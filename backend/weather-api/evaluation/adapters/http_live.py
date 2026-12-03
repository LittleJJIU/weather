"""Opt-in isolated HTTP adapter for read-only/live E2E cases."""
import time

import requests

from evaluation.core.traces import EvaluationTrace


def collect_http(case, config):
    if not config.get("isolated_environment"):
        raise ValueError("live HTTP evaluation requires isolated_environment=true")
    if case.extensions.get("side_effecting") and not config.get("allow_side_effects"):
        raise ValueError("side-effecting case requires explicit isolated authorization")
    base = str(config.get("base_url", "")).rstrip("/")
    token_env = config.get("token_env")
    if not base or not token_env:
        raise ValueError("live base_url and token_env are required")
    import os
    token = os.getenv(token_env)
    if not token:
        raise ValueError("live evaluation token is unavailable")
    trace = EvaluationTrace(case.case_id, "live", dict(config["components"]))
    started = time.monotonic()
    try:
        response = requests.post(base + config.get("chat_path", "/api/v1/agent/inspection/chat"),
            headers={"Authorization": "Bearer " + token},
            json={"message": case.message}, timeout=tuple(config.get("http_timeout", [3, 60])))
        value = response.json()
        trace.final_response = value
        trace.stage("http", "executed" if response.ok else "failed", value={"status_code": response.status_code},
                    error=None if response.ok else "http_error")
    except Exception as error:
        trace.stage("http", "failed", error=type(error).__name__)
    trace.elapsed_ms = (time.monotonic() - started) * 1000
    return trace
