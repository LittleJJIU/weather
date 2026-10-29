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
