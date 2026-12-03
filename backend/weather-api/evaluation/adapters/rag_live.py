"""Read-only adapter for the complete production RAG retrieval chain."""
import time

from evaluation.core.traces import EvaluationTrace


def collect_rag(case, config):
    if config["mode"] != "live" or not config.get("isolated_environment"):
        raise ValueError("RAG evaluation requires isolated live configuration")
    from app.services.inspection_agent.rag import InspectionKnowledgeRetriever, RetrievalConfig
    from evaluation.runners.archive.rag_ablation_live import ExistingKnowledgeBase, LiveQwen

    retrieval_config = RetrievalConfig.from_env()
    if not retrieval_config.rewrite_enabled or not retrieval_config.rerank_enabled:
        raise ValueError("formal RAG evaluation requires rewrite and rerank enabled")
    trace = EvaluationTrace(case.case_id, "live", dict(config["components"]))
    started = time.monotonic()
    qwen = LiveQwen()
    retriever = InspectionKnowledgeRetriever(ExistingKnowledgeBase(), retrieval_config, qwen)
    try:
        results = retriever.search(case.message, 5)
        qwen.drain()
        trace.stage("retrieval", value={"chunk_ids": [item["chunk_id"] for item in results],
                    "results": [{key: item.get(key) for key in
                                ("chunk_id", "document_id", "section", "rank", "reranked")}
                                for item in results]})
        trace.model_calls = [{"stage": call["stage"], "input_tokens": None,
                              "output_tokens": None, "cache_hit": None,
                              "thinking_enabled": False}
                             for call in qwen.calls]
        elapsed_ms = (time.monotonic() - started) * 1000
        stage_timing = {"rag_" + stage + "_model_ms": sum(call.get("latency_ms", 0)
                        for call in qwen.calls if call.get("stage") == stage)
                        for stage in ("rewrite", "rerank")}
        stage_timing["rag_total_ms"] = elapsed_ms
        trace.stage("diagnostics", value={"timing": stage_timing,
            "rag_rewrite_enabled": retrieval_config.rewrite_enabled,
            "rag_rerank_enabled": retrieval_config.rerank_enabled,
            "rag_model_calls": list(qwen.calls),
        })
    finally:
        retriever.close()
    trace.elapsed_ms = (time.monotonic() - started) * 1000
    return trace
