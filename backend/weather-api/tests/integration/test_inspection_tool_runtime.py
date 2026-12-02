"""Real SQL fences and atomic Redis Lua; no model/vector/business network required."""
import copy
import json
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import fakeredis
from fastapi import HTTPException
from app.services.inspection_agent import orchestrator
from app.services.inspection_agent.circuit_breaker import CircuitBreaker, BREAKER_NAMESPACE
from app.services.inspection_agent.knowledge_revision import SQLRevisionStore, KnowledgeRevision, RevisionUnavailable
from app.services.inspection_agent.tool_cache import CACHE_NAMESPACE, ToolCache
from app.services.inspection_agent.tool_registry import KNOWLEDGE_TOOL, ALARM_TOOL
from app.services.inspection_agent.tool_runtime import ToolRuntime, STATS_NAMESPACE
from app.services.inspection_agent.tools.knowledge import KnowledgeToolError
from app.services.inspection_agent.tools.alarms import AlarmToolError
from tests.fixtures.tool_runtime_fixtures import revision_store
from tests.integration.test_inspection_agent_rag_tool import knowledge_result, PassBudget, assistant_calls, tool_call, final, USER, NOW


class RuntimeTest(unittest.TestCase):
    def setUp(self):
        self.revisions = revision_store(self)
        self.server = fakeredis.FakeServer()
        self.client = self.new_client()
        self.runtime = self.new_runtime()
        self.handler = MagicMock(side_effect=lambda *_: knowledge_result())
        self.spec = replace(KNOWLEDGE_TOOL, handler=self.handler)
        self.args = {'query': 'Go1 连接', 'top_k': 3}
        self.context = SimpleNamespace(user=USER, token='token')

    def new_client(self):
        return fakeredis.FakeRedis(server=self.server, decode_responses=True)

    def new_runtime(self, **kwargs):
        runtime = ToolRuntime(self.new_client(), SQLRevisionStore(self.revisions.scope, self.revisions.sessions),
                              config_version=lambda: 'test-config-v1', **kwargs)
        self.addCleanup(runtime.close)
        return runtime

    def execute(self, **args):
        return self.runtime.execute(self.spec, self.context, {**self.args, **args})

    def age_open(self, name=KNOWLEDGE_TOOL.name):
        key = BREAKER_NAMESPACE + name
        self.client.hset(key, 'opened', time.time() - 61)

    def open_rag(self):
        self.handler.side_effect = KnowledgeToolError('knowledge_unavailable', '项目资料未能核实。')
        for _ in range(5): self.assertFalse(self.execute().result['success'])
        self.assertEqual(self.handler.call_count, 5)

    def test_normalized_query_top_k_config_ttl_and_copy_isolation(self):
        first = self.execute()
        self.assertTrue(first.handler_executed); self.assertFalse(first.cached)
        first.result['chunks'][0]['content'] = 'MUTATED'
        cached = self.execute(query='  Go1\n连接 ')
        self.assertTrue(cached.cached); self.assertFalse(cached.handler_executed)
        self.assertNotEqual(cached.result['chunks'][0]['content'], 'MUTATED')
        cached.result['chunks'].clear()
        self.assertTrue(self.execute().result['chunks'])
        self.execute(top_k=2); self.assertEqual(self.handler.call_count, 2)
        self.runtime.config_version = lambda: 'test-config-v2'
        self.execute(); self.assertEqual(self.handler.call_count, 3)
        for key in self.client.scan_iter(CACHE_NAMESPACE + '*'): self.client.pexpire(key, 1)
        time.sleep(0.01)
        self.execute(); self.assertEqual(self.handler.call_count, 4)
        keys = list(self.client.scan_iter(CACHE_NAMESPACE + '*'))
        self.assertTrue(keys); self.assertTrue(all(self.client.pttl(key) <= 300000 for key in keys))

    def test_only_valid_nonempty_success_can_be_cached(self):
        for result in [knowledge_result(False), {'success': False, 'code': 'knowledge_disabled'},
                       {'success': True, 'found': True, 'chunks': [{}], 'returned_count': 1},
                       {'success': 'yes'}]:
            self.handler.side_effect = lambda *_: copy.deepcopy(result)
            self.execute(); self.execute()
            self.assertFalse(list(self.client.scan_iter(CACHE_NAMESPACE + '*')))
        self.handler.side_effect = lambda *_: knowledge_result()
        self.assertTrue(self.execute().result['success'])
        self.assertTrue(self.execute().cached)

    def test_corrupted_cache_is_bypassed_and_never_used_as_sources(self):
        self.execute()
        for key in self.client.scan_iter(CACHE_NAMESPACE + '*'):
            self.client.set(key, '{"success":true,"found":true,"chunks":[{}]}')
        result = self.execute()
        self.assertFalse(result.cached); self.assertTrue(result.result['success'])
        self.assertEqual(self.handler.call_count, 2)

    def test_cross_worker_cache_revision_and_statistics(self):
        second = self.new_runtime()
        self.execute()
        self.assertTrue(second.execute(self.spec, self.context, self.args).cached)
        stats = second.stats(self.spec.name)
        self.assertEqual(stats['scope'], 'redis')
        self.assertEqual((stats['success'], stats['cache_hits'], stats['handler_calls']), (2, 1, 1))
        before = self.revisions.snapshot()
        with SQLRevisionStore(self.revisions.scope, self.revisions.sessions).mutation():
            self.assertTrue(second.revisions.snapshot()[1])
            self.assertEqual(second.execute(self.spec, self.context, self.args).result['code'], 'knowledge_updating')
        self.assertNotEqual(self.revisions.snapshot()[0], before[0])
        self.assertFalse(second.execute(self.spec, self.context, self.args).cached)
        self.assertEqual(self.handler.call_count, 2)

    def test_update_overlaps_cache_hit_does_not_return_cached_data(self):
        self.execute()
        get = self.runtime.cache.get
        def overlap(key):
            value = get(key)
            with self.revisions.mutation(): pass
            return value
        with patch.object(self.runtime.cache, 'get', side_effect=overlap):
            result = self.execute()
        self.assertFalse(result.cached)
        self.assertNotIn('chunks', result.result)  # Old snapshot cannot become evidence.

    def test_old_inflight_retrieval_cannot_fill_new_revision(self):
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def slow(*_):
            started.set(); release.wait(3); return knowledge_result()
        self.handler.side_effect = slow
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.execute)
            self.assertTrue(started.wait(2))
            with self.revisions.mutation(): pass
            release.set(); result = future.result(3)
        self.assertEqual(result.result['code'], 'knowledge_revision_changed')
        self.assertFalse(list(self.client.scan_iter(CACHE_NAMESPACE + '*')))
        self.handler.side_effect = lambda *_: knowledge_result()
        self.assertFalse(self.execute().cached)

    def test_revision_unavailable_bypasses_cache(self):
        self.execute()
        with patch.object(self.runtime.revisions, 'snapshot', side_effect=RuntimeError('private')):
            self.assertTrue(self.execute().result['success'])
            self.assertFalse(self.execute().cached)
        self.assertEqual(self.handler.call_count, 3)

    def test_redis_down_bypasses_cache_and_falls_back_to_local_breaker(self):
        broken = MagicMock()
        broken.get.side_effect = broken.eval.side_effect = broken.pipeline.side_effect = RuntimeError('private')
        self.runtime.cache.client = self.runtime.breaker.client = broken
        self.assertTrue(self.execute().result['success']); self.assertFalse(self.execute().cached)
        self.assertEqual(self.handler.call_count, 2)
        self.open_rag_after_reset()
        self.assertEqual(self.execute().result['code'], 'tool_circuit_open')
        self.assertEqual(self.runtime.stats(self.spec.name, shared=False)['scope'], 'process')

    def open_rag_after_reset(self):
        self.handler.reset_mock()
        self.open_rag()

    def test_alarms_ignore_ttl_even_if_spec_is_accidentally_cache_enabled(self):
        handler = MagicMock(return_value={'success': True, 'total': 0, 'records': []})
        spec = replace(ALARM_TOOL, cache_ttl=300, handler=handler)
        for _ in range(3):
            result = self.runtime.execute(spec, self.context, {})
            self.assertFalse(result.cached); self.assertTrue(result.handler_executed)
        self.assertEqual(handler.call_count, 3)
        self.assertFalse(list(self.client.scan_iter(CACHE_NAMESPACE + '*')))

    def test_five_failures_open_and_open_rejections_do_not_count_as_downstream(self):
        self.open_rag()
        for _ in range(5): self.assertEqual(self.execute().result['code'], 'tool_circuit_open')
        self.assertEqual(self.handler.call_count, 5)
        handler = MagicMock(return_value={'success': True})
        self.assertTrue(self.runtime.execute(replace(ALARM_TOOL, handler=handler), self.context, {}).result['success'])
        self.assertEqual(self.runtime.stats(self.spec.name)['rejected'], 5)

    def test_shared_half_open_single_probe_success_failure_and_stale_completions(self):
        self.open_rag(); second = self.new_runtime()
        self.assertFalse(second.breaker.acquire(self.spec.name, self.spec).allowed)
        self.age_open()
        barrier = threading.Barrier(12)
        def acquire(i):
            barrier.wait(3)
            return (self.runtime if i % 2 else second).breaker.acquire(self.spec.name, self.spec)
        with ThreadPoolExecutor(max_workers=12) as pool: permits = list(pool.map(acquire, range(12)))
        self.assertEqual(sum(permit.allowed for permit in permits), 1)
        probe = next(item for item in permits if item.allowed)
        self.assertEqual(probe.state, 'HALF_OPEN')
        second.breaker.record(self.spec.name, self.spec, probe, 'failure')
        self.assertFalse(self.runtime.breaker.acquire(self.spec.name, self.spec).allowed)
        self.age_open()
        next_probe = second.breaker.acquire(self.spec.name, self.spec)
        self.runtime.breaker.record(self.spec.name, self.spec, probe, 'success')
        self.assertFalse(self.runtime.breaker.acquire(self.spec.name, self.spec).allowed)
        second.breaker.record(self.spec.name, self.spec, next_probe, 'success')
        self.assertEqual(self.runtime.breaker.acquire(self.spec.name, self.spec).state, 'CLOSED')

    def test_local_three_states_and_abandoned_probe_deadline(self):
        clock = [0]
        breaker = CircuitBreaker(clock=lambda: clock[0])
        for _ in range(5):
            permit = breaker.acquire(self.spec.name, self.spec)
            breaker.record(self.spec.name, self.spec, permit, 'failure')
        self.assertFalse(breaker.acquire(self.spec.name, self.spec).allowed)
        clock[0] = 61
        probe = breaker.acquire(self.spec.name, self.spec)
        self.assertTrue(probe.allowed); self.assertEqual(probe.state, 'HALF_OPEN')
        self.assertFalse(breaker.acquire(self.spec.name, self.spec).allowed)
        clock[0] = 61 + self.spec.timeout_seconds + 6
        self.assertFalse(breaker.acquire(self.spec.name, self.spec).allowed)
        breaker.record(self.spec.name, self.spec, probe, 'success')
        self.assertFalse(breaker.acquire(self.spec.name, self.spec).allowed)
        clock[0] += 61
        probe = breaker.acquire(self.spec.name, self.spec)
        breaker.record(self.spec.name, self.spec, probe, 'success')
        self.assertEqual(breaker.acquire(self.spec.name, self.spec).state, 'CLOSED')

    def test_permission_arguments_disabled_and_empty_are_not_infrastructure_failures(self):
        for code in ['alarm_forbidden', 'alarm_auth_error', 'invalid_tool_arguments', 'knowledge_disabled']:
            self.handler.side_effect = KnowledgeToolError(code, '拒绝或未启用')
            for _ in range(6): self.assertEqual(self.execute().result['code'], code)
        self.handler.side_effect = lambda *_: knowledge_result(False)
        for _ in range(6): self.assertTrue(self.execute().result['success'])
        self.assertEqual(self.runtime.breaker.acquire(self.spec.name, self.spec).state, 'CLOSED')

    def test_timeout_has_bounded_capacity_and_late_result_cannot_cache(self):
        runtime = self.new_runtime(workers=1)
        release, ended = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def slow(*_):
            release.wait(3); ended.set(); return knowledge_result()
        spec = replace(self.spec, handler=slow, timeout_seconds=0.02)
        self.assertEqual(runtime.execute(spec, self.context, self.args).result['code'], 'tool_timeout')
        self.assertEqual(runtime.execute(spec, self.context, self.args).result['code'], 'tool_runtime_busy')
        release.set(); self.assertTrue(ended.wait(2))
        self.assertFalse(list(self.client.scan_iter(CACHE_NAMESPACE + '*')))

    def test_cache_hit_still_calls_qwen_and_reports_actual_provenance(self):
        traces, sources = [], []
        def run(answer):
            replies = [assistant_calls(tool_call(self.spec.name, json.dumps(self.args), 'k')), final(answer)]
            trace, collector = [], []
            with patch.object(orchestrator, 'get_tool_runtime', return_value=self.runtime), \
                    patch.object(orchestrator, 'TOOLS', {**orchestrator.TOOLS, self.spec.name: self.spec}), \
                    patch.object(orchestrator, 'TokenBudgetManager', return_value=PassBudget()), \
                    patch.object(orchestrator, 'now_shanghai', return_value=NOW), \
                    patch.object(orchestrator, 'complete_turn', side_effect=[(r, 'qwen') for r in replies]) as model:
                result = orchestrator.run_legacy_agent([{'role': 'user', 'content': 'Go1怎么连接'}], answer,
                                                USER, 'token', trace, collector)
            self.assertEqual(model.call_count, 2)
            traces.append(trace); sources.append(collector)
            return result[0]
        self.assertNotEqual(run('本轮回答一'), run('本轮回答二'))
        self.assertEqual(self.handler.call_count, 1)
        event = next(item for item in traces[-1] if item['event'] == 'tool')
        self.assertTrue(event['cached']); self.assertFalse(event['handler_executed'])
        self.assertEqual(event['knowledge_execution']['state'], 'FOUND')
        self.assertEqual(sources[0], sources[1]); self.assertTrue(sources[1])

    def test_rag_open_allows_disclosed_general_answer_alarms_open_fail_closed(self):
        self.open_rag()
        with patch.object(orchestrator, 'get_tool_runtime', return_value=self.runtime), \
                patch.object(orchestrator, 'TOOLS', {**orchestrator.TOOLS, self.spec.name: self.spec}), \
                patch.object(orchestrator, 'TokenBudgetManager', return_value=PassBudget()), \
                patch.object(orchestrator, 'now_shanghai', return_value=NOW), \
                patch.object(orchestrator, 'complete_turn', side_effect=[
                    (assistant_calls(tool_call(self.spec.name, json.dumps(self.args), 'k')), 'qwen'),
                    (final('未能核实项目资料；一般知识可用于初步参考。'), 'qwen')]):
            trace = []
            orchestrator.run_legacy_agent([{'role': 'user', 'content': 'Go1怎么连接'}], 'r', USER, 'token', trace)
        self.assertEqual(trace[-1]['knowledge_execution']['state'], 'FAILED')
        handler = MagicMock(side_effect=AlarmToolError('alarm_timeout', '查询超时'))
        spec = replace(ALARM_TOOL, handler=handler)
        for _ in range(5): self.runtime.execute(spec, self.context, {})
        with patch.object(orchestrator, 'get_tool_runtime', return_value=self.runtime), \
                patch.object(orchestrator, 'TOOLS', {**orchestrator.TOOLS, spec.name: spec}), \
                patch.object(orchestrator, 'TokenBudgetManager', return_value=PassBudget()), \
                patch.object(orchestrator, 'now_shanghai', return_value=NOW), \
                patch.object(orchestrator, 'complete_turn', side_effect=[
                    (assistant_calls(tool_call(spec.name, '{}', 'a')), 'qwen'),
                    (final('历史统计为9条'), 'qwen'), (final('共9条'), 'qwen')]):
            with self.assertRaises(HTTPException) as error:
                orchestrator.run_legacy_agent([{'role': 'user', 'content': '查询裂缝告警'}], 'a', USER, 'token')
        self.assertEqual(error.exception.detail['code'], 'alarm_query_incomplete')
        self.assertEqual(handler.call_count, 5)

    def test_invalid_arguments_are_rejected_before_runtime_or_breaker(self):
        with patch.object(orchestrator, 'get_tool_runtime', return_value=self.runtime) as runtime, \
                patch.object(orchestrator, 'TokenBudgetManager', return_value=PassBudget()), \
                patch.object(orchestrator, 'now_shanghai', return_value=NOW), \
                patch.object(orchestrator, 'complete_turn', side_effect=[
                    (assistant_calls(tool_call(self.spec.name, '{"query":"x","top_k":99}', 'k')), 'qwen'),
                    (final('未能核实项目资料，可以提供一般性说明。'), 'qwen')]):
            orchestrator.run_legacy_agent([{'role': 'user', 'content': 'Go1连接'}], 'r', USER, 'token')
            runtime.assert_not_called()
        self.assertFalse(list(self.client.scan_iter(BREAKER_NAMESPACE + '*')))

    def test_invalid_downstream_response_counts_towards_breaker(self):
        self.handler.side_effect = lambda *_: {'success': True, 'found': True, 'chunks': [{}]}
        for _ in range(5):
            self.assertEqual(self.execute().result['code'], 'knowledge_invalid_response')
        self.assertEqual(self.execute().result['code'], 'tool_circuit_open')
        self.assertEqual(self.handler.call_count, 5)

    def test_stalled_rag_cannot_consume_live_alarm_execution_capacity(self):
        runtime = self.new_runtime(workers=1)
        release = threading.Event()
        self.addCleanup(release.set)
        def slow(*_):
            release.wait(3); return knowledge_result()
        spec = replace(self.spec, handler=slow, timeout_seconds=0.02)
        self.assertEqual(runtime.execute(spec, self.context, self.args).result['code'], 'tool_timeout')
        alarm = replace(ALARM_TOOL, handler=lambda *_: {'success': True, 'total': 0, 'records': []})
        self.assertTrue(runtime.execute(alarm, self.context, {}).result['success'])
        release.set()



