"""Run only in fresh, randomly named owned MySQL test schemas; never business tables."""
import argparse
import unittest
from tests.integration.test_refresh_sessions import RefreshSessionsTest
from tests.integration.live.verify_inspection_mysql import MySQLConversationsTest


class MySQLRefreshSessionsTest(RefreshSessionsTest):
    make_engine = MySQLConversationsTest.make_engine


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true')
    if not parser.parse_args().run:
        parser.error('--run required')
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(MySQLRefreshSessionsTest)
    raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
