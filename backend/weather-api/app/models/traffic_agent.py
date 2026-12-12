from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, JSON, LargeBinary, String, Text, UniqueConstraint, inspect, text
from sqlalchemy.dialects.mysql import DATETIME

from app.core.database import Base


timestamp = DateTime().with_variant(DATETIME(fsp=6), "mysql")


class TrafficInvestigationRun(Base):
    __tablename__ = "traffic_investigation_runs"
    __table_args__ = (
        UniqueConstraint("owner_id", "request_id", name="uq_traffic_investigation_request"),
        Index("ix_traffic_investigation_queue", "status", "created_at"),
        Index("ix_traffic_investigation_history", "owner_id", "created_at"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id = Column(String(32), primary_key=True)
    owner_id = Column(Integer, nullable=False)
    request_id = Column(String(80), nullable=False)
    event_id = Column(Integer, nullable=False)
    question = Column(Text, nullable=False)
    event = Column(JSON, nullable=False)
    evidence_digest = Column(String(64), nullable=False)
    video_digest = Column(String(64), nullable=False)
    policy = Column(JSON, nullable=False)
    status = Column(String(24), nullable=False)
    stage = Column(String(24), nullable=False)
    attempts = Column(Integer, nullable=False, default=0)
    attempt_id = Column(String(32))
    lease_until = Column(timestamp)
    result = Column(JSON)
    error = Column(JSON)
    created_at = Column(timestamp, nullable=False)
    started_at = Column(timestamp)
    updated_at = Column(timestamp, nullable=False)


class TrafficConversation(Base):
    __tablename__ = "traffic_conversations"
    __table_args__ = (Index("ix_traffic_conversation_owner", "owner_id", "deleted_at", "updated_at"),
                      {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"})

    id = Column(String(80), primary_key=True)
    owner_id = Column(Integer, nullable=False)
    title = Column(String(80), nullable=False)
    active_request = Column(String(80))
    created_at = Column(timestamp, nullable=False)
    updated_at = Column(timestamp, nullable=False)
    deleted_at = Column(timestamp)


class TrafficChatTurn(Base):
    """An ordered user message and its execution state and assistant result."""

    __tablename__ = "traffic_chat_turns"
    __table_args__ = (
        UniqueConstraint("owner_id", "request_id", name="uq_traffic_chat_request"),
        Index("ix_traffic_chat_conversation", "conversation_id", "id"),
        Index("ix_traffic_chat_queue", "status", "lease_until", "id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_id = Column(String(80), ForeignKey("traffic_conversations.id"), nullable=False)
    owner_id = Column(Integer, nullable=False)
    request_id = Column(String(80))
    message_id = Column(String(80), nullable=False)
    role = Column(String(12), nullable=False, default="user")
    content = Column(Text, nullable=False)
    origin = Column(String(16), nullable=False, default="traffic")
    fingerprint = Column(String(64))
    payload = Column(JSON)
    attachments = Column(JSON)
    status = Column(String(16), nullable=False)
    stage = Column(String(24), nullable=False)
    attempts = Column(Integer, nullable=False, default=0)
    attempt_id = Column(String(32))
    lease_until = Column(timestamp)
    deadline_at = Column(timestamp)
    investigation_id = Column(String(32))
    partial = Column(JSON)
    result = Column(JSON)
    error = Column(JSON)
    created_at = Column(timestamp, nullable=False)
    updated_at = Column(timestamp, nullable=False)


class TrafficContextSummary(Base):
    __tablename__ = "traffic_context_summaries"
    __table_args__ = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}

    conversation_id = Column(String(80), ForeignKey("traffic_conversations.id"), primary_key=True)
    owner_id = Column(Integer, nullable=False)
    through_turn_id = Column(Integer, nullable=False)
    snapshot = Column(JSON, nullable=False)
    updated_at = Column(timestamp, nullable=False)


class TrafficMemoryVector(Base):
    """Disposable local embeddings. Source text stays in the conversation."""
    __tablename__ = "traffic_memory_vectors"
    __table_args__ = (Index("ix_traffic_vectors_owner", "owner_id", "conversation_id", "turn_id"),
                      {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"})

    turn_id = Column(Integer, ForeignKey("traffic_chat_turns.id"), primary_key=True)
    role = Column(String(12), primary_key=True)
    offset = Column(Integer, primary_key=True)
    owner_id = Column(Integer, nullable=False)
    conversation_id = Column(String(80), nullable=False)
    fingerprint = Column(String(64), nullable=False)
    embedding = Column(LargeBinary, nullable=False)


def ensure_investigation_schema(bind):
    table = TrafficInvestigationRun.__table__
    table.create(bind, checkfirst=True)
    with bind.begin() as connection:
        columns = {column["name"] for column in inspect(connection).get_columns(table.name)}
        if "started_at" not in columns:
            start_type = table.c.started_at.type.compile(dialect=connection.dialect)
            connection.execute(text(f"ALTER TABLE traffic_investigation_runs ADD COLUMN started_at {start_type} NULL"))
