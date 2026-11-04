import time
import asyncio
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import FileResponse

from app.api.v1.auth import get_current_user
from app.agent.registry import ToolContext, audit
from app.agent.runtime import runtime
from app.agent.media import media_store
from app.agent.schemas import ChatRequest, ChatResponse
from app.agent.service import TrafficAgent
from app.agent.tools.traffic import build_traffic_registry
from app.llm.client import LLMClient
from app.llm.config import LLMConfig
from app.llm.errors import AgentError
from app.models.schemas import UserResponse

router = APIRouter()


def authorize(user, config):
    if user.role not in config.allowed_roles:
        raise AgentError("permission_denied", "当前账号没有使用 Traffic 智能体的权限。", 403)


def as_http_error(error):
    return HTTPException(error.status_code, detail={"code": error.code, "message": error.message})


@router.get("/status")
def agent_status(user: UserResponse = Depends(get_current_user)):
    try:
        config = LLMConfig.from_env()
        authorize(user, config)
        return {"workspace": "traffic", "enabled": config.enabled,
                "model": config.model if config.enabled else None,
                "toolsEnabled": config.enabled and config.tools_enabled,
                "timeoutSeconds": config.timeout_seconds, "maxMessageChars": 4000,
                "reviewTimeoutSeconds": config.review_timeout_seconds,
                "maxOutputTokens": config.max_tokens, "thinkingTokenBudget": config.thinking_token_budget,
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
        context = ToolContext(user.id, frozenset({"traffic.read"}), body.clientRequestId)
        agent = TrafficAgent(LLMClient(config), build_traffic_registry(), media_store=media_store)
        return await runtime.run(user.id, lambda: agent.chat(body, context))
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
