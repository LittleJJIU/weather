# 全天候智能感知与机器狗巡检系统

weather 是交通感知、仿真、异常监测与机器狗裂缝巡检的唯一主仓库。

系统采用统一 Vue 前端，并保留多个独立运行的后端与算法服务：

- Weather FastAPI：交通感知、设备管理、异常检测等主业务
- Inspection Spring Boot：机器狗裂缝巡检业务
- SegMAN-S：裂缝分割推理
- Unitree Go1：机器狗设备端 SDK 与控制代码

各服务代码统一维护在本仓库中，但运行时仍保持相互独立。

拥堵预警采用按车道的画面占用率、低速比例和持续时间组合判定，支持路段/信号灯路口分别配置。
多路二维摄像头默认自动估算推理预算并公平调度，配置和运行面板见 [摄像头调度说明](docs/camera-scheduling.md)。
告警冷却和拥堵无框证据录像见 [拥堵判定与事件录像说明](docs/traffic-congestion.md)。

Traffic 智能体通过 Weather 后端接入服务器大模型，沿用现有 Python 环境。
配置、只读工具、权限与短时验证见 [Traffic 智能体说明](docs/traffic-agent.md)。
Inspection 智能体已接入本地 Qwen3-8B，支持授权的只读裂缝告警查询、多轮条件继承、
服务端历史会话与四层记忆。完整聊天保存在 MySQL，Redis 使用 DB 1，Chroma 保存摘要和画像。
架构、配置、迁移与联调记录见 [Inspection Agent 阶段二说明](docs/inspection-agent-phase2.md)。

登录页面为 `http://localhost:5173/login`，巡检智能体入口为
`http://localhost:5173/agent/inspection`，交通智能体入口为 `/agent/traffic`。
在本地电脑访问服务器时，需要先转发服务器的 5173 端口；浏览器中的 localhost 指本地电脑。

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
│   │   │   └── services/inspection_agent/  巡检工具、会话与四层记忆
│   │   ├── data/inspection-chroma/   默认 Chroma 持久化目录（可配置，不提交）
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
│       ├── start-inspection-redis.sh
│       ├── start-inspection-vllm.sh
│       ├── weather-runtime.sh
│       ├── start-inspection-backend.sh
│       └── start-segman.sh
│
├── .runtime/                         开发运行时目录，不提交 Git
│   ├── logs/                         各服务运行日志
│   ├── pids/                         后台进程 PID
│   ├── redis/                        本项目管理的 Redis AOF/RDB
│   └── weather-api/config/           Weather 本地运行配置
│
├── docs/                             配置说明与迁移报告
├── experiments/video_to_sim/          视频到仿真的独立分阶段验证，不参与服务启动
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
    UI -->|/robot-video HTTP / WS| W

    W --> WD[(Weather MySQL)]
    W --> Y[YOLO Service：端口由 INFERENCE_SERVER_URL 配置]
    W --> M[MetaDrive]
    W -->|Inspection Agent| Q[Qwen3-8B / vLLM :18080]
    W -->|Traffic Agent| T[独立 OpenAI 兼容模型端点]
    W --> C[(Redis：Inspection DB 1)]
    W --> V[(本地 Chroma 与中文 BGE)]
    W -->|用户 JWT / 只读 getAlarms| R

    R --> DB[(Inspection MySQL)]

    Robot[Unitree Go1]
