# Evaluation report example

This is the deterministic framework smoke from 2026-12-03, not a real-model
quality result. Dataset: `fixtures/evaluation_smoke@1.0.0`; mode: `mock`.

| Module | Metric | Value | Numerator / denominator |
|---|---|---:|---:|
| Intent | Accuracy | 1.000 | 1 / 1 |
| Intent | Macro-F1 | 1.000 | — |
| Intent | Slot Accuracy | 1.000 | 2 / 2 |
| Execution | Route Accuracy | 1.000 | 1 / 1 |
| Execution | Tool Call Accuracy | 1.000 | 1 / 1 |
| Execution | Task Success Rate | 1.000 | 1 / 1 |
| Execution | Wrong Filter Rate | 0.000 | 0 / 1 |
| RAG | Hit@3 / Hit@5 | 1.000 / 1.000 | 1 / 1 |
| RAG | Recall@3 / Recall@5 | 1.000 / 1.000 | 1 / 1 |
| RAG | MRR@5 | 1.000 | 1 / 1 |
| Response | Correctness / Completeness | 5.0 / 4.0 | 1 judged response |
| Response | Relevance / Helpfulness | 5.0 / 4.0 | 1 judged response |
| Response | Overall | 4.5 | 1 judged response |

Monitor: mean 20 ms, P50 18 ms, P95/P99 30 ms, four collected traces,
zero timeout/error/degradation. Token and cache data were `unavailable`, as the
Mock fixture exposed neither. A formal report must retain this distinction and
must not present these smoke values as model accuracy.
