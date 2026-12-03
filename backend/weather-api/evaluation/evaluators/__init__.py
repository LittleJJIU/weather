"""Four user-facing Inspection Agent evaluation capabilities."""
from importlib import import_module

MODULES = ("intent", "execution", "rag", "response")


def load_evaluator(name):
    if name not in MODULES:
        raise ValueError("unknown evaluator: " + name)
    return import_module("evaluation.evaluators." + name)
