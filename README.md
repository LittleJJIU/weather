# 全天候智能感知与机器狗巡检系统

weather 是交通感知、仿真、异常监测与机器狗裂缝巡检的唯一主仓库。

系统采用统一 Vue 前端，并保留多个独立运行的后端与算法服务：

- Weather FastAPI：交通感知、设备管理、异常检测等主业务
- Inspection Spring Boot：机器狗裂缝巡检业务
- SegMAN-S：裂缝分割推理
- Unitree Go1：机器狗设备端 SDK 与控制代码

各服务代码统一维护在本仓库中，但运行时仍保持相互独立。

拥堵预警采用按车道的画面占用率、低速比例和持续时间组合判定，支持路段/信号灯路口分别配置。
告警冷却和拥堵无框证据录像见 [拥堵判定与事件录像说明](docs/traffic-congestion.md)。

Traffic 智能体通过 Weather 后端接入服务器大模型，沿用现有 Python 环境。
配置、只读工具、权限与短时验证见 [Traffic 智能体说明](docs/traffic-agent.md)。
Inspection 智能体和第二模型由后续工作接入。

---

## 项目结构

```text
weather/
├── frontend/                         Vue 3 + TypeScript
│                                    交通监测与机器狗巡检统一 Web UI
│
├── backend/
│   ├── weather-api/                  Weather FastAPI 主后端
│   │   ├── app/                      FastAPI 主服务代码
│   │   ├── models/2Ddetect/          YOLO 类别配置与本地权重
│   │   ├── static/
│   │   ├── uploads/
│   │   ├── tests/
│   │   ├── tools/
│   │   ├── scripts/                   管理、维护、演示数据与仿真脚本
│   │   ├── run_server.py             FastAPI 启动入口
│   │   ├── inference_server.py       YOLO 2D 独立推理服务
│   │   └── requirements.txt
│   │
│   └── inspection-api/               机器狗巡检 Spring Boot 后端
│       ├── inspection-main/          Controller、Service、启动模块
│       ├── inspection-common/        通用响应、枚举、Swagger
│       ├── inspection-data/          实体、MyBatis Mapper
│       ├── .mvn/
│       ├── mvnw
│       ├── mvnw.cmd
│       └── pom.xml
│
├── algorithms/
│   └── crack-segmentation/
│       └── segman/                   SegMAN-S 裂缝分割服务
│           ├── app.py
│           ├── check_checkpoint.py
│           ├── configs/
│           ├── models/
│           ├── install_gpu.sh
│           └── requirements-base.txt
│
├── robot/
│   └── unitree-go1/                  Unitree Go1 控制代码与 SDK
│
├── database/
│   ├── weather/                      Weather 数据库参考结构
│   │   └── schema.sql
│   └── inspection/                   巡检数据库初始化与 Docker Compose
│       ├── minimal_crack.sql
│       ├── docker-compose.yml
│       └── README.md
│
├── deploy/
│   └── scripts/
│       ├── start-weather-backend.sh
│       ├── start-weather-inference.sh
│       ├── weather-runtime.sh
│       ├── start-inspection-backend.sh
│       └── start-segman.sh
│
├── .runtime/                         开发运行时目录，不提交 Git
│   ├── logs/                         各服务运行日志
│   ├── pids/                         后台进程 PID
│   └── weather-api/config/           Weather 本地运行配置
│
├── docs/                             配置说明与迁移报告
├── metadrive-main/                   MetaDrive 仿真引擎
│
├── dev.sh                            A6000 开发环境一键启动
├── stop.sh                           停止 dev.sh 启动的开发服务
├── .env.example                      本地 Docker Compose 示例配置
├── setup.md                          Windows 配置说明
├── update.txt                        Windows 已有环境更新说明
└── README.md
```

模型权重、运行数据、密码、日志、PID 和本机环境文件不纳入版本管理。

