import time
import asyncio
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from app.agent.live import live_events
from app.agent.memory.retrieval import semantic_memory
from sqlalchemy.exc import SQLAlchemyError

from app.api.v1.auth import get_current_user
from app.agent.chat_jobs import ChatJobView, chat_jobs
from app.agent.registry import ToolContext, audit, traffic_permissions
from app.agent.runtime import runtime
from app.agent.media import media_store
from app.agent.schemas import ChatRequest, ChatResponse
from app.agent.service import TrafficAgent
from app.agent.tools.traffic import build_traffic_registry
from app.agent.workflows.diagnostic_media import diagnostic_frames
from app.agent.workflows.investigation import enabled as investigations_enabled
from app.llm.client import LLMClient
from app.llm.config import LLMConfig
from app.llm.capacity import resolve_capacity
from app.llm.errors import AgentError
from app.models.schemas import UserResponse

router = APIRouter()
CHAT_RESPONSE_GRACE_SECONDS = 2


def authorize(user, config):
    if user.role not in config.allowed_roles:
        raise AgentError("permission_denied", "当前账号没有使用 Traffic 智能体的权限。", 403)


def as_http_error(error):
    return HTTPException(error.status_code, detail={"code": error.code, "message": error.message})


def _chat_components(user, body, config):
    context = ToolContext(user.id, traffic_permissions(user.role), body.clientRequestId,
                          browser_frames=tuple(body.diagnosticBrowserFrames))
    agent = TrafficAgent(LLMClient(config), build_traffic_registry(), media_store=media_store)
    return agent, context


@router.get("/status")
def agent_status(user: UserResponse = Depends(get_current_user)):
    try:
        config = LLMConfig.from_env()
        authorize(user, config)
        config = resolve_capacity(config)
        return {"workspace": "traffic", "enabled": config.enabled,
                "contextWindowSource": config.capacity_source, "streamEnabled": config.stream_enabled,
                "reasoningModes": ["auto", "fast", "deep"], "fastModel": config.fast_model or None,
                "semanticMemory": semantic_memory.status if semantic_memory.enabled() else "disabled",
                "model": config.model if config.enabled else None,
                "toolsEnabled": config.enabled and config.tools_enabled,
                "timeoutSeconds": config.timeout_seconds, "maxMessageChars": 4000,
                "reviewTimeoutSeconds": config.review_timeout_seconds,
                "investigationsEnabled": investigations_enabled(),
                "chatJobsEnabled": True,
                "serverConversations": True,
                "maxOutputTokens": config.max_tokens, "thinkingTokenBudget": config.thinking_token_budget,
                "contextWindowTokens": config.context_window,
                "attachments": {**media_store.capabilities(), "maxImagesPerRequest": config.max_images_per_request,
                                "sampleStride": config.video_frame_stride},
                "status": "configured" if config.enabled else "disabled"}
    except AgentError as exc:
        raise as_http_error(exc) from None


@router.post("/attachments")
async def upload_attachment(request: Request, name: str = Header(..., alias="X-Attachment-Name", min_length=1, max_length=1080),
                            user: UserResponse = Depends(get_current_user)):
    outcome = "ok"
    try:
        config = LLMConfig.from_env()
        authorize(user, config)
        config.require_enabled()
        # Raw streaming, authenticated before reading the body. Avoid loading a
        # potentially large multipart body into the legacy FastAPI parser.
        return await asyncio.wait_for(media_store.save_upload(user.id, unquote(name), request.stream()), timeout=120)
    except asyncio.TimeoutError:
        outcome = "upload_timeout"
        raise as_http_error(AgentError(outcome, "附件上传超时，请重试。", 408)) from None
    except AgentError as exc:
        outcome = exc.code
        raise as_http_error(exc) from None
    except asyncio.CancelledError:
        outcome = "client_cancelled"
        raise
    except Exception:
        outcome = "upload_failed"
        raise as_http_error(AgentError(outcome, "附件上传失败，请稍后重试。", 500)) from None
    finally:
        audit.info("media_upload user_id=%s outcome=%s", user.id, outcome)


@router.get("/events/{event_id}/review")
def prepare_event_review(event_id: int, user: UserResponse = Depends(get_current_user)):
    outcome = "ok"
    permission_granted = False
    try:
        config = LLMConfig.from_env()
        authorize(user, config)
        permission_granted = True
        config.require_enabled()
        if not 1 <= event_id <= 2147483647:
            raise AgentError("invalid_event", "事件编号无效。", 400)
        # Preparing a draft does not invoke the model or mutate the event.
        result = media_store.review_draft(user.id, event_id)
        return result
    except AgentError as exc:
        outcome = exc.code
        raise as_http_error(exc) from None
    except Exception:
        outcome = "evidence_unavailable"
        raise as_http_error(AgentError("evidence_unavailable", "暂时无法读取事件证据，请稍后重试。", 503)) from None
    finally:
        audit.info("review_draft user_id=%s event_id=%s permission_granted=%s outcome=%s",
                   user.id, event_id, permission_granted, outcome)


