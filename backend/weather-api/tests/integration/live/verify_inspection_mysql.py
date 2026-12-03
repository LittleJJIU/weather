"""Opt-in real MySQL tests. Creates/drops ONLY random, newly owned test schemas.

python tests/verify_inspection_mysql.py --run
Uses Weather's configured MySQL server, never its configured application schema.
Requires CREATE/DROP DATABASE privileges; never grants them or falls back to the
application database. LLM and Spring remain mocked, Redis/Chroma are not tested.
"""
import argparse
import os
from pathlib import Path
import secrets
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from app.core.database import engine
from tests.integration.test_inspection_conversations import InspectionConversationsTest
from tests.integration.test_inspection_titles import TitleTaskTest
from tests.integration.test_inspection_tool_runtime import RevisionProtocolTest
from app.services.inspection_agent.knowledge_revision import KnowledgeRevision, SQLRevisionStore
from sqlalchemy.orm import sessionmaker


def server_url():
    url = make_url(os.environ.get('INSPECTION_TEST_MYSQL_URL') or engine.url)
    if url.get_backend_name() != 'mysql':
        raise ValueError('INSPECTION_TEST_MYSQL_URL 必须使用 MySQL。')
    return url.set(database=None)


class MySQLConversationsTest(InspectionConversationsTest):
    def make_engine(self, _folder):
        admin = create_engine(server_url(), hide_parameters=True,
                              connect_args={'connect_timeout': 3, 'read_timeout': 15})
        self.addCleanup(admin.dispose)
        name = 'weather_inspection_verify_' + secrets.token_hex(8)
        with admin.begin() as connection:
            # No IF NOT EXISTS: a preexisting database must never become ours.
            connection.execute(text('CREATE DATABASE `' + name + '` CHARACTER SET utf8mb4'))
        def cleanup():
            # Registered only after CREATE succeeded; this name was generated here.
            with admin.begin() as connection:
                connection.execute(text('DROP DATABASE `' + name + '`'))
        self.addCleanup(cleanup)
        return create_engine(server_url().set(database=name), hide_parameters=True,
                             connect_args={'connect_timeout': 3, 'read_timeout': 15})


class MySQLTitleTaskTest(TitleTaskTest):
    make_engine = MySQLConversationsTest.make_engine


class MySQLRevisionProtocolTest(RevisionProtocolTest):
    make_engine = MySQLConversationsTest.make_engine

    def setUp(self):
        bind = self.make_engine('')
        self.addCleanup(bind.dispose)
        KnowledgeRevision.__table__.create(bind)
        self.store = SQLRevisionStore('mysql-test-scope', sessionmaker(bind=bind), wait_seconds=0)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true', help='explicitly run isolated MySQL schema tests')
    args = parser.parse_args()
    if not args.run:
        parser.print_help()
        sys.exit(2)
    # Fail once before the suite if this least-privilege application account
    # cannot create an isolated schema. Never fall back to real user/chat tables.
    preflight = create_engine(server_url(), hide_parameters=True,
                              connect_args={'connect_timeout': 3, 'read_timeout': 15})
    name = 'weather_inspection_verify_' + secrets.token_hex(8)
    created = False
    try:
        with preflight.begin() as connection:
            connection.execute(text('CREATE DATABASE `' + name + '` CHARACTER SET utf8mb4'))
            created = True
    except SQLAlchemyError:
        print('MySQL 联调未运行：无法连接或创建独立测试库。请配置具备测试库权限的 INSPECTION_TEST_MYSQL_URL；未写入业务库。', file=sys.stderr)
        sys.exit(1)
    finally:
        if created:
            with preflight.begin() as connection:
                connection.execute(text('DROP DATABASE `' + name + '`'))
        preflight.dispose()
    # Load only the MySQL subclass, not its imported SQLite base class.
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(case)
                               for case in (MySQLConversationsTest, MySQLTitleTaskTest, MySQLRevisionProtocolTest))
    sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
