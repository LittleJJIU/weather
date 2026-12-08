"""Intent embedding lifecycle, recovery, breaker and deadline tests."""
import asyncio
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services.inspection_agent.circuit_breaker import CircuitBreaker
from app.services.inspection_agent.intent_config import IntentRetrievalConfig
from app.services.inspection_agent.intent_embedding import IntentExampleRetriever


class GoodEmbedding:
    def __init__(self, dimension=2):
        self.calls = 0
        self.dimension = dimension

    def __call__(self, texts):
        self.calls += 1
        return [[float(index + offset + 1) for offset in range(self.dimension)]
                for index, _ in enumerate(texts)]


class FailingEmbedding:
    def __init__(self):
        self.calls = 0

    def __call__(self, _texts):
        self.calls += 1
        raise RuntimeError('backend unavailable')


class FailOnceEmbedding(GoodEmbedding):
    def __call__(self, texts):
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError('first initialization failed')
        return [[float(index + offset + 1) for offset in range(self.dimension)]
                for index, _ in enumerate(texts)]


class DimensionShiftEmbedding(GoodEmbedding):
    def __call__(self, texts):
        self.calls += 1
        dimension = 2 if self.calls == 1 else 3
        return [[float(index + offset + 1) for offset in range(dimension)]
                for index, _ in enumerate(texts)]


class BlockingEmbedding(GoodEmbedding):
    def __init__(self):
        super().__init__()
        self.started = threading.Event()
        self.release = threading.Event()

    def __call__(self, texts):
        self.calls += 1
        self.started.set()
        self.release.wait(3)
        return [[float(index + 1), float(index + 2)] for index, _ in enumerate(texts)]


def config(**values):
    defaults = dict(timeout_seconds=0.03, warmup_timeout_seconds=0.2,
                    failure_threshold=2, recovery_seconds=0.05,
                    max_concurrency=1, queue_capacity=0)
    defaults.update(values)
    return IntentRetrievalConfig(**defaults)


