# Inspection Agent unified evaluation

`evaluation/` measures model/system behavior. `tests/` remains responsible for
deterministic correctness, permissions, safety, idempotency and historical bug
contracts. Evaluation code is not imported by the production request path.

## Structure

```text
evaluation/
├── core/                 # cases, datasets, traces, environment and reports
├── adapters/             # Mock, Hybrid intent, full Live pipeline and Live RAG
├── datasets/
│   ├── candidates/       # pending human review: single-turn, multi-turn, RAG
│   ├── archive/legacy/   # previous capability datasets, retained for history
│   └── rag/              # frozen index review material and synthetic documents
├── evaluators/           # intent, execution, rag, response
├── judges/               # deterministic checks and independent LLM judge
├── metrics/              # classification, ranking, rate and latency functions
├── monitor.py            # shared metrics over already-collected traces
├── regression.py         # offline baseline/candidate regression classification
├── configs/              # Mock/Hybrid/Live; historical ablations are archived
├── runners/
│   └── archive/          # historical RAG ablation runners
└── results/
    ├── archive/          # preserved historical runs
    └── runs/             # ignored local outputs
```

## Four evaluators

1. **IntentEvaluator** scores Accuracy, Macro-F1 and Slot Accuracy. Slots include
   time semantics, alarm type/mode, follow-up state and the final normalized
   query, so single-turn and multi-turn context behavior share one protocol.
2. **ExecutionEvaluator** scores Route Accuracy, exact Tool Call Accuracy, Task
   Success Rate and Wrong Filter Rate. Tool arguments use strict structural
   equality: a missing key differs from a key explicitly set to `null`.
   Task success requires every labeled route/tool/result/fact/status check; a
   successful status alone is insufficient.
3. **RAGEvaluator** uses Macro Recall@3 and Macro Recall@5 as its primary
   metrics, alongside Hit@3, Hit@5 and MRR@5 over the
   complete production chain. `RetrievalConfig` and `.env.example` default to
   Rewrite=true and Rerank=true. The adapter rejects a formal run if either is
   disabled. Historical ablation code/results remain archived but are not part
   of the daily suite.
4. **ResponseEvaluator** uses an independent no-tool LLM judge for Correctness,
   Completeness, Relevance and Helpfulness (1–5). The overall score is their
   arithmetic mean. Deterministic business-fact failure forces Correctness to 1
   and marks the quality gate failed, regardless of the other scores. Judge
   reasons remain in per-case predictions for human review.

## Metric formulas

- Intent Accuracy = correctly predicted primary intents / samples with both labels;
  Macro-F1 is the unweighted mean of per-intent F1; Slot Accuracy = correct
  reviewed slots / reviewed slots reached by the pipeline.
- Route Accuracy and Tool Call Accuracy = exact matches / applicable executed
  cases. Tool matching includes ordered names and strict argument structures.
  Task Success Rate = cases passing every applicable route, tool, result, fact
  and status check / cases with sufficient end-to-end evidence. Wrong Filter
  Rate = no-type alarm queries carrying an unintended type filter / executed
  reviewed no-type alarm queries.
- Macro Recall@K (reported as `recall_at_3` and `recall_at_5`) gives each
  eligible question equal weight. Sum `|Top-K ∩ Gold| / |Gold|` per question
  and divide by the number of questions with reviewed, nonempty Gold and
  completed retrieval. An empty result counts as zero. For example, 1/1
  and 0/3 give a mean of 0.5.
- Hit@K is the fraction of eligible cases with a gold chunk in Top-K. MRR@5
  averages the reciprocal rank of the first gold chunk, with zero when absent.
- Each Response dimension is the arithmetic mean of its 1–5 judge scores.
  Overall = `(Correctness + Completeness + Relevance + Helpfulness) / 4` per
  completely judged response, then averaged. A deterministic fact failure
  forces Correctness to 1 and fails the quality gate.

Every metric output includes its numerator, denominator or scoring population,
scope, aggregation and missing-value policy. A stage not reached is unavailable,
not an incorrect or correct prediction.