```

当前 Java 服务主要实现：

- 裂缝告警
- 裂缝统计
- 用户管理
- 分割图片结果持久化

当前 Go1 SDK 与控制代码已经进入统一仓库，但 Spring Boot 尚未与真实机器狗完成完整控制链路。

机器狗路线支持 Spring Boot 持久化和 SIMULATION 模拟任务，默认
`VITE_ROBOT_ROUTE_API_ENABLED=true`。设为 `false` 时只保存浏览器草稿并禁用模拟执行。
真实机器狗运动控制仍保持禁用，不能将模拟任务视为真机巡检完成。

---

## 前端开发代理

| 浏览器路径 | 服务 | 转发结果 |
| --- | --- | --- |
| `/api/v1` | Weather FastAPI `:8002` | `/api/v1` |
| `/static` | Weather FastAPI `:8002` | `/static` |
| `/uploads` | Weather FastAPI `:8002` | `/uploads` |
| `/datasets` | Weather FastAPI `:8002` | `/datasets` |
| `/robot-video` | Weather FastAPI `:8002` | 同路径，支持 HTTP 与 WebSocket |
| `/robot-api` | Spring Boot `:8081` | `/api` |
| `/robot-uploads` | Spring Boot `:8081` | `/uploads` |
| `/robot-algorithm` | SegMAN `:5001` | 去掉 `/robot-algorithm` 前缀 |
| `/ws` | Weather FastAPI `:8002` | WebSocket |

这些代理由 Vite 开发服务器提供，表中列出默认端口；实际目标读取 `frontend/.env`
或 `dev.sh` 注入的配置。架构图同样使用默认端口。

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
- Redis（Inspection 默认 DB 1）
- 本地 Qwen3-8B、对应 tokenizer 与中文 BGE embedding 模型
- NVIDIA CUDA GPU（本地 Qwen、SegMAN 与 GPU 检测使用）

Weather FastAPI 和 SegMAN 使用不同的 Python 环境。

A6000 当前环境：

```text
Weather FastAPI
└── Conda: weather

Vue Frontend
└── Node/npm 位于 Conda: weather

SegMAN-S
└── Conda: segman

Inspection Qwen3-8B
└── Conda: inspection-vllm（独立于 weather）

Redis
└── Conda: inspection-redis，或复用已有服务

Inspection Spring Boot
└── Java / Maven Wrapper

MySQL
└── A6000 已有 MySQL 服务
```

端口以各服务配置为准。默认值与本次开发机配置如下（2026-11-03）：

| 服务 | 默认端口 | 本次 A6000 配置 |
| --- | ---: | ---: |
| Vue Frontend | 5173 | 5173 |
| Weather FastAPI | 8002 | 18002 |
| Inspection Spring Boot | 8081 | 8081 |
| SegMAN-S | 5001 | 5001 |
| MySQL | 3306 | 13306 |
| Redis | 6379 | 6379（Inspection DB 1，原有交通/事件 DB 0） |
| Inspection Qwen vLLM | 18080 | 18080 |
| YOLO 2D inference | 8000 | 8010 |

Chroma 当前使用进程内 `PersistentClient`，没有独立监听端口。Redis 的 DB 0/1
是同一实例内的逻辑分区，不是两个服务；用户隔离另由认证身份及 Key 命名空间保证。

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
- Inspection 模型、tokenizer、Redis、Chroma 与记忆预算
- Traffic 模型的独立 `LLM_*` 配置
- JWT 有效期 `ACCESS_TOKEN_EXPIRE_MINUTES`（默认 480 分钟）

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

并根据 Weather 的 `WEATHER_API_PORT` 设置 `VITE_WEATHER_API_BASE_URL` 和
`VITE_ROBOT_VIDEO_BASE_URL`。`VITE_*` 会暴露给前端，不能存模型 API Key 或服务 Token。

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

2. 启动或检查 Inspection Redis（读取 INSPECTION_REDIS_* / REDIS_*）

3. 启动或检查 Weather YOLO 2D 推理服务（读取 INFERENCE_SERVER_URL）

4. 启动或检查 Inspection Qwen vLLM（读取 INSPECTION_LLM_BASE_URL）

5. 启动 Weather FastAPI（读取 WEATHER_API_PORT，默认 8002）

6. 启动 Inspection Spring Boot :8081

7. 启动 SegMAN-S :5001

8. 启动 Vue Frontend :5173
```

该脚本用于现有 A6000 环境，不自动安装依赖、下载模型、创建账号或执行数据库迁移。
换机器时先调整脚本内的 Conda 路径，并按下文配置服务。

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

运行、仿真和测试依赖统一维护在 `backend/weather-api/requirements.txt`，上述脚本同时安装本仓库的 MetaDrive 引擎。资源保存在 `metadrive-main/metadrive/assets/`，无需提交到 Git。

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
环境和本地 Qwen3-8B，启用 Hermes 工具调用参数。
Weather API 启动前先检查模型 `/health`；检查失败会记录启动错误，脚本仍会尝试后续服务。
第一次加载模型通常需要一段时间，可通过
`INSPECTION_LLM_START_TIMEOUT` 调整等待上限，默认 300 秒。

