# Weather API layout

The service root intentionally contains only stable entry points, dependency
manifests, environment templates, and top-level resources.

- `app/`: FastAPI routes, domain logic, inference clients, and runtime services.
- `models/`: model metadata and local runtime weights.
- `scripts/`: operator administration, diagnostics, maintenance and simulation commands.
- `tests/`: deterministic unit, integration and historical regression tests.
- `evaluation/`: versioned datasets, Mock/Hybrid/Live adapters, four capability evaluators and reports.
- `tools/`: standalone media and RTSP utilities.
- `datasets/` and `uploads/`: local runtime data; not source code.
- `run_server.py`: Weather API entry point.
- `inference_server.py`: independent 2D YOLO inference entry point.
- `requirements.txt`: unified runtime, simulation, and test dependencies.

Install the matching PyTorch build first, then install `requirements.txt` in the
existing Weather environment. The local MetaDrive engine and assets still use
`deploy/scripts/setup-weather-simulation.sh`; no separate test or simulation
requirements file is needed. See the repository [`setup.md`](../../setup.md).

Mutable settings are stored under the repository-level
`.runtime/weather-api/config/` directory instead of beside the source files.
Existing root-level JSON settings are migrated there automatically on first
startup. The `.runtime/` directory is local and is not committed to Git.

Run command modules from this directory. See [`scripts/README.md`](scripts/README.md)
for administration and maintenance examples, [`tests/README.md`](tests/README.md)
for software-test entry points, and [`evaluation/README.md`](evaluation/README.md)
for model/system evaluation commands and metric scope.

Traffic Agent uses backend-only LLM configuration and the existing `requests`
dependency. Its client lives in `app/llm/`, orchestration and read-only tools in
`app/agent/`, and routes in `app/api/v1/agent.py`. See
[`docs/traffic-agent.md`](../../docs/traffic-agent.md) for configuration, permissions,
extension points and short validation commands. Inspection remains independent.

Traffic Agent modules are grouped by responsibility:

- `app/llm/`: lazy configuration, authenticated gateway client, and safe errors.
- `app/agent/media/store.py`: upload ownership, retention, and event resolution.
- `app/agent/media/processing.py`: bounded local decoding and image encoding.
- `app/agent/media/prepare.py`: timestamped samples, visual inputs, and batch limits.
- `app/agent/media/types.py`: internal limits and prepared-input containers.
- `app/agent/review/`: editable review drafts, spatial rules, and trajectory data.
- `app/agent/service.py` and `runtime.py`: model/tool orchestration and admission.
- `app/agent/tools/`: authorized, read-only business queries.

API callers continue to import `MediaStore` and `media_store` from
`app.agent.media`. Keep generated diagnostics under `.runtime/qa/`, runtime
configuration under `.runtime/weather-api/config/`, and synthetic tests under
`tests/`; none belongs in the application source directories.

Inspection's phase-one OpenAI tool loop is in `app/services/inspection_agent/`.
Its only tool reads authorized crack alarms from Spring Boot. See the
[experiment report](../../docs/experiments/inspection-agent-phase1.md) for the
schema, time defaults, role settings, traces, tests, and live integration status.

Inspection intent recognition runs Input Guard → trusted six-message context →
full-request Pattern fast path → isolated BGE-M3 Top-K examples → one JSON-Schema
LLM call → Python grounding validation. Model/Schema failures use the already
computed Pattern and example candidates; they never bypass request limits,
attachment authorization or deterministic tool planning. BGE failure falls back
to local character bigram/trigram retrieval. `patrol_query` is recognized as a
read-only intent but remains an unsupported capability until its device access
contract and Spring response schema are verified.

## 多摄像头自动调度

二维摄像头自动共享推理能力，无需手动填写显存或总 FPS。在系统设置的“摄像头调度”查看预算、各路实际 FPS 和可选策略。更新后同时重启主后端与 YOLO 服务，详见 [调度说明](../../docs/camera-scheduling.md)。

## 登录与自动续期

默认 Access JWT 60 分钟，MySQL Refresh Session 30 天滑动、90 天最长生命周期。
部署前运行 `PYTHONPATH=. python scripts/admin/migrate_refresh_sessions.py`，配置 HTTPS 和明确的
`AUTH_ALLOWED_ORIGINS`。完整接口、安全限制、浏览器恢复与验证命令见
[认证文档](../../docs/authentication.md)。既有 `.env` 的 JWT 有效期配置不会自动被新默认值覆盖。
