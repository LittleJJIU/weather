"""Retrieval-only scoring for the full production RAG chain."""
from evaluation.metrics.ranking import quality
from evaluation.metrics.tasks import rate_metric
from .common import stage_value


def evaluate(case, trace):
    retrieval = stage_value(trace, "retrieval") or {}
    ranked = retrieval.get("chunk_ids") if isinstance(retrieval, dict) else None
    gold = case.expected.get("gold_chunk_ids", [])
    values = quality(ranked or [], gold) if ranked is not None else {
        key: None for key in ("hit_at_3", "hit_at_5", "recall_at_3", "recall_at_5", "reciprocal_rank")}
    return {"case_id": case.case_id, "gold_ids": gold, "ranked_ids": ranked,
            **values, "correct": values["hit_at_5"] == 1 if values["hit_at_5"] is not None else None,
            "first_error_stage": trace.first_error_stage()}


def _mean(rows, field, scope):
    values = [row[field] for row in rows if row.get(field) is not None]
    metric = rate_metric(sum(values), len(values), scope=scope,
                       missing="cases without reviewed gold or executed retrieval are excluded")
    if field.startswith("recall_at_"):
        metric["aggregation"] = "macro"
    return metric


def summarize(rows):
    return {
        "hit_at_3": _mean(rows, "hit_at_3", "reviewed RAG cases"),
        "hit_at_5": _mean(rows, "hit_at_5", "reviewed RAG cases"),
        "recall_at_3": _mean(rows, "recall_at_3", "reviewed RAG cases"),
        "recall_at_5": _mean(rows, "recall_at_5", "reviewed RAG cases"),
        "mrr_at_5": _mean(rows, "reciprocal_rank", "reviewed RAG cases"),
    }
