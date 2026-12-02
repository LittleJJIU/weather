# Weather API tests

- `unit/`: deterministic, fast, no real service dependency.
- `integration/`: isolated API/SQLite/fakeredis/temporary Chroma/runtime tests.
- `integration/live/`: explicit real-service checks; not normally discovered.
- `regression/`: historical defect contracts.
- `fixtures/`: Mock factories and local test applications, never evaluation gold.

Run from `backend/weather-api`:

```bash
PYTHONPATH=. python -m tests --suite unit
PYTHONPATH=. python -m tests --suite regression
PYTHONPATH=. python -m tests --suite integration
PYTHONPATH=. python -m tests --suite all
```

The baseline before restructuring was 930 tests with two failures and one skip.
The failures remain enabled and are recorded in `known_failures.json`.
CI uses `--enforce-known-failures`: it passes only when the observed integration
failures exactly equal that manifest, and fails for either a new failure or the
unexpected disappearance of a recorded one. No test is converted to a skip or
an expected-failure decorator.
