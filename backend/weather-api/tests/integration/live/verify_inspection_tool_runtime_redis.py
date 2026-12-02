"""Run tool-runtime contracts against real Redis, using a random private key prefix.

--spawn-local starts a disposable redis-server over a private Unix socket.
Otherwise INSPECTION_TEST_REDIS_URL supplies the private test connection.
Never flushes a database or reads/deletes keys outside this run's random prefix.
"""
import argparse
import os
import multiprocessing
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
import redis
from app.services.inspection_agent import circuit_breaker, tool_cache, tool_runtime
import tests.integration.test_inspection_tool_runtime as contracts


def process_observe(connection, prefix, database_url, scope, mode, barrier, output):
    """Independent worker: no Python runtime/breaker/cache state inherited."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from dataclasses import replace
    from app.services.inspection_agent.knowledge_revision import SQLRevisionStore
    from app.services.inspection_agent.tool_registry import KNOWLEDGE_TOOL
    tool_cache.CACHE_NAMESPACE = prefix + 'cache:'
    circuit_breaker.BREAKER_NAMESPACE = prefix + 'breaker:'
    tool_runtime.STATS_NAMESPACE = prefix + 'stats:'
    client = (redis.Redis(unix_socket_path=connection[1], decode_responses=True, socket_timeout=1)
              if connection[0] == 'unix' else redis.Redis.from_url(connection[1], decode_responses=True, socket_timeout=1))
    engine = create_engine(database_url)
    runtime = tool_runtime.ToolRuntime(client, SQLRevisionStore(scope, sessionmaker(bind=engine)),
                                      config_version=lambda: 'test-config-v1')
    try:
        if barrier is not None: barrier.wait(15)
        if mode == 'probe':
            permit = runtime.breaker.acquire(KNOWLEDGE_TOOL.name, KNOWLEDGE_TOOL)
            output.put((permit.allowed, permit.backend, permit.state))
        else:
            spec = replace(KNOWLEDGE_TOOL, handler=lambda *_: contracts.knowledge_result())
            result = runtime.execute(spec, None, {'query': 'Go1 连接', 'top_k': 3})
            output.put((result.cached, result.handler_executed, result.result.get('code')))
    except Exception as exc:
        output.put(('error', type(exc).__name__))
    finally:
        runtime.close(); engine.dispose(); client.close()


def run(client_factory, connection):
    class RealRedisRuntimeTest(contracts.RuntimeTest):
        def new_client(self):
            client = client_factory()
            self.addCleanup(client.close)
            return client

        def setUp(self):
            prefix = 'weather:inspection:tool-verify:' + secrets.token_hex(16) + ':'
            self.runtime_prefix = prefix
            for module, attr, suffix in [
                (tool_cache, 'CACHE_NAMESPACE', 'cache:'), (contracts, 'CACHE_NAMESPACE', 'cache:'),
                (circuit_breaker, 'BREAKER_NAMESPACE', 'breaker:'), (contracts, 'BREAKER_NAMESPACE', 'breaker:'),
                (tool_runtime, 'STATS_NAMESPACE', 'stats:'), (contracts, 'STATS_NAMESPACE', 'stats:'),
            ]:
                change = patch.object(module, attr, prefix + suffix)
                change.start(); self.addCleanup(change.stop)
            def cleanup():
                with client_factory() as client:
                    for key in client.scan_iter(match=prefix + '*'): client.delete(key)
            self.addCleanup(cleanup)
            super().setUp()
        def test_independent_process_workers_share_revision_cache_and_single_probe(self):
            context = multiprocessing.get_context('spawn')
            database_url = str(self.revisions.sessions.kw['bind'].url)
            def observe(mode, count=1):
                queue = context.Queue()
                barrier = context.Barrier(count) if count > 1 else None
                processes = [context.Process(target=process_observe, args=(
                    connection, self.runtime_prefix, database_url, self.revisions.scope, mode, barrier, queue))
                    for _ in range(count)]
                try:
                    for process in processes: process.start()
                    results = [queue.get(timeout=30) for _ in processes]
                    for process in processes:
                        process.join(timeout=10)
                        self.assertEqual(process.exitcode, 0)
                    self.assertTrue(all(item[0] != 'error' for item in results), results)
                    return results
                finally:
                    for process in processes:
                        if process.is_alive(): process.terminate(); process.join(timeout=5)
                    queue.close(); queue.join_thread()
            self.execute()
            self.assertEqual(observe('cache')[0][:2], (True, False))
            with self.revisions.mutation():
                self.assertEqual(observe('cache')[0][2], 'knowledge_updating')
            self.assertEqual(observe('cache')[0][:2], (False, True))
            # Failed calls must not use the successful cache populated above.
            for key in self.client.scan_iter(contracts.CACHE_NAMESPACE + '*'): self.client.delete(key)
            self.open_rag_after_reset(); self.age_open()
            probes = observe('probe', count=6)
            self.assertEqual(sum(item[0] for item in probes), 1)
            self.assertTrue(all(item[1:] == ('redis', 'HALF_OPEN') for item in probes))

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(RealRedisRuntimeTest)
    return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true')
    parser.add_argument('--spawn-local', action='store_true')
    args = parser.parse_args()
    if not args.run:
        parser.print_help(); return 2
    if not args.spawn_local:
        factory = lambda: redis.Redis.from_url(
            os.getenv('INSPECTION_TEST_REDIS_URL', 'redis://127.0.0.1:6379/15'),
            decode_responses=True, socket_connect_timeout=1, socket_timeout=1)
        try:
            with factory() as client: client.ping()
        except Exception:
            print('Redis 工具联调未运行：测试连接不可用。', file=sys.stderr); return 1
        return run(factory, ('url', os.getenv('INSPECTION_TEST_REDIS_URL', 'redis://127.0.0.1:6379/15')))
    binary = shutil.which('redis-server')
    if not binary:
        print('Redis 工具联调未运行：找不到 redis-server。', file=sys.stderr); return 1
    with tempfile.TemporaryDirectory(prefix='inspection-tool-redis-') as folder:
        socket = str(Path(folder) / 'redis.sock')
        process = subprocess.Popen([binary, '--port', '0', '--unixsocket', socket,
                                    '--unixsocketperm', '700', '--save', '', '--appendonly', 'no',
                                    '--dir', folder], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            factory = lambda: redis.Redis(unix_socket_path=socket, decode_responses=True, socket_timeout=1)
            deadline = time.monotonic() + 5
            while True:
                try:
                    with factory() as client: client.ping()
                    break
                except redis.RedisError:
                    if time.monotonic() >= deadline: raise RuntimeError('Disposable Redis unavailable')
                    time.sleep(0.05)
            return run(factory, ('unix', socket))
        finally:
            process.terminate()
            process.wait(timeout=5)


if __name__ == '__main__':
    sys.exit(main())
