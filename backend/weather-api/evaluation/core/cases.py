"""Versioned evaluation cases. Mock fixtures intentionally live elsewhere."""
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


CAPABILITIES = frozenset({
    "intent", "execution", "rag", "response",
})

LEGACY_CAPABILITIES = {
    "context": "intent", "routing": "execution", "tools": "execution",
    "e2e": "execution", "performance": None,
}

CAPABILITY_FIELDS = {
    "intent": ("primary_intent",),
    "execution": (),
    "rag": (),
    "response": (),
}


@dataclass(frozen=True)
class BaseCase:
    case_id: str
    category: str
    message: str
    history: List[Dict[str, str]] = field(default_factory=list)
    previous_query: Optional[Dict[str, Any]] = None
    expected: Dict[str, Any] = field(default_factory=dict)
    tags: List[str] = field(default_factory=list)
    capabilities: List[str] = field(default_factory=list)
    extensions: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict):
            raise ValueError("case must be an object")
        known = {"case_id", "category", "message", "history", "previous_query",
                 "expected", "tags", "capabilities"}
        missing = [name for name in ("case_id", "category", "message", "expected") if name not in value]
        if missing:
            raise ValueError("case missing fields: " + ", ".join(missing))
        capabilities = []
        for item in value.get("capabilities") or [value["category"]]:
            mapped = LEGACY_CAPABILITIES.get(item, item)
            if mapped and mapped not in capabilities:
                capabilities.append(mapped)
        if any(item not in CAPABILITIES for item in capabilities):
            raise ValueError("unknown evaluation capability")
        history = value.get("history", [])
        if (not isinstance(history, list) or any(
                not isinstance(item, dict) or item.get("role") not in {"user", "assistant"}
                or not isinstance(item.get("content"), str) for item in history)):
            raise ValueError("invalid case history")
        expected = value["expected"]
        if not isinstance(expected, dict):
            raise ValueError("expected must be an object")
        for capability in capabilities:
            required = CAPABILITY_FIELDS[capability]
            if required and not any(name in expected for name in required):
                raise ValueError(f"{capability} case lacks its expected schema")
        tags = value.get("tags", [])
        if not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags):
            raise ValueError("invalid case tags")
        return cls(
            case_id=str(value["case_id"]), category=str(value["category"]),
            message=str(value["message"]), history=history,
            previous_query=value.get("previous_query"), expected=expected,
            tags=tags, capabilities=list(capabilities),
            extensions={key: item for key, item in value.items() if key not in known},
        )

    def as_dict(self):
        value = {
            "case_id": self.case_id, "category": self.category, "message": self.message,
            "history": self.history, "previous_query": self.previous_query,
            "expected": self.expected, "tags": self.tags, "capabilities": self.capabilities,
        }
        value.update(self.extensions)
        return value