@router.get("/attachments/{attachment_id}/content")
def attachment_content(attachment_id: str, user: UserResponse = Depends(get_current_user)):
    outcome = "ok"
    permission_granted = False
    try:
        authorize(user, LLMConfig.from_env())
        permission_granted = True
        attachment, path, _ = media_store.resolve(user.id, attachment_id)
        # Fixed content types; never serve uploaded HTML/SVG or a client path.
        content_type = {"video": "video/webm" if attachment.name.lower().endswith(".webm") else "video/mp4",
                        "image": "application/octet-stream", "text": "text/plain; charset=utf-8"}[attachment.kind]
        return FileResponse(path, media_type=content_type, filename=attachment.name,
                            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
    except AgentError as exc:
        outcome = exc.code
        raise as_http_error(exc) from None
    except Exception:
        outcome = "evidence_unavailable"
        raise as_http_error(AgentError("evidence_unavailable", "暂时无法读取附件，请稍后重试。", 503)) from None
    finally:
        audit.info("media_access user_id=%s permission_granted=%s outcome=%s", user.id, permission_granted, outcome)


@router.post("/chat", response_model=ChatResponse)
async def chat(body: ChatRequest, user: UserResponse = Depends(get_current_user)):
    started = time.monotonic()
    outcome = "ok"
    permission_granted = False
    config = None
    try:
        config = LLMConfig.from_env()
        authorize(user, config)
        permission_granted = True
        config.require_enabled()
        agent, context = _chat_components(user, body, config)
        deadline = config.review_timeout_seconds if body.attachmentIds else config.timeout_seconds
        return await asyncio.wait_for(
            runtime.run(user.id, lambda: agent.chat(body, context)),
            timeout=deadline + CHAT_RESPONSE_GRACE_SECONDS,
        )
    except asyncio.TimeoutError:
        outcome = "chat_deadline"
        raise as_http_error(AgentError(outcome, "Traffic 服务端处理超时，未能在本次问答时限内返回结果。", 504)) from None
    except AgentError as exc:
        outcome = exc.code
        raise as_http_error(exc) from None
    except asyncio.CancelledError:
        outcome = "client_cancelled"
        raise
    except Exception:
        outcome = "internal_error"
        # Do not log exception text/tracebacks which may contain HTTP headers,
        # database credentials, prompts or provider response bodies.
        raise as_http_error(AgentError(outcome, "智能体处理失败，请稍后重试。", 500)) from None
    finally:
        audit.info("chat user_id=%s request_id=%s permission_granted=%s model=%s outcome=%s duration_ms=%s",
                   user.id, body.clientRequestId, permission_granted, config.model if config and config.enabled else "disabled",
                   outcome, int((time.monotonic() - started) * 1000))


@router.get("/diagnostics/frames/{frame_id}")
def diagnostic_frame(frame_id: str = Path(..., regex=r"^[a-f0-9]{32}$"),
                     user: UserResponse = Depends(get_current_user)):
    try:
        authorize(user, LLMConfig.from_env())
        jpeg = diagnostic_frames.get(user.id, frame_id)
        if jpeg is None:
            raise AgentError("diagnostic_frame_unavailable", "诊断帧已过期或不可用。可重新排查获取当前画面。", 404)
        return Response(jpeg, media_type="image/jpeg",
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
    except AgentError as exc:
        raise as_http_error(exc) from None


@router.post("/chat/requests", response_model=ChatJobView, status_code=202)
def submit_chat(body: ChatRequest, response: Response, user: UserResponse = Depends(get_current_user)):
    try:
        config = LLMConfig.from_env()
        authorize(user, config)
        config.require_enabled()
        timeout = config.review_timeout_seconds if body.attachmentIds else config.timeout_seconds
        if body.investigationEventId:
            timeout = 45 * 60
        response.headers["Cache-Control"] = "no-store"
        return chat_jobs.submit(user.id, body, timeout + CHAT_RESPONSE_GRACE_SECONDS)
    except AgentError as exc:
        raise as_http_error(exc) from None
    except SQLAlchemyError:
        raise as_http_error(AgentError("chat_storage_unavailable", "暂时无法保存或读取问答任务。", 503)) from None


@router.get("/chat/requests/{request_id}", response_model=ChatJobView)
def get_chat_request(response: Response, request_id: str = Path(..., regex=r"^[A-Za-z0-9_-]{1,80}$"),
                     user: UserResponse = Depends(get_current_user)):
    try:
        authorize(user, LLMConfig.from_env())
        response.headers["Cache-Control"] = "no-store"
        return chat_jobs.get(user.id, request_id)
    except AgentError as exc:
        raise as_http_error(exc) from None
    except SQLAlchemyError:
        raise as_http_error(AgentError("chat_storage_unavailable", "暂时无法读取问答任务。", 503)) from None

@router.get("/chat/requests/{request_id}/stream")
def stream_chat_request(request_id: str = Path(..., regex=r"^[A-Za-z0-9_-]{1,80}$"),
                        user: UserResponse = Depends(get_current_user)):
    try:
        config = LLMConfig.from_env()
        authorize(user, config)
        config.require_enabled()
        job = chat_jobs.get(user.id, request_id)
        return StreamingResponse(live_events(chat_jobs, user.id, request_id, job),
                                 media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
    except AgentError as exc:
        raise as_http_error(exc) from None
    except SQLAlchemyError:
        raise as_http_error(AgentError("chat_storage_unavailable", "暂时无法读取问答任务。", 503)) from None
