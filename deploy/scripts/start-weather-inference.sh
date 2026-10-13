#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
source "${PROJECT_ROOT}/deploy/scripts/weather-runtime.sh"
load_weather_runtime
cd "${PROJECT_ROOT}/backend/weather-api"
if [[ -f .env ]]; then
    set -a
    source .env
    set +a
fi
weather_bypass_local_proxy

# Match INFERENCE_SERVER_URL rather than inference_server.py's default 8000.
host=0.0.0.0
if [[ "${INFERENCE_SERVER_URL}" == 'http://[::1]'* ]]; then
    host=::
fi
exec "${WEATHER_PYTHON:-python}" inference_server.py \
    --host "${host}" --port "${INFERENCE_PORT}" "$@"
