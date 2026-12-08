# Test and evaluation migration map

This map records responsibility changes. File contents and assertions were
retained unless the entry explicitly says that it is a new framework file.

## Software tests

| Previous location | New location | Responsibility |
|---|---|---|
| `tests/test_agent_*.py`, API/runtime tests and Inspection integration tests | `tests/integration/test_*.py` | Isolated component integration |
| Pure calculation, contract, parser and policy `tests/test_*.py` | `tests/unit/test_*.py` | Deterministic unit tests |
| Alarm type, month routing, greeting, evidence and response defect tests | `tests/regression/test_*.py` | Historical issue regression |
| `tests/verify_inspection_{chroma,mysql,redis,refresh_mysql,tool_runtime_redis}.py` | `tests/integration/live/` | Explicit real-infrastructure checks |
| `tests/*_fixtures.py`, `tests/inspection_acceptance_app.py`, `tests/refresh_browser_app.py` | `tests/fixtures/` | Reusable doubles and local applications |

The original test module basename is unchanged, so a specific test can be
found by basename. Import and patch targets were updated to their package path.
`tests/known_failures.json` preserves the two pre-existing failures.

## Evaluation runners

| Previous file | New file |
|---|---|
| `tests/evaluate_inspection_rag_real.py` | `evaluation/runners/archive/rag_ablation_live.py` |
| `tests/evaluate_inspection_rag_retrieval.py` | `evaluation/runners/archive/rag_synthetic_legacy.py` |
| `tests/evaluate_inspection_rag_real_agent.py` | `evaluation/runners/rag_agent_live.py` |
| `tests/evaluate_inspection_rag_authenticated.py` | `evaluation/runners/e2e_authenticated_live.py` |
| `tests/report_inspection_rag_real.py` | `evaluation/runners/archive/rag_ablation_report.py` |
| `tests/verify_inspection_business.py` | `evaluation/runners/e2e_business_live.py` |
| `tests/verify_inspection_flow.py` | `evaluation/runners/flow_live.py` |
| `tests/verify_inspection_live_memory.py` | `evaluation/runners/context_memory_live.py` |
| `tests/verify_inspection_optional_rag_live.py` | `evaluation/runners/optional_rag_live.py` |
| `tests/verify_inspection_phase5.py` | `evaluation/runners/phase5_live.py` |
| `tests/verify_inspection_phase6.py` | `evaluation/runners/phase6_live.py` |
| `tests/verify_inspection_rag_authenticated_recovery.py` | `evaluation/runners/e2e_recovery_live.py` |
| `scripts/evaluation/diagnose_multi_agent_timing.py` | `evaluation/runners/performance_study.py` |
| `scripts/evaluation/diagnose_composer_evidence.py` | `evaluation/runners/response_composer_diagnostic.py` |
| `scripts/evaluation/diagnose_policy_attribution.py` | `evaluation/runners/response_policy_study.py` |
| `scripts/evaluation/evaluate_low_risk_draft.py` | `evaluation/runners/response_low_risk_study.py` |
| `scripts/evaluation/smoke_core_evidence.py` | `evaluation/runners/response_smoke.py` |
| Remaining `scripts/evaluation/{verify,evaluate}_*.py` | matching capability-named file in `evaluation/runners/` |

These specialized runners remain for reproducibility. New cross-capability
runs use `python -m evaluation` and its shared collection/reporting path.

## Data and results

| Previous location | New location |
|---|---|
| `tests/fixtures/inspection_phase5_routes.json` | `evaluation/datasets/archive/legacy/routing/routes.v1.json` |
| `tests/fixtures/inspection_rag_retrieval/*` | `evaluation/datasets/archive/legacy/rag/synthetic_retrieval.v1.json`, `documents/synthetic/`, and `configs/baselines/` |
| `tests/fixtures/inspection_rag_real_eval/*` | versioned files under `evaluation/datasets/rag/` |
| `scripts/evaluation/results/*` | `evaluation/results/archive/*` |

The legacy routing object is retained inside each migrated case for old-runner
compatibility. Historical reports are archived byte-for-byte and are not
rewritten to make their old command references look current.

## Diagnostics and maintenance

| Previous location | New location |
|---|---|
| `scripts/verify_task_services.py` | `scripts/diagnostics/check_task_services.py` |
| `scripts/check_llm.py` | `scripts/diagnostics/check_llm.py` |
| `scripts/inspection_agent_experiment.py` | `scripts/diagnostics/inspection_agent_experiment.py` |
| `scripts/verify_inspection_segman.py` | `scripts/diagnostics/verify_inspection_segman.py` |
| destructive reset/clear scripts | remain in `scripts/maintenance/` |

## New shared framework

`evaluation/core`, `adapters`, `evaluators`, `metrics`, `judges`, `configs`,
the unified runner, versioned capability datasets, and their unit tests are new.
They do not participate in the production request path.

The later four-module consolidation moved prior capability datasets under
`datasets/archive/legacy/`, archived RAG ablation runners under
`runners/archive/`, and introduced pending-review single-turn, multi-turn and
RAG candidate datasets.