class RevisionProtocolTest(unittest.TestCase):
    def setUp(self):
        self.store = revision_store(self)

    def test_success_and_confirmed_rollback_publish_fresh_revisions(self):
        before = self.store.snapshot()
        with self.store.mutation():
            during = self.store.snapshot()
            self.assertTrue(during[1]); self.assertNotEqual(before[0], during[0])
        after = self.store.snapshot()
        self.assertFalse(after[1]); self.assertNotEqual(after[0], during[0])
        with self.assertRaises(ValueError):
            with self.store.mutation() as mutation:
                mutation.restored = True
                raise ValueError('confirmed rollback')
        self.assertFalse(self.store.snapshot()[1])
        self.assertNotEqual(self.store.snapshot()[0], after[0])

    def test_unknown_rollback_or_publication_failure_keep_durable_fence(self):
        with self.assertRaises(ValueError):
            with self.store.mutation() as mutation:
                mutation.restored = False
                raise ValueError('unknown partial write')
        reader = SQLRevisionStore(self.store.scope, self.store.sessions, wait_seconds=0)
        self.assertTrue(reader.snapshot()[1])
        with self.assertRaises(RevisionUnavailable):
            with reader.mutation(): self.fail('Cannot permit another writer')

    def test_publish_failure_cannot_reactivate_old_keys(self):
        before = self.store.snapshot()
        with patch.object(self.store, '_publish', side_effect=RuntimeError('db unavailable')):
            with self.assertRaises(RevisionUnavailable):
                with self.store.mutation(): pass
        self.assertTrue(self.store.snapshot()[1])
        self.assertNotEqual(self.store.snapshot()[0], before[0])

    def test_owner_fence_rejects_late_publication(self):
        with self.assertRaises(RevisionUnavailable):
            with self.store.mutation():
                with self.store.sessions() as db:
                    db.query(KnowledgeRevision).filter_by(scope=self.store.scope).update({'owner': 'other-owner'})
                    db.commit()
        self.assertTrue(self.store.snapshot()[1])

    def test_unconfirmed_normal_exit_cannot_publish(self):
        with self.assertRaises(RevisionUnavailable):
            with self.store.mutation() as mutation:
                mutation.restored = False
        self.assertTrue(self.store.snapshot()[1])
