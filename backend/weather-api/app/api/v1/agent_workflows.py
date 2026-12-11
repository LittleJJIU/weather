"""Authenticated W1 submissions, status polling, and bound video access."""
import time
from typing import List

from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import FileResponse
from sqlalchemy.exc import SQLAlchemyError

from app.agent.media import media_store
from app.agent.workflows.contracts import InvestigationRequest, InvestigationRunResponse
from app.agent.workflows.investigation import bind_evidence, enqueue_investigation
from app.agent.workflows.repository import repository
from app.api.v1.agent import as_http_error, authorize
from app.api.v1.auth import get_current_user
from app.llm.config import LLMConfig
from app.llm.errors import AgentError


router = APIRouter(prefix="/workflows/runs")


def allowed_user(user=Depends(get_current_user)):
    try:
        authorize(user, LLMConfig.from_env())
        return user
    except AgentError as exc:
        raise as_http_error(exc) from None


def _call(operation, *args):
    try:
        return operation(*args)
    except AgentError as exc:
        raise as_http_error(exc) from None
    except SQLAlchemyError:
        raise as_http_error(AgentError("investigation_storage_unavailable", "暂时无法读取或保存复核任务。", 503)) from None


def _submit(owner_id, request):
    return enqueue_investigation(owner_id, request, LLMConfig.from_env(), store=media_store, repository=repository)


@router.post("", response_model=InvestigationRunResponse, status_code=202)
def submit(body: InvestigationRequest, user=Depends(allowed_user)):
    return _call(_submit, user.id, body)


@router.get("", response_model=List[InvestigationRunResponse])
def history(offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=50), user=Depends(allowed_user)):
    return _call(repository.list, user.id, offset, limit)


@router.get("/{run_id}", response_model=InvestigationRunResponse)
def status(run_id: str = Path(..., regex=r"^[a-f0-9]{32}$"), user=Depends(allowed_user)):
    return _call(repository.get, user.id, run_id)


@router.post("/{run_id}/cancel", response_model=InvestigationRunResponse)
def cancel(run_id: str = Path(..., regex=r"^[a-f0-9]{32}$"), user=Depends(allowed_user)):
    return _call(repository.cancel, user.id, run_id)


def _read_evidence(owner_id, run_id):
    event_id, digest = repository.evidence_reference(owner_id, run_id)
    source = bind_evidence(media_store, owner_id, event_id, time.monotonic() + 15)
    if source.video_digest != digest:
        raise AgentError("evidence_changed", "原复核录像已变更，无法按旧时间点核对。", 409)
    return source


@router.get("/{run_id}/evidence")
def evidence(run_id: str = Path(..., regex=r"^[a-f0-9]{32}$"), user=Depends(allowed_user)):
    source = _call(_read_evidence, user.id, run_id)
    attachment = source.attachment
    content_type = "video/webm" if attachment.name.lower().endswith(".webm") else "video/mp4"
    return FileResponse(source.path, media_type=content_type, filename=attachment.name,
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
