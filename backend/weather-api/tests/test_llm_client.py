import json
import time
import unittest
from unittest.mock import MagicMock, patch

import requests
from urllib3.exceptions import ReadTimeoutError

from app.llm.client import LLMClient
from app.llm.config import LLMConfig
from app.llm.errors import AgentError


class ConfigTests(unittest.TestCase):
    def config(self, **values):
        with patch.dict('os.environ', values, clear=True), patch('app.llm.config.load_dotenv'):
            return LLMConfig.from_env()

    def test_missing_or_explicitly_disabled_config_does_not_block_startup(self):
        self.assertFalse(self.config().enabled)
        self.assertFalse(self.config(LLM_ENABLED='false', LLM_BASE_URL='invalid', LLM_TIMEOUT_SECONDS='invalid').enabled)

    def test_existing_three_field_configuration_is_supported_without_rewriting_secrets(self):
        config = self.config(LLM_BASE_URL='http://127.0.0.1:4000/v1', LLM_API_KEY='private-test', LLM_MODEL='qwen3-vl-8b-thinking')
        self.assertTrue(config.enabled)
        self.assertEqual(config.allowed_roles, ('admin',))
        self.assertEqual(config.max_tokens, 4096)
        self.assertEqual(config.max_images_per_request, 6)
        self.assertEqual(config.review_frames_per_batch, 160)
        self.assertEqual(config.review_timeout_seconds, 600)
        self.assertEqual(config.video_frame_stride, 2)
        self.assertEqual(config.thinking_token_budget, 0)
        self.assertNotIn('private-test', repr(config))

    def test_video_stride_is_configurable_and_rejects_unsafe_values(self):
        values = dict(LLM_ENABLED='true', LLM_BASE_URL='http://127.0.0.1:4000/v1', LLM_API_KEY='test', LLM_MODEL='model')
        self.assertEqual(self.config(**values, LLM_VIDEO_FRAME_STRIDE='4').video_frame_stride, 4)
        for stride in ['0', '-1', '31', '1.5', 'invalid']:
            with self.subTest(stride=stride), self.assertRaises(AgentError):
                self.config(**values, LLM_VIDEO_FRAME_STRIDE=stride)

    def test_thinking_budget_leaves_room_for_final_answer(self):
        values = dict(LLM_ENABLED='true', LLM_BASE_URL='http://127.0.0.1:4000/v1', LLM_API_KEY='test', LLM_MODEL='model', LLM_MAX_TOKENS='8192')
        self.assertEqual(self.config(**values, LLM_THINKING_TOKEN_BUDGET='4096').thinking_token_budget, 4096)
        for budget in ['-1', '8192', '16384', 'invalid']:
            with self.subTest(budget=budget), self.assertRaises(AgentError):
                self.config(**values, LLM_THINKING_TOKEN_BUDGET=budget)
        with self.assertRaises(AgentError) as failure:
            self.config(**{**values, 'LLM_MAX_TOKENS': '16384'})
        self.assertIn('LLM_MAX_TOKENS', failure.exception.message)
        self.assertIn('8192', failure.exception.message)

    def test_bad_or_unsafe_enabled_config_has_only_curated_error(self):
        for url in ['http://remote.example/v1', 'http://user:password@127.0.0.1/v1', 'http://127.0.0.1/v1?key=secret', 'http://127.0.0.1:bad/v1']:
            with self.subTest(url=url), self.assertRaises(AgentError) as raised:
                self.config(LLM_ENABLED='true', LLM_BASE_URL=url, LLM_API_KEY='private-test', LLM_MODEL='model')
            self.assertEqual(raised.exception.status_code, 503)
            self.assertNotIn('private-test', str(raised.exception))
            self.assertNotIn(url, str(raised.exception))


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.config = LLMConfig('http://127.0.0.1:4000/v1', 'private-test', enabled=True)
        self.session = MagicMock()
        self.session.__enter__.return_value = self.session
        self.response = MagicMock(status_code=200)
        self.response.__enter__.return_value = self.response
        self.session.post.return_value = self.response
        self.client = LLMClient(self.config, lambda: self.session)
        self.data = {'choices': [{'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': '回答'}}]}

    def complete(self):
        self.response.iter_content.return_value = [json.dumps(self.data).encode()]
        return self.client.complete([{'role': 'user', 'content': 'test'}], deadline=time.monotonic() + 10)

    def test_request_is_backend_only_bounded_and_does_not_follow_redirects(self):
        self.assertEqual(self.complete()['content'], '回答')
        self.assertFalse(self.session.trust_env)
        kwargs = self.session.post.call_args.kwargs
        self.assertFalse(kwargs['allow_redirects'])
        self.assertFalse(kwargs['json']['stream'])
        self.assertNotIn('tools', kwargs['json'])
        self.assertNotIn('thinking_token_budget', kwargs['json'])

    def test_native_thinking_budget_is_sent_without_logging_reasoning_or_credentials(self):
        from dataclasses import replace
        self.client.config = replace(self.config, max_tokens=8192, thinking_token_budget=4096)
        self.data['choices'][0]['message']['reasoning_content'] = 'private-reasoning'
        self.data['usage'] = {'prompt_tokens': 100, 'completion_tokens': 4300,
                              'completion_tokens_details': {'reasoning_tokens': 4096}}
        with self.assertLogs('traffic.agent.llm', level='INFO') as logs:
            self.complete()
        payload = self.session.post.call_args.kwargs['json']
        self.assertEqual(payload['max_tokens'], 8192)
        self.assertEqual(payload['thinking_token_budget'], 4096)
        output = '\n'.join(logs.output)
        self.assertIn('reasoning_tokens=4096', output)
        self.assertNotIn('private-test', output)
        self.assertNotIn('private-reasoning', output)

    def test_media_options_do_not_override_model_or_enable_arbitrary_fields(self):
        self.response.iter_content.return_value = [json.dumps(self.data).encode()]
        self.client.complete([], deadline=time.monotonic() + 10,
                             media_options={'mm_processor_kwargs': {'do_sample_frames': False}})
        payload = self.session.post.call_args.kwargs['json']
        self.assertEqual(payload['model'], self.config.model)
        self.assertFalse(payload['mm_processor_kwargs']['do_sample_frames'])
        with self.assertRaises(AgentError):
            self.client.complete([], deadline=time.monotonic() + 10, media_options={'model': 'another-model'})

    def test_upstream_errors_do_not_leak_keys_or_expire_weather_login(self):
        for status, code, local_status in [(401, 'upstream_auth_error', 502), (403, 'upstream_auth_error', 502),
                                          (429, 'upstream_rate_limited', 503), (503, 'upstream_unavailable', 502),
                                          (504, 'timeout', 504), (302, 'upstream_unavailable', 502),
                                          (400, 'upstream_input_rejected', 502), (413, 'upstream_input_rejected', 502)]:
            self.response.status_code = status
            with self.subTest(status=status), self.assertRaises(AgentError) as raised:
                self.complete()
            self.assertEqual((raised.exception.code, raised.exception.status_code), (code, local_status))
            self.assertNotIn('private-test', str(raised.exception))

    def test_connection_and_timeout_errors_are_safe(self):
        for error, code in [(requests.Timeout('private-test'), 'timeout'), (requests.ConnectionError('private-test'), 'connection_failed')]:
            self.session.post.side_effect = error
            with self.assertRaises(AgentError) as raised:
                self.complete()
            self.assertEqual(raised.exception.code, code)
            self.assertNotIn('private-test', str(raised.exception))

    def test_malformed_truncated_and_oversized_outputs_are_not_success(self):
        for data in [{}, {'choices': []}, {'choices': [{'finish_reason': 'length', 'message': {'role': 'assistant'}}]}]:
            self.data = data
            with self.assertRaises(AgentError):
                self.complete()
        self.response.iter_content.return_value = [b'x' * (2 * 1024 * 1024 + 1)]
        with self.assertRaises(AgentError):
            self.client.complete([], deadline=time.monotonic() + 10)

    def test_expired_deadline_never_calls_gateway(self):
        with self.assertRaises(AgentError):
            self.client.complete([], deadline=time.monotonic() - 1)
        self.session.post.assert_not_called()

    def test_timeout_while_reading_response_is_not_misclassified_as_connection_failure(self):
        self.response.iter_content.side_effect = requests.ConnectionError(ReadTimeoutError(None, None, 'private-test'))
        with self.assertRaises(AgentError) as raised:
            self.complete()
        self.assertEqual((raised.exception.code, raised.exception.status_code), ('timeout', 504))
        self.assertNotIn('private-test', str(raised.exception))

    def test_partial_final_answer_is_preserved_and_marked_without_retry(self):
        self.data = {'choices': [{'finish_reason': 'length', 'message': {
            'role': 'assistant', 'content': '<think>private-reasoning</think>当前没有足够的交通采样',
            'reasoning_content': 'private-reasoning'}}]}
        result = self.complete()
        self.assertEqual(result['content'], '当前没有足够的交通采样')
        self.assertTrue(result['_truncated'])
        self.session.post.assert_called_once()
        self.assertEqual(self.session.post.call_args.kwargs['json']['max_tokens'], 4096)

    def test_reasoning_only_output_limit_does_not_become_a_visible_answer(self):
        for content in [None, '<think>private-incomplete', '<think>private-reasoning</think>']:
            self.data = {'choices': [{'finish_reason': 'length', 'message': {
                'role': 'assistant', 'content': content, 'reasoning_content': 'private-reasoning'}}]}
            with self.subTest(content=content), self.assertRaises(AgentError) as raised:
                self.complete()
            self.assertEqual(raised.exception.code, 'output_limit')
            self.assertNotIn('private-', str(raised.exception))

    def test_upstream_shortened_output_budget_reports_counts_without_reasoning(self):
        from dataclasses import replace
        self.client.config = replace(self.config, max_tokens=8192, thinking_token_budget=4096)
        self.data = {'choices': [{'finish_reason': 'length', 'message': {
            'role': 'assistant', 'content': None, 'reasoning_content': 'private-reasoning'}}],
            'usage': {'prompt_tokens': 15425, 'completion_tokens': 959}}
        with self.assertRaises(AgentError) as failure:
            self.complete()
        self.assertIn('15425', failure.exception.message)
        self.assertIn('959', failure.exception.message)
        self.assertIn('8192', failure.exception.message)
        self.assertIn('上游上下文', failure.exception.message)
        self.assertNotIn('private-', failure.exception.message)

    def test_truncated_tool_call_is_rejected_even_with_parseable_arguments(self):
        self.data = {'choices': [{'finish_reason': 'length', 'message': {
            'role': 'assistant', 'content': None, 'tool_calls': [
                {'id': 'call-1', 'type': 'function', 'function': {'name': 'safe_query', 'arguments': '{}'}}]}}]}
        with self.assertRaises(AgentError) as raised:
            self.complete()
        self.assertEqual(raised.exception.code, 'output_limit')


if __name__ == '__main__':
    unittest.main()
