"""Load, validate and filter versioned evaluation datasets."""
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import List

from .cases import BaseCase


@dataclass(frozen=True)
class Dataset:
    dataset_id: str
    version: str
    annotation: dict
    cases: List[BaseCase]
    path: Path
    sha256: str


def load_dataset(path):
    path = Path(path).resolve()
    raw = path.read_bytes()
    value = json.loads(raw)
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise ValueError("unsupported dataset schema")
    for field in ("dataset_id", "version", "cases"):
        if field not in value:
            raise ValueError("dataset missing " + field)
    if not isinstance(value["cases"], list):
        raise ValueError("dataset cases must be a list")
    cases = [BaseCase.from_dict(item) for item in value["cases"]]
    identifiers = [case.case_id for case in cases]
    if len(identifiers) != len(set(identifiers)):
        raise ValueError("duplicate case_id")
    return Dataset(str(value["dataset_id"]), str(value["version"]),
                   dict(value.get("annotation", {})), cases, path,
                   hashlib.sha256(raw).hexdigest())


def load_dataset_selection(value, datasets_root=None):
    """Load one dataset, a directory, or the complete versioned dataset suite."""
    if str(value) == "all":
        if datasets_root is None:
            raise ValueError("datasets_root is required for all")
        paths = sorted(path for path in Path(datasets_root).rglob("*.v*.json")
                       if "archive" not in path.parts)
    else:
        candidate = Path(value)
        paths = sorted(candidate.rglob("*.v*.json")) if candidate.is_dir() else [candidate]
    datasets = []
    for path in paths:
        try:
            datasets.append(load_dataset(path))
        except ValueError:
            if len(paths) == 1:
                raise
    if not datasets:
        raise ValueError("no evaluation datasets selected")
    if len(datasets) == 1:
        return datasets[0]
    cases, identifiers = [], set()
    for dataset in datasets:
        for case in dataset.cases:
            if case.case_id in identifiers:
                raise ValueError("duplicate case_id across datasets: " + case.case_id)
            identifiers.add(case.case_id)
            cases.append(case)
    digest = hashlib.sha256("".join(item.sha256 for item in datasets).encode()).hexdigest()
    annotation = {"datasets": [item.dataset_id for item in datasets]}
    if any(item.annotation.get("review_status") == "pending_human_review" for item in datasets):
        annotation["review_status"] = "pending_human_review"
    return Dataset("suite/all", "+".join(item.version for item in datasets),
                   annotation, cases,
                   Path(datasets_root or paths[0].parent).resolve(), digest)


def filter_cases(cases, *, categories=(), tags=(), case_ids=()):
    categories, tags, case_ids = set(categories), set(tags), set(case_ids)
    return [case for case in cases
            if (not categories or case.category in categories)
            and (not tags or tags.issubset(set(case.tags)))
            and (not case_ids or case.case_id in case_ids)]
