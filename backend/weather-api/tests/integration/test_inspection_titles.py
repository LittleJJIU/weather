"""Independent title calls, validation, commit boundary and CAS races."""
import unittest
from unittest.mock import patch
import requests
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from app.api.v1 import inspection_agent as api
from app.models.inspection import InspectionConversation as Conversation
from app.models.models import User
from app.services.inspection_agent import titles
from app.services.inspection_agent.memory.conversations import ConversationRepository
from scripts.admin.migrate_inspection_conversations import migrate
import tests.integration.test_inspection_conversations as fixtures

_GENERATE_TITLE = titles.generate_title


class TitleFormatTest(unittest.TestCase):
    def test_formats(self):
        for title in ['问候', '最近三天危险裂缝告警', 'Go1连接配置']:
            self.assertEqual(titles.validate_title(' ' + title + ' '), title)
        for value in [None, '', '字', '长' * 19, '主题\n解释', '主题\u2028解释', '"巡检主题"',
                      '“巡检主题”', '1. 巡检主题', '一、巡检主题', '标题：巡检主题',
                      '<think>主题</think>', '```主题```', '!!!', '新会话']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                titles.validate_title(value)

    def test_dedicated_prompt_and_bounded_request(self):
        with patch.object(titles.inspection_llm, '_complete', return_value=(
                {'content': '危险裂缝告警统计'}, 'qwen')) as model:
            self.assertEqual(titles.generate_title('最近三天危险裂缝有多少？', 'title-r'), '危险裂缝告警统计')
        args, kwargs = model.call_args
        self.assertEqual(args[0], [{'role': 'user', 'content': '最近三天危险裂缝有多少？'}])
        self.assertEqual(args[2], titles.TITLE_PROMPT)
        self.assertEqual(kwargs['timeout'], (3, 15))
        self.assertEqual(kwargs['max_tokens'], 64)
        self.assertNotIn('tools', kwargs)

    def test_fallback(self):
        self.assertEqual(titles.fallback_title('你好'), '你好')
        self.assertEqual(titles.fallback_title('长' * 4000), '长' * 18)
        self.assertEqual(titles.fallback_title('最近\n 三天  告警'), '最近 三天 告警')

    def test_upgrade_preserves_existing_titles_and_is_repeatable(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        User.__table__.create(engine)
        with engine.begin() as db:
            db.execute(text('CREATE TABLE inspection_conversations (id VARCHAR(36) PRIMARY KEY NOT NULL, '
                            'user_id INTEGER NOT NULL REFERENCES users(id), title VARCHAR(80) NOT NULL, '
                            'created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL, '
                            'is_deleted BOOLEAN NOT NULL DEFAULT 0, deleted_at DATETIME, '
                            'message_count INTEGER NOT NULL DEFAULT 0, active_request_id VARCHAR(128))'))
            db.execute(text('CREATE INDEX ix_inspection_conversations_owner ON '
                            'inspection_conversations(user_id,is_deleted,updated_at,id)'))
            db.execute(text("INSERT INTO inspection_conversations(id,user_id,title,created_at,updated_at) "
                            "VALUES ('legacy',1,'新会话',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"))
        migrate(engine); migrate(engine)
        with engine.connect() as db:
            self.assertEqual(tuple(db.execute(text('SELECT title,title_source FROM inspection_conversations')).one()),
                             ('新会话', 'manual'))


class TitleTaskTest(unittest.TestCase):
    setUp = fixtures.InspectionConversationsTest.setUp
    make_engine = fixtures.InspectionConversationsTest.make_engine
    make_app = fixtures.InspectionConversationsTest.make_app
    create = fixtures.InspectionConversationsTest.create
    chat = fixtures.InspectionConversationsTest.chat
    detail = fixtures.InspectionConversationsTest.detail

    def first_turn(self, question='最近三天危险裂缝有多少？'):
        ident = self.create(title='新会话')
        with patch.object(api, 'run_agent', return_value=('已回答', 'qwen')), patch.object(api, 'name_conversation') as task:
            self.assertEqual(self.chat(ident, question, 'first').status_code, 200)
        self.assertEqual(task.call_count, 1)
        return ident, task.call_args.args

    def test_commit_independent_session_and_duplicate_tasks(self):
        ident, args = self.first_turn()
        titles.name_conversation(*args); titles.name_conversation(*args)
        self.title_model.assert_called_once()
        self.assertEqual(self.detail(ident).json()['title'], '巡检主题咨询')
        self.assertEqual(self.detail(ident).json()['messageCount'], 2)
        with patch.object(api, 'name_conversation') as task:
            self.assertEqual(self.chat(ident, request_id='first', message='最近三天危险裂缝有多少？').status_code, 200)
            with patch.object(api, 'run_agent', return_value=('后续', 'qwen')):
                self.assertEqual(self.chat(ident, request_id='second').status_code, 200)
            task.assert_not_called()

    def test_timeout_invalid_output_and_database_failure_preserve_chat(self):
        for question, failure in [('长' * 4000, requests.Timeout()), ('你好', ValueError()), ('告警', HTTPException(502))]:
            ident, args = self.first_turn(question)
            with patch.object(titles, 'generate_title', side_effect=failure):
                titles.name_conversation(*args)
            self.assertEqual(self.detail(ident).json()['title'], titles.fallback_title(question))
            self.assertEqual(len(self.detail(ident).json()['messages']), 2)
        titles.name_conversation(lambda: (_ for _ in ()).throw(RuntimeError()), 1, ident, args[-1])
        self.assertEqual(len(self.detail(ident).json()['messages']), 2)

    def test_failure_retry_is_first_successful_turn(self):
        ident = self.create(title='新会话')
        with patch.object(api, 'run_agent', side_effect=HTTPException(503, 'unavailable')), patch.object(api, 'name_conversation') as task:
            self.assertEqual(self.chat(ident, request_id='failed').status_code, 503)
            task.assert_not_called()
        self.assertEqual(self.detail(ident).json()['title'], '新会话')
        with patch.object(api, 'run_agent', return_value=('完成', 'qwen')):
            self.assertEqual(self.chat(ident, request_id='retry').status_code, 200)
        self.assertEqual(self.detail(ident).json()['title'], '巡检主题咨询')

    def test_manual_rename_delete_next_request_and_duplicate_win_during_model_call(self):
        for action in ['rename', 'delete', 'later', 'duplicate']:
            ident, args = self.first_turn()
            def race(*_):
                with self.sessions() as db:
                    repo = ConversationRepository(db, 1)
                    if action == 'rename': repo.rename(ident, '新会话')
                    elif action == 'delete': repo.delete(ident)
                    elif action == 'later': repo.reserve(ident, 'second', '下一条问题')
                    else:
                        with patch.object(titles, 'generate_title', return_value='先完成的主题'):
                            titles.name_conversation(*args)
                return '不应覆盖的自动标题'
            with patch.object(titles, 'generate_title', side_effect=race):
                titles.name_conversation(*args)
            with self.sessions() as db:
                row = db.query(Conversation).get(ident)
                self.assertEqual(row.title, '先完成的主题' if action == 'duplicate' else '新会话')
                if action == 'rename': self.assertEqual(row.title_source, 'manual')
                if action == 'delete': self.assertTrue(row.is_deleted)

    def test_other_user_wrong_turn_and_later_completed_turn_are_ineligible(self):
        ident, args = self.first_turn()
        titles.name_conversation(args[0], 2, ident, args[-1])
        titles.name_conversation(args[0], 1, ident, 'wrong-turn')
        with patch.object(api, 'run_agent', return_value=('后续回答', 'qwen')):
            self.assertEqual(self.chat(ident, request_id='second').status_code, 200)
        titles.name_conversation(*args)
        self.title_model.assert_not_called()
        self.assertEqual(self.detail(ident).json()['title'], '新会话')

    def test_manual_title_not_scheduled(self):
        ident = self.create(title='手动主题')
        with patch.object(api, 'run_agent', return_value=('回答', 'qwen')), patch.object(api, 'name_conversation') as task:
            self.assertEqual(self.chat(ident).status_code, 200)
        task.assert_not_called()

    def test_invalid_model_result_uses_fallback(self):
        for value in ['', '标题：告警统计', '告警统计\n额外解释', '过长' * 20]:
            ident, args = self.first_turn('最近三天的告警统计')
            with patch.object(titles, 'generate_title', side_effect=_GENERATE_TITLE), \
                    patch.object(titles.inspection_llm, '_complete', return_value=({'content': value}, 'qwen')):
                titles.name_conversation(*args)
            self.assertEqual(self.detail(ident).json()['title'], '最近三天的告警统计')

    def test_scheduler_failure_does_not_change_successful_chat(self):
        ident = self.create(title='新会话')
        with patch.object(api, 'run_agent', return_value=('已成功', 'qwen')), \
                patch.object(api.BackgroundTasks, 'add_task', side_effect=RuntimeError()):
            self.assertEqual(self.chat(ident).status_code, 200)
        self.assertEqual(len(self.detail(ident).json()['messages']), 2)
