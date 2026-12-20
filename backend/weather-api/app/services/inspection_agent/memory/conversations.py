"""User-scoped SQL repository, durable request reservation and atomic turn commit.

No Redis/Chroma dependency. Conditional UPDATE makes reservation safe on MySQL
and SQLite; no process-local lock is relied on for cross-worker exclusion.
"""
import hashlib
import json
import re
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from uuid import NAMESPACE_URL, uuid4, uuid5

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.models.inspection import InspectionConversation as Conversation, InspectionMessage as Message, InspectionTurn as Turn


def error(status, code, message, request_id=None):
    detail = {"code": code, "message": message}
    if request_id is not None:
        detail["requestId"] = request_id
    return HTTPException(status_code=status, detail=detail)


def request_fingerprint(message, attachment_ids=()):
    from ..attachments import normalize_ids
    identifiers = normalize_ids(attachment_ids)
    payload = {'message': message}
    if identifiers: payload['attachmentIds'] = identifiers  # Preserve old text-only fingerprints.
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False,
                                    sort_keys=True).encode('utf-8')).hexdigest()


@contextmanager
def database_errors(db):
    try:
        yield
    except SQLAlchemyError:
        try:
            db.rollback()
        except SQLAlchemyError:
            pass
        raise error(503, "inspection_database_unavailable", "聊天存储暂不可用，请使用相同请求 ID 重试。") from None


def timestamp(value):
    return value.replace(tzinfo=timezone.utc)


def safe_sources(value):
    if not isinstance(value, list) or len(value) > 5:
        return []
    result, identities = [], set()
    for source in value:
        document_id = source.get('document_id', source.get('documentId')) if isinstance(source, dict) else None
        chunk_id = source.get('chunk_id', source.get('chunkId')) if isinstance(source, dict) else None
        identity = (document_id, chunk_id)
        if (not isinstance(source, dict)
                or not isinstance(document_id, str) or not document_id or len(document_id) > 256
                or not isinstance(chunk_id, str) or not chunk_id or len(chunk_id) > 256
                or not isinstance(source.get('title'), str) or not source['title']
                or len(source['title']) > 300
                or not isinstance(source.get('section', ''), str)
                or len(source.get('section', '')) > 500
                or identity in identities):
            return []
        identities.add(identity)
        result.append({'document_id': document_id, 'chunk_id': chunk_id,
                       'title': source['title'], 'section': source.get('section', '')})
    return result


def conversation_data(row):
    return {"id": row.id, "title": row.title, "createdAt": timestamp(row.created_at),
            "updatedAt": timestamp(row.updated_at), "messageCount": row.message_count}


