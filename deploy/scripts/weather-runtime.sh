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
