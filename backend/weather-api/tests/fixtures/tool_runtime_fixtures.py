"""Isolated real SQL revision state and redis-py/Lua surface for tool tests."""
import tempfile
from pathlib import Path
from unittest.mock import patch
import fakeredis
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.services.inspection_agent.knowledge_revision import KnowledgeRevision, SQLRevisionStore
from app.services.inspection_agent.tool_runtime import ToolRuntime


def revision_store(test, scope='test-knowledge'):
    folder = tempfile.TemporaryDirectory(prefix='inspection-tool-revision-')
    test.addCleanup(folder.cleanup)
    engine = create_engine('sqlite:///' + str(Path(folder.name) / 'revisions.sqlite'),
                           connect_args={'check_same_thread': False, 'timeout': 10})
    test.addCleanup(engine.dispose)
    KnowledgeRevision.__table__.create(engine)
    return SQLRevisionStore(scope, sessionmaker(bind=engine), wait_seconds=0.5)


def install_runtime(test):
    runtime = ToolRuntime(fakeredis.FakeRedis(decode_responses=True), revision_store(test),
                          config_version=lambda: 'fixture-v1')
    test.addCleanup(runtime.close)
    for target in ('app.services.inspection_agent.orchestrator.get_tool_runtime',
                   'app.services.inspection_agent.execution.get_tool_runtime'):
        mock = patch(target, return_value=runtime)
        mock.start()
        test.addCleanup(mock.stop)
    return runtime
