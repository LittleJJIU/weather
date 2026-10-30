# Weather API layout

The service root intentionally contains only stable entry points, dependency
manifests, environment templates, and top-level resources.

- `app/`: FastAPI routes, domain logic, inference clients, and runtime services.
- `models/`: model metadata and local runtime weights.
- `scripts/`: operator-run administration, data, maintenance, and simulation commands.
- `tests/`: unit and short integration tests.
- `tools/`: standalone media and RTSP utilities.
- `datasets/` and `uploads/`: local runtime data; not source code.
- `run_server.py`: Weather API entry point.
- `inference_server.py`: independent 2D YOLO inference entry point.
- `requirements*.txt`: runtime, simulation, and test dependency sets.

Mutable settings are stored under the repository-level
`.runtime/weather-api/config/` directory instead of beside the source files.
Existing root-level JSON settings are migrated there automatically on first
startup. The `.runtime/` directory is local and is not committed to Git.

Run command modules from this directory. See [`scripts/README.md`](scripts/README.md)
for administration and maintenance examples.

Traffic Agent uses backend-only LLM configuration and the existing `requests`
dependency. Its client lives in `app/llm/`, orchestration and read-only tools in
`app/agent/`, and routes in `app/api/v1/agent.py`. See
[`docs/traffic-agent.md`](../../docs/traffic-agent.md) for configuration, permissions,
extension points and short validation commands. Inspection remains independent.

Inspection's phase-one OpenAI tool loop is in `app/services/inspection_agent/`.
Its only tool reads authorized crack alarms from Spring Boot. See the
[experiment report](../../docs/experiments/inspection-agent-phase1.md) for the
schema, time defaults, role settings, traces, tests, and live integration status.
