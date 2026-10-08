#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${PROJECT_ROOT}/algorithms/crack-segmentation/segman"
if [[ -f .env ]]; then
  set -a
  source .env
  set +a
fi
"${SEGMAN_PYTHON:-python}" check_checkpoint.py
exec "${SEGMAN_PYTHON:-python}" app.py "$@"
