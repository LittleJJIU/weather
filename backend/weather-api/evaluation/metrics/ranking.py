from .tasks import rate_metric


def quality(ids, gold):
    """Legacy-compatible multi-label Top-K measures used by live RAG studies."""
    gold = set(gold)
    if not gold:
        return {key: None for key in (
            "hit_at_3", "hit_at_5", "recall_at_3", "recall_at_5", "reciprocal_rank")}
    rank = next((index for index, ident in enumerate(ids[:5], 1) if ident in gold), None)
    return {
        "hit_at_3": int(bool(set(ids[:3]) & gold)),
        "hit_at_5": int(bool(set(ids[:5]) & gold)),
        "recall_at_3": len(set(ids[:3]) & gold) / len(gold),
        "recall_at_5": len(set(ids[:5]) & gold) / len(gold),
        "reciprocal_rank": 1 / rank if rank else 0,
    }


def percentile(values, proportion):
    import math
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * proportion) - 1)]


def ranking_metrics(rows, k=3):
    usable = [row for row in rows if row.get("gold_ids")]
    hits, reciprocal = 0, 0.0
    for row in usable:
        ranked, gold = row.get("ranked_ids", []), set(row["gold_ids"])
        hits += bool(gold.intersection(ranked[:k]))
        ranks = [index + 1 for index, item in enumerate(ranked) if item in gold]
        reciprocal += 1 / min(ranks) if ranks else 0
    return {
        f"hit_at_{k}": rate_metric(hits, len(usable), scope="cases with non-empty gold ids"),
        "mrr": {**rate_metric(reciprocal, len(usable), scope="cases with non-empty gold ids"),
                "aggregation": "mean reciprocal rank"},
        "excluded_without_gold": len(rows) - len(usable),
    }