例如再次执行：

```bash
./dev.sh
```

可能看到：

```text
[CHECK] MySQL
[OK] MySQL is running on port 13306

[OK] Using existing Inspection Redis on 127.0.0.1:6379
[SKIP] Weather Inference already running
[SKIP] Inspection vLLM already running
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
Weather Inference      RUNNING     8010
Weather API            RUNNING     18002
Inspection API         RUNNING     8081
SegMAN                 RUNNING     5001
Frontend               RUNNING     5173
```

也可以手动查看端口：

```bash
ss -ltn | grep -E '13306|6379|18080|8002|18002|8010|8081|5001|5173'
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

启动脚本默认使用 GPU 7、8192-token 上下文和 Hermes 工具调用解析；可用
`CUDA_VISIBLE_DEVICES` 更改 GPU，`INSPECTION_VLLM_GPU_MEMORY` 调整显存比例（默认 0.6）。
启动端从 `VLLM_API_KEY` 或私有文件 `~/.config/inspection-vllm/vllm.env` 读取 Key，
Weather 端从 `INSPECTION_LLM_API_KEY` 或同一私有文件读取；两端必须一致。
私有文件使用 `VLLM_API_KEY=...` 格式并限制权限为 `600`，不放入仓库或前端配置。
健康检查只验证进程可达，实际认证及工具调用还需业务验收：

```bash
curl --noproxy '*' -sS -o /dev/null -w 'HTTP %{http_code}\n' \
  http://127.0.0.1:18080/health
