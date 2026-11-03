#!/usr/bin/env bash
set -euo pipefail

# Use the existing inspection-vllm environment without requiring conda activate.
CONDA_ROOT="/DATACENTER2/zhengying.xian/software/miniconda3"
VLLM_ENV="${INSPECTION_VLLM_ENV:-${CONDA_ROOT}/envs/inspection-vllm}"
VLLM_PYTHON="${VLLM_ENV}/bin/python"
VLLM_BIN="${VLLM_ENV}/bin/vllm"
MODEL_PATH="${1:-${INSPECTION_VLLM_MODEL_PATH:-}}"
if [[ -z "${MODEL_PATH}" || ! -d "${MODEL_PATH}" ]]; then
  echo "Usage: bash deploy/scripts/start-inspection-vllm.sh /path/to/Qwen3-8B" >&2
  exit 2
fi
if [[ $# -gt 0 ]]; then shift; fi
if [[ ! -x "${VLLM_PYTHON}" || ! -x "${VLLM_BIN}" ]]; then
  echo "Missing inspection-vllm environment: ${VLLM_ENV}" >&2
  exit 1
fi

# Parse the existing private key file; never source/execute it or print the key.
if [[ -z "${VLLM_API_KEY:-}" ]]; then
  VLLM_API_KEY="$("${VLLM_PYTHON}" - <<'PY'
from pathlib import Path
from dotenv import dotenv_values
import sys
key = (dotenv_values(Path.home() / '.config/inspection-vllm/vllm.env', interpolate=False).get('VLLM_API_KEY') or '').strip()
if not key or '\r' in key or '\n' in key:
    print('Missing or invalid private VLLM_API_KEY configuration.', file=sys.stderr)
    sys.exit(1)
print(key)
PY
)"
fi
export VLLM_API_KEY
export CUDA_VISIBLE_DEVICES="${CUDA_VISIBLE_DEVICES:-7}"
export VLLM_USE_FLASHINFER_SAMPLER="${VLLM_USE_FLASHINFER_SAMPLER:-0}"

exec "${VLLM_BIN}" serve "${MODEL_PATH}" \
  --host "${INSPECTION_VLLM_HOST:-127.0.0.1}" \
  --port "${INSPECTION_VLLM_PORT:-18080}" \
  --served-model-name "${INSPECTION_VLLM_MODEL_NAME:-inspection-qwen3-8b}" \
  --max-model-len 8192 \
  --gpu-memory-utilization "${INSPECTION_VLLM_GPU_MEMORY:-0.6}" \
  --enforce-eager \
  --enable-auto-tool-choice \
  --tool-call-parser hermes \
  "$@"
