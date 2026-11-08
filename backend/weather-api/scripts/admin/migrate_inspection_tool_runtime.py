"""Create only the durable Inspection knowledge revision table. Default: read-only."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from sqlalchemy import inspect
from sqlalchemy.schema import CreateTable
from app.core.database import engine
from app.services.inspection_agent.knowledge_revision import KnowledgeRevision


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--apply', action='store_true')
    group.add_argument('--sql', action='store_true')
    args = parser.parse_args(argv)
    try:
        if args.sql:
            print(str(CreateTable(KnowledgeRevision.__table__).compile(dialect=engine.dialect)) + ';')
            return 0
        if args.apply:
            KnowledgeRevision.__table__.create(engine, checkfirst=True)
        exists = inspect(engine).has_table(KnowledgeRevision.__tablename__)
        print('知识库修订表已就绪。' if exists else '缺少知识库修订表，请执行 --apply。')
        return 0 if exists else 2
    except Exception:
        print('知识库修订表迁移失败；未输出连接凭据。', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