class ConversationRepository:
    def __init__(self, db, user_id):
        self.db, self.user_id = db, user_id

    def owned(self, conversation_id, lock=False):
        query = self.db.query(Conversation).filter(
            Conversation.id == conversation_id, Conversation.user_id == self.user_id,
            Conversation.is_deleted.is_(False))
        if lock:
            query = query.with_for_update().populate_existing()
        row = query.first()
        if row is None:
            raise error(404, "conversation_not_found", "会话不存在或不可访问。")
        return row

    def create(self, title="新会话", conversation_id=None):
        now = datetime.utcnow()
        row = Conversation(id=conversation_id or str(uuid4()), user_id=self.user_id, title=title,
                           title_source="pending" if title == "新会话" else "manual",
                           created_at=now, updated_at=now, message_count=0, is_deleted=False)
        self.db.add(row)
        self.db.commit()
        return row

    def list(self, limit, offset):
        query = self.db.query(Conversation).filter(
            Conversation.user_id == self.user_id, Conversation.is_deleted.is_(False))
        total = query.count()
        rows = query.order_by(Conversation.updated_at.desc(), Conversation.id.desc()).offset(offset).limit(limit).all()
        return {"items": [conversation_data(row) for row in rows], "total": total,
                "limit": limit, "offset": offset, "hasMore": offset + len(rows) < total}

    def detail(self, conversation_id, limit, before_sequence):
        row = self.owned(conversation_id)
        query = self.db.query(Message).filter(Message.conversation_id == row.id)
        if before_sequence is not None:
            query = query.filter(Message.sequence < before_sequence)
        # Fetch one extra row to determine whether another bounded page exists.
        rows = query.order_by(Message.sequence.desc()).limit(limit + 1).all()
        more, rows = len(rows) > limit, list(reversed(rows[:limit]))
        return {**conversation_data(row), "messages": [
            {"id": item.id, "sequence": item.sequence, "role": item.role, "content": item.content,
             "createdAt": timestamp(item.created_at), "clientRequestId": request_id,
             "sources": sources if item.role == "assistant" else [],
             "attachments": self._attachments(item),
             **(metadata if item.role == 'assistant' else {})}
            for item, request_id, sources, metadata in self._with_turn_data(rows)],
            "limit": limit, "hasMore": more,
            "nextBeforeSequence": rows[0].sequence if more else None}

    def _attachments(self, message):
        from ..attachments import AttachmentManager
        return [item for item in AttachmentManager().for_turn(self.db, self.user_id, message.turn_id)
                if bool(item['metadata'].get('derived')) == (message.role == 'assistant')]

    def _with_turn_data(self, rows):
        if not rows:
            return []
        turns = {item.id: item for item in self.db.query(Turn).filter(
            Turn.conversation_id == rows[0].conversation_id,
            Turn.id.in_({row.turn_id for row in rows})).all()}
        result = []
        for row in rows:
            turn = turns[row.turn_id]
            response = turn.response if isinstance(turn.response, dict) else {}
            sources = safe_sources(response.get('sources', []))
            metadata = {
                'status': response.get('status', 'success'),
                'error_code': response.get('error_code', ''),
                # Old rows keep their audit payload, but technical warning text
                # is not projected back into the ordinary-user presentation.
                'user_message': None,
                'retryable': response.get('retryable', False),
                'completion_status': response.get('completion_status') or {
                    'clarification': 'clarification', 'unsupported': 'unsupported',
                    'failed': 'unavailable',
                }.get(response.get('status'), 'completed'),
            }
            result.append((row, turn.client_request_id, sources, metadata))
        return result

    def rename(self, conversation_id, title):
        row = self.owned(conversation_id, lock=True)
        row.title, row.updated_at, row.title_source = title, datetime.utcnow(), "manual"
        self.db.commit()
        return conversation_data(row)

    def delete(self, conversation_id):
        row = self.owned(conversation_id, lock=True)
        if row.active_request_id is not None:
            raise error(409, "conversation_busy", "会话仍在处理请求，请完成后再删除。")
        row.is_deleted, row.deleted_at = True, datetime.utcnow()
        row.updated_at = row.deleted_at
        self.db.commit()
        # Every read/reservation checks this durable tombstone. Later memory
        # adapters must do so before restoring any cache or archived checkpoint.

    def resolve(self, conversation_id, request_id, message):
        if conversation_id is not None:
            return self.owned(conversation_id).id
        # Compatible with the phase-one first message and stable if its response
        # is lost. Encoding the tuple prevents user/request delimiter collisions.
        key = json.dumps([self.user_id, request_id], separators=(",", ":"))
        ident = str(uuid5(NAMESPACE_URL, "weather:inspection:" + key))
        existing = self.db.query(Conversation).filter(Conversation.id == ident).first()
        if existing is not None:
            return self.owned(ident).id  # Deleted conversations must never revive.
        try:
            self.create("新会话", ident)
        except IntegrityError:
            self.db.rollback()  # Another worker created the same initial request.
            self.owned(ident)
        return ident

    def turn(self, conversation_id, request_id, lock=False):
        query = self.db.query(Turn).filter(Turn.conversation_id == conversation_id,
                                           Turn.client_request_id == request_id)
        if lock:
            query = query.with_for_update().populate_existing()
        return query.first()

    def receipt_state(self, conversation_id, request_id):
        self.owned(conversation_id)
        return self.db.query(Turn.id, Turn.fingerprint, Turn.status).filter(
            Turn.conversation_id == conversation_id, Turn.client_request_id == request_id).first()

    def replay(self, row, fingerprint):
        if row.fingerprint != fingerprint:
            raise error(409, "request_id_conflict", "同一请求 ID 不能用于不同消息。", row.client_request_id)
        if row.status == "processing":
            raise error(409, "request_processing", "请求正在处理或结果尚未确认，请勿更换请求 ID 重发。", row.client_request_id)
        if row.status == "completed":
            from ..task_context import public_receipt
            return public_receipt(row.response)
        if row.status == "failed":
            raise HTTPException(status_code=row.http_status, detail=row.response["detail"])
        raise error(503, "turn_state_invalid", "请求状态异常，请联系管理员。", row.client_request_id)

    def reserve(self, conversation_id, request_id, message, attachment_ids=()):
        fingerprint = request_fingerprint(message, attachment_ids)
        self.owned(conversation_id)
        existing = self.turn(conversation_id, request_id)
        if existing is not None:
            return None, self.replay(existing, fingerprint)
        # Atomic compare-and-set, independent of SELECT FOR UPDATE support.
        claimed = self.db.query(Conversation).filter(
            Conversation.id == conversation_id, Conversation.user_id == self.user_id,
            Conversation.is_deleted.is_(False), Conversation.active_request_id.is_(None),
        ).update({Conversation.active_request_id: request_id}, synchronize_session=False)
        if not claimed:
            self.db.rollback()
            self.owned(conversation_id)
            existing = self.turn(conversation_id, request_id)
            if existing is not None:
                return None, self.replay(existing, fingerprint)
            raise error(409, "conversation_busy", "会话正在处理上一条消息，请完成后重试。", request_id)
        # Current locking read avoids a stale MySQL REPEATABLE READ snapshot.
        existing = self.turn(conversation_id, request_id, lock=True)
        if existing is not None:
            self.db.rollback()
            return None, self.replay(existing, fingerprint)
        row = Turn(id=str(uuid4()), conversation_id=conversation_id, client_request_id=request_id,
                   fingerprint=fingerprint, message=message, status="processing")
        self.db.add(row)
        if attachment_ids:
            from ..attachments import AttachmentManager
            self.db.flush()
            AttachmentManager().bind(self.db, self.user_id, conversation_id, row.id, attachment_ids)
        self.db.commit()  # Durable before any model/tool execution.
        return row.id, None

    def recent_context(self, conversation_id, query, max_messages=8, max_chars=5000):
        self.owned(conversation_id)
        rows = self.db.query(Message).filter(Message.conversation_id == conversation_id).order_by(
            Message.sequence.desc()).limit(max_messages).all()
        # Keep complete question/answer pairs, never truncate or rewrite SQL data.
        budget, pairs = max_chars - len(query), []
        for index in range(0, len(rows) - 1, 2):
            answer, question = rows[index:index + 2]
            cost = len(question.content) + len(answer.content)
            if question.role != "user" or answer.role != "assistant" or cost > budget:
                break
            pairs[0:0] = [{"role": "user", "content": question.content},
                          {"role": "assistant", "content": answer.content}]
            budget -= cost
        return pairs + [{"role": "user", "content": query}]

    def has_private_attachments(self, conversation_id):
        from app.models.inspection import InspectionTurnAttachment
        return self.db.query(InspectionTurnAttachment.turn_id).join(Turn,
            Turn.id == InspectionTurnAttachment.turn_id).filter(Turn.conversation_id == conversation_id).first() is not None

    def working_messages(self, conversation_id, limit, after_sequence=0):
        self.owned(conversation_id)
        rows = self.db.query(Message.sequence, Message.role, Message.content).filter(
            Message.conversation_id == conversation_id,
            Message.sequence > after_sequence).order_by(Message.sequence.desc()).limit(limit).all()
        return [{'sequence': row.sequence, 'role': row.role, 'content': row.content} for row in reversed(rows)]

    def message_range(self, conversation_id, start_sequence, end_sequence):
        self.owned(conversation_id)
        rows = self.db.query(Message.sequence, Message.role, Message.content, Message.created_at).filter(
            Message.conversation_id == conversation_id, Message.sequence >= start_sequence,
            Message.sequence <= end_sequence).order_by(Message.sequence).all()
        return [{'sequence': row.sequence, 'role': row.role, 'content': row.content,
                 'created_at': timestamp(row.created_at).isoformat()} for row in rows]

    def latest_alarm_query(self, conversation_id):
        from ..task_context import PRIVATE_ALARM_QUERY
        self.owned(conversation_id)
        row = self.db.query(Turn.response).join(Message, Message.turn_id == Turn.id).filter(
            Turn.conversation_id == conversation_id, Message.role == 'assistant',
            Turn.status == 'completed').order_by(Message.sequence.desc()).first()
        if row and isinstance(row.response, dict):
            return row.response.get(PRIVATE_ALARM_QUERY)
        return None

    def latest_task_state(self, conversation_id, *, with_attachment_ids=False):
        from ..task_context import PRIVATE_TASK_STATE, validated_state
        from app.models.inspection import InspectionPerceptionResult as Result
        self.owned(conversation_id)
        rows = self.db.query(Turn).filter(Turn.conversation_id == conversation_id,
            Turn.status.in_(['completed', 'failed']),
            Turn.created_at >= datetime.utcnow() - timedelta(minutes=30)
        ).order_by(Turn.completed_at.desc(), Turn.created_at.desc(), Turn.id.desc()).limit(6).all()

        def answer(state, identifiers=()):
            return (state, tuple(identifiers)) if with_attachment_ids else state

        for row in rows:
            if row.status != 'completed':
                # An actual failed business turn is a barrier; never reuse its mask.
                return answer({'version': 1, 'status': 'failed', 'tasks': []})
            response = row.response if isinstance(row.response, dict) else {}
            state = validated_state(response.get(PRIVATE_TASK_STATE))
            if PRIVATE_TASK_STATE in response:
                if state is None: return answer(None)
                if state.get('continuation_blocked'): return answer(state)
                if not state['tasks'] and state['status'] in {'clarification', 'unsupported'}:
                    continue  # Pure clarification does not erase the last successful task.
                if not any(task['task_type'] == 'perception_query' for task in state['tasks']):
                    return answer(state)  # A knowledge/document/alarm turn is a topic barrier.
            identifiers = [item[0] for item in self.db.query(Result.attachment_id).filter(
                Result.turn_id == row.id, Result.user_id == self.user_id).limit(6).all()]
            if state is not None:
                return answer(state, identifiers)
            if identifiers:
                # Backward compatibility uses real persisted results, never prose.
                return answer({'version': 1, 'status': 'success', 'tasks': [{'agent_name': 'perception_agent',
                    'task_type': 'perception_query', 'status': 'success', 'tools': ['segment_crack_image']}]}, identifiers)
            return answer(None)  # Unknown legacy business turn: do not cross it.
        return answer(None)

    def complete(self, conversation_id, turn_id, response, *, task_state=None, alarm_query=None):
        conversation = self.owned(conversation_id, lock=True)
        turn = self.db.query(Turn).filter(Turn.id == turn_id, Turn.conversation_id == conversation_id).with_for_update().one()
        if turn.status != "processing" or conversation.active_request_id != turn.client_request_id:
            raise error(409, "turn_state_conflict", "请求提交状态冲突，请使用原请求 ID 查询。", turn.client_request_id)
        now, sequence = datetime.utcnow(), conversation.message_count
        self.db.add_all([
            Message(conversation_id=conversation_id, turn_id=turn.id, sequence=sequence + 1,
                    role="user", content=turn.message, created_at=turn.created_at),
            Message(conversation_id=conversation_id, turn_id=turn.id, sequence=sequence + 2,
                    role="assistant", content=response["message"], created_at=now),
        ])
        from ..task_context import PRIVATE_TASK_STATE, PRIVATE_ALARM_QUERY, validated_state
        stored = dict(response)
        if alarm_query is not None:
            stored[PRIVATE_ALARM_QUERY] = alarm_query
        if task_state is not None:
            state = validated_state(task_state)
            if state is None: raise ValueError('invalid server task state')
            stored[PRIVATE_TASK_STATE] = state
        turn.status, turn.response, turn.http_status, turn.completed_at = "completed", stored, 200, now
        conversation.message_count, conversation.updated_at = sequence + 2, now
        conversation.active_request_id = None
        # Materialize before commit expires ORM attributes; cache maintenance
        # must not require another SQL connection after a successful commit.
        receipt = {'id': turn.id, 'client_request_id': turn.client_request_id, 'fingerprint': turn.fingerprint,
                   'status': 'completed', 'response': response, 'http_status': 200, 'message': turn.message}
        self.db.commit()  # Both messages, order counter, receipt and release together.
        return sequence + 2, receipt

    def failed(self, conversation_id, turn_id, failure):
        conversation = self.owned(conversation_id, lock=True)
        turn = self.db.query(Turn).filter(Turn.id == turn_id, Turn.conversation_id == conversation_id).with_for_update().one()
        if turn.status != "processing" or conversation.active_request_id != turn.client_request_id:
            raise error(409, "turn_state_conflict", "请求提交状态冲突，请使用原请求 ID 查询。", turn.client_request_id)
        turn.status, turn.response = "failed", {"detail": failure.detail}
        turn.http_status, turn.completed_at = failure.status_code, datetime.utcnow()
        conversation.active_request_id = None
        receipt = {'id': turn.id, 'client_request_id': turn.client_request_id, 'fingerprint': turn.fingerprint,
                   'status': 'failed', 'response': turn.response, 'http_status': turn.http_status}
        self.db.commit()
        return receipt
