"""Resolve model capacity from the configured gateway without sending chat data."""
import logging
import threading
import time
from dataclasses import replace

import requests


log = logging.getLogger("traffic.agent.capacity")
_lock = threading.Lock()
_cache = {}


def _read_window(config, model):
    with requests.Session() as session:
        session.trust_env = False
        for path in ("/model/info", "/models"):
            response = session.get(config.base_url + path, timeout=(1, 2), allow_redirects=False,
                                   headers={"Authorization": "Bearer " + config.api_key})
            if response.status_code != 200:
                continue
            for row in response.json().get("data", []):
                if row.get("model_name", row.get("id")) != model:
                    continue
                info = row.get("model_info") or {}
                for value in (row.get("max_model_len"), info.get("max_model_len"),
                              info.get("context_window"), info.get("max_input_tokens")):
                    if type(value) is int and 4096 <= value <= 16_777_216:
                        return value
    return None


def resolve_capacity(config, *, refresh=False):
    if not config.enabled or not config.auto_window:
        return config
    key = (config.base_url, config.model)
    with _lock:
        now = time.monotonic()
        value, expiry = _cache.get(key, (None, 0))
        if refresh or now >= expiry:
            try:
                value = _read_window(config, config.model)
            except (requests.RequestException, ValueError, AttributeError, TypeError):
                value = None
            _cache[key] = value, now + (60 if value else 15)
            log.info("traffic_model_capacity model=%s tokens=%s source=%s", config.model,
                     value or config.context_window, "gateway" if value else "fallback")
    window = value or config.context_window
    output = min(config.max_tokens, window - 2048 - max(512, window // 32))
    return replace(config, context_window=window, max_tokens=output,
                   thinking_token_budget=min(config.thinking_token_budget, output - 1),
                   capacity_source="gateway" if value else "fallback")
