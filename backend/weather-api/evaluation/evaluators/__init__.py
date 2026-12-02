"""Eight Inspection Agent evaluation capabilities."""
from importlib import import_module

MODULES = ("intent", "context", "routing", "tools", "rag", "response", "e2e", "performance")


def load_evaluator(name):
    if name not in MODULES:
        raise ValueError("unknown evaluator: " + name)
    return import_module("evaluation.evaluators." + name)