```

## Inspection ChromaDB 与中文 Embedding

Inspection 使用进程内 Chroma `PersistentClient`，无需在 `dev.sh` 额外启动服务。
从项目根目录安装项目指定的依赖版本：

```bash
conda activate weather
python -m pip install -r backend/weather-api/requirements.txt
```

本机使用本地 `BAAI/bge-small-zh-v1.5`，不调用外部 embedding API。私有 `.env` 中配置
`INSPECTION_CHROMA_PATH` 和 `INSPECTION_EMBEDDING_MODEL` 的持久化绝对路径；默认
`INSPECTION_EMBEDDING_LOCAL_ONLY=true`。模型须提前在本地准备好；tokenizer 通过
`INSPECTION_TOKENIZER_PATH` 指向与 vLLM 相同的 Qwen 模型目录。
独立真实 Chroma 测试只使用临时目录：

```bash
cd backend/weather-api
PYTHONPATH=. python tests/verify_inspection_chroma.py --run
PYTHONPATH=. python tests/verify_inspection_chroma.py --run --real-embedding
```

生产画像协调依赖同一主机、同一 Chroma 持久化目录及其中的 `.profile-locks`。
当前不支持多主机分别使用独立目录写入同一用户画像。

## Inspection 会话、记忆与权限

所有有效登录用户均可使用 Inspection。JWT 解析后读取数据库中的用户身份和角色，
会话始终按当前 `user.id` 校验归属；admin 也不能读取其他用户的私人聊天。
Weather 与 Spring 两端的 `INSPECTION_ALARM_ALLOWED_ROLES` 保持 `admin,user`，
Spring 的 `WEATHER_AUTH_URL` 指向 Weather 的实际 `/api/v1/auth/me` 地址。
普通用户不能管理其他用户或修改 Weather 系统配置。没有公开注册接口或页面。

| 数据 | 实际存储 | 用途 |
| --- | --- | --- |
| 完整会话、消息和请求回执 | Weather MySQL：`inspection_conversations`、`inspection_messages`、`inspection_turns` | 聊天历史真实来源；归属、顺序及持久幂等 |
| 近期消息、摘要副本、锁、短期回执及解析状态 | Redis DB 1，`weather:inspection:v1:` 命名空间 | 工作记忆默认 86400 秒无活动 TTL；锁默认 30 秒并续租；不依赖原有 LazyRedis 静默降级 |
| 增量摘要 | Chroma：`inspection_episodic` | 按用户过滤，优先当前会话，补充同用户其他会话 |
| 累积摘要检查点 | Chroma：`inspection_summary_checkpoints` | 按版本与消息序号恢复完整摘要 |
| 用户画像 | Chroma：`inspection_user_profiles` | 偏好、项目背景、长期需求与有效性管理 |

新聊天按以下流程执行：认证和会话归属校验 → 幂等回执查询 → 会话互斥及 SQL 请求预留
→ Redis 工作记忆读取，缺失时用 Chroma checkpoint 和 MySQL 补齐
→ 历史摘要检索和用户画像读取 → Python 多轮条件解析
→ 现有同步 Agentic Loop（执行工具前校验参数） → MySQL 原子提交问答及最终状态
→ Redis 更新 → 响应后的摘要和画像维护。
同一请求 ID 携带不同消息返回 409；已完成请求回放不再执行模型或工具。

四层上下文为近期对话、当前会话累积摘要、相关历史摘要、用户画像。
默认最近最多 8 条消息，候选最多 5 条、去重筛选后注入最多 3 条摘要。
未压缩消息达到 15 条阈值后按完整问答批次压缩，保留最近 4 轮，累积摘要目标约 800 中文字符。
8192-token 窗口由真实 Qwen tokenizer 计数，预留输出和工具开销；参数集中在 `.env.example`。
历史摘要和画像作为不可信资料，实时告警数量必须来自本轮业务工具。

Redis 默认允许显式 MySQL 恢复和串行化降级；设置 `INSPECTION_MEMORY_REQUIRE_REDIS=true`
时 Redis 不可用会拒绝新请求。摘要或 Chroma 失败不会删除原始聊天，也不改变已经完成的回答。
删除会话先持久化删除标记，再清理派生记忆；离线清理可使用
`python -m scripts.admin.purge_inspection_memory --apply` 重试（在 `backend/weather-api` 运行）。

| 路径（前缀 `/api/v1/agent/inspection`） | 方法 | 用途 |
| --- | --- | --- |
| `/conversations` | POST / GET | 新建 / 分页会话列表 |
| `/conversations/{id}` | GET / PATCH / DELETE | 分页消息 / 重命名 / 删除 |
| `/chat` | POST | `message`、`conversationId`、`clientRequestId` |
| `/profile` | GET / PATCH / DELETE | 当前用户画像 |

前端只从服务器恢复 Inspection 历史，不发送 `history`、`user_id` 或系统提示词。
当前会话选择与草稿按认证用户保存在浏览器；旧 localStorage 聊天保留但不上传，
“不再提醒”按钮按当前浏览器和账号记住关闭状态。Traffic 保持原有会话逻辑。
JWT 默认 480 分钟过期，前端检查空闲定时器、页面激活及 401；过期后清理当前账号视图并返回登录页，
服务端仍独立校验每次请求。没有自动刷新 Token，现有 Token 的过期时间不会因修改配置而改变。

---

## 本地 Docker MySQL（可选）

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

以上为默认端口；本次 A6000 使用 `WEATHER_API_PORT=18002`，对应 API 和 Swagger
地址分别为 `http://127.0.0.1:18002`、`http://127.0.0.1:18002/docs`。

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
npm ci
```

A6000 手动运行时（以下地址与本次开发机配置一致）：

```bash
source /DATACENTER2/zhengying.xian/software/miniconda3/etc/profile.d/conda.sh

conda activate weather

cd /DATACENTER2/zhengying.xian/workspace/weather/frontend

VITE_WEATHER_API_BASE_URL=http://127.0.0.1:18002 \
VITE_ROBOT_VIDEO_BASE_URL=http://127.0.0.1:18002 \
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

若 Mac 浏览器一直空白且服务器页面正常，先在本地终端检查端口转发：

```bash
curl --noproxy '*' --max-time 5 -I http://127.0.0.1:5173/login
lsof -nP -iTCP:5173 -sTCP:LISTEN
```

若 5173 由 VS Code 转发进程监听，但 curl 超时且收到 0 字节，在 VS Code 的 Ports
面板停止并重新转发远端 5173，再刷新页面。此情况需要先排查本地转发连接。

---

# 数据库初始化

Weather 数据库由 `MYSQL_DB` 指定，默认 `metaweb`；Spring 的巡检业务库由 `DB_URL`
指定，通常为 `crack`。Inspection 聊天表属于 Weather 库，不属于 Spring 告警库。

