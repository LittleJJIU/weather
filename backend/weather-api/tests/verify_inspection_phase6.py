"""Opt-in local Qwen tokenizer/vLLM and temporary Chroma reconciliation check.

No business transcript, profile or alarm service is modified. --run checks the
local tokenizer; --vllm additionally sends synthetic requests to configured Qwen.
"""
import argparse
import json
import tempfile
from dataclasses import asdict
from pathlib import Path

import requests
from dotenv import load_dotenv

from app.services.inspection_agent.token_budget import TokenBudgetManager, MemoryMessage
from app.services.inspection_agent.tool_registry import TOOLS
from app.services.inspection_llm import SYSTEM_PROMPT, load_settings


def verify_profiles():
    import chromadb
    from chromadb.config import Settings
    from app.services.inspection_agent.memory.chroma_memory import InspectionChromaArchive
    from app.services.inspection_agent.memory.profile import ProfileGenerator
    with tempfile.TemporaryDirectory(prefix='phase6-real-profile-') as folder:
        archive = InspectionChromaArchive(client=chromadb.PersistentClient(
            path=folder, settings=Settings(anonymized_telemetry=False)))
        current = archive.update_profile(101, {
            'preferences': ['偏好使用中文回答技术问题'],
            'project_context': ['目前负责北桥巡检项目'],
            'long_term_needs': ['希望每周获得巡检趋势报告']})
        messages = [
            {'sequence': 1, 'role': 'user', 'content':
             '北桥项目已经结束，目前负责隧道裂缝巡检。以后不用每周生成巡检趋势报告了。'},
            {'sequence': 2, 'role': 'assistant', 'content': '已了解变化。'}]
        generator = ProfileGenerator()
        additions = generator.extract(messages, 'phase6-real-update')
        operations = generator.reconcile(current, additions, messages, 'phase6-real-update')
        updated = archive.reconcile_profile(101, operations, 'synthetic', 1, 2,
                                            expected_version=current.version)
        assert any('隧道' in value for value in updated.data['project_context'])
        assert not any('北桥' in value for value in updated.data['project_context'])
        assert updated.data['long_term_needs'] == []
        assert updated.data['preferences'] == ['偏好使用中文回答技术问题']
        repeat = [
            {'sequence': 3, 'role': 'user', 'content': '目前仍然负责隧道裂缝巡检项目。'},
            {'sequence': 4, 'role': 'assistant', 'content': '明白。'}]
        operations = generator.reconcile(updated, generator.extract(repeat, 'phase6-repeat'),
                                         repeat, 'phase6-repeat')
        repeated = archive.reconcile_profile(101, operations, 'synthetic', 3, 4,
                                             expected_version=updated.version)
        assert len(repeated.data['project_context']) == 1
        print('PASS: real Qwen/BGE/temporary Chroma profile update, cancellation, KEEP and deduplication')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true')
    parser.add_argument('--vllm', action='store_true')
    parser.add_argument('--profiles', action='store_true',
                        help='also verify real Qwen profile reconciliation in temporary Chroma with local BGE')
    args = parser.parse_args()
    if not args.run:
        print('未执行；添加 --run，真实服务再添加 --vllm。')
        return 2
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    manager = TokenBudgetManager()
    tools = [spec.openai_schema() for spec in TOOLS.values()]
    chinese = '用户负责桥梁巡检，希望每周提供中文裂缝趋势报告。'
    count = manager.text_tokens(chinese)
    print('Chinese chars=', len(chinese), 'Qwen tokens=', count)
    messages = [MemoryMessage('system', '用户画像资料。' * 1000, 'profile', 1),
                MemoryMessage('system', '相关历史：北桥项目。' * 1000, 'history', 0.5),
                MemoryMessage('system', '会话摘要：用户负责巡检。' * 1000, 'summary')]
    for index in range(4):
        messages.extend([MemoryMessage('user', '此前用户问题。' * 300, 'recent'),
                         MemoryMessage('assistant', '此前巡检回答。' * 300, 'recent')])
    messages.append({'role': 'user', 'content': '这是一条预算联调合成请求，请只回答“已验证”，无需调用工具。'})
    initial = manager.fit(messages, SYSTEM_PROMPT, tools)
    assert initial.report.trimmed_items > 0
    assert initial.report.input_tokens + initial.output_tokens + manager.settings.safety_margin <= 8192
    print('initial_budget=', asdict(initial.report))
    if not args.vllm:
        print('PASS: local Qwen tokenizer and bounded Chinese context')
        return 0
    base, model, key = load_settings('phase6-verification')
    origin = base.removesuffix('/v1')
    session = requests.Session()
    session.trust_env = False
    session.headers['Authorization'] = 'Bearer ' + key
    # Compare full rendered tool schemas and all three loop message structures.
    call = {'role': 'assistant', 'content': None, 'tool_calls': [{
        'id': 'synthetic-call', 'type': 'function',
        'function': {'name': 'get_recent_alarms', 'arguments': '{}'}}]}
    result = {'success': True, 'source': 'synthetic-verification-only', 'total': 123,
              'type': 'DANGER', 'start_time': '2026-11-01 00:00:00',
              'end_time': '2026-11-03 00:00:00', 'returned_count': 20,
              'records': [{'id': i, 'location_desc': '合成位置描述' * 400} for i in range(20)]}
    second = manager.fit([*initial, call, {'role': 'tool', 'tool_call_id': 'synthetic-call',
                                          'content': json.dumps(result, ensure_ascii=False)}],
                         SYSTEM_PROMPT, tools)
    third = manager.fit([*second, {'role': 'assistant', 'content': '请根据已验证结果回答。'}],
                        SYSTEM_PROMPT, tools)
    for index, fitted in enumerate((initial, second, third), 1):
        wire = [{'role': 'system', 'content': SYSTEM_PROMPT}, *[dict(item) for item in fitted]]
        response = session.post(origin + '/tokenize', json={
            'model': model, 'messages': wire, 'tools': tools, 'add_generation_prompt': True},
            timeout=(3, 30))
        response.raise_for_status()
        remote_count = response.json()['count']
        delta = remote_count - fitted.report.input_tokens
        print('round=', index, 'local=', fitted.report.input_tokens, 'vllm=', remote_count, 'delta=', delta)
        assert abs(delta) <= manager.settings.template_margin
        assert remote_count + fitted.output_tokens <= manager.settings.model_window
        completion = session.post(base + '/chat/completions', json={
            'model': model, 'messages': wire, 'tools': tools, 'tool_choice': 'auto',
            'max_tokens': fitted.output_tokens, 'temperature': 0, 'stream': False}, timeout=(3, 100))
        completion.raise_for_status()
        actual = completion.json()['usage']['prompt_tokens']
        assert abs(actual - fitted.report.input_tokens) <= manager.settings.template_margin
        print('completion_round=', index, 'http=', completion.status_code, 'prompt_tokens=', actual)
    session.close()
    print('PASS: local tokenizer matches real vLLM; three bounded synthetic requests accepted')
    if args.profiles:
        verify_profiles()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
