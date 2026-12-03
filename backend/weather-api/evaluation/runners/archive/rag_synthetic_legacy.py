"""Offline retrieval comparison on synthetic fixtures, not official documents.

Vector retrieval uses the configured local BGE model. The Qwen boundary is a
deterministic test double, so this evaluates orchestration/fallback mechanics,
not the quality or latency of a live Qwen deployment.
"""
import json
import re
import statistics
import tempfile
import time
from pathlib import Path

import chromadb
from chromadb.config import Settings
from dotenv import load_dotenv

from app.services.inspection_agent.memory.chroma_memory import ChineseEmbeddingFunction
from app.services.inspection_agent.rag import (
    ChunkerConfig,
    DocumentLoader,
    InspectionKnowledgeRetriever,
    KnowledgeBase,
    RetrievalConfig,
    StructuredChunker,
)


BACKEND = Path(__file__).resolve().parents[2]
FIXTURE_ROOT = BACKEND / "evaluation" / "datasets" / "rag"
load_dotenv(BACKEND / ".env")


class DeterministicQwenBoundary:
    """Format-compatible test double; it contains no official domain answers."""

    def complete(self, prompt, _system_prompt, _request_id):
        if "改写为" in prompt:
            query = json.loads(prompt.split("原始查询：", 1)[1])
            return json.dumps([query + " 相关说明", query + " 操作与限制"], ensure_ascii=False)
        query = json.loads(prompt.split("问题：", 1)[1].split("\n候选：", 1)[0])
        candidates = json.loads(prompt.split("\n候选：", 1)[1])
        query_chars = set(re.sub(r"[\W_]", "", query))
        scored = []
        for item in candidates:
            text = item["title"] + item["section"] + item["content"]
            overlap = len(query_chars.intersection(set(re.sub(r"[\W_]", "", text))))
            scored.append((-overlap, item["index"]))
        return json.dumps([index for _, index in sorted(scored)])


def evaluate(retriever, cases):
    reciprocal, recalled, failures, latencies = [], 0, 0, []
    labeled = [case for case in cases if case["expected_section"] is not None]
    for case in cases:
        started = time.perf_counter()
        try:
            results = retriever.search(case["query"], top_k=3)
        except Exception:
            results, failures = [], failures + 1
        latencies.append((time.perf_counter() - started) * 1000)
        expected = case["expected_section"]
        if expected is None:
            continue
        rank = next((item["rank"] for item in results
                     if item["section"].endswith(expected)), None)
        recalled += int(rank is not None)
        reciprocal.append(0 if rank is None else 1 / rank)
    ordered = sorted(latencies)
    p95 = ordered[max(0, int(len(ordered) * 0.95) - 1)]
    return {
        "queries": len(cases),
        "labeled_queries": len(labeled),
        "recall_at_3": round(recalled / len(labeled), 4),
        "mrr": round(statistics.mean(reciprocal), 4),
        "avg_latency_ms": round(statistics.mean(latencies), 2),
        "p95_latency_ms": round(p95, 2),
        "failures": failures,
    }


def main():
    dataset = json.loads((BACKEND / "evaluation/datasets/archive/legacy/rag/synthetic_retrieval.v1.json").read_text(encoding="utf-8"))
    cases = [{"query": item["message"],
              "expected_section": next(iter(item["expected"].get("gold_sections", [])), None),
              "category": next((tag for tag in item["tags"] if tag not in {"rag", "synthetic"}), "unknown")}
             for item in dataset["cases"]]
    with tempfile.TemporaryDirectory(prefix="inspection-rag-eval-") as temporary:
        embedding = ChineseEmbeddingFunction()
        client = chromadb.PersistentClient(
            path=temporary, settings=Settings(anonymized_telemetry=False))
        kb = KnowledgeBase(
            DocumentLoader([FIXTURE_ROOT / "documents" / "synthetic"]),
            StructuredChunker(ChunkerConfig(target_chars=300, overlap_chars=50, max_chars=500)),
            client=client, embedding_function=embedding,
            embedding_model=embedding.model_name, persist_path=temporary)
        for path in sorted((FIXTURE_ROOT / "documents" / "synthetic").rglob("*.md")):
            kb.import_file(path)

        modes = {
            "A_vector": (False, False),
            "B_vector_rewrite": (True, False),
            "C_vector_rerank": (False, True),
            "D_rewrite_rerank": (True, True),
        }
        report = {}
        for name, (rewrite, rerank) in modes.items():
            config = RetrievalConfig(
                rewrite_enabled=rewrite, rerank_enabled=rerank,
                timeout_seconds=10, top_k=3, candidate_k=10)
            retriever = InspectionKnowledgeRetriever(
                kb, config, DeterministicQwenBoundary())
            try:
                report[name] = evaluate(retriever, cases)
            finally:
                retriever.close()
        print(json.dumps({
            "fixture": "synthetic-test-fixture; not official documentation",
            "embedding_model": embedding.model_name,
            "qwen": "deterministic interface test double",
            "results": report,
        }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
