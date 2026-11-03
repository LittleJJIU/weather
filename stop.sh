#!/usr/bin/env bash

set -uo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
RUNTIME_DIR="${PROJECT_ROOT}/.runtime"
PID_DIR="${RUNTIME_DIR}/pids"
STOP_TIMEOUT="${STOP_TIMEOUT:-10}"
STOP_FAILURES=0

usage() {
    cat <<'EOF'
Usage: ./stop.sh

Stop the development services started by dev.sh. MySQL and Redis instances
without this project's PID file are not managed and will not be stopped.

Environment:
  STOP_TIMEOUT  Seconds to wait after SIGTERM before SIGKILL (default: 10)
EOF
}

case "${1:-}" in
    -h|--help)
        usage
        exit 0
        ;;
    "")
        ;;
    *)
        usage >&2
        exit 2
        ;;
esac

if [[ ! "${STOP_TIMEOUT}" =~ ^[0-9]+$ ]]; then
    echo "[ERROR] STOP_TIMEOUT must be a non-negative integer" >&2
    exit 2
fi

source "${PROJECT_ROOT}/deploy/scripts/weather-runtime.sh"
# Configuration errors must not prevent stopping already tracked processes.
if ! load_weather_runtime; then
    INFERENCE_PORT="unknown"
    WEATHER_API_PORT="unknown"
fi
if ! load_inspection_redis_runtime; then
    INSPECTION_REDIS_EFFECTIVE_PORT="unknown"
fi
if ! load_inspection_llm_runtime; then
    INSPECTION_LLM_PORT="unknown"
fi

port_in_use() {
    local port="$1"

    if command -v ss >/dev/null 2>&1; then
        ss -ltnH | awk -v port=":${port}" '
            $4 ~ port"$" {
                found=1
            }
            END {
                exit !found
            }
        '
        return $?
    fi

    if command -v lsof >/dev/null 2>&1; then
        lsof -iTCP:"${port}" -sTCP:LISTEN >/dev/null 2>&1
        return $?
    fi

    return 1
}

process_alive() {
    local pid="$1"
    local state

    kill -0 "${pid}" 2>/dev/null || return 1

    # kill -0 also succeeds for zombies, but a zombie no longer needs a signal.
    state="$(ps -o stat= -p "${pid}" 2>/dev/null || true)"
    [[ -n "${state}" && "${state}" != Z* ]]
}

