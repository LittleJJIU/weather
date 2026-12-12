"""Build model context and archive only committed, owner-scoped Traffic turns."""
import hashlib
import json
import logging
import re
from datetime import timezone

from sqlalchemy import or_
from sqlalchemy.exc import SQLAlchemyError

from app.models.traffic_agent import TrafficChatTurn as Turn, TrafficContextSummary as Summary, TrafficConversation as Conversation
from .memory.summary import KEEP_RECENT, VERSION, advance_summary, source_excerpt, source_messages, source_spans
from .memory.task import TurnMemory, legacy_state, saved_record
from .schemas import ChatRequest
from .workflows.situation import SHANGHAI


ARCHIVE_BATCH = 48
RECALL_LIMIT = 6
log = logging.getLogger("traffic.agent.context")


def _history_part(row):
    messages = []
    excerpts = []
    for role, text, origin in source_messages(row):
        if not text.strip():
            continue
        if origin == "imported":
            messages.append({"role": "user", "content": f"用户导入的历史资料（原角色 {role}）：{text}"})
        else:
            messages.append({"role": role, "content": text})
        excerpts.extend(source_spans(row, role, text, origin))
    return {"message_id": row.message_id, "messages": messages, "excerpts": excerpts}


def _compat_history(parts):
    """Build the existing bounded ChatRequest field for older internal callers."""
    history, length = [], 0
    for part in parts:
        messages = [{**item, "content": item["content"][:4000]} for item in part["messages"]]
        size = sum(len(item["content"]) for item in messages)
        if length + size > 16000 or len(history) + len(messages) > 12:
            break
        history[0:0] = messages
        length += size
    return history


def verified_snapshot(committed, snapshot):
    """Do not send stale or corrupted excerpts to the model, even after import."""
    if snapshot.get("version") != VERSION:
        return {}
    ids = {item["turn_id"] for item in snapshot["excerpts"]}
    rows = committed.filter(Turn.id.in_(ids)).all() if ids else []
    sources = {}
    for row in rows:
        for role, text, origin in source_messages(row):
            sources[row.id, row.message_id, role, origin] = (text, hashlib.sha256(text.encode()).hexdigest())

    def verified(item):
        source = sources.get((item["turn_id"], item["message_id"], item["role"], item["origin"]))
        return (source and source[1] == item["source_sha256"] and
                0 <= item["start"] < item["end"] <= len(source[0]) and
                source[0][item["start"]:item["end"]] == item["text"])

    return {**snapshot, "excerpts": [item for item in snapshot["excerpts"] if verified(item)]}


def _archive(db, row, committed, before):
    summary = db.query(Summary).filter_by(conversation_id=row.conversation_id, owner_id=row.owner_id).one_or_none()
    snapshot = verified_snapshot(committed, summary.snapshot) if summary else {}
    covered = snapshot.get("through_turn_id", 0)
    if covered > before:
        snapshot, covered = {}, 0
    while covered < before:
        rows = committed.filter(Turn.id > covered, Turn.id <= before).order_by(Turn.id).limit(ARCHIVE_BATCH).all()
        if not rows:
            break
        snapshot = advance_summary(snapshot, rows)
        covered = snapshot["through_turn_id"]
    if snapshot:
        if summary is None:
            summary = Summary(conversation_id=row.conversation_id, owner_id=row.owner_id)
            db.add(summary)
        summary.through_turn_id = covered
        summary.snapshot, summary.updated_at = snapshot, row.updated_at
    return snapshot


def turn_task(row):
    if row is None:
        return {}
    record = saved_record(row.result)
    return record["task"] if record else legacy_state(row.result, row.message_id, row.attachments or [])


def build_chat_context(db, row, recall):
    committed = db.query(Turn).filter(Turn.conversation_id == row.conversation_id, Turn.owner_id == row.owner_id,
                                      Turn.status == "completed", Turn.id < row.id)
    recent = committed.order_by(Turn.id.desc()).limit(KEEP_RECENT + 1).all()
    before = recent.pop().id if len(recent) > KEEP_RECENT else None
    snapshot = {}
    if before is not None:
        try:
            with db.begin_nested():
                snapshot = _archive(db, row, committed, before)
        except SQLAlchemyError:
            log.warning("traffic_summary_unavailable turn=%s", row.id)

    prior = turn_task(recent[0]) if recent else {}
    parts = tuple(_history_part(item) for item in recent)
    body = ChatRequest.parse_obj(dict(row.payload, history=_compat_history(parts)))
    as_of = row.created_at.replace(tzinfo=timezone.utc).astimezone(SHANGHAI).isoformat(timespec="seconds")
    body._memory = TurnMemory(row.message_id, body.message, as_of, prior, snapshot, parts, recall, tuple(row.attachments or []))
    return body


def recall_history(db, owner, conversation, before, query, keywords=()):
    committed = db.query(Turn).filter_by(owner_id=owner, conversation_id=conversation, status="completed").filter(Turn.id < before)
    if match := re.fullmatch(r"([A-Za-z0-9_-]{1,80}):[1-4]", query):
        row = committed.filter_by(message_id=match[1]).one_or_none()
        record = saved_record(row.result) if row else None
        return {"receipts": [item for item in (record or {}).get("receipts", []) if item["id"] == query]}
    filters = [condition for token in dict.fromkeys([query, *keywords]) for condition in (
        Turn.content.contains(token, autoescape=True), Turn.result["message"].as_string().contains(token, autoescape=True),
    )]
    rows = committed.filter(or_(Turn.message_id == query, *filters)).order_by(Turn.id.desc()).limit(RECALL_LIMIT * 4).all()
    hits = [item for row in rows for item in source_excerpt(row, query, keywords)]
    hits.sort(key=lambda item: (item["message_id"] == query, query.lower() in item["text"].lower(),
                                sum(token.lower() in item["text"].lower() for token in keywords)), reverse=True)
    return {"history": hits[:RECALL_LIMIT]}


def bound_review_task(sessions, owner, request_id, event_id):
    """Pass only still-owned, same-event context to a background video review."""
    try:
        with sessions() as db:
            current = db.query(Turn).join(Conversation, Turn.conversation_id == Conversation.id).filter(
                Turn.owner_id == owner, Turn.request_id == request_id, Turn.status.in_(("running", "waiting")),
                Conversation.owner_id == owner, Conversation.deleted_at.is_(None),
            ).one_or_none()
            if current is None or not any(item.get("eventId") == event_id for item in current.attachments or []):
                return {}
            previous = db.query(Turn).filter_by(conversation_id=current.conversation_id, owner_id=owner, status="completed").filter(
                Turn.id < current.id).order_by(Turn.id.desc()).first()
            task = turn_task(previous)
            return task.get("fields", {}) if task.get("event", {}).get("id") == event_id else {}
    except SQLAlchemyError:
        log.warning("traffic_review_context_unavailable")
        return {}


def serialize_result(result):
    payload = json.loads(result.json())
    if result._memory_record is not None:
        payload["_traffic_memory"] = result._memory_record
    return payload
