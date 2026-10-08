# 全天候智能感知与机器狗巡检系统

weather 是交通感知、仿真、异常监测与机器狗裂缝巡检的唯一主仓库。统一 Vue 前端连接独立的 FastAPI、Spring Boot 和 SegMAN 服务。机器狗设备端 SDK 与控制代码也保存在本仓库。

## 项目结构

```text
weather/
├── frontend/                         Vue 3 + TypeScript，交通监测和机器狗巡检 UI
├── backend/
│   ├── weather-api/                  FastAPI、YOLO 推理入口、交通数据库脚本和测试
│   │   ├── app/                      主服务入口 app/main.py
│   │   ├── models/2Ddetect/           类别配置、校验值与本地 YOLO 权重
│   │   ├── static/、uploads/         原有媒体与上传目录
│   │   ├── tests/、tools/
│   │   ├── run_server.py
│   │   ├── inference_server.py       独立的可选 YOLO 服务，默认 8000
│   │   └── requirements.txt
│   └── inspection-api/               Spring Boot 巡检业务服务
│       ├── inspection-main/          Controller、Service、启动模块
│       ├── inspection-common/        通用响应、枚举、Swagger
│       ├── inspection-data/          实体、MyBatis Mapper
│       ├── .mvn/、mvnw、mvnw.cmd
│       └── pom.xml
├── algorithms/crack-segmentation/segman/
│   ├── app.py、check_checkpoint.py    独立 SegMAN-S 服务与权重检查
│   ├── configs/、models/
│   └── install_gpu.sh、requirements-base.txt
├── robot/unitree-go1/                 Go1 控制、Camera/legged/ultrasonic SDK
├── database/inspection/               巡检 MySQL Compose 与 minimal_crack.sql
├── deploy/scripts/                    三个独立服务的统一启动入口
├── docs/                              Windows 配置说明与迁移报告
├── metadrive-main/                     原有 MetaDrive 仿真引擎源码
├── .env.example                       Compose 示例配置
├── setup.md、update.txt                原有 weather 配置指南（已更新路径）
└── README.md
```

模型权重、运行数据、密码和本机环境文件不纳入版本管理。YOLO 权重放在
`backend/weather-api/models/2Ddetect/best.pt`，SegMAN checkpoint 放在
`algorithms/crack-segmentation/segman/models/best_IoU.crack_iter_36000.pth`；
模型配置和类别表保留在 Git 中。本机迁移时已有权重仍保留，其他环境需自行配置。

## 系统架构

```mermaid
flowchart LR
    UI[Vue Frontend :5173]
    UI -->|/api/v1、/static、/uploads、/ws| W[Weather FastAPI :8002]
    UI -->|/robot-api → /api| R[Inspection Spring Boot :8081]
    UI -->|/robot-uploads → /uploads| R
    UI -->|/robot-algorithm → /| S[SegMAN-S :5001]
    W --> WD[(MySQL metaweb)]
    W --> Y[可选 YOLO 服务 :8000]
    W --> M[MetaDrive]
    R --> DB[(MySQL crack :3306)]
    Robot[Unitree Go1 SDK 与控制代码]
```

当前 Java 服务实现的是告警、统计、用户与图片持久化，尚未实现前端预留的机器狗路线下发接口。
Go1 控制代码独立保留，不表示 Spring Boot 已经连接真实设备。
`VITE_ROBOT_ROUTE_API_ENABLED=false` 时路线草稿仅保存在浏览器。

| 浏览器路径 | 默认服务 | 转发后路径 |
| --- | --- | --- |
| /api/v1 | FastAPI :8002 | /api/v1 |
| /robot-api | Spring Boot :8081 | /api |
| /robot-uploads | Spring Boot :8081 | /uploads |
| /robot-algorithm | SegMAN :5001 | 去掉 /robot-algorithm 前缀 |

这些是 Vite 开发代理；生产环境也应由反向代理提供同样的路由，Vite 构建产物本身不提供代理。

## 环境与配置

使用 Node.js 18+、npm、JDK 17、Maven Wrapper、Python 3.10、MySQL 8.0。
SegMAN 需要 NVIDIA CUDA GPU，依赖版本和安装方法见其 [README](algorithms/crack-segmentation/segman/README.md)；
weather 与 SegMAN 应使用各自的 Python 环境。MetaDrive、Redis、MonoDINO 与 RTSP 工具按需启用，
原有 Windows 流程见 [配置说明](docs/weather-setup-windows.md) 和 [setup.md](setup.md)。

首次启动前分别复制示例文件；已有 .env 请保留并按需更新：

```bash
cp .env.example .env
cp backend/weather-api/.env.example backend/weather-api/.env
cp backend/inspection-api/.env.example backend/inspection-api/.env
cp algorithms/crack-segmentation/segman/.env.example algorithms/crack-segmentation/segman/.env
cp frontend/.env.example frontend/.env
```

- 根 .env：为 Compose 设置 MYSQL_ROOT_PASSWORD；MYSQL_DATABASE 保持 crack。
- weather-api/.env：配置 metaweb 数据库与 SECRET_KEY。用
  `python -c "import secrets; print(secrets.token_hex(32))"` 生成本地密钥。
  INFERENCE_MODEL_PATH 与 INFERENCE_CLASSES_PATH 相对仓库根目录解析；
  旧的 backend/models/... 本机配置与本仓库旧 backend 下的绝对模型路径仍兼容，
  推荐更新到 backend/weather-api/models/...。