## Monitor

The Monitor consumes the same request trace; it never sends another request.
It reuses request timing/debug data and reports mean/P50/P95/P99 total and stage
latency, Pattern fast-path and fallback rates, embedding backend/source
distribution, LLM calls, tokens, cache hits, timeout/error/degradation rates. Values
not exposed by an upstream component are `null`/`unavailable`, never estimated.

## Data review state

Formal candidates are:

- `datasets/candidates/single_turn.v1.json`
- `datasets/candidates/multi_turn.v1.json`
- `datasets/candidates/rag.v1.json`

All currently have `review_status=pending_human_review`. Hybrid/Live execution
is rejected until reviewers verify labels, bind RAG gold chunks, check Few-shot
separation and change the status. Runtime model output never creates gold.

## Smoke command

Smoke uses a dedicated deterministic fixture, not formal gold, and Mock consumes
only explicit `mock_prediction`; it cannot fall back to `expected`:

```bash
PYTHONPATH=. python -m evaluation run \
  --module all \
  --dataset tests/fixtures/evaluation_smoke.v1.json \
  --mode mock --config evaluation/configs/mock.json \
  --output /tmp/inspection-evaluation-smoke
```

After human approval, a real intent pilot can use Hybrid. Full Execution,
Response and RAG acceptance uses an explicitly authorized isolated Live config:

Hybrid runs the real recognizer/Agent/composer models with deterministic,
in-process read-only business tools. It never executes device control or writes.
Formal RAG is Live-only because retrieval scores must use the real knowledge
index, Embedding and Rerank components.

```bash
PYTHONPATH=. python -m evaluation run \
  --module intent,execution,response \
  --dataset evaluation/datasets/approved \
  --mode hybrid --config evaluation/configs/hybrid.json \
  --repeat 3 --output evaluation/results/runs/hybrid-candidate
```

```bash
PYTHONPATH=. python -m evaluation run \
  --module all --dataset evaluation/datasets/candidates \
  --mode live --config /private/isolated-live.json --allow-live \
  --repeat 3 --output evaluation/results/runs/candidate
```

Live intent-only cases use one isolated conversation per sample. The adapter
replays user turns in order, sends a fresh request ID per turn and deletes the
conversation on exit. A failed history turn stops the sample. Only the current
turn is scored. The existing admin-only debug switch
`INSPECTION_CHAT_DEBUG_SUMMARY_ENABLED` and multi-agent routing must be enabled
for HTTP intent diagnostics. Missing observations are excluded from scoring.
Cases requiring execution or response evidence use the full pipeline once.

Filtering and reruns remain supported through `--category`, `--tags`,
`--failed-from`, `--repeat` and the non-RAG `--ablation no_history` option.

## Regression

Regression reads completed outputs and never invokes an LLM:

```bash
PYTHONPATH=. python -m evaluation compare \
  --baseline evaluation/results/runs/baseline \
  --candidate evaluation/results/runs/candidate \
  --absolute-threshold 0.02 --relative-threshold 0.05 \
  --output evaluation/results/runs/comparison
```

Before comparison it requires identical dataset ID/version/hash, sample set,
mode, component configuration, selected modules, selected case count and repeat
count. It reports metric deltas, scenario changes, Fixed Cases, Regressed Cases,
Persistent Failures and Stable Cases.
Cases lacking an executed/scored stage are listed as Unavailable and are never
counted as stable, correct or incorrect.

## Outputs

```text
config.json                 experiment configuration
environment.json            Git/model/component/dataset/repeat identity
metrics.json                four evaluator summaries
monitor.json                shared operational metrics
predictions.jsonl           raw/parsed/final/plan/tool/response/judge evidence
failures.jsonl              failed or first-error-stage samples
report.md                   system report
modules/{intent,execution,rag,response,monitor}.md
```

Every rate records numerator, denominator, scope, aggregation and missing-value
policy. Mock, Hybrid and Live results are never aggregated or presented as the
same accuracy population.
