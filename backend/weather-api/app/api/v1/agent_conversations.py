"""Owner-scoped Traffic conversations and explicit legacy transcript imports."""
from typing import List, Optional

from fastapi import APIRouter, Depends, Path, Query, Response
from sqlalchemy.exc import SQLAlchemyError

from app.agent.chat_jobs import conversation_repository as sessions
from app.agent.conversation_contracts import ConversationDetail, ConversationImport, ConversationSummary, ConversationTitle
from app.api.v1.agent_workflows import allowed_user
from app.api.v1.agent import as_http_error
from app.llm.errors import AgentError

router = APIRouter(prefix="/conversations")
CONVERSATION_ID = r"^[A-Za-z0-9_-]{1,80}$"


def _run(response, operation, *args):
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return operation(*args)
    except AgentError as exc:
        raise as_http_error(exc) from None
    except SQLAlchemyError:
        raise as_http_error(AgentError("conversation_storage_unavailable", "会话存储暂不可用，请稍后重试。", 503)) from None


@router.get("", response_model=List[ConversationSummary])
def list_conversations(response: Response, offset: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=50),
                       user=Depends(allowed_user)):
    return _run(response, sessions.list, user.id, offset, limit)


@router.post("/import", response_model=ConversationSummary)
def import_conversation(body: ConversationImport, response: Response, user=Depends(allowed_user)):
    return _run(response, sessions.import_history, user.id, body)


@router.get("/{conversation_id}", response_model=ConversationDetail)
def conversation(response: Response, conversation_id: str = Path(..., regex=CONVERSATION_ID),
                 before: Optional[int] = Query(None, ge=1), limit: int = Query(30, ge=1, le=50),
                 user=Depends(allowed_user)):
    return _run(response, sessions.detail, user.id, conversation_id, before, limit)


@router.get("/{conversation_id}/memory")
def conversation_memory(response: Response, conversation_id: str = Path(..., regex=CONVERSATION_ID),
                        user=Depends(allowed_user)):
    return _run(response, sessions.memory, user.id, conversation_id)


@router.get("/{conversation_id}/memory/sources/{message_id}")
def memory_source(response: Response, conversation_id: str = Path(..., regex=CONVERSATION_ID),
                  message_id: str = Path(..., regex=CONVERSATION_ID), user=Depends(allowed_user)):
    return _run(response, sessions.memory_source, user.id, conversation_id, message_id)


@router.patch("/{conversation_id}", response_model=ConversationSummary)
def rename(body: ConversationTitle, response: Response, conversation_id: str = Path(..., regex=CONVERSATION_ID),
           user=Depends(allowed_user)):
    return _run(response, sessions.rename, user.id, conversation_id, body.title)


@router.delete("/{conversation_id}", status_code=204, response_class=Response)
def delete(conversation_id: str = Path(..., regex=CONVERSATION_ID), user=Depends(allowed_user)):
    response = Response(status_code=204)
    _run(response, sessions.delete, user.id, conversation_id)
    return response
