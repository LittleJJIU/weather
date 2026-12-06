"""Intent embedding breaker, deadline, warmup and isolation tests."""
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

from app.services.inspection_agent.circuit_breaker import CircuitBreaker
from app.services.inspection_agent.intent_config import IntentRetrievalConfig
from app.services.inspection_agent.intent_embedding import IntentExampleRetriever


class GoodEmbedding:
    def __init__(self):
        self.calls = 0

    def __call__(self, texts):
        self.calls += 1
        return [[1.0, float(index + 1)] for index, _ in enumerate(texts)]


class FailingEmbedding:
    def __init__(self):
        self.calls = 0

    def __call__(self, texts):
        self.calls += 1
        raise RuntimeError('backend unavailable')


class BlockingEmbedding:
    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()
        self.calls = 0

    def __call__(self, texts):
        self.calls += 1
        self.started.set()
        self.release.wait(3)
        return [[1.0, float(index + 1)] for index, _ in enumerate(texts)]


def config(**values):
    defaults = dict(timeout_seconds=0.1, warmup_timeout_seconds=0.5,
                    failure_threshold=2, recovery_seconds=1.0,
                    max_concurrency=1, queue_capacity=0)
    defaults.update(values)
    return IntentRetrievalConfig(**defaults)


class IntentEmbeddingRuntimeTest(unittest.TestCase):
    def retriever(self, embedding, *, clock=None, **settings):
        breaker = CircuitBreaker(clock=clock or time.monotonic)
        value = IntentExampleRetriever(config(**settings), embedding_function=embedding,
                                       breaker=breaker)
        self.addCleanup(value.close)
        return value

    def test_normal_retrieval_caches_examples_and_reports_monitor_fields(self):
        embedding = GoodEmbedding()
        retriever = self.retriever(embedding)
        first, diagnostics = retriever.retrieve_with_diagnostics('检测这张图片是否有裂缝')
        second = retriever.retrieve('查询最近告警')
        self.assertEqual(first[0].backend, 'bge-m3')
        self.assertEqual(second[0].backend, 'bge-m3')
        self.assertEqual(embedding.calls, 2)  # examples+query once, then query only
        self.assertEqual(diagnostics['circuit_breaker_state'], 'CLOSED')
        self.assertEqual(set(diagnostics), {'embedding_backend', 'embedding_latency_ms',
            'circuit_breaker_state', 'failure_count', 'timeout_count', 'fallback_rate',
            'recovery_count', 'warmup_status'})

    def test_continuous_failures_open_and_reject_without_backend_call(self):
        embedding = FailingEmbedding()
        retriever = self.retriever(embedding)
        for _ in range(2):
            self.assertEqual(retriever.retrieve('检测图片')[0].backend, 'ngram')
        self.assertEqual(retriever.stats()['circuit_breaker_state'], 'OPEN')
        retriever.retrieve('再检测图片')
        self.assertEqual(embedding.calls, 2)
        self.assertEqual(retriever.stats()['failure_count'], 2)

    def test_timeout_is_real_deadline_capacity_is_bounded_and_late_result_isolated(self):
        embedding = BlockingEmbedding()
        retriever = self.retriever(embedding, timeout_seconds=0.02)
        started = time.monotonic()
        first = retriever.retrieve('检测图片')
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.2)
        self.assertTrue(embedding.started.wait(1))
        second = retriever.retrieve('查询告警')
        self.assertEqual((first[0].backend, second[0].backend), ('ngram', 'ngram'))
        self.assertEqual(embedding.calls, 1)  # no queued duplicate while work is still alive
        self.assertIsNone(retriever._vectors)
        embedding.release.set()
        time.sleep(0.03)
        self.assertIsNone(retriever._vectors)  # timed-out completion cannot publish cache
        self.assertEqual(retriever.stats()['timeout_count'], 1)

    def test_half_open_allows_one_probe_and_success_recovers(self):
        clock = [0.0]
        embedding = FailingEmbedding()
        retriever = self.retriever(embedding, clock=lambda: clock[0])
        retriever.retrieve('一'); retriever.retrieve('二')
        clock[0] = 2.0
        good = BlockingEmbedding()
        retriever._embedding = good
        barrier = threading.Barrier(6)

        def retrieve(_):
            barrier.wait(2)
            return retriever.retrieve('检测图片')[0].backend

        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [pool.submit(retrieve, index) for index in range(6)]
            self.assertTrue(good.started.wait(1))
            # Keep the HALF_OPEN owner alive until all competitors have had an
            # opportunity to observe and reject the same generation.
            time.sleep(0.05)
            good.release.set()
            backends = [future.result(2) for future in futures]
        self.assertEqual(backends.count('bge-m3'), 1)
        self.assertEqual(good.calls, 1)
        self.assertEqual(retriever.stats()['circuit_breaker_state'], 'CLOSED')
        self.assertEqual(retriever.stats()['recovery_count'], 1)

    def test_failed_half_open_probe_reopens_and_old_generation_cannot_recover(self):
        clock = [0.0]
        embedding = FailingEmbedding()
        retriever = self.retriever(embedding, clock=lambda: clock[0])
        retriever.retrieve('一'); retriever.retrieve('二')
        old = retriever.breaker.acquire('intent_embedding', retriever.breaker_config)
        self.assertFalse(old.allowed)
        clock[0] = 2.0
        probe = retriever.breaker.acquire('intent_embedding', retriever.breaker_config)
        self.assertEqual(probe.state, 'HALF_OPEN')
        retriever.breaker.record('intent_embedding', retriever.breaker_config, probe, 'failure')
        retriever.breaker.record('intent_embedding', retriever.breaker_config, probe, 'success')
        self.assertEqual(retriever.stats()['circuit_breaker_state'], 'OPEN')

    def test_warmup_has_separate_budget_caches_examples_and_failure_is_nonfatal(self):
        embedding = GoodEmbedding()
        retriever = self.retriever(embedding, timeout_seconds=0.01,
                                   warmup_timeout_seconds=0.5)
        self.assertTrue(retriever.warmup())
        self.assertEqual(retriever.stats()['warmup_status'], 'ready')
        self.assertIsNotNone(retriever._vectors)
        self.assertEqual(embedding.calls, 1)
        retriever.retrieve('检测图片')
        self.assertEqual(embedding.calls, 2)

        failed = self.retriever(FailingEmbedding())
        self.assertFalse(failed.warmup())
        self.assertEqual(failed.stats()['warmup_status'], 'failed')
        self.assertEqual(failed.retrieve('检测图片')[0].backend, 'ngram')

    def test_invalid_input_is_neutral_and_redis_outage_uses_local_breaker(self):
        embedding = GoodEmbedding()
        broken = MagicMock()
        broken.eval.side_effect = broken.hgetall.side_effect = RuntimeError('redis down')
        retriever = IntentExampleRetriever(config(), embedding_function=embedding,
            breaker=CircuitBreaker(broken))
        self.addCleanup(retriever.close)
        self.assertEqual(retriever.retrieve('')[0].backend, 'ngram')
        self.assertEqual(retriever.stats()['failure_count'], 0)
        self.assertEqual(retriever.retrieve('检测图片')[0].backend, 'bge-m3')


if __name__ == '__main__':
    unittest.main()
