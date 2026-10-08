#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${PROJECT_ROOT}/backend/inspection-api"
if [[ -f .env ]]; then
  set -a
  source .env
  set +a
fi
./mvnw -pl inspection-main -am package -DskipTests
exec java -jar inspection-main/target/inspection-main-1.0.jar "$@"