二维检测视频数据：
通过网盘分享的文件：videos.zip
链接: https://pan.baidu.com/s/132KeyEDRmjy7yVc5kzLn1w?pwd=y5fp 提取码: y5fp

YOLO 权重默认放置：

```text
backend/weather-api/models/2Ddetect/best.pt
```

SegMAN checkpoint 默认放置：

```text
algorithms/crack-segmentation/segman/models/best_IoU.crack_iter_36000.pth
```

模型配置和类别表保留在 Git 中。

---

# 系统架构

```mermaid
flowchart LR
    UI[Vue Frontend :5173]

    UI -->|/api/v1| W[Weather FastAPI :8002]
    UI -->|/robot-api → /api| R[Inspection Spring Boot :8081]
    UI -->|/robot-uploads → /uploads| R
    UI -->|/robot-algorithm → /| S[SegMAN-S :5001]

    W --> WD[(Weather MySQL)]
    W --> Y[YOLO Service：端口由 INFERENCE_SERVER_URL 配置]
    W --> M[MetaDrive]

    R --> DB[(Inspection MySQL)]

    Robot[Unitree Go1]
```

当前 Java 服务主要实现：

- 裂缝告警
- 裂缝统计
- 用户管理
- 分割图片结果持久化

当前 Go1 SDK 与控制代码已经进入统一仓库，但 Spring Boot 尚未与真实机器狗完成完整控制链路。

当前前端预留机器狗路线功能。

当：

```text
VITE_ROBOT_ROUTE_API_ENABLED=false
```

时，路线草稿仅保存在浏览器。

---

## 前端开发代理

| 浏览器路径 | 服务 | 转发结果 |
| --- | --- | --- |
| `/api/v1` | Weather FastAPI `:8002` | `/api/v1` |
| `/static` | Weather FastAPI `:8002` | `/static` |
| `/uploads` | Weather FastAPI `:8002` | `/uploads` |
| `/robot-api` | Spring Boot `:8081` | `/api` |
| `/robot-uploads` | Spring Boot `:8081` | `/uploads` |
| `/robot-algorithm` | SegMAN `:5001` | 去掉 `/robot-algorithm` 前缀 |
| `/ws` | Weather FastAPI `:8002` | WebSocket |

这些代理由 Vite 开发服务器提供。

如果默认的 `8002` 被其他项目占用，可在 `backend/weather-api/.env` 设置
`WEATHER_API_PORT=18002`。`dev.sh` 会让 Weather 和前端代理使用该端口。
同时在 `backend/inspection-api/.env` 设置
`WEATHER_AUTH_URL=http://127.0.0.1:18002/api/v1/auth/me`，并重启 Inspection。
单独启动前端时，还需在 `frontend/.env` 设置
`VITE_WEATHER_API_BASE_URL=http://127.0.0.1:18002` 和
`VITE_ROBOT_VIDEO_BASE_URL=http://127.0.0.1:18002`。
启动脚本会校验 Weather API 身份，其他服务占用端口时会报错，状态表显示 `IN USE`。

生产部署时，应由 Nginx 或其他反向代理提供相同路由。

---

# 运行环境

主要依赖：

- Python 3.10
- Node.js 18+
- npm
- JDK 17
- Maven Wrapper
- MySQL 8.0
- NVIDIA CUDA GPU

Weather FastAPI 和 SegMAN 使用不同的 Python 环境。

A6000 当前环境：

```text
Weather FastAPI
└── Conda: weather

Vue Frontend
└── Node/npm 位于 Conda: weather

SegMAN-S
└── Conda: segman

Inspection Spring Boot
└── Java / Maven Wrapper

MySQL
└── A6000 已有 MySQL 服务
```

当前 A6000 主要端口：

| 服务 | 端口 |
| --- | ---: |
| Vue Frontend | 5173 |
| Weather FastAPI | 8002 |
| Inspection Spring Boot | 8081 |
| SegMAN-S | 5001 |
| MySQL | 13306 |
| YOLO 2D inference | `INFERENCE_SERVER_URL` 指定，示例默认 8000、A6000 当前 8010 |

