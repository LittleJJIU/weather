"""Public, lazily loaded Inspection Memory API.

Lazy exports keep ``token_budget -> memory.config`` free of package-level
cycles while ensuring every public name resolves to the single implementation
in this package.
"""
from importlib import import_module


_EXPORTS = {
    "ArchiveUnavailable": ("chroma_memory", "ArchiveUnavailable"),
    "ChineseEmbeddingFunction": ("chroma_memory", "ChineseEmbeddingFunction"),
    "ConversationLease": ("manager", "ConversationLease"),
    "ConversationRepository": ("conversations", "ConversationRepository"),
    "DisabledArchive": ("chroma_memory", "DisabledArchive"),
    "InspectionChromaArchive": ("chroma_memory", "InspectionChromaArchive"),
    "InspectionMemoryManager": ("manager", "InspectionMemoryManager"),
    "InspectionRedisStore": ("manager", "InspectionRedisStore"),
    "MemorySettings": ("config", "MemorySettings"),
    "MemoryUnavailable": ("manager", "MemoryUnavailable"),
    "ProfileGenerationError": ("profile", "ProfileGenerationError"),
    "ProfileGenerator": ("profile", "ProfileGenerator"),
    "ProfileVersionConflict": ("chroma_memory", "ProfileVersionConflict"),
    "SummaryCheckpoint": ("chroma_memory", "SummaryCheckpoint"),
    "SummaryGenerationError": ("summary", "SummaryGenerationError"),
    "SummaryGenerator": ("summary", "SummaryGenerator"),
    "TokenBudgetSettings": ("config", "TokenBudgetSettings"),
    "UserProfile": ("chroma_memory", "UserProfile"),
    "conversation_data": ("conversations", "conversation_data"),
    "database_errors": ("conversations", "database_errors"),
    "default_persist_path": ("chroma_memory", "default_persist_path"),
    "digest": ("manager", "digest"),
    "encode": ("manager", "encode"),
    "error": ("conversations", "error"),
    "get_archive_store": ("chroma_memory", "get_archive_store"),
    "get_memory_store": ("manager", "get_memory_store"),
    "maintain_conversation": ("maintenance", "maintain_conversation"),
    "memory_keys": ("manager", "memory_keys"),
    "request_fingerprint": ("conversations", "request_fingerprint"),
    "safe_sources": ("conversations", "safe_sources"),
}

__all__ = tuple(_EXPORTS)


def __getattr__(name):
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(name)
    value = getattr(import_module(f"{__name__}.{target[0]}"), target[1])
    globals()[name] = value
    return value
