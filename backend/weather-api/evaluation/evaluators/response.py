"""Four-dimension LLM-judge scoring with deterministic business-fact gating."""
from evaluation.judges.deterministic import contains_all
from evaluation.metrics.tasks import rate_metric
from .common import stage_value


DIMENSIONS = ("correctness", "completeness", "relevance", "helpfulness")


def evaluate(case, trace):
    response = trace.final_response or {}
    content = response.get("content") or response.get("message")
    judgment = stage_value(trace, "judge")
    facts = case.expected.get("response_facts", [])
    facts_valid = contains_all(content, facts) if content is not None and facts else None
    scores, reasons = {}, {}
    if isinstance(judgment, dict):
        for name in DIMENSIONS:
            item = judgment.get(name, {})
            score = item.get("score") if isinstance(item, dict) else None
            if isinstance(score, int) and 1 <= score <= 5:
                scores[name] = score
                reasons[name] = str(item.get("reason", ""))[:1000]
    if facts_valid is False:
        scores["correctness"] = 1
        reasons["correctness"] = "确定性业务事实校验失败；Correctness 强制为 1。"
    overall = sum(scores.values()) / 4 if set(scores) == set(DIMENSIONS) else None
    minimum_score = case.expected.get("minimum_response_score", 3.0)
    if not isinstance(minimum_score, (int, float)):
        minimum_score = 3.0
    quality_pass = (overall is not None and overall >= float(minimum_score)
                    and facts_valid is not False)
    return {"case_id": case.case_id, "scores": scores, "reasons": reasons,
            "overall_score": overall, "business_facts_valid": facts_valid,
            "minimum_response_score": float(minimum_score),
            "quality_pass": quality_pass if overall is not None else None,
            "correct": quality_pass if overall is not None else None,
            "first_error_stage": trace.first_error_stage()}


def summarize(rows):
    result = {}
    for name in DIMENSIONS:
        values = [row["scores"][name] for row in rows if name in row.get("scores", {})]
        result[name] = {**rate_metric(sum(values), len(values),
            scope=f"responses scored by the independent judge for {name}",
            missing="judge-unavailable responses are excluded"), "aggregation": "mean 1-5 score"}
    values = [row["overall_score"] for row in rows if row.get("overall_score") is not None]
    result["overall_score"] = {**rate_metric(sum(values), len(values),
        scope="responses with all four judge dimensions",
        missing="incomplete judgments are excluded"), "aggregation": "mean of four dimensions"}
    facts = [row["business_facts_valid"] for row in rows if row.get("business_facts_valid") is not None]
    result["deterministic_fact_pass_rate"] = rate_metric(sum(facts), len(facts),
        scope="responses with deterministic fact labels")
    return result
