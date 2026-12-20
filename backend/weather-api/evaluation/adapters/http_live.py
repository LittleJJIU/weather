"""Opt-in isolated HTTP adapter for read-only/live E2E cases."""
import os
import re
import time
import uuid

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
    token = os.getenv(token_env)
    if not token:
        raise ValueError("live evaluation token is unavailable")
    trace = EvaluationTrace(case.case_id, "live", dict(config["components"]))
    started = time.monotonic()
    chat = base + config.get("chat_path", "/api/v1/agent/inspection/chat")
    conversations = chat.rsplit("/", 1)[0] + "/conversations"
    options = {"headers": {"Authorization": "Bearer " + token}, "allow_redirects": False,
               "timeout": tuple(config.get("http_timeout", [3, 60]))}
    history = [item["content"] for item in case.history if item["role"] == "user"]
    with requests.Session() as session:
        session.trust_env = False
        cid = None
        try:
            created = session.post(conversations, json={}, **options)
            if created.status_code != 201:
                trace.stage("http", "failed", value={"status_code": created.status_code}, error="create_failed")
                return trace
            ident = created.json().get("id")
            if not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", ident):
                raise ValueError("invalid conversation")
            cid = ident
            for index, message in enumerate([*history, case.message]):
                request_id = uuid.uuid4().hex
                response = session.post(chat, json={"message": message, "conversationId": cid,
                    "clientRequestId": request_id}, **options)
                data = {"status_code": response.status_code, "turn": index + 1}
                if response.status_code != 200:
                    trace.stage("http", "failed", value=data, error="chat_failed")
                    return trace
                value = response.json()
                if value.get("conversationId") != cid or value.get("requestId") != request_id:
                    raise ValueError("unmatched chat response")
                if index < len(history) and value.get("completion_status") != "completed":
                    trace.stage("http", "failed", value=data, error="history_incomplete")
                    return trace
            trace.stage("http", value=data)
            trace.final_response = value
            _observe(trace, value)
        except Exception as error:
            trace.stage("http", "failed", error=type(error).__name__)
        finally:
            trace.elapsed_ms = (time.monotonic() - started) * 1000
            if cid:
                _cleanup(session, conversations + "/" + cid, options, trace)
    return trace


def _cleanup(session, url, options, trace):
    try:
        deletion = session.delete(url, **options)
        if deletion.status_code != 204:
            trace.stage("cleanup", "failed", error="delete_failed")
    except Exception as error:
        trace.stage("cleanup", "failed", error=type(error).__name__)


def _observe(trace, value):
    debug = value.get("debug") or value.get("diagnostics") or {}
    intent = debug.get("intent") or {}
    if intent.get("primary"):
        fields = {"primary_intent": intent["primary"]}
        if "secondary" in intent:
            fields["secondary_intents"] = intent["secondary"]
        entities = debug.get("intent_entities") or {}
        for key in ("alarm_type", "alarm_type_mode", "is_follow_up"):
            if key in entities:
                fields[key] = entities[key]
        trace.stage("validated_intent", value=fields)
        trace.stage("observed_intent_fields", value=list(fields))
    else:
        trace.stage("validated_intent", "not_reached")
    if isinstance(debug.get("final_query"), dict):
        trace.stage("final_query", value=debug["final_query"])
    else:
        trace.stage("final_query", "not_reached")