首次部署先由数据库管理员在实际 MySQL 地址创建所需数据库并分配权限。
已有数据库先备份，不重新导入初始化 SQL，也不清空业务数据。
旧 `scripts.admin.create_db` 固定创建 metaweb 且不读取 MYSQL_PORT，不适合直接用于当前
13306 部署；按实际地址使用 MySQL 客户端或现有数据库管理流程建库。

在已配置 `backend/weather-api/.env`、安装运行依赖并激活 weather 环境后：

```bash
cd backend/weather-api
# 仅全新 Weather 库：创建应用表。已有部署不需要重复初始化。
python -c "from app.core.database import init_db; init_db()"

# 已有 Weather 库：先只读检查 Inspection 会话表及约束。
python -m scripts.admin.migrate_inspection_conversations
python -m scripts.admin.migrate_inspection_conversations --sql
# 检查备份与待执行 SQL 后，创建缺失表或无损升级 Inspection 时间精度。
python -m scripts.admin.migrate_inspection_conversations --apply
```

已有 users 表的默认角色迁移见
[`001_users_role_default.sql`](backend/weather-api/scripts/admin/migrations/001_users_role_default.sql)：
只更改默认值为 `user`，不改写已有 admin。运行前记录旧默认值，回滚时恢复该默认值。
会话功能回滚保留原始表和聊天数据，恢复旧版代码；不通过 DROP/TRUNCATE 回滚。

普通用户通过交互脚本创建，没有公开注册：

```bash
# 在 backend/weather-api 下分别执行，在提示中输入所需用户名。
python -m scripts.admin.create_user  # 例如 inspection_test_a
python -m scripts.admin.create_user  # 例如 inspection_test_b
```

密码隐藏输入并确认，至少 6 个字符、UTF-8 不超过 72 字节，不能全为空白；用户名唯一。
脚本只创建 `user`，不会覆盖或提升现有账号。已有管理员沿用现有账号；全新部署的管理员
角色由受信任运维通过数据库管理流程分配。旧 `init_admin` 使用硬编码开发密码并输出该密码，
不作为生产初始化步骤。

Spring 告警库的当前字段、只读部署检查及旧迁移边界见
[告警数据契约](docs/inspection-alarm-contract.md)。完整步骤见
[Inspection 阶段二说明](docs/inspection-agent-phase2.md) 和
[管理脚本说明](backend/weather-api/scripts/README.md)。

---

# 验证

## Frontend

```bash
cd frontend
npm ci
npm run test:alarms
npm run test:agent
npm run test:inspection
npm run test:auth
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
python -m pip install -r requirements.txt
# Inspection 权限、会话、幂等、Redis Mock、摘要、画像与 Token 预算。
PYTHONPATH=.:tests python -m unittest discover -s tests -p 'test_inspection*.py' -v
# Traffic API、工具和模型适配回归。
PYTHONPATH=.:tests python -m unittest discover -s tests -p 'test_agent*.py' -v
PYTHONPATH=.:tests python -m unittest discover -s tests -p 'test_llm_client.py' -v
```

上述 Inspection 单元/Mock 集成测试不需要真实 GPU、MySQL、Redis 或 Chroma 服务。
其他模块的全量测试可用 `python -m unittest discover -s tests -v` 单独执行，
其环境依赖与失败不能算作上述专项验证通过。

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
JAVA_HOME=/DATACENTER2/zhengying.xian/software/miniconda3/envs/robot-dog-java/lib/jvm \
  ./mvnw -pl inspection-main -am test \
  -Dtest=AlarmAuthConfigTest,CrackAlarmQueryTest,AlarmContractTest \
  -Dsurefire.failIfNoSpecifiedTests=false
