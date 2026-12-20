"""Inspection-only durable transcript. Times are stored as naive UTC in MySQL."""
from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME, VARCHAR

from app.core.database import Base


def opaque_string(length):
    # MySQL's usual utf8mb4 collation is case insensitive, request IDs are not.
    return String(length).with_variant(VARCHAR(length, charset="ascii", collation="ascii_bin"), "mysql")


def utc_datetime():
    return DateTime().with_variant(DATETIME(fsp=6), "mysql")


class InspectionConversation(Base):
    __tablename__ = "inspection_conversations"
    __table_args__ = (
        Index("ix_inspection_conversations_owner", "user_id", "is_deleted", "updated_at", "id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id = Column(opaque_string(36), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    title = Column(String(80), nullable=False)
    # Existing titles are preserved as manual during schema upgrades.
    title_source = Column(String(12), nullable=False, default="manual", server_default="manual")
    created_at = Column(utc_datetime(), nullable=False, default=datetime.utcnow)
    updated_at = Column(utc_datetime(), nullable=False, default=datetime.utcnow)
    is_deleted = Column(Boolean, nullable=False, default=False, server_default="0")
    deleted_at = Column(utc_datetime(), nullable=True)
    message_count = Column(Integer, nullable=False, default=0, server_default="0")
    # Durable reservation, not a time-based lease. Never auto-expire uncertain work.
    active_request_id = Column(opaque_string(128), nullable=True)


class InspectionTurn(Base):
    __tablename__ = "inspection_turns"
    __table_args__ = (
        UniqueConstraint("conversation_id", "client_request_id", name="uq_inspection_turn_request"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id = Column(opaque_string(36), primary_key=True)
    conversation_id = Column(opaque_string(36), ForeignKey("inspection_conversations.id"), nullable=False)
    client_request_id = Column(opaque_string(128), nullable=False)
    fingerprint = Column(opaque_string(64), nullable=False)
    message = Column(Text, nullable=False)
    status = Column(String(20), nullable=False)  # processing / completed / failed
    response = Column(JSON, nullable=True)
    http_status = Column(Integer, nullable=True)
    created_at = Column(utc_datetime(), nullable=False, default=datetime.utcnow)
    completed_at = Column(utc_datetime(), nullable=True)


class InspectionMessage(Base):
    __tablename__ = "inspection_messages"
    __table_args__ = (
        UniqueConstraint("conversation_id", "sequence", name="uq_inspection_message_sequence"),
        UniqueConstraint("turn_id", "role", name="uq_inspection_message_turn_role"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_id = Column(opaque_string(36), ForeignKey("inspection_conversations.id"), nullable=False)
    turn_id = Column(opaque_string(36), ForeignKey("inspection_turns.id"), nullable=False)
    sequence = Column(Integer, nullable=False)
    role = Column(String(20), nullable=False)
    content = Column(Text, nullable=False)
    created_at = Column(utc_datetime(), nullable=False, default=datetime.utcnow)


class InspectionAttachment(Base):
    __tablename__ = 'inspection_attachments'
    __table_args__ = (Index('ix_inspection_attachment_owner', 'user_id', 'conversation_id'),
                      {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4'})
    id = Column(opaque_string(32), primary_key=True)
    user_id = Column(Integer, ForeignKey('users.id'), nullable=False)
    conversation_id = Column(opaque_string(36), ForeignKey('inspection_conversations.id'), nullable=True)
    name = Column(String(160), nullable=False)
    kind = Column(String(16), nullable=False)
    mime = Column(String(100), nullable=False)
    size = Column(Integer, nullable=False)
    sha256 = Column(opaque_string(64), nullable=False)
    metadata_json = Column(JSON, nullable=False)
    # Parsed local chunks are private data, never Chroma/global knowledge.
    chunks = Column(JSON, nullable=False)
    created_at = Column(utc_datetime(), nullable=False, default=datetime.utcnow)
    expires_at = Column(utc_datetime(), nullable=True)
    is_deleted = Column(Boolean, nullable=False, default=False)


class InspectionTurnAttachment(Base):
    __tablename__ = 'inspection_turn_attachments'
    __table_args__ = {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4'}
    turn_id = Column(opaque_string(36), ForeignKey('inspection_turns.id'), primary_key=True)
    attachment_id = Column(opaque_string(32), ForeignKey('inspection_attachments.id'), primary_key=True)


class InspectionPerceptionResult(Base):
    __tablename__ = 'inspection_perception_results'
    __table_args__ = {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4'}
    id = Column(opaque_string(32), primary_key=True)
    user_id = Column(Integer, ForeignKey('users.id'), nullable=False)
    attachment_id = Column(opaque_string(32), ForeignKey('inspection_attachments.id'), nullable=False)
    turn_id = Column(opaque_string(36), ForeignKey('inspection_turns.id'), nullable=False)
    metrics = Column(JSON, nullable=False)
    overlay_attachment_id = Column(opaque_string(32), ForeignKey('inspection_attachments.id'), nullable=False)
    created_at = Column(utc_datetime(), nullable=False, default=datetime.utcnow)


class InspectionAlarmWrite(Base):
    __tablename__ = 'inspection_alarm_writes'
    __table_args__ = (UniqueConstraint('user_id', 'client_request_id', name='uq_inspection_alarm_write_request'),
                      UniqueConstraint('result_id', name='uq_inspection_alarm_write_result'),
                      {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4'})
    id = Column(opaque_string(32), primary_key=True)
    user_id = Column(Integer, ForeignKey('users.id'), nullable=False)
    client_request_id = Column(opaque_string(128), nullable=False)
    result_id = Column(opaque_string(32), ForeignKey('inspection_perception_results.id'), nullable=False)
    fingerprint = Column(opaque_string(64), nullable=False)
    confirmation_hash = Column(opaque_string(64), nullable=False)
    expires_at = Column(utc_datetime(), nullable=False)
    status = Column(String(20), nullable=False)  # prepared / processing / consumed / completed / uncertain
    response = Column(JSON, nullable=True)


INSPECTION_TABLES = (
    InspectionConversation.__table__, InspectionTurn.__table__, InspectionMessage.__table__,
    InspectionAttachment.__table__, InspectionTurnAttachment.__table__,
    InspectionPerceptionResult.__table__, InspectionAlarmWrite.__table__,
)
