"""Opt-in real Redis + temporary SQLite + Mock LLM/Spring integration tests.

INSPECTION_TEST_REDIS_URL is a private environment variable, never a CLI option.
All writes use a fresh random namespace. No FLUSHDB/FLUSHALL, business-key scan
or application MySQL writes. Only keys under our own random prefix are deleted.
"""
import argparse
import os
from pathlib import Path
import secrets
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import redis
from app.services.inspection_agent.memory import manager as memory
from app.services.inspection_agent.memory.config import MemorySettings
import tests.integration.test_inspection_conversations as sql_tests
import tests.integration.test_inspection_memory as memory_tests


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true')
    if not parser.parse_args().run:
        parser.print_help()
        return 2
    client = redis.Redis.from_url(os.getenv('INSPECTION_TEST_REDIS_URL') or 'redis://127.0.0.1:6379/15',
                                  decode_responses=True, socket_connect_timeout=1, socket_timeout=1,
                                  retry_on_timeout=False)
    try:
        client.ping()
    except (redis.RedisError, ValueError, OSError):
        print('Redis 联调未运行：测试服务不可连接或认证失败。请配置 INSPECTION_TEST_REDIS_URL；未写入业务缓存。', file=sys.stderr)
        client.close()
        return 1
    prefix = 'weather:inspection:verify:' + secrets.token_hex(16) + ':'

    def real_store(**settings):
        return memory.InspectionRedisStore(client, MemorySettings(**settings))

    try:
        with patch.object(memory, 'MEMORY_NAMESPACE', prefix), patch.object(sql_tests, 'make_memory_store', real_store):
            suite = unittest.TestSuite([
                unittest.defaultTestLoader.loadTestsFromTestCase(sql_tests.InspectionConversationsTest),
                unittest.defaultTestLoader.loadTestsFromTestCase(memory_tests.InspectionMemoryTest),
            ])
            return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1
    finally:
        # SCAN is restricted to this run's private prefix; no database flush.
        try:
            for key in client.scan_iter(match=prefix + '*', count=100):
                client.delete(key)
        finally:
            client.close()


if __name__ == '__main__':
    sys.exit(main())