---

# 环境配置

各服务使用自己的 `.env`。

## Weather FastAPI

配置文件：

```text
backend/weather-api/.env
```

首次配置：

```bash
cp backend/weather-api/.env.example backend/weather-api/.env
```

主要配置：

- Weather MySQL
- Redis
- SECRET_KEY
- YOLO 模型
- 推理服务
- 视频流
- 跟踪器

生成 SECRET_KEY：

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

YOLO 推荐配置：

```dotenv
INFERENCE_MODEL_PATH=backend/weather-api/models/2Ddetect/best.pt
INFERENCE_CLASSES_PATH=backend/weather-api/models/2Ddetect/classes.yaml
```

---

## Inspection Spring Boot

配置文件：

```text
backend/inspection-api/.env
```

首次配置：

```bash
cp backend/inspection-api/.env.example backend/inspection-api/.env
```

A6000 当前 MySQL 使用：

```text
127.0.0.1:13306
```

例如：

```dotenv
DB_URL=jdbc:mysql://127.0.0.1:13306/crack?useUnicode=true&characterEncoding=UTF-8&serverTimezone=Asia/Shanghai
DB_USERNAME=实际用户名
DB_PASSWORD=实际密码
```

上传目录与日志目录使用：

```text
APP_UPLOAD_DIR
APP_LOG_DIR
```

---

## SegMAN-S

配置文件：

```text
algorithms/crack-segmentation/segman/.env
```

首次配置：

```bash
cp algorithms/crack-segmentation/segman/.env.example \
   algorithms/crack-segmentation/segman/.env
```

主要配置：

```dotenv
SEGMAN_MODEL_PATH=
SEGMAN_CONFIG_PATH=
SEGMAN_DEVICE=
```

默认设备：

```text
cuda:0
```

默认端口：

```text
5001
```

---

## Frontend

配置文件：

```text
frontend/.env
```

首次配置：

```bash
cp frontend/.env.example frontend/.env
```

机器狗相关服务默认：

```text
Inspection API :8081
SegMAN         :5001
```

A6000 的 `dev.sh` 启动前端时会设置：

```text
VITE_ROBOT_API_BASE_URL=http://127.0.0.1:8081
VITE_ROBOT_ALGORITHM_BASE_URL=http://127.0.0.1:5001
```

---

# A6000 开发环境一键启动

A6000 推荐使用项目根目录：

```text
dev.sh
```

统一启动开发环境。

## 首次设置权限

```bash
chmod +x dev.sh stop.sh
```

检查 Shell 语法：

```bash
bash -n dev.sh stop.sh
```

没有输出表示语法检查通过。

---

## 一键启动

进入项目根目录：

```bash
cd /DATACENTER2/zhengying.xian/workspace/weather
```

执行：

```bash
./dev.sh
```

脚本将依次：

```text
1. 检查 MySQL :13306

2. 启动 Weather YOLO 2D 推理服务（读取 INFERENCE_SERVER_URL）

3. 启动 Weather FastAPI :8002

4. 启动 Inspection Spring Boot :8081

5. 启动 SegMAN-S :5001

6. 启动 Vue Frontend :5173
```

二维推理地址从 `backend/weather-api/.env` 的 `INFERENCE_SERVER_URL` 读取。
本机 HTTP 地址会自动启动 `inference_server.py` 并检查 `/health`；远端地址只检查健康状态，不启动本机副本。
Weather API 的启动脚本会为 `localhost`、`127.0.0.1` 和 `::1` 设置 `NO_PROXY` / `no_proxy`，避免本机推理请求经过代理。

每个服务使用独立进程组运行。`dev.sh` 会等待对应端口实际开始监听后再报告启动成功，默认最多等待 120 秒。如果首次 Maven 构建需要更长时间，可调整：

```bash
DEV_START_TIMEOUT=300 ./dev.sh
```

A6000 已有 MySQL 服务，因此 `dev.sh`：

