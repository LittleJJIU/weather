#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
CONDA_ROOT="/DATACENTER2/zhengying.xian/software/miniconda3"
REDIS_ENV="${INSPECTION_REDIS_ENV:-${CONDA_ROOT}/envs/inspection-redis}"
REDIS_SERVER="${REDIS_ENV}/bin/redis-server"
REDIS_RUNTIME_DIR="${INSPECTION_REDIS_RUNTIME_DIR:-${PROJECT_ROOT}/.runtime/redis}"

if [[ -f "${PROJECT_ROOT}/backend/weather-api/.env" ]]; then
    set -a
    source "${PROJECT_ROOT}/backend/weather-api/.env"
    set +a
fi

redis_host="${INSPECTION_REDIS_HOST:-${REDIS_HOST:-127.0.0.1}}"
redis_port="${INSPECTION_REDIS_PORT:-${REDIS_PORT:-6379}}"

case "${redis_host}" in
    127.0.0.1|localhost|::1)
        ;;
    *)
        echo "[ERROR] The managed Inspection Redis must bind to loopback, got: ${redis_host}" >&2
        exit 2
        ;;
esac

if [[ ! "${redis_port}" =~ ^[0-9]+$ ]] || \
   (( 10#${redis_port} < 1 || 10#${redis_port} > 65535 )); then
    echo "[ERROR] Invalid Inspection Redis port: ${redis_port}" >&2
    exit 2
fi

if [[ -n "${INSPECTION_REDIS_USERNAME:-${REDIS_USERNAME:-}}" || \
      -n "${INSPECTION_REDIS_PASSWORD:-${REDIS_PASSWORD:-}}" || \
      "${INSPECTION_REDIS_TLS:-false}" == "true" ]]; then
    echo "[ERROR] dev.sh manages loopback Redis without ACL/TLS." >&2
    echo "        Use an externally managed Redis for ACL/TLS settings." >&2
    exit 2
fi

if [[ ! -x "${REDIS_SERVER}" ]]; then
    echo "[ERROR] redis-server not found: ${REDIS_SERVER}" >&2
    echo "        Install it with:" >&2
    echo "        ${CONDA_ROOT}/bin/conda create -y -n inspection-redis --override-channels -c conda-forge redis-server=7.2.11" >&2
    exit 1
fi

mkdir -p "${REDIS_RUNTIME_DIR}/data"

# Stay in the foreground so dev.sh owns the process group and stop.sh can
# terminate only this project's Redis. Logs are captured by dev.sh.
exec "${REDIS_SERVER}" \
    --bind "${redis_host}" \
    --port "${redis_port}" \
    --protected-mode yes \
    --daemonize no \
    --logfile "" \
    --dir "${REDIS_RUNTIME_DIR}/data" \
    --dbfilename dump.rdb \
    --appendonly yes \
    --appendfsync everysec
