import time
import asyncio

from fastapi import APIRouter, Depends, HTTPException

from app.api.v1.auth import get_current_user
from app.agent.registry import ToolContext, audit
from app.agent.runtime import runtime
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
                "status": "configured" if config.enabled else "disabled"}
    except AgentError as exc:
        raise as_http_error(exc) from None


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
        agent = TrafficAgent(LLMClient(config), build_traffic_registry())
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
