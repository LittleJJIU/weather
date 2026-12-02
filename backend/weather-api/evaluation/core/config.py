"""Experiment configuration and component-mode accounting."""
import json
from copy import deepcopy
from pathlib import Path


RUN_MODES = {"mock", "hybrid", "live"}
COMPONENTS = ("llm", "embedding", "rerank", "redis", "chromadb", "segman", "business_api")


def deep_merge(base, override):
    result = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def load_config(path, *, mode=None, ablations=()):
    path = Path(path).resolve()
    value = json.loads(path.read_text())
    selected = mode or value.get("mode")
    if selected not in RUN_MODES:
        raise ValueError("mode must be mock, hybrid or live")
    value["mode"] = selected
    components = value.setdefault("components", {})
    for name in COMPONENTS:
        components.setdefault(name, "not_used")
    for name in ablations:
        candidate = path.parent / "ablations" / (name + ".json")
        if not candidate.is_file():
            raise ValueError("unknown ablation: " + name)
        value = deep_merge(value, json.loads(candidate.read_text()))
    if selected == "live" and not value.get("isolated_environment", False):
        raise ValueError("live mode requires an isolated environment config")
    return value