```text
只检查 13306
```

不会：

```text
启动 Docker
创建 MySQL
删除 MySQL
停止服务器数据库
```

---

## Conda 环境

执行 `dev.sh` 前不需要手动：

```bash
conda activate weather
```

也不需要：

```bash
conda activate segman
```

脚本会直接使用：

```text
/DATACENTER2/zhengying.xian/software/miniconda3/envs/weather/bin/python
```

运行 Weather FastAPI。

仿真工厂也使用此 `weather` Python 环境。首次安装或重建环境后，执行以下命令安装仓库内的 MetaDrive、Panda3D 等依赖，并下载匹配版本的道路、车辆和纹理资源：

```bash
WEATHER_PYTHON=/DATACENTER2/zhengying.xian/software/miniconda3/envs/weather/bin/python \
  bash deploy/scripts/setup-weather-simulation.sh
```

安装清单位于 `backend/weather-api/requirements-simulation.txt`。资源保存在 `metadrive-main/metadrive/assets/`，无需提交到 Git。

SegMAN 使用：

```text
/DATACENTER2/zhengying.xian/software/miniconda3/envs/segman/bin/python
```

Frontend 使用 weather Conda 环境中的：

```text
node
npm
```

因此即使当前终端显示：

```text
(base)
```

也可以直接：

```bash
./dev.sh
```

---

# 防止重复启动

`dev.sh` 会检查：

- PID
- 服务端口

如果服务已经运行：

```text
[SKIP] Weather API already running
```

不会再次创建相同服务。

Inspection Redis 也由 `dev.sh` 管理。它使用独立的
`inspection-redis` Conda 环境、仅监听 `.env` 配置的本机地址，并把持久化文件写到
`.runtime/redis/`。如果配置端口已有可正常 PING 的 Redis，脚本会复用但不接管该进程，
`stop.sh` 也不会停止它。

Inspection Qwen vLLM 同样由 `dev.sh` 管理。脚本直接使用 `inspection-vllm` Conda
环境和本地 Qwen3-8B，固定启用 Hermes 工具调用参数，并等待 `/health` 成功后再启动
Weather API。第一次加载模型通常需要一段时间，可通过
`INSPECTION_LLM_START_TIMEOUT` 调整等待上限，默认 300 秒。

例如再次执行：

```bash
./dev.sh
```

可能看到：

```text
[CHECK] MySQL
[OK] MySQL is running on port 13306

[SKIP] Weather API already running
[SKIP] Inspection API already running
[SKIP] SegMAN already running
[SKIP] Frontend already running
```

---

# 运行状态

启动完成后会输出类似：

```text
Service                Status      Port
---------------------  ----------  --------
MySQL                  RUNNING     13306
Inspection Redis       RUNNING     6379
Inspection vLLM        RUNNING     18080
Weather API            RUNNING     8002
Inspection API         RUNNING     8081
SegMAN                 RUNNING     5001
Frontend               RUNNING     5173
```

也可以手动查看端口：

```bash
ss -ltn | grep -E '13306|6379|18080|8002|8081|5001|5173'
```

---

# 开发运行目录

运行 `dev.sh` 后会自动创建：

```text
.runtime/
├── logs/
├── pids/
├── redis/                              Inspection Redis AOF/RDB 数据
└── weather-api/
    └── config/                        摄像头区域、检测与异常设置
```

该目录仅保存运行时文件，不提交 Git。

`.gitignore` 应包含：

```gitignore
.runtime/
```

---

## 日志

日志位于：

```text
.runtime/logs/
├── weather-inference.log
├── inspection-redis.log
├── inspection-vllm.log
├── weather-api.log
├── inspection-api.log
├── segman.log
└── frontend.log
```

查看 Weather API：

```bash
tail -f .runtime/logs/weather-api.log
```

查看 Inspection Redis：

```bash
tail -f .runtime/logs/inspection-redis.log
```

查看 Inspection Qwen vLLM：

