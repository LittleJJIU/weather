#!/usr/bin/env bash

set -uo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"

CONDA_ROOT="/DATACENTER2/zhengying.xian/software/miniconda3"

WEATHER_ENV="${CONDA_ROOT}/envs/weather"
SEGMAN_ENV="${CONDA_ROOT}/envs/segman"
REDIS_ENV="${CONDA_ROOT}/envs/inspection-redis"
VLLM_ENV="${CONDA_ROOT}/envs/inspection-vllm"

export WEATHER_PYTHON="${WEATHER_ENV}/bin/python"
export SEGMAN_PYTHON="${SEGMAN_ENV}/bin/python"
export INSPECTION_REDIS_ENV="${REDIS_ENV}"
export INSPECTION_VLLM_ENV="${VLLM_ENV}"

DEV_START_TIMEOUT="${DEV_START_TIMEOUT:-120}"
INSPECTION_LLM_START_TIMEOUT="${INSPECTION_LLM_START_TIMEOUT:-300}"
START_FAILURES=0

if [[ ! "${DEV_START_TIMEOUT}" =~ ^[1-9][0-9]*$ ]]; then
    echo "[ERROR] DEV_START_TIMEOUT must be a positive integer" >&2
    exit 2
fi
if [[ ! "${INSPECTION_LLM_START_TIMEOUT}" =~ ^[1-9][0-9]*$ ]]; then
    echo "[ERROR] INSPECTION_LLM_START_TIMEOUT must be a positive integer" >&2
    exit 2
fi


# ============================================================
# 日志和 PID
# ============================================================

RUNTIME_DIR="${PROJECT_ROOT}/.runtime"
LOG_DIR="${RUNTIME_DIR}/logs"
PID_DIR="${RUNTIME_DIR}/pids"

mkdir -p "${LOG_DIR}"
mkdir -p "${PID_DIR}"

source "${PROJECT_ROOT}/deploy/scripts/weather-runtime.sh"
load_weather_runtime || exit 2
load_inspection_redis_runtime || exit 2
load_inspection_llm_runtime || exit 2
weather_bypass_local_proxy


# ============================================================
# 检查端口
# ============================================================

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

collect_process_tree() {
    local root_pid="$1"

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
                if (!changed) break
            }
            for (i=0; i<count; i++) {
                if (included[pid[i]]) print pid[i]
            }
        }
    '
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

