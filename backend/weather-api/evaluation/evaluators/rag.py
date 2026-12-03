from evaluation.metrics.ranking import ranking_metrics
from evaluation.judges.deterministic import contains_all
from .common import stage_value, summarize_boolean


def evaluate(case, trace):
    retrieval = stage_value(trace, "retrieval") or {}
    response = trace.final_response or {}
    gold = case.expected.get("gold_chunk_ids", [])
    ranked = retrieval.get("chunk_ids") if isinstance(retrieval, dict) else None
    gold_sections = case.expected.get("gold_sections", [])
    ranked_sections = retrieval.get("sections", []) if isinstance(retrieval, dict) else []
    if not gold and gold_sections:
        gold, ranked = gold_sections, ranked_sections
    sources = response.get("sources") if isinstance(response, dict) else None
    answer = response.get("content") if isinstance(response, dict) else None
    response_facts = case.expected.get("response_facts", [])
    generation_correct = (contains_all(answer, response_facts)
                          if answer is not None and response_facts else None)
    source_faithful = None
    if sources is not None and ranked is not None:
        source_faithful = all(source.get("chunk_id") in set(ranked) for source in sources)
    return {"case_id": case.case_id, "gold_ids": gold, "ranked_ids": ranked or [],
            "source_faithful": source_faithful, "answer": answer,
            "generation_correct": generation_correct,
            "first_error_stage": trace.first_error_stage()}


def summarize(rows):
    return {"retrieval": ranking_metrics(rows),
            "generation_quality": summarize_boolean(
                rows, "generation_correct", "RAG answers with labeled response facts"),
            "source_faithfulness": summarize_boolean(
                rows, "source_faithful", "responses with both retrieval results and citations")}