```bash
tail -f .runtime/logs/inspection-vllm.log
```

查看 Weather YOLO 2D 推理服务：

```bash
tail -f .runtime/logs/weather-inference.log
```

查看 Inspection API：

```bash
tail -f .runtime/logs/inspection-api.log
```

查看 SegMAN：

```bash
tail -f .runtime/logs/segman.log
```

查看 Frontend：

```bash
tail -f .runtime/logs/frontend.log
```

---

## PID

后台服务 PID 位于：

```text
.runtime/pids/
├── weather-inference.pid
├── inspection-redis.pid
├── inspection-vllm.pid
├── weather-api.pid
├── inspection-api.pid
├── segman.pid
└── frontend.pid
```

这些 PID 用于判断由 `dev.sh` 启动的服务是否仍在运行。

---

# 一键停止

停止 `dev.sh` 启动的前端、SegMAN、Inspection API、Weather API、Inspection Qwen
vLLM、YOLO 2D 推理服务和 Inspection Redis：

```bash
./stop.sh
```

`stop.sh` 会按启动的相反顺序停止各服务的整个进程组，并兼容旧版 `dev.sh` 创建的父子进程树。脚本先发送 `SIGTERM`，默认等待 10 秒；仍未退出时再发送 `SIGKILL`。可按需要调整等待时间：

```bash
STOP_TIMEOUT=20 ./stop.sh
```

脚本仅会停止由 `.runtime/pids/` 记录且与本项目匹配的进程，会清理无效或陈旧的 PID 文件。A6000 上的 MySQL 由服务器统一管理，`stop.sh` 不会停止 MySQL，也不会停止由其他方式启动、没有项目 PID 文件的 Redis 或 vLLM。

---

# 手动启动方式

如果不使用 `dev.sh`，仍然可以分别启动各服务。

---

## MySQL

### A6000

A6000 使用服务器已有 MySQL：

```text
127.0.0.1:13306
```

检查：

```bash
ss -ltn | grep 13306
```

测试连接：

```bash
mysql \
  -h 127.0.0.1 \
  -P 13306 \
  -u <username> \
  -p
```

A6000 不需要使用本项目 Docker Compose 启动 MySQL。

## Inspection Redis

首次在无 sudo 环境安装独立 Redis：

```bash
/DATACENTER2/zhengying.xian/software/miniconda3/bin/conda create \
  -y -n inspection-redis --override-channels -c conda-forge \
  redis-server=7.2.11
```

安装后由 `./dev.sh` 自动启动。单独前台启动可使用：

```bash
./deploy/scripts/start-inspection-redis.sh
```

默认读取 `backend/weather-api/.env` 的 `INSPECTION_REDIS_*`，为空时继承
`REDIS_HOST/REDIS_PORT`。开发脚本只管理回环地址上的无 ACL/TLS Redis；需要 ACL、TLS
或远程 Redis 时，应由外部服务管理，`dev.sh` 只做连接健康检查。
Redis 服务仍共用一个 6379 端口；原有交通/事件 Key 使用 DB 0，Inspection 工作记忆使用
`INSPECTION_REDIS_DB=1`。

检查连接：

```bash
/DATACENTER2/zhengying.xian/software/miniconda3/envs/inspection-redis/bin/redis-cli \
  -h 127.0.0.1 -p 6379 ping
```

## Inspection Qwen vLLM

安装环境和模型存在时，`./dev.sh` 会自动启动并等待健康检查。单独前台启动仍可使用：

```bash
bash deploy/scripts/start-inspection-vllm.sh \
  /DATACENTER2/zhengying.xian/models/Qwen3-8B
```

启动脚本固定使用 GPU 7、8192 上下文、Hermes 工具调用解析和现有私有 API Key，日志中
不会输出 Key。健康检查：

```bash
curl --noproxy '*' -sS -o /dev/null -w 'HTTP %{http_code}\n' \
  http://127.0.0.1:18080/health
```

## Inspection ChromaDB 与中文 Embedding

