"""Retry Redis cleanup for SQL-tombstoned Inspection conversations only.

Default is read-only. No transcript/user changes, no FLUSHDB, no key scans.
"""
import argparse
from fastapi import HTTPException

from sqlalchemy.exc import SQLAlchemyError

from app.core.database import SessionLocal
from app.models.inspection import InspectionConversation as Conversation
from app.services.inspection_agent.memory import MemoryUnavailable, get_memory_store, memory_keys
from app.services.inspection_agent.chroma_memory import ArchiveUnavailable, get_archive_store


def purge(db, store, apply=False, archive=None):
    rows = db.query(Conversation.id, Conversation.user_id).filter(Conversation.is_deleted.is_(True))
    if not apply:
        return rows.count()
    store.call('ping')
    count = 0
    for row in rows.yield_per(100):
        keys = memory_keys(row.user_id, row.id)
        with store.lock(keys) as lease:
            if lease is None:
                raise MemoryUnavailable()
            store.clear(keys)
        if archive is not None and archive.enabled:
            archive.delete_conversation(row.user_id, row.id)
        count += 1
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='clear only deleted conversations Redis memory')
    args = parser.parse_args()
    try:
        with SessionLocal() as db:
            count = purge(db, get_memory_store(), args.apply, get_archive_store())
    except (SQLAlchemyError, MemoryUnavailable, ArchiveUnavailable, HTTPException):
        print('清理未完成：MySQL/Redis/Chroma 不可用或会话仍被占用。可稍后安全重试；原始聊天未改写。')
        return 1
    print(('已清理删除会话缓存：' if args.apply else '待检查的已删除会话数：') + str(count))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