- inspection-api/.env：设置 DB_URL、DB_USERNAME、DB_PASSWORD；与 MySQL 保持一致。
  APP_UPLOAD_DIR、APP_LOG_DIR 相对该服务目录解析。
- SegMAN .env：设置 SEGMAN_MODEL_PATH、SEGMAN_CONFIG_PATH、SEGMAN_DEVICE。
  相对模型/配置路径相对 SegMAN 服务目录解析；默认 cuda:0，端口 5001。
  checkpoint 检查也读取 SEGMAN_MODEL_PATH。
- frontend/.env：本地代理默认 8081/5001，设备地址可留空。

示例文件只包含空密码、本地地址和相对路径。三个 Bash 启动脚本通过自身位置定位仓库，
加载对应服务的 .env，使用当前环境的 Python/Java；可通过 WEATHER_PYTHON、SEGMAN_PYTHON
指定解释器。脚本可从任意工作目录调用，启动前应先激活对应环境。

已有设备记录中指向本仓库旧 backend 上传目录的绝对路径，在读取视频时自动映射到
backend/weather-api；仅当旧文件不存在且新文件存在时生效，不改写数据库或外部视频地址。

## 启动顺序

以下命令从 weather 根目录运行，各服务使用独立终端。全部服务均由本仓库启动。

### 1. MySQL

设置根 .env 的本地密码后执行：

```bash
docker compose -f database/inspection/docker-compose.yml up -d
```

Compose 的 SQL 绑定路径相对 database/inspection 解析，首次创建数据卷时初始化
alarm、crack_type、sys_user。SQL 原样保留；已有数据卷不会自动重新导入。
`.env.example` 使用 `COMPOSE_PROJECT_NAME=database` 沿用迁移前的默认项目名，
以便复用 `database_inspection_mysql_data`；原环境若使用自定义项目名，应设置成原值。
不执行删除容器或数据卷的命令；现有 MySQL 占用 3306 时请直接使用它或配置其他端口。

weather 原数据库仍为 metaweb，配置后在 weather Python 环境中初始化：

```bash
cd backend/weather-api
python create_db.py
python init_admin.py
cd ../..
```

默认管理员与数据库细节见 Windows 配置文档；生产使用时调整账号。

### 2. Weather FastAPI

在 weather Python 环境中安装依赖，再启动：

```bash
python -m pip install -r backend/weather-api/requirements.txt
# 可选仿真：python -m pip install -e ./metadrive-main
./deploy/scripts/start-weather-backend.sh
```

默认 8002。原有二维检测功能需要时，另开同一 Python 环境的终端运行：

```bash
cd backend/weather-api
python inference_server.py
```

YOLO 默认 8000，MonoDINO 客户端默认连接 8003；这些运行方式与原 weather 一致。

### 3. Inspection Spring Boot

在 JDK 17 环境中执行：

```bash
./deploy/scripts/start-inspection-backend.sh
```

脚本在 backend/inspection-api 下先执行
`./mvnw -pl inspection-main -am package -DskipTests`，再运行
`java -jar inspection-main/target/inspection-main-1.0.jar`。默认 8081。
原有 /api/getCountDetails、/api/getCrackTrend、/api/getCenterCrackNum、
/api/getAlarms、/api/alarms/{id}/handle、/api/save_segmented_image 均保留。

### 4. SegMAN-S

首次准备独立 Python 3.10 环境和官方 CUDA 算子：

```bash
cd algorithms/crack-segmentation/segman
python3.10 -m venv .venv
source .venv/bin/activate
./install_gpu.sh
cd ../../..
./deploy/scripts/start-segman.sh
```

先放置原 checkpoint 或设置 SEGMAN_MODEL_PATH。
脚本先执行 python check_checkpoint.py，再执行 python app.py。默认 5001；
GET /health、POST /upload_image、POST /upload_batch、POST /upload_video 保持原接口。
GPU 环境不可用时可以做语法检查，实际推理仍要求 CUDA。

### 5. Vue frontend

```bash
cd frontend
npm install
npm run dev
```

打开 http://localhost:5173。统一 frontend 已包含机器狗巡检页面。

## 验证命令

分别在对应语言环境中执行：

```bash
(cd frontend && npm install && npm run build)
(cd backend/weather-api && python -m compileall -q app tests tools *.py)
(cd backend/weather-api && python -m unittest discover -s tests -v)
(cd backend/weather-api && python -c "from app.main import app; print(app.title)")
(cd backend/inspection-api && ./mvnw clean package -DskipTests)
(cd algorithms/crack-segmentation/segman && python -m py_compile app.py check_checkpoint.py configs/segman_s_omi30k.py)
(cd algorithms/crack-segmentation/segman && python check_checkpoint.py)
bash -n deploy/scripts/*.sh
```

FastAPI import 需要安装依赖并配置 SECRET_KEY；数据库生命周期、实时巡检、
真实视频流、CUDA 推理和 Go1 运动控制应在相应环境中单独验证。
迁移来源、目录清单、旧路径检查、实际验证结果见 [迁移报告](docs/integration-report.md)。