步骤四使用进程内 Chroma `PersistentClient`，无需在 `dev.sh` 额外启动服务。安装固定依赖：

```bash
conda activate weather
python -m pip install -r backend/weather-api/requirements.txt
```

本机使用本地 `BAAI/bge-small-zh-v1.5`，不调用外部 embedding API。私有 `.env` 中配置
`INSPECTION_CHROMA_PATH` 和 `INSPECTION_EMBEDDING_MODEL` 的持久化绝对路径；默认
`INSPECTION_EMBEDDING_LOCAL_ONLY=true`。独立真实 Chroma 测试只使用临时目录：

```bash
cd backend/weather-api
PYTHONPATH=. python tests/verify_inspection_chroma.py --run
```

---

### 本地 Docker 环境

如果其他开发机器没有现成 MySQL，可以使用：

```text
database/inspection/docker-compose.yml
```

复制：

```bash
cp .env.example .env
```

配置：

```dotenv
MYSQL_ROOT_PASSWORD=
MYSQL_DATABASE=crack
MYSQL_PORT=3306
COMPOSE_PROJECT_NAME=database
```

启动：

```bash
docker compose \
  -f database/inspection/docker-compose.yml \
  up -d
```

首次创建数据卷时：

```text
minimal_crack.sql
```

会初始化：

```text
alarm
crack_type
sys_user
```

已有数据卷不会自动重新导入初始化 SQL。

不要随意执行：

```bash
docker compose down -v
```

否则可能删除数据库数据。

---

# Weather FastAPI

手动启动：

```bash
./deploy/scripts/start-weather-backend.sh
```

默认：

```text
http://127.0.0.1:8002
```

Swagger：

```text
http://127.0.0.1:8002/docs
```

---

# YOLO 独立推理服务

`dev.sh` 会自动启动本机 YOLO 2D 推理服务，`stop.sh` 会在 Weather API 停止后关闭它。
服务使用 Weather Conda 环境、已有模型配置和独立的日志/PID 文件。

需要单独启动时，在项目根目录运行：

```bash
WEATHER_PYTHON=/DATACENTER2/zhengying.xian/software/miniconda3/envs/weather/bin/python \
  ./deploy/scripts/start-weather-inference.sh
```

端口从 `backend/weather-api/.env` 读取，例如：

```text
INFERENCE_SERVER_URL=http://127.0.0.1:8010
```

未设置时使用 `http://127.0.0.1:8000`。推理模型在首次检测请求时加载；`/health` 的 `not_loaded` 表示服务可达且权重文件存在，实际推理后变为 `ok`。

MonoDINO 客户端默认：

```text
8003
```

MonoDINO 3D 服务不在本次一键启停范围内，仍需单独部署服务端。

---

# Inspection Spring Boot

手动启动：

```bash
./deploy/scripts/start-inspection-backend.sh
```

脚本会进入：

```text
backend/inspection-api
```

先执行：

```bash
./mvnw -pl inspection-main -am package -DskipTests
```

然后：

```bash
java -jar inspection-main/target/inspection-main-1.0.jar
```

默认端口：

```text
8081
```

主要接口包括：

```text
GET  /api/getCountDetails

GET  /api/getCrackTrend

GET  /api/getCenterCrackNum

GET  /api/getAlarms

POST /api/alarms/{id}/handle

POST /api/save_segmented_image
```

---

# SegMAN-S

手动启动：

```bash
./deploy/scripts/start-segman.sh
```

脚本会先执行：

```bash
python check_checkpoint.py
```

确认模型权重。

随后执行：

```bash
python app.py
```

默认端口：

```text
5001
```

接口：

```text
GET  /health

POST /upload_image

POST /upload_batch

POST /upload_video
```

实际推理需要 CUDA 环境。

---

# Vue Frontend

前端位于：

```text
frontend/
```

首次安装依赖：

```bash
cd frontend
npm install
```

A6000 手动运行时，原启动方式为：