def wait_for(predicate, timeout=1.5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return False


class IntentEmbeddingRuntimeTest(unittest.TestCase):
    def retriever(self, embedding, **settings):
        value = IntentExampleRetriever(config(**settings), embedding_function=embedding,
                                       breaker=CircuitBreaker())
        self.addCleanup(value.close)
        return value

    def test_normal_retrieval_uses_precomputed_vectors_and_reports_event(self):
        embedding = GoodEmbedding()
        retriever = self.retriever(embedding)
        self.assertTrue(retriever.warmup())
        hits, diagnostics = retriever.retrieve_with_diagnostics('检测这张图片是否有裂缝')
        self.assertEqual(hits[0].backend, 'bge-m3')
        self.assertEqual(embedding.calls, 2)
        self.assertEqual(diagnostics['embedding_outcome'], 'success')
        self.assertFalse(diagnostics['embedding_fallback_used'])
        self.assertEqual(diagnostics['embedding_operation'], 'query')
        self.assertEqual(diagnostics['embedding_events'][0]['embedding_operation'], 'warmup')

    def test_no_cache_request_falls_back_immediately_and_starts_one_warmup(self):
        embedding = BlockingEmbedding()
        retriever = self.retriever(embedding, warmup_timeout_seconds=1)
        barrier = threading.Barrier(8)

        def retrieve(_):
            barrier.wait(1)
            started = time.monotonic()
            hits, diagnostics = retriever.retrieve_with_diagnostics('检测图片')
            return hits[0].backend, diagnostics['embedding_outcome'], time.monotonic() - started

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(retrieve, range(8)))
        self.assertTrue(embedding.started.wait(1))
        self.assertTrue(all(item[0] == 'ngram' and item[1] == 'warmup_pending' for item in results))
        self.assertTrue(all(item[2] < 0.15 for item in results))
        self.assertEqual(embedding.calls, 1)
        embedding.release.set()
        self.assertTrue(wait_for(lambda: retriever.stats()['warmup_status'] == 'ready'))
        self.assertEqual(retriever.retrieve('检测图片')[0].backend, 'bge-m3')

    def test_dimension_mismatch_is_failure_clears_only_stale_cache_and_falls_back(self):
        embedding = DimensionShiftEmbedding()
        retriever = self.retriever(embedding, failure_threshold=1, recovery_seconds=1)
        self.assertTrue(retriever.warmup())
        stale = retriever._vectors
        hits, diagnostics = retriever.retrieve_with_diagnostics('检测图片')
        self.assertEqual(hits[0].backend, 'ngram')
        self.assertEqual(diagnostics['embedding_outcome'], 'dimension_mismatch')
        self.assertEqual(diagnostics['failure_count'], 1)
        self.assertEqual(diagnostics['circuit_breaker_state'], 'OPEN')
        self.assertIsNot(retriever._vectors, stale)
        self.assertIsNone(retriever._vectors)

    def test_invalidated_cache_is_rebuilt_by_recovery_warmup(self):
        embedding = DimensionShiftEmbedding()
        retriever = self.retriever(embedding, failure_threshold=1, recovery_seconds=0.05)
        self.assertTrue(retriever.warmup())
        retriever.retrieve('检测图片')
        embedding.dimension = 3
        # DimensionShift emits three dimensions after its first call, so the
        # HALF_OPEN recovery warmup rebuilds a coherent three-dimensional cache.
        self.assertTrue(wait_for(lambda: retriever.stats()['warmup_status'] == 'ready'))
        self.assertEqual(len(retriever._vectors[0]), 3)
        self.assertEqual(retriever.retrieve('再次检测')[0].backend, 'bge-m3')

    def test_first_warmup_failure_automatically_recovers_after_cooldown(self):
        embedding = FailOnceEmbedding()
        retriever = self.retriever(embedding, failure_threshold=1, recovery_seconds=0.05)
        self.assertTrue(retriever.start_warmup())
        self.assertTrue(wait_for(lambda: retriever.stats()['warmup_status'] == 'ready'))
        self.assertEqual(embedding.calls, 2)
        self.assertEqual(retriever.stats()['circuit_breaker_state'], 'CLOSED')
        self.assertEqual(retriever.retrieve('检测图片')[0].backend, 'bge-m3')

    def test_recovery_warmup_uses_long_budget_while_requests_fallback_quickly(self):
        embedding = BlockingEmbedding()
        retriever = self.retriever(embedding, timeout_seconds=0.01,
                                   warmup_timeout_seconds=0.2)
        self.assertTrue(retriever.start_warmup())
        self.assertTrue(embedding.started.wait(1))
        started = time.monotonic()
        hits, diagnostics = retriever.retrieve_with_diagnostics('检测图片')
        self.assertLess(time.monotonic() - started, 0.08)
        self.assertEqual(hits[0].backend, 'ngram')
        self.assertEqual(diagnostics['embedding_outcome'], 'warmup_pending')
        time.sleep(0.03)  # longer than the normal query budget
        embedding.release.set()
        self.assertTrue(wait_for(lambda: retriever.stats()['warmup_status'] == 'ready'))

    def test_warmup_timeout_and_close_fence_late_results(self):
        timed = BlockingEmbedding()
        retriever = self.retriever(timed, warmup_timeout_seconds=0.02,
                                   recovery_seconds=1)
        retriever.start_warmup()
        self.assertTrue(timed.started.wait(1))
        self.assertTrue(wait_for(lambda: retriever.stats()['warmup_status'] == 'timeout'))
        timed.release.set()
        time.sleep(0.04)
        self.assertIsNone(retriever._vectors)

        late = BlockingEmbedding()
        closing = self.retriever(late, warmup_timeout_seconds=1)
        closing.start_warmup()
        self.assertTrue(late.started.wait(1))
        self.assertTrue(closing.close())
        self.assertFalse(closing.close())
        late.release.set()
        time.sleep(0.04)
        self.assertIsNone(closing._vectors)
        self.assertFalse(closing.start_warmup())
        calls = late.calls
        hits, diagnostic = closing.retrieve_with_diagnostics('关闭后请求')
        self.assertEqual(hits[0].backend, 'ngram')
        self.assertIn(diagnostic['embedding_outcome'], {'busy', 'warmup_pending'})
        self.assertEqual(late.calls, calls)

    def test_close_cancels_queued_work_without_waiting_for_running_inference(self):
        embedding = BlockingEmbedding()
        self.addCleanup(embedding.release.set)
        retriever = self.retriever(embedding, queue_capacity=1,
                                   timeout_seconds=1, warmup_timeout_seconds=1)
        with ThreadPoolExecutor(max_workers=2) as callers:
            running = callers.submit(retriever._run, ['running'], 1)
            self.assertTrue(embedding.started.wait(1))
            queued = callers.submit(retriever._run, ['queued'], 1)
            self.assertTrue(wait_for(lambda: len(retriever._futures) == 2))
            started = time.monotonic()
            self.assertTrue(retriever.close())
            self.assertLess(time.monotonic() - started, 0.1)
            self.assertEqual(queued.result(1)[1]['outcome'], 'busy')
            embedding.release.set()
            self.assertEqual(running.result(1)[1]['outcome'], 'busy')
        self.assertEqual(embedding.calls, 1)

    def test_default_singleton_is_thread_safe_and_recreated_after_close(self):
        old = IntentExampleRetriever()
        old.close()
        barrier = threading.Barrier(12)

        def construct(_):
            barrier.wait(2)
            return IntentExampleRetriever()

        with ThreadPoolExecutor(max_workers=12) as pool:
            instances = list(pool.map(construct, range(12)))
        self.assertEqual(len({id(item) for item in instances}), 1)
        current = instances[0]
        self.assertFalse(current._closed)
        current.close()
        restarted = IntentExampleRetriever()
        self.addCleanup(restarted.close)
        self.assertIsNot(restarted, current)
        self.assertFalse(restarted._closed)

    def test_redis_outage_uses_local_breaker_and_input_error_is_neutral(self):
        embedding = GoodEmbedding()
        broken = MagicMock()
        broken.eval.side_effect = broken.hgetall.side_effect = RuntimeError('redis down')
        retriever = IntentExampleRetriever(config(), embedding_function=embedding,
            breaker=CircuitBreaker(broken))
        self.addCleanup(retriever.close)
        hits, diagnostic = retriever.retrieve_with_diagnostics('')
        self.assertEqual(hits[0].backend, 'ngram')
        self.assertEqual(diagnostic['embedding_outcome'], 'input_error')
        self.assertEqual(retriever.stats()['failure_count'], 0)
        self.assertTrue(retriever.warmup())
        self.assertEqual(retriever.retrieve('检测图片')[0].backend, 'bge-m3')

    def test_fastapi_lifespan_closes_the_same_retriever(self):
        from app import main
        retriever = MagicMock()
        db = MagicMock()

        async def exercise():
            with patch.object(main, 'init_db'), \
                    patch('app.services.inspection_agent.intent_embedding.IntentExampleRetriever',
                          return_value=retriever), \
                    patch('app.core.database.SessionLocal', return_value=db), \
                    patch.object(main.stream_manager, 'start'), \
                    patch.object(main.stream_manager, 'stop'), \
                    patch.object(main.robot_video_manager, 'start'), \
                    patch.object(main.robot_video_manager, 'close'), \
                    patch.object(main.event_simulation_manager, 'start'), \
                    patch.object(main.event_simulation_manager, 'close'):
                async with main.lifespan(main.app):
                    retriever.start_warmup.assert_called_once_with()
                    retriever.close.assert_not_called()
                retriever.close.assert_called_once_with()
        asyncio.run(exercise())


if __name__ == '__main__':
    unittest.main()
