"""Execution adapters keep Mock, Hybrid and Live evidence separate."""
from .mock import collect_mock

__all__ = ["collect_mock"]