```bash
source /DATACENTER2/zhengying.xian/software/miniconda3/etc/profile.d/conda.sh

conda activate weather

cd /DATACENTER2/zhengying.xian/workspace/weather/frontend

VITE_ROBOT_API_BASE_URL=http://127.0.0.1:8081 \
VITE_ROBOT_ALGORITHM_BASE_URL=http://127.0.0.1:5001 \
npm run dev \
  -- \
  --host 0.0.0.0 \
  --port 5173 \
  --strictPort
```

正常启动后 Vite 会显示：

```text
Local:   http://localhost:5173/
Network: http://<server-ip>:5173/
```

使用 `dev.sh` 时无需手动执行上述命令。

---

# 数据库初始化

Weather 原有数据库仍为 `metaweb`。

首次初始化 Weather 数据库：

```bash
cd backend/weather-api
```

执行：

```bash
python -m scripts.admin.create_db
python -m scripts.admin.init_admin
```

然后：

```bash
cd ../..
```

数据库与默认管理员的详细说明见：

```text
setup.md
```

---

# 验证

## Frontend

```bash
cd frontend
npm run build
```

---

## Weather FastAPI

```bash
cd backend/weather-api
```

语法检查：

```bash
python -m compileall -q app tests tools *.py
```

测试：

```bash
python -m unittest discover -s tests -v
```

应用加载：

```bash
python -c "from app.main import app; print(app.title)"
```

---

## Inspection Spring Boot

```bash
cd backend/inspection-api
```

执行：

```bash
./mvnw clean package -DskipTests
```

---

## SegMAN

```bash
cd algorithms/crack-segmentation/segman
```

执行：

```bash
python -m py_compile \
  app.py \
  check_checkpoint.py \
  configs/segman_s_omi30k.py
```

检查 checkpoint：

```bash
python check_checkpoint.py
```

---

## Shell 脚本

检查：

```bash
bash -n dev.sh stop.sh
```

以及：

```bash
bash -n deploy/scripts/*.sh
```

无输出表示 Shell 语法正确。

---

# 当前系统状态

当前仓库已经完成：

```text
统一 Vue Frontend
        ✅
        │
        ├── Weather FastAPI
        │       ✅
        │
        ├── Inspection Spring Boot
        │       ✅
        │
        └── SegMAN-S
                ✅
```

机器狗相关代码已经统一进入：

```text
weather/
```

包括：

```text
机器狗巡检 UI
        ↓
frontend/

机器狗业务后端
        ↓
backend/inspection-api/

裂缝分割
        ↓
algorithms/crack-segmentation/segman/

巡检数据库
        ↓
database/inspection/

Unitree Go1
        ↓
robot/unitree-go1/
```

当前系统采用：

```text
一个 Git 仓库
+
多个独立运行服务
```

而不是将：

```text
FastAPI
Spring Boot
SegMAN
```

强行合并成单个进程。

后续主要工作包括：

- Spring Boot 与 Go1 真机通信
- 机器狗巡检任务下发
- 机器狗图像采集
- 裂缝自动分割
- 巡检结果自动保存
- 裂缝告警与前端展示
- 完整巡检业务闭环

完整迁移来源、目录清单、路径检查和验证记录见：

```text
docs/integration-report.md
```

## 机器狗实时视频与模拟巡检（2026-10-13 增量）

现有巡检页面新增统一摄像头切换、明确标记的 DEMO 视频、实时 SegMAN 原始/掩码/叠加显示，以及 Spring Boot 路线持久化与 SIMULATION 任务。真实运动控制保持禁用。

配置、非破坏性 SQL migration、新 API 示例、现有 dev.sh 启动方式、GPU 验收脚本和 Pi 视频桥接部署见 [机器狗视频与模拟巡检说明](docs/robot-patrol-realtime.md)。已有前端 `.env` 若设置 `VITE_ROBOT_ROUTE_API_ENABLED=false`，启用后端路线与模拟时需改为 `true`。