process_matches_service() {
    local pid="$1"
    local expected_command="$2"
    local process_cwd
    local process_command

    process_cwd="$(readlink -f "/proc/${pid}/cwd" 2>/dev/null || true)"
    process_command="$(ps -o args= -p "${pid}" 2>/dev/null || true)"

    case "${process_cwd}" in
        "${PROJECT_ROOT}"|"${PROJECT_ROOT}"/*)
            ;;
        *)
            return 1
            ;;
    esac

    [[ "${process_command}" =~ ${expected_command} ]]
}

collect_process_group() {
    local pgid="$1"

    ps -eo pid=,pgid=,stat= | awk -v pgid="${pgid}" '
        $2 == pgid && $3 !~ /^Z/ { print $1 }
    '
}

process_list_matches_service() {
    local expected_command="$1"
    shift

    local pid
    for pid in "$@"; do
        if process_matches_service "${pid}" "${expected_command}"; then
            return 0
        fi
    done

    return 1
}

collect_process_tree() {
    local root_pid="$1"

    # Snapshot descendants before signalling the parent. This keeps child
    # processes stoppable even if the parent exits and they are re-parented.
    ps -eo pid=,ppid= | awk -v root="${root_pid}" '
        {
            pid[count]=$1
            parent[$1]=$2
            count++
        }
        END {
            included[root]=1

            for (pass=0; pass<count; pass++) {
                changed=0
                for (i=0; i<count; i++) {
                    if (!included[pid[i]] && included[parent[pid[i]]]) {
                        included[pid[i]]=1
                        changed=1
                    }
                }
                if (!changed) {
                    break
                }
            }

            # Signal descendants before their parent.
            for (i=count-1; i>=0; i--) {
                if (pid[i] != root && included[pid[i]]) {
                    print pid[i]
                }
            }
            print root
        }
    '
}

stop_service() {
    local name="$1"
    local pid_name="$2"
    local expected_command="$3"
    local pid_file="${PID_DIR}/${pid_name}"
    local pid
    local deadline
    local alive
    local process_cwd
    local process_command
    local mode=""
    local -a processes=()
    local -a remaining=()

    if [[ ! -f "${pid_file}" ]]; then
        echo "[SKIP] ${name} is not tracked (no PID file)"
        return
    fi

    pid="$(<"${pid_file}")"

    if [[ ! "${pid}" =~ ^[1-9][0-9]*$ ]]; then
        echo "[WARN] Removing invalid PID file for ${name}: ${pid_file}"
        rm -f -- "${pid_file}"
        return
    fi

    # New dev.sh versions make the recorded PID the process-group ID. Check
    # that first; it still works if the original group leader has exited.
    mapfile -t processes < <(collect_process_group "${pid}")
    if (( ${#processes[@]} > 0 )) && \
       process_list_matches_service "${expected_command}" "${processes[@]}"; then
        mode="group"
    elif process_alive "${pid}"; then
        # Compatibility with services started by the previous dev.sh, which
        # recorded a wrapper shell PID without creating a separate group.
        mapfile -t processes < <(collect_process_tree "${pid}")
        if process_list_matches_service "${expected_command}" "${processes[@]}"; then
            mode="tree"
        fi
    fi

    if [[ -z "${mode}" ]] && ! process_alive "${pid}"; then
        echo "[INFO] ${name} is already stopped; removing stale PID file"
        rm -f -- "${pid_file}"
        return
    fi

    if [[ -z "${mode}" ]]; then
        process_cwd="$(readlink -f "/proc/${pid}/cwd" 2>/dev/null || true)"
        process_command="$(ps -o args= -p "${pid}" 2>/dev/null || true)"
        echo "[WARN] ${name} PID ${pid} does not match the process started by dev.sh"
        echo "       Command: ${process_command:-unknown}"
        echo "       CWD:     ${process_cwd:-unknown}"
        echo "       Removing stale PID file without sending a signal"
        rm -f -- "${pid_file}"
        return
    fi

    echo "[STOP] ${name} (PID ${pid}) ..."
    if [[ "${mode}" == "group" ]]; then
        kill -TERM -- "-${pid}" 2>/dev/null || true
    else
        kill -TERM "${processes[@]}" 2>/dev/null || true
    fi

    deadline=$((SECONDS + STOP_TIMEOUT))
    while (( SECONDS < deadline )); do
        if [[ "${mode}" == "group" ]]; then
            mapfile -t remaining < <(collect_process_group "${pid}")
            (( ${#remaining[@]} > 0 )) && alive=true || alive=false
        else
            alive=false
            for process_pid in "${processes[@]}"; do
                if process_alive "${process_pid}"; then
                    alive=true
                    break
                fi
            done
        fi

        if [[ "${alive}" == false ]]; then
            break
        fi

        sleep 0.2
    done

    remaining=()
    if [[ "${mode}" == "group" ]]; then
        mapfile -t remaining < <(collect_process_group "${pid}")
    else
        for process_pid in "${processes[@]}"; do
            if process_alive "${process_pid}"; then
                remaining+=("${process_pid}")
            fi
        done
    fi

    if (( ${#remaining[@]} > 0 )); then
        echo "[WARN] ${name} did not stop within ${STOP_TIMEOUT}s; sending SIGKILL"
        if [[ "${mode}" == "group" ]]; then
            kill -KILL -- "-${pid}" 2>/dev/null || true
        else
            kill -KILL "${remaining[@]}" 2>/dev/null || true
        fi
        sleep 0.2
    fi

    remaining=()
    if [[ "${mode}" == "group" ]]; then
        mapfile -t remaining < <(collect_process_group "${pid}")
    else
        for process_pid in "${processes[@]}"; do
            if process_alive "${process_pid}"; then
                remaining+=("${process_pid}")
            fi
        done
    fi

    if (( ${#remaining[@]} == 0 )); then
        rm -f -- "${pid_file}"
        echo "[OK] ${name} stopped"
    else
        echo "[ERROR] Failed to stop ${name}; still running: ${remaining[*]}" >&2
        STOP_FAILURES=$((STOP_FAILURES + 1))
    fi
}

echo
echo "========================================"
echo " Stopping Weather Development Environment"
echo "========================================"
echo

# Stop in reverse startup order so callers disappear before their dependencies.
stop_service \
    "Frontend" \
    "frontend.pid" \
    '(^|[[:space:]/])(npm([[:space:]]+run)?[[:space:]]+dev|vite)([[:space:]]|$)'

stop_service \
    "SegMAN" \
    "segman.pid" \
    '(^|[[:space:]/])(start-segman\.sh|check_checkpoint\.py|app\.py)([[:space:]]|$)'

stop_service \
    "Inspection API" \
    "inspection-api.pid" \
    '(start-inspection-backend\.sh|/mvnw([[:space:]]|$)|inspection-main[^[:space:]]*\.jar)'

stop_service \
    "Weather API" \
    "weather-api.pid" \
    '(^|[[:space:]/])(start-weather-backend\.sh|run_server\.py)([[:space:]]|$)'

stop_service \
    "Inspection vLLM" \
    "inspection-vllm.pid" \
    '(^|[[:space:]/])(start-inspection-vllm\.sh|vllm)([[:space:]]|$)'

stop_service \
    "Weather Inference" \
    "weather-inference.pid" \
    '(^|[[:space:]/])(start-weather-inference\.sh|inference_server\.py)([[:space:]]|$)'

stop_service \
    "Inspection Redis" \
    "inspection-redis.pid" \
    '(^|[[:space:]/])(start-inspection-redis\.sh|redis-server)([[:space:]]|$)'

echo
echo "========================================"
echo " Shutdown finished"
echo "========================================"
echo

printf "%-22s %-12s %-8s\n" "Service" "Status" "Port"
printf "%-22s %-12s %-8s\n" "---------------------" "------------" "--------"

for item in \
    "MySQL:13306:UNMANAGED" \
    "Inspection Redis:${INSPECTION_REDIS_EFFECTIVE_PORT}:STOPPED" \
    "Weather Inference:${INFERENCE_PORT}:STOPPED" \
    "Inspection vLLM:${INSPECTION_LLM_PORT}:STOPPED" \
    "Weather API:${WEATHER_API_PORT}:STOPPED" \
    "Inspection API:8081:STOPPED" \
    "SegMAN:5001:STOPPED" \
    "Frontend:5173:STOPPED"
do
    name="${item%%:*}"
    rest="${item#*:}"
    port="${rest%%:*}"
    stopped_status="${rest##*:}"

    if [[ "${stopped_status}" == "UNMANAGED" ]]; then
        status="UNMANAGED"
    elif port_in_use "${port}"; then
        status="IN USE"
    else
        status="STOPPED"
    fi

    printf "%-22s %-12s %-8s\n" "${name}" "${status}" "${port}"
done

echo
echo "MySQL and any untracked Redis/vLLM instance are managed externally and were not stopped."

if (( STOP_FAILURES > 0 )); then
    exit 1
fi