managed_service_running() {
    local recorded_pid="$1"
    local expected_command="$2"
    local -a candidates=()

    mapfile -t candidates < <(collect_process_group "${recorded_pid}")
    if (( ${#candidates[@]} > 0 )) && \
       process_list_matches_service "${expected_command}" "${candidates[@]}"; then
        return 0
    fi

    if process_alive "${recorded_pid}"; then
        mapfile -t candidates < <(collect_process_tree "${recorded_pid}")
        if process_list_matches_service "${expected_command}" "${candidates[@]}"; then
            return 0
        fi
    fi

    return 1
}

started_service_alive() {
    local recorded_pid="$1"
    local -a group_members=()

    if process_alive "${recorded_pid}"; then
        return 0
    fi

    # A process group may remain alive after its original leader exits.
    mapfile -t group_members < <(collect_process_group "${recorded_pid}")
    (( ${#group_members[@]} > 0 ))
}

stop_started_process() {
    local pid="$1"
    local pgid
    local -a processes=()

    mapfile -t processes < <(collect_process_group "${pid}")
    pgid="$(ps -o pgid= -p "${pid}" 2>/dev/null | tr -d ' ' || true)"
    if [[ "${pgid}" == "${pid}" || ${#processes[@]} -gt 0 ]]; then
        kill -TERM -- "-${pid}" 2>/dev/null || true
        sleep 1
        kill -KILL -- "-${pid}" 2>/dev/null || true
        return
    fi

    mapfile -t processes < <(collect_process_tree "${pid}")
    if (( ${#processes[@]} > 0 )); then
        kill -TERM "${processes[@]}" 2>/dev/null || true
        sleep 1
        kill -KILL "${processes[@]}" 2>/dev/null || true
    fi
}

# ============================================================
# 后台启动服务
#
# 参数：
#   $1 服务名
#   $2 端口
#   $3 PID 文件
#   $4 日志文件
#   $5 用于校验进程归属的命令正则
#   后面的内容为启动命令
# ============================================================

start_service() {
    local name="$1"
    local port="$2"
    local pid_file="${PID_DIR}/$3"
    local log_file="${LOG_DIR}/$4"
    local expected_command="$5"
    local pid
    local deadline

    shift 5

    # --------------------------------------------------------
    # 先检查已有 PID
    # --------------------------------------------------------

    if [[ -f "${pid_file}" ]]; then
        local old_pid
        old_pid="$(<"${pid_file}")"

        if [[ "${old_pid}" =~ ^[1-9][0-9]*$ ]] && \
           managed_service_running "${old_pid}" "${expected_command}"; then
            echo "[SKIP] ${name} already running (PID ${old_pid})"
            return
        else
            echo "[INFO] Removing stale PID file for ${name}"
            rm -f "${pid_file}"
        fi
    fi

    # --------------------------------------------------------
    # 检查端口
    # --------------------------------------------------------

    if port_in_use "${port}"; then
        echo "[ERROR] ${name} port ${port} is already in use by an untracked service"
        echo "        Refusing to treat another listener as this project's service"
        START_FAILURES=$((START_FAILURES + 1))
        return
    fi

    # --------------------------------------------------------
    # 启动
    # --------------------------------------------------------

    echo "[START] ${name} ..."

    # When setsid is available, each service gets its own session/process
    # group. The fallback remains compatible with stop.sh's tree mode.
    (
        cd "${PROJECT_ROOT}"
        if command -v setsid >/dev/null 2>&1; then
            exec setsid "$@"
        else
            exec "$@"
        fi
    ) > "${log_file}" 2>&1 &

    pid=$!

    echo "${pid}" > "${pid_file}"

    deadline=$((SECONDS + DEV_START_TIMEOUT))
    while (( SECONDS < deadline )); do
        if port_in_use "${port}"; then
            echo "[OK] ${name} started and is listening on port ${port} (PID ${pid})"
            return
        fi

        # This PID was created by this function, so existence is sufficient
        # here. Command matching during exec would introduce a startup race.
        if ! started_service_alive "${pid}"; then
            echo "[ERROR] ${name} exited before port ${port} became ready"
            echo "        Check log: ${log_file}"
            rm -f -- "${pid_file}"
            START_FAILURES=$((START_FAILURES + 1))
            return
        fi

        sleep 0.2
    done

    echo "[ERROR] ${name} did not listen on port ${port} within ${DEV_START_TIMEOUT}s"
    echo "        Check log: ${log_file}"
    stop_started_process "${pid}"
    rm -f -- "${pid_file}"
    START_FAILURES=$((START_FAILURES + 1))
}


echo
echo "========================================"
echo " Weather Development Environment"
echo "========================================"
echo


# ============================================================
# 1. MySQL
#
# A6000 上使用服务器已有 MySQL
# dev.sh 不负责启动或关闭数据库
# ============================================================

echo "[CHECK] MySQL"

if port_in_use 13306; then
    echo "[OK] MySQL is running on port 13306"
else
    echo "[WARN] MySQL is NOT listening on port 13306"
    echo "       Please check the server MySQL service"
fi

echo


# ============================================================
# 2. Inspection Redis (start before Weather API)
# ============================================================

inspection_redis_healthy() {
    (
        cd "${PROJECT_ROOT}/backend/weather-api" || exit 1
        "${WEATHER_PYTHON}" -c \
            'from app.services.inspection_agent.memory import get_memory_store; assert get_memory_store().client.ping() is True'
    ) >/dev/null 2>&1
}

if inspection_redis_is_local "${INSPECTION_REDIS_EFFECTIVE_HOST}"; then
    if port_in_use "${INSPECTION_REDIS_EFFECTIVE_PORT}"; then
        if inspection_redis_healthy; then
            echo "[OK] Using existing Inspection Redis on ${INSPECTION_REDIS_EFFECTIVE_HOST}:${INSPECTION_REDIS_EFFECTIVE_PORT}"
            echo "     It is not tracked and will not be stopped by stop.sh"
        else
            echo "[ERROR] Redis port ${INSPECTION_REDIS_EFFECTIVE_PORT} is occupied but the configured Redis PING failed"
            START_FAILURES=$((START_FAILURES + 1))
        fi
    elif [[ -x "${REDIS_ENV}/bin/redis-server" ]]; then
        start_service \
            "Inspection Redis" \
            "${INSPECTION_REDIS_EFFECTIVE_PORT}" \
            "inspection-redis.pid" \
            "inspection-redis.log" \
            '(^|[[:space:]/])(start-inspection-redis\.sh|redis-server)([[:space:]]|$)' \
            "${PROJECT_ROOT}/deploy/scripts/start-inspection-redis.sh"
    else
        echo "[ERROR] Inspection Redis environment not found: ${REDIS_ENV}"
        echo "        Install with:"
        echo "        ${CONDA_ROOT}/bin/conda create -y -n inspection-redis --override-channels -c conda-forge redis-server=7.2.11"
        START_FAILURES=$((START_FAILURES + 1))
    fi
else
    echo "[INFO] Inspection Redis is external: ${INSPECTION_REDIS_EFFECTIVE_HOST}:${INSPECTION_REDIS_EFFECTIVE_PORT}"
fi

if ! inspection_redis_healthy; then
    echo "[ERROR] Inspection Redis health check failed; check .runtime/logs/inspection-redis.log"
    START_FAILURES=$((START_FAILURES + 1))
fi

echo


# ============================================================
# 3. Weather 2D inference (start before its API consumer)
# ============================================================

if weather_url_is_local "${INFERENCE_SERVER_URL}"; then
    start_service \
        "Weather Inference" \
        "${INFERENCE_PORT}" \
        "weather-inference.pid" \
        "weather-inference.log" \
        '(^|[[:space:]/])(start-weather-inference\.sh|inference_server\.py)([[:space:]]|$)' \
        "${PROJECT_ROOT}/deploy/scripts/start-weather-inference.sh"
else
    echo "[INFO] Weather inference is external: ${INFERENCE_SERVER_URL}"
fi

if ! weather_check_inference_health; then
    echo "[ERROR] Weather inference health check failed; check .runtime/logs/weather-inference.log"
    START_FAILURES=$((START_FAILURES + 1))
fi

echo


# ============================================================
# 4. Inspection Qwen vLLM (start before Weather API)
# ============================================================

if inspection_llm_is_local "${INSPECTION_LLM_EFFECTIVE_URL}"; then
    if [[ ! -x "${VLLM_ENV}/bin/vllm" ]]; then
        echo "[ERROR] Inspection vLLM environment not found: ${VLLM_ENV}"
        START_FAILURES=$((START_FAILURES + 1))
    elif [[ ! -d "${INSPECTION_VLLM_MODEL_PATH}" ]]; then
        echo "[ERROR] Inspection model directory not found: ${INSPECTION_VLLM_MODEL_PATH}"
        START_FAILURES=$((START_FAILURES + 1))
    elif port_in_use "${INSPECTION_LLM_PORT}" && inspection_llm_healthy; then
        vllm_pid_file="${PID_DIR}/inspection-vllm.pid"
        if [[ -f "${vllm_pid_file}" ]] && \
           managed_service_running "$(<"${vllm_pid_file}")" \
             '(^|[[:space:]/])(start-inspection-vllm\.sh|vllm)([[:space:]]|$)'; then
            echo "[SKIP] Inspection vLLM already running (PID $(<"${vllm_pid_file}"))"
        else
            echo "[OK] Using existing Inspection vLLM on ${INSPECTION_LLM_EFFECTIVE_URL}"
            echo "     It is not tracked and will not be stopped by stop.sh"
        fi
    else
        start_service \
            "Inspection vLLM" \
            "${INSPECTION_LLM_PORT}" \
            "inspection-vllm.pid" \
            "inspection-vllm.log" \
            '(^|[[:space:]/])(start-inspection-vllm\.sh|vllm)([[:space:]]|$)' \
            "${PROJECT_ROOT}/deploy/scripts/start-inspection-vllm.sh" \
            "${INSPECTION_VLLM_MODEL_PATH}"
    fi
else
    echo "[INFO] Inspection LLM is external: ${INSPECTION_LLM_EFFECTIVE_URL}"
fi

llm_deadline=$((SECONDS + INSPECTION_LLM_START_TIMEOUT))
llm_ready=false
while (( SECONDS < llm_deadline )); do
    if inspection_llm_healthy 2>/dev/null; then
        llm_ready=true
        echo "[OK] Inspection vLLM health check passed"
        break
    fi
    sleep 1
done
if [[ "${llm_ready}" != true ]]; then
    echo "[ERROR] Inspection vLLM did not become healthy within ${INSPECTION_LLM_START_TIMEOUT}s"
    echo "        Check log: ${LOG_DIR}/inspection-vllm.log"
    START_FAILURES=$((START_FAILURES + 1))
fi

echo


# ============================================================
# 5. Weather FastAPI
# ============================================================

start_service \
    "Weather API" \
    "${WEATHER_API_PORT}" \
    "weather-api.pid" \
    "weather-api.log" \
    '(^|[[:space:]/])(start-weather-backend\.sh|run_server\.py)([[:space:]]|$)' \
    "${PROJECT_ROOT}/deploy/scripts/start-weather-backend.sh" --reload

if ! weather_check_api_health; then
    echo "[ERROR] Weather API check failed; check the configured port and .runtime/logs/weather-api.log"
    START_FAILURES=$((START_FAILURES + 1))
fi

echo


# ============================================================
# 6. Inspection Spring Boot
# ============================================================

start_service \
    "Inspection API" \
    "8081" \
    "inspection-api.pid" \
    "inspection-api.log" \
    '(start-inspection-backend\.sh|/mvnw([[:space:]]|$)|inspection-main[^[:space:]]*\.jar)' \
    "${PROJECT_ROOT}/deploy/scripts/start-inspection-backend.sh"

echo


# ============================================================
# 7. SegMAN
# ============================================================

if [[ -x "${SEGMAN_PYTHON}" ]]; then

    start_service \
        "SegMAN" \
        "5001" \
        "segman.pid" \
        "segman.log" \
        '(^|[[:space:]/])(start-segman\.sh|check_checkpoint\.py|app\.py)([[:space:]]|$)' \
        "${PROJECT_ROOT}/deploy/scripts/start-segman.sh"

else
    echo "[WARN] SegMAN Python not found:"
    echo "       ${SEGMAN_PYTHON}"
    START_FAILURES=$((START_FAILURES + 1))
fi

echo


# ============================================================
# 8. Vue Frontend
# 使用 weather Conda 环境中的 Node / npm
# ============================================================

if [[ -x "${WEATHER_ENV}/bin/node" && -x "${WEATHER_ENV}/bin/npm" ]]; then

    start_service \
        "Frontend" \
        "5173" \
        "frontend.pid" \
        "frontend.log" \
        '(^|[[:space:]/])(npm([[:space:]]+run)?[[:space:]]+dev|vite)([[:space:]]|$)' \
        bash -c \
        "export PATH='${WEATHER_ENV}/bin':\"\$PATH\" && \
         cd '${PROJECT_ROOT}/frontend' && \
         VITE_WEATHER_API_BASE_URL=http://127.0.0.1:${WEATHER_API_PORT} \
         VITE_ROBOT_VIDEO_BASE_URL=http://127.0.0.1:${WEATHER_API_PORT} \
         VITE_ROBOT_API_BASE_URL=http://127.0.0.1:8081 \
         VITE_ROBOT_ALGORITHM_BASE_URL=http://127.0.0.1:5001 \
         npm run dev -- --host 0.0.0.0 --port 5173 --strictPort"

else
    echo "[WARN] Node/npm not found in weather environment:"
    echo "       ${WEATHER_ENV}/bin"
    START_FAILURES=$((START_FAILURES + 1))
fi

echo


# ============================================================
# 最终状态
# ============================================================

echo "========================================"
echo " Startup finished"
echo "========================================"
echo

printf "%-22s %-10s %-8s\n" "Service" "Status" "Port"
printf "%-22s %-10s %-8s\n" "---------------------" "----------" "--------"

for item in \
    "MySQL:13306:" \
    "Inspection Redis:${INSPECTION_REDIS_EFFECTIVE_PORT}:inspection-redis.pid" \
    "Weather Inference:${INFERENCE_PORT}:weather-inference.pid" \
    "Inspection vLLM:${INSPECTION_LLM_PORT}:inspection-vllm.pid" \
    "Weather API:${WEATHER_API_PORT}:weather-api.pid" \
    "Inspection API:8081:inspection-api.pid" \
    "SegMAN:5001:segman.pid" \
    "Frontend:5173:frontend.pid"
do
    name="${item%%:*}"
    rest="${item#*:}"
    port="${rest%%:*}"
    pid_file="${PID_DIR}/${rest#*:}"

    if port_in_use "${port}"; then
        if [[ "${name}" == "MySQL" ]] || \
           { [[ -f "${pid_file}" ]] && started_service_alive "$(<"${pid_file}")"; }; then
            printf "%-22s %-10s %-8s\n" "${name}" "RUNNING" "${port}"
        else
            printf "%-22s %-10s %-8s\n" "${name}" "IN USE" "${port}"
        fi
    else
        printf "%-22s %-10s %-8s\n" "${name}" "STOPPED" "${port}"
    fi
done


echo
echo "Logs:"
echo "  .runtime/logs/inspection-redis.log"
echo "  .runtime/logs/weather-inference.log"
echo "  .runtime/logs/inspection-vllm.log"
echo "  .runtime/logs/weather-api.log"
echo "  .runtime/logs/inspection-api.log"
echo "  .runtime/logs/segman.log"
echo "  .runtime/logs/frontend.log"

echo
echo "Frontend:"
echo "  http://<A6000-IP>:5173"

echo
echo "Stop services:"
echo "  ./stop.sh"

echo
echo "查看日志："
echo "  tail -f .runtime/logs/inspection-redis.log"
echo "  tail -f .runtime/logs/weather-inference.log"
echo "  tail -f .runtime/logs/inspection-vllm.log"
echo "  tail -f .runtime/logs/weather-api.log"
echo "  tail -f .runtime/logs/inspection-api.log"
echo "  tail -f .runtime/logs/segman.log"
echo "  tail -f .runtime/logs/frontend.log"

echo

if (( START_FAILURES > 0 )); then
    exit 1
fi
