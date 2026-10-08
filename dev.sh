#!/usr/bin/env bash

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

CONDA_ROOT="/DATACENTER2/zhengying.xian/software/miniconda3"

WEATHER_ENV="${CONDA_ROOT}/envs/weather"
SEGMAN_ENV="${CONDA_ROOT}/envs/segman"

export WEATHER_PYTHON="${WEATHER_ENV}/bin/python"
export SEGMAN_PYTHON="${SEGMAN_ENV}/bin/python"


# ============================================================
# 日志和 PID
# ============================================================

RUNTIME_DIR="${PROJECT_ROOT}/.runtime"
LOG_DIR="${RUNTIME_DIR}/logs"
PID_DIR="${RUNTIME_DIR}/pids"

mkdir -p "${LOG_DIR}"
mkdir -p "${PID_DIR}"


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

# ============================================================
# 后台启动服务
#
# 参数：
#   $1 服务名
#   $2 端口
#   $3 PID 文件
#   $4 日志文件
#   后面的内容为启动命令
# ============================================================

start_service() {
    local name="$1"
    local port="$2"
    local pid_file="${PID_DIR}/$3"
    local log_file="${LOG_DIR}/$4"

    shift 4

    # --------------------------------------------------------
    # 先检查已有 PID
    # --------------------------------------------------------

    if [[ -f "${pid_file}" ]]; then
        local old_pid
        old_pid="$(cat "${pid_file}")"

        if kill -0 "${old_pid}" 2>/dev/null; then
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
        echo "[SKIP] ${name} port ${port} is already in use"
        return
    fi

    # --------------------------------------------------------
    # 启动
    # --------------------------------------------------------

    echo "[START] ${name} ..."

    (
        cd "${PROJECT_ROOT}"
        "$@"
    ) > "${log_file}" 2>&1 &

    local pid=$!

    echo "${pid}" > "${pid_file}"

    # 等待一下，检查进程有没有立即退出
    sleep 1

    if kill -0 "${pid}" 2>/dev/null; then
        echo "[OK] ${name} started (PID ${pid})"
    else
        echo "[ERROR] ${name} failed to start"
        echo "        Check log: ${log_file}"
        rm -f "${pid_file}"
    fi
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
# 2. Weather FastAPI
# ============================================================

start_service \
    "Weather API" \
    "8002" \
    "weather-api.pid" \
    "weather-api.log" \
    "${PROJECT_ROOT}/deploy/scripts/start-weather-backend.sh"

echo


# ============================================================
# 3. Inspection Spring Boot
# ============================================================

if command -v java >/dev/null 2>&1; then

    start_service \
        "Inspection API" \
        "8081" \
        "inspection-api.pid" \
        "inspection-api.log" \
        "${PROJECT_ROOT}/deploy/scripts/start-inspection-backend.sh"

else
    echo "[WARN] Java not found, skipping Inspection API"
fi

echo


# ============================================================
# 4. SegMAN
# ============================================================

if [[ -x "${SEGMAN_PYTHON}" ]]; then

    start_service \
        "SegMAN" \
        "5001" \
        "segman.pid" \
        "segman.log" \
        "${PROJECT_ROOT}/deploy/scripts/start-segman.sh"

else
    echo "[WARN] SegMAN Python not found:"
    echo "       ${SEGMAN_PYTHON}"
fi

echo


# ============================================================
# 5. Vue Frontend
# 使用 weather Conda 环境中的 Node / npm
# ============================================================

if [[ -x "${WEATHER_ENV}/bin/node" && -x "${WEATHER_ENV}/bin/npm" ]]; then

    start_service \
        "Frontend" \
        "5173" \
        "frontend.pid" \
        "frontend.log" \
        bash -c \
        "export PATH='${WEATHER_ENV}/bin':\"\$PATH\" && \
         cd '${PROJECT_ROOT}/frontend' && \
         VITE_ROBOT_API_BASE_URL=http://127.0.0.1:8081 \
         VITE_ROBOT_ALGORITHM_BASE_URL=http://127.0.0.1:5001 \
         npm run dev -- --host 0.0.0.0 --port 5173 --strictPort"

else
    echo "[WARN] Node/npm not found in weather environment:"
    echo "       ${WEATHER_ENV}/bin"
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
    "MySQL:13306" \
    "Weather API:8002" \
    "Inspection API:8081" \
    "SegMAN:5001" \
    "Frontend:5173"
do
    name="${item%:*}"
    port="${item##*:}"

    if port_in_use "${port}"; then
        printf "%-22s %-10s %-8s\n" "${name}" "RUNNING" "${port}"
    else
        printf "%-22s %-10s %-8s\n" "${name}" "STOPPED" "${port}"
    fi
done


echo
echo "Logs:"
echo "  logs/weather-api.log"
echo "  logs/inspection-api.log"
echo "  logs/segman.log"
echo "  logs/frontend.log"

echo
echo "Frontend:"
echo "  http://<A6000-IP>:5173"

echo
echo "查看日志："
echo "  tail -f logs/weather-api.log"
echo "  tail -f logs/inspection-api.log"
echo "  tail -f logs/segman.log"
echo "  tail -f logs/frontend.log"

echo