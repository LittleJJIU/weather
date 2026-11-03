#!/usr/bin/env bash
# Shared configuration for the development launchers (source this file).

weather_url_port() {
    local url="$1"
    local authority="${url#*://}"
    local port
    if [[ "${url}" != http://* && "${url}" != https://* ]]; then
        echo "[ERROR] Inference service URL must use http:// or https://" >&2
        return 1
    fi
    authority="${authority%%/*}"
    if [[ "${authority}" =~ :([0-9]+)$ ]]; then
        port="${BASH_REMATCH[1]}"
    elif [[ "${url}" == https://* ]]; then
        port=443
    elif [[ "${url}" == http://* ]]; then
        port=80
    fi
    if [[ ${#port} -gt 5 ]] || (( 10#${port} < 1 || 10#${port} > 65535 )); then
        echo "[ERROR] Invalid inference service port: ${port}" >&2
        return 1
    fi
    printf '%s\n' "$((10#${port}))"
}

weather_check_inference_health() {
    local response
    response="$(curl --noproxy '*' --fail --silent --show-error --max-time 5 \
        "${INFERENCE_SERVER_URL%/}/health")" || return 1
    printf '%s' "${response}" | "${WEATHER_PYTHON:-python}" -c '
import json
import sys
try:
    data = json.load(sys.stdin)
    status = data.get("status")
    if status not in {"ok", "not_loaded", "loading"} or not data.get("model"):
        raise ValueError("response does not describe a ready inference service")
    print("[OK] Weather inference health: {} ({})".format(data["model"], status))
except (ValueError, AttributeError) as exc:
    print("[ERROR] Invalid inference health response: {}".format(exc), file=sys.stderr)
    sys.exit(1)
'
}

weather_url_is_local() {
    [[ "$1" =~ ^http://(127\.0\.0\.1|localhost|\[::1\])(:[0-9]+)?/?$ ]]
}

weather_check_api_health() {
    local response
    response="$(curl --noproxy '*' --fail --silent --show-error --max-time 5 \
        "http://127.0.0.1:${WEATHER_API_PORT}/openapi.json")" || return 1
    printf '%s' "${response}" | "${WEATHER_PYTHON:-python}" -c '
import json
import sys
try:
    data = json.load(sys.stdin)
    if (data.get("info", {}).get("title") != "MetaWebSystem API"
            or "/api/v1/auth/me" not in data.get("paths", {})):
        raise ValueError("port is not serving the Weather API")
    print("[OK] Weather API identity verified")
except (ValueError, AttributeError) as exc:
    print("[ERROR] Invalid Weather API response: {}".format(exc), file=sys.stderr)
    sys.exit(1)
'
}

load_weather_runtime() {
    local -a settings=()
    # Read the same .env as start-weather-backend.sh without importing its
    # database credentials or unrelated variables into dev.sh/stop.sh.
    mapfile -t settings < <(
        if [[ -f "${PROJECT_ROOT}/backend/weather-api/.env" ]]; then
            source "${PROJECT_ROOT}/backend/weather-api/.env" || exit 1
        fi
        printf '%s\n' \
            "${INFERENCE_SERVER_URL:-http://127.0.0.1:8000}" \
            "${WEATHER_API_PORT:-8002}"
    )
    if (( ${#settings[@]} != 2 )); then
        echo "[ERROR] Could not read Weather inference configuration" >&2
        return 1
    fi
    INFERENCE_SERVER_URL="${settings[0]}"
    INFERENCE_PORT="$(weather_url_port "${INFERENCE_SERVER_URL}")" || return 1
    if [[ ! "${settings[1]}" =~ ^[0-9]+$ ]]; then
        echo "[ERROR] WEATHER_API_PORT must be a port number" >&2
        return 1
    fi
    WEATHER_API_PORT="$(weather_url_port "http://127.0.0.1:${settings[1]}")" || return 1
    export INFERENCE_SERVER_URL INFERENCE_PORT WEATHER_API_PORT
}

weather_bypass_local_proxy() {
    # Preserve proxy settings for external downloads, but send loopback
    # inference/API requests directly to the local services.
    export NO_PROXY="${NO_PROXY:+${NO_PROXY},}${no_proxy:+${no_proxy},}localhost,127.0.0.1,::1"
    export no_proxy="${NO_PROXY}"
}

load_inspection_redis_runtime() {
    local -a settings=()

    mapfile -t settings < <(
        if [[ -f "${PROJECT_ROOT}/backend/weather-api/.env" ]]; then
            source "${PROJECT_ROOT}/backend/weather-api/.env" || exit 1
        fi
        printf '%s\n' \
            "${INSPECTION_REDIS_HOST:-${REDIS_HOST:-127.0.0.1}}" \
            "${INSPECTION_REDIS_PORT:-${REDIS_PORT:-6379}}"
    )
    if (( ${#settings[@]} != 2 )); then
        echo "[ERROR] Could not read Inspection Redis configuration" >&2
        return 1
    fi
    if [[ -z "${settings[0]}" || "${settings[0]}" =~ [[:space:]/] ]]; then
        echo "[ERROR] Invalid Inspection Redis host" >&2
        return 1
    fi
    if [[ ! "${settings[1]}" =~ ^[0-9]+$ ]] || \
       (( 10#${settings[1]} < 1 || 10#${settings[1]} > 65535 )); then
        echo "[ERROR] Invalid Inspection Redis port" >&2
        return 1
    fi

    INSPECTION_REDIS_EFFECTIVE_HOST="${settings[0]}"
    INSPECTION_REDIS_EFFECTIVE_PORT="$((10#${settings[1]}))"
    export INSPECTION_REDIS_EFFECTIVE_HOST INSPECTION_REDIS_EFFECTIVE_PORT
}

inspection_redis_is_local() {
    case "$1" in
        127.0.0.1|localhost|::1)
            return 0
            ;;
        *)
            return 1
            ;;
    esac
}

load_inspection_llm_runtime() {
    local -a settings=()

    mapfile -t settings < <(
        if [[ -f "${PROJECT_ROOT}/backend/weather-api/.env" ]]; then
            source "${PROJECT_ROOT}/backend/weather-api/.env" || exit 1
        fi
        printf '%s\n' \
            "${INSPECTION_LLM_BASE_URL:-http://127.0.0.1:18080/v1}" \
            "${INSPECTION_VLLM_MODEL_PATH:-/DATACENTER2/zhengying.xian/models/Qwen3-8B}" \
            "${INSPECTION_LLM_MODEL:-inspection-qwen3-8b}"
    )
    if (( ${#settings[@]} != 3 )); then
        echo "[ERROR] Could not read Inspection LLM configuration" >&2
        return 1
    fi

    INSPECTION_LLM_EFFECTIVE_URL="${settings[0]%/}"
    INSPECTION_LLM_PORT="$(weather_url_port "${INSPECTION_LLM_EFFECTIVE_URL}")" || return 1
    INSPECTION_VLLM_MODEL_PATH="${settings[1]}"
    INSPECTION_VLLM_MODEL_NAME="${settings[2]}"
    if [[ -z "${INSPECTION_VLLM_MODEL_PATH}" ]]; then
        echo "[ERROR] Inspection vLLM model path is empty" >&2
        return 1
    fi
    INSPECTION_VLLM_PORT="${INSPECTION_LLM_PORT}"
    export INSPECTION_LLM_EFFECTIVE_URL INSPECTION_LLM_PORT INSPECTION_VLLM_MODEL_PATH
    export INSPECTION_VLLM_PORT INSPECTION_VLLM_MODEL_NAME
}

inspection_llm_is_local() {
    [[ "$1" =~ ^http://(127\.0\.0\.1|localhost|\[::1\])(:[0-9]+)?/v1/?$ ]]
}

inspection_llm_health_url() {
    local root="${1%/}"
    root="${root%/v1}"
    printf '%s/health\n' "${root}"
}

inspection_llm_healthy() {
    curl --noproxy '*' --fail --silent --show-error --max-time 3 \
        "$(inspection_llm_health_url "${INSPECTION_LLM_EFFECTIVE_URL}")" \
        >/dev/null
}
