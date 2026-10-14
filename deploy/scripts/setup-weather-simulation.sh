#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
simulation_python="${WEATHER_PYTHON:-python}"

"${simulation_python}" -m pip install \
    -r "${PROJECT_ROOT}/backend/weather-api/requirements-simulation.txt" \
    -e "${PROJECT_ROOT}/metadrive-main"
"${simulation_python}" -c 'from metadrive.pull_asset import pull_asset; pull_asset(False)'
"${simulation_python}" -c '
import sys
from metadrive import MetaDriveEnv
from metadrive.version import VERSION, asset_version
assert asset_version() == VERSION, "MetaDrive assets do not match the installed engine"
print("Simulation dependencies and assets ready:", VERSION, sys.executable)
'
