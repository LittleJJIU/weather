"""Durable publication fence shared by every knowledge writer and tool worker."""
import hashlib
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from sqlalchemy import Boolean, Column, String
from sqlalchemy.exc import IntegrityError

from app.core.database import Base, SessionLocal


class KnowledgeRevision(Base):
    __tablename__ = 'inspection_knowledge_revisions'
    __table_args__ = {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4'}
    scope = Column(String(64), primary_key=True)
    revision = Column(String(32), nullable=False)
    updating = Column(Boolean, nullable=False, default=False)
    owner = Column(String(32), nullable=True)


class RevisionUnavailable(Exception):
    pass


@dataclass
class Mutation:
    # False exactly while the vector index may contain partially written data.
    restored: bool = True


def knowledge_scope(persist_path=None, collection=None):
    backend = Path(__file__).resolve().parents[3]
    path = Path(persist_path or os.getenv('INSPECTION_CHROMA_PATH') or backend / 'data/inspection-chroma').expanduser()
    path = (path if path.is_absolute() else backend / path).resolve()
    collection = collection or os.getenv('INSPECTION_RAG_COLLECTION', 'inspection_knowledge')
    return hashlib.sha256((str(path) + '\0' + collection).encode()).hexdigest()


class SQLRevisionStore:
    def __init__(self, scope, sessions=SessionLocal, wait_seconds=10):
        self.scope, self.sessions, self.wait_seconds = scope, sessions, wait_seconds

    def _ensure(self):
        with self.sessions() as db:
            if db.query(KnowledgeRevision.scope).filter_by(scope=self.scope).first():
                return
            db.add(KnowledgeRevision(scope=self.scope, revision=uuid4().hex, updating=False))
            try:
                db.commit()
            except IntegrityError:
                db.rollback()  # Another worker initialized this scope.

    def snapshot(self):
        """Fresh transaction for every read; never retain a REPEATABLE READ snapshot."""
        with self.sessions() as db:
            row = db.query(KnowledgeRevision).filter_by(scope=self.scope).first()
            if row is not None:
                return row.revision, row.updating
        self._ensure()
        return self.snapshot()

    def _begin(self, owner):
        self._ensure()
        deadline = time.monotonic() + self.wait_seconds
        while True:
            with self.sessions() as db:
                changed = db.query(KnowledgeRevision).filter_by(scope=self.scope, updating=False).update(
                    {'revision': uuid4().hex, 'updating': True, 'owner': owner}, synchronize_session=False)
                db.commit()
            if changed == 1:
                return
            if time.monotonic() >= deadline:
                raise RevisionUnavailable('Knowledge update already active or requires recovery')
            time.sleep(0.02)

    def _publish(self, owner):
        with self.sessions() as db:
            changed = db.query(KnowledgeRevision).filter_by(scope=self.scope, updating=True, owner=owner).update(
                {'revision': uuid4().hex, 'updating': False, 'owner': None}, synchronize_session=False)
            if changed != 1:
                raise RevisionUnavailable('Knowledge publication ownership changed')
            db.commit()

    @contextmanager
    def mutation(self):
        owner, state = uuid4().hex, Mutation()
        try:
            self._begin(owner)  # Must commit BEFORE any vector mutation.
        except Exception as exc:
            raise RevisionUnavailable('Cannot fence knowledge update') from exc
        try:
            yield state
        except BaseException:
            # Unknown/failed rollback leaves the durable updating fence in place.
            if state.restored:
                try:
                    self._publish(owner)
                except Exception as exc:
                    raise RevisionUnavailable('Knowledge rollback publication failed') from exc
            raise
        else:
            if not state.restored:
                raise RevisionUnavailable('Index mutation not confirmed complete')
            try:
                self._publish(owner)
            except Exception as exc:
                # Never clear the fence after a failed publication.
                raise RevisionUnavailable('Knowledge publication failed') from exc