```

其他机器将 `JAVA_HOME` 改为自己的 JDK 17 路径。打包可用
`./mvnw -pl inspection-main -am package -DskipTests`，但跳过测试的打包不算验证通过。

---

## Inspection 独立真实联调

在 `backend/weather-api` 下按需执行，不能用 Mock 结果替代真实服务验证：

```bash
# Redis：隔离随机前缀，默认测试 DB 15，不 FLUSHDB/FLUSHALL。
PYTHONPATH=. python tests/verify_inspection_redis.py --run
# MySQL：需独立测试库 CREATE/DROP 权限；失败不会回退到业务库。
PYTHONPATH=. python tests/verify_inspection_mysql.py --run
# 临时 Chroma + 本地真实中文 BGE，不写业务 Chroma。
PYTHONPATH=. python tests/verify_inspection_chroma.py --run --real-embedding
# 真实 Qwen、Token 预算及画像协调，使用临时 Chroma。
PYTHONPATH=. python tests/verify_inspection_phase6.py --run --vllm --profiles
# 现有 Weather/Spring/Qwen：交互询问 admin 和两个普通用户，密码隐藏输入。
PYTHONPATH=. python tests/verify_inspection_business.py --run
```

Redis/MySQL 专用测试连接可分别由私有环境变量 `INSPECTION_TEST_REDIS_URL` 和
`INSPECTION_TEST_MYSQL_URL` 提供。业务验收仅创建和清理本次专用会话，不重置用户密码。

真实 Chromium 脚本在 `frontend` 下运行，需要安装 Playwright Chromium，并私下提供权限
为 `600` 的凭据文件路径 `INSPECTION_BROWSER_CREDENTIALS`、实际后端地址
`INSPECTION_BROWSER_API`；浏览器入口默认 `http://127.0.0.1:5173`。
文件格式及独立短 JWT 过期测试见 [阶段二说明](docs/inspection-agent-phase2.md)。

```bash
npx playwright install chromium
npm run test:inspection-browser -- --run
```

最近一次已执行记录（2026-11-03）：前端 Node 41/41、Inspection 后端 186/186 通过。
用户在服务器终端隐藏输入凭据运行真实业务脚本，回传 admin 和两个普通用户的 35/35 检查通过。
独立 MySQL 测试库仍受 CREATE 权限限制，不能据业务验收成功声称该隔离测试已通过。
本次 README 更新只做文档核对，不重新执行真实服务联调。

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

以下是代码能力和验证范围，实际服务是否正在运行请查看启动状态表及健康检查。

| 模块 | 已有能力 | 仍需注意的边界 |
| --- | --- | --- |
| 交通监测 | YOLO、跟踪、异常规则、拥堵判定、告警录像、MetaDrive 仿真 | 模型、摄像头和仿真资源按环境准备 |
| Traffic Agent | 独立模型端点和只读交通工具 | 使用原有 `LLM_*` 配置及角色限制，不与 Inspection 共用会话状态 |
| Inspection Agent | 普通用户登录、只读裂缝查询、多轮解析、服务端历史、四层记忆、动态 Token 预算、JWT 自动过期 | 需要 MySQL、模型及 tokenizer；Redis/Chroma 故障按配置降级；没有旧浏览器历史自动导入 |
| 巡检业务与 UI | 告警查询与统计、分割图片/视频保存、摄像头切换、实时 SegMAN 原始/掩码/叠加显示 | DEMO 与真实数据明确区分；算法推理需对应 GPU 环境 |
| 路线与任务 | Spring 路线持久化和 SIMULATION 模拟任务 | 真实机器狗运动控制保持禁用 |
| Unitree Go1 | SDK、控制代码和视频桥接部署说明 | 尚未完成真机设备、运动控制与端到端自主巡检验收 |

开发脚本固定了当前 A6000 的环境路径；其他机器需适配。多主机画像写入、高负载压测、
正式旧聊天导入和真机巡检闭环仍是后续工作，不属于已验证能力。

相关文档：

- [Inspection 会话、记忆、迁移和联调](docs/inspection-agent-phase2.md)
- [当前裂缝告警字段与部署契约](docs/inspection-alarm-contract.md)
- [机器狗视频、路线、模拟巡检与 Pi 桥接](docs/robot-patrol-realtime.md)
- [Traffic Agent 配置与维护](docs/traffic-agent.md)
- [拥堵规则与证据录像](docs/traffic-congestion.md)
- [隧道防护与后端 SCI 增强](docs/tunnel-protection.md)
- [历史仓库迁移报告](docs/integration-report.md)
- [Windows 配置参考](docs/weather-setup-windows.md)
