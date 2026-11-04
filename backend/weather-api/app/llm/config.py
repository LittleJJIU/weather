"""Load lazily: a missing gateway must never prevent Weather from starting."""
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

from .errors import AgentError


@dataclass(frozen=True)
class LLMConfig:
    base_url: str
    api_key: str = field(repr=False)
    model: str = "qwen3-vl-8b-thinking"
    enabled: bool = False
    timeout_seconds: int = 300
    max_tokens: int = 4096
    tools_enabled: bool = True
    allowed_roles: tuple = ("admin",)
    max_images_per_request: int = 6
    review_frames_per_batch: int = 24
    review_timeout_seconds: int = 600

    @classmethod
    def from_env(cls):
        load_dotenv(Path(__file__).resolve().parents[2] / ".env")
        base = os.getenv("LLM_BASE_URL", "").strip().rstrip("/")
        key = os.getenv("LLM_API_KEY", "").strip()
        model = os.getenv("LLM_MODEL", "").strip()

        def flag(name, default):
            value = os.getenv(name, str(default)).strip().lower()
            if value not in {"true", "false", "1", "0"}:
                raise ValueError(name)
            return value in {"true", "1"}

        try:
            # Existing installations with all three connection fields are opt-in.
            enabled = flag("LLM_ENABLED", bool(base and key and model))
            if not enabled:
                return cls(base_url="", api_key="", enabled=False)
            parsed = urlsplit(base)
            if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                    or parsed.username or parsed.password or parsed.query or parsed.fragment
                    or not parsed.path.endswith("/v1") or parsed.port == 0
                    or not key or "\n" in key or "\r" in key
                    or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", model)):
                raise ValueError("connection")
            if parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
                raise ValueError("remote HTTP is not permitted")
            timeout = int(os.getenv("LLM_TIMEOUT_SECONDS", "300"))
            tokens = int(os.getenv("LLM_MAX_TOKENS", "4096"))
            images = int(os.getenv("LLM_MAX_IMAGES_PER_REQUEST", "6"))
            batch_frames = int(os.getenv("LLM_REVIEW_FRAMES_PER_BATCH", "24"))
            review_timeout = int(os.getenv("LLM_REVIEW_TIMEOUT_SECONDS", "600"))
            roles = tuple(r.strip() for r in os.getenv("LLM_ALLOWED_ROLES", "admin").split(",") if r.strip())
            if (not 5 <= timeout <= 300 or not 128 <= tokens <= 8192 or not roles
                    or not 1 <= images <= 12 or not 4 <= batch_frames <= 48 or not 30 <= review_timeout <= 900):
                raise ValueError("limits")
            return cls(base, key, model, True, timeout, tokens, flag("LLM_TOOLS_ENABLED", True), roles, images, batch_frames, review_timeout)
        except (ValueError, TypeError):
            raise AgentError("configuration_error", "大模型配置不完整或无效，请联系管理员检查后端配置。", 503) from None

    def require_enabled(self):
        if not self.enabled:
            raise AgentError("disabled", "Traffic 大模型功能尚未启用。", 503)
