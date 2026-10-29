# 机器狗系统并入 weather：迁移报告

验证日期：2026-10-08（Asia/Shanghai）。工作分支：`refactor/integrate-robot-dog-system`。
所有变更仅在 weather 工作目录；未提交 commit、未 push、未修改远程 main。
同级机器狗源仓库保持原分支 `feat/segman-service`，工作树未修改。

## 来源与修改前分析

两个远端 main 已通过现有 SSH 凭据只读核实：

| 仓库 | main commit | 迁移基准 |
| --- | --- | --- |
| weather | a0b10f51588976a3a3eb90d8fa90d9e361bddfb8 | 当前工作分支起点 |
| 机器狗巡检仓库 | d06a57c2576cfa2d0ce021f932e95090b861f9d6 | 从同级 robot-dog-sys 的 main 提取 |

核对了两边根 README、.gitignore、全部适用 .env.example、Vite 代理、Python 入口、
Maven pom/wrapper、application.yml/logback、Compose 与 SQL、SegMAN 安装/权重检查脚本。
旧机器狗前端的开发代理为 /api 和 /algorithm；weather 已经通过 robotPatrol.ts
使用 /robot-api 与 /robot-algorithm，并在 Vite 中转发到 8081/5001。
因此保留 weather 的统一前端与现有 API 调用方式。

源仓库本地 HEAD 为 acd1a77，较 main 仅 app.py 与 install_gpu.sh 有额外修改。
遵照以 main 为基准的要求，本次没有引入这两项 feature 分支修改。

## 目录迁移

| 来源（同级 robot-dog-sys 的 main） | weather 目标 | main 文件数 |
| --- | --- | ---: |
| backend/inspection-server | backend/inspection-api | 43 |
| algorithm/segman_service | algorithms/crack-segmentation/segman | 8 |
| database | database/inspection | 3 |
| robot_dog/unitree_go1 | robot/unitree-go1 | 7961 |

原 weather/backend 的 72 个已跟踪文件均已迁到 backend/weather-api；
本机 .env、上传数据、静态文件、缓存和模型也随服务目录保留。

本机 `docs/source-tree.txt` 保留迁移时的全量目录快照，包含 Go1 SDK、OpenCV、MetaDrive
以及源仓库已有的 CMake 构建目录；不展开 node_modules、dist、target、Python 缓存、上传数据和权重。
该自动生成快照与 `docs/git-status.txt` 均仅作本机交付记录，不纳入版本控制。
主要结构为：

```text
weather/
├── frontend/
├── backend/
│   ├── weather-api/
│   │   ├── app/
│   │   ├── models/2Ddetect/
│   │   ├── static/
│   │   ├── uploads/              本机运行数据，忽略
│   │   ├── tests/
│   │   ├── tools/
│   │   ├── scripts/
│   │   ├── run_server.py
│   │   ├── inference_server.py
│   │   └── requirements.txt
│   └── inspection-api/
│       ├── inspection-main/
│       ├── inspection-common/
│       ├── inspection-data/
│       ├── .mvn/
│       ├── mvnw
│       ├── mvnw.cmd
│       ├── pom.xml
│       ├── .env.example
│       └── README.md
├── algorithms/crack-segmentation/segman/
│   ├── app.py
│   ├── check_checkpoint.py
│   ├── configs/
│   ├── models/
│   ├── install_gpu.sh
│   ├── requirements-base.txt
│   ├── .env.example
│   └── README.md
├── robot/unitree-go1/
│   ├── UnitreecameraSDK/
│   ├── unitree_legged_sdk-go1/
│   ├── unitree_ultrasonic_sdk/
│   ├── images/
│   └── 当前控制/采集代码
├── database/
│   ├── weather/schema.sql
│   └── inspection/
│       ├── minimal_crack.sql
│       ├── docker-compose.yml
│       └── README.md
├── deploy/scripts/
│   ├── start-weather-backend.sh
│   ├── start-inspection-backend.sh
│   └── start-segman.sh
├── docs/
├── metadrive-main/
├── .env.example
├── .gitignore
├── README.md
├── setup.md
└── update.txt
```

## 没有迁移或删除的内容

没有删除任何源仓库文件、SDK、控制逻辑、SQL 表或业务功能。

旧 frontend/traffic-fe-master 不迁入；其界面已在 weather/frontend 中。
源仓库根 .git、旧根 README、旧根环境文件不复制；weather 使用自己的 Git、README 与示例配置。
源 SegMAN 的 .venv、__pycache__ 和 .env 是本机环境，不复制到统一仓库。
原 checkpoint 单独复制到新的 models 目录用于本机验证，继续被 Git 忽略。
weather 原 YOLO best.pt 也保留在本机新目录，按“禁止提交权重”要求移除原 .gitignore 例外，
后续提交会移除旧 backend/models/2Ddetect/best.pt 的跟踪路径；不改权重内容，不清理历史。

SDK 逐文件 Git blob 校验：7961 个文件全部存在、内容全部一致。
UnitreecameraSDK/build、build1 的 CMakeCache.txt、CMakeFiles、目标文件和
bins/ 中的示例二进制均保留。发现 36 个 CMakeCache/对象/库/二进制类文件，
其中 .a/.so 包括必需的 amd64/arm64 SDK 库；本次未清理。
后续 Git 工作区整理将两个 Camera SDK CMake 构建目录及 Vim 临时文件加入忽略规则，
仅排除提交，不删除文件。SDK 源码、必需库、示例二进制和厂商文档继续纳入版本控制。
历史 SDK/CMake 文件可能带原作者本机目录及设备地址，这些是原样保留的供应商/构建内容；
重新编译应使用新的构建目录。应用配置和新增脚本不包含本机绝对路径。

## 配置和路径修改

- 根 .gitignore：覆盖 .env、权重、Python 环境/缓存、target、node_modules、uploads、logs、.DS_Store；
  保留 .env.example、Maven wrapper jar、SDK 库和模型配置。
  补充 Camera SDK build/build1、编辑器临时文件、PID、测试覆盖率产物及本机快照。
  UI 持久化的 app/anomaly_config.json 保留本机但不提交，代码默认配置仍位于 app/core/rules.py。
- 根 .env.example：新增 Compose 空密码示例，默认 crack/3306；
  COMPOSE_PROJECT_NAME=database 保留迁移前默认数据卷命名。
- backend/weather-api/.env.example：更新模型与配置位置；本机旧 .env 不改写。
- backend/inspection-api/.env.example：数据库密码示例置空，8081 与上传/日志配置保持原值。
- algorithms/crack-segmentation/segman/.env.example：保留 CUDA/5001 和服务相对路径；
  补充可选数据集/输出目录配置说明。
- frontend/.env.example：仅更新服务目录说明；端口和代理变量值不变。
- frontend/vite.config.mts、frontend/src/api/robotPatrol.ts：核对后无需修改，四类代理和 API 保持原样。
- application.yml、logback-spring.xml、所有 pom.xml、Maven wrapper：原样保留。
- database/inspection/docker-compose.yml、minimal_crack.sql：原样保留；SQL 绑定路径验证通过。
- FastAPI：修复仓库根路径、MetaDrive/PYTHONPATH、内置前端视频路径；
  服务启动 cwd 与 .env 加载定位到 weather-api；
  模型/类别路径兼容旧 backend/models/... 和新 backend/weather-api/models/...。
  已有设备视频和模型的旧仓库绝对路径可在读取时映射到迁移目录，不改写数据库；
  已存在路径、外部路径、RTSP/HTTP 地址与 simulation 保持原值。
- SegMAN：相对模型/配置路径定位到 SERVICE_DIR；
  check_checkpoint.py 支持 SEGMAN_MODEL_PATH 和命令行参数；
  configs 仅替换训练机绝对 data_root/work_dir 为可配置的相对路径，模型结构 AST 未变。
- README.md 重写全系统说明；原 Windows 配置说明移至 docs/weather-setup-windows.md；
  setup.md、update.txt、服务 README、工具命令示例均更新为新目录。
- 三个 deploy/scripts 启动脚本均使用自身位置计算根目录，进入服务目录、加载服务 .env 后启动。
  启动脚本、mvnw 和 install_gpu.sh 已设置可执行权限。

## 旧路径检查

全源码搜索旧仓库名、旧 backend/inspection-server、algorithm/segman_service、
frontend/traffic-fe-master、robot_dog_sys：运行配置、源码、shell 示例与服务说明中无失效路径。
本报告的来源表和排除说明保留旧名字用于记录迁移映射。
根 README 中 backend/models/... 只描述兼容的历史 .env 配置。

没有旧机器狗前端资源依赖。frontend/package-lock.json 在 npm install 产生的
无关元数据变动已恢复；没有引入依赖升级或前端 API 重写。

## 实际验证结果

| 组件 | 检查 | 结果 |
| --- | --- | --- |
| frontend | npm install；npm run build | 通过，Vite 2123 模块；仅已有大 chunk 提示 |
| weather FastAPI | compileall 覆盖 app/tests/tools/scripts/入口脚本 | 通过 |
| weather FastAPI | from app.main import app | 通过，MetaWebSystem API |
| weather FastAPI | 旧/新模型与类别路径、4 个内置视频、static/uploads、MetaDrive 根路径 | 通过 |
| weather FastAPI | unittest discover，21 项 | 18 通过，2 错误，1 失败；原有三项问题在重构前 17 项测试中同样出现 |
| weather FastAPI | 新增 4 项历史上传路径兼容测试 | 全部通过，覆盖旧绝对/相对路径、已存在文件、外部地址 |
| inspection Spring Boot | ./mvnw clean package -DskipTests | 四模块 BUILD SUCCESS，生成 inspection-main-1.0.jar |
| inspection Spring Boot | ./mvnw -pl inspection-main -am package -DskipTests | 通过 |
| SegMAN | py_compile app.py/check_checkpoint.py/config | 通过 |
| SegMAN | 默认 checkpoint 与相对 SEGMAN_MODEL_PATH | 通过，711 state entries、29416459 tensor elements |
| SegMAN CUDA | /health 与 /upload_image | 200，输出字段兼容 |
| SegMAN CUDA | /upload_batch，两张图片 | 200，results 字段兼容 |
| SegMAN CUDA | /upload_video，两帧短视频 | 200，video/mp4，下载名称兼容 |
| SegMAN | 缺 multipart 参数 | 三个上传接口返回 400 |
| Compose | docker compose config 与 SQL bind 源文件 | 通过，minimal_crack.sql 存在 |
| 启动脚本 | bash -n；从 /tmp 验证 Python cwd/命令/env | 通过 |
| 启动脚本 | 从 /tmp 验证 Spring Boot 构建/cwd/jar（Java 启动使用替身） | 通过 |
| 迁移完整性 | Java 业务源码/SQL 原样；Go1 7961 文件；YOLO/SegMAN checkpoint 哈希；模型 AST | 通过 |
| Git | git diff --check；源仓库工作树 | 通过；源仓库未修改 |

Python 两项错误均为现有 weather 环境缺 lap>=0.5.12；
失败项为 test_parking_rule_creates_parking_event，预期 1 事件实际 0。
在重构前 HEAD 导出的临时源码上用同一环境复测，三项结果一致；
不修改与此次目录整合无关的停车/跟踪业务。

最初尝试源仓库的 SegMAN .venv 时，其 NumPy 2.2.6 与旧 PyTorch/算子不兼容，
/health 返回 503。改用服务器现有 segman Conda 环境
（Python 3.10.21、PyTorch 2.1.2+cu121、NumPy 1.26.4）后全部 CUDA 检查通过。
验证使用 CUDA_VISIBLE_DEVICES=2、SEGMAN_DEVICE=cuda:0 选择空闲 GPU；
没有改模型、训练参数、checkpoint 或 CUDA 推理方式。
测试通过 Flask test_client 执行，没有留驻监听进程。

## 启动顺序与命令

首次按 [根 README](../README.md) 复制各 .env.example，设置本机密码、JWT 密钥及权重。
在 weather 根目录分别启动，独立终端与语言环境：

```bash
# 1. MySQL（根 .env 填好密码；已有数据库时复用它）
docker compose -f database/inspection/docker-compose.yml up -d

# weather 首次初始化，在 weather Python 环境内
(cd backend/weather-api && python -m scripts.admin.create_db && python -m scripts.admin.init_admin)

# 2. FastAPI :8002，在 weather Python 环境内
./deploy/scripts/start-weather-backend.sh

# 原 weather 二维检测需要的独立服务 :8000，另开终端
(cd backend/weather-api && python inference_server.py)

# 3. Spring Boot :8081，JDK 17 环境
./deploy/scripts/start-inspection-backend.sh

# 4. SegMAN :5001，独立 CUDA Python 环境
./deploy/scripts/start-segman.sh

# 5. Vue :5173
cd frontend
npm install
npm run dev
```

服务器已有环境可分别使用 conda activate weather、conda activate robot-dog-java、
conda activate segman。部署代码不写死 Conda 安装路径。
可以在当前终端设置 WEATHER_PYTHON 或 SEGMAN_PYTHON 选择解释器。
生产部署需配置和 Vite 相同的反向代理路由。

## 无法验证的部分

Docker 客户端及 Compose 可用，但当前账号无法访问 /var/run/docker.sock。
因此没有创建/修改数据库容器，没有执行 SQL，没有验证 MySQL 业务读写与完整
FastAPI lifespan / Spring Boot 数据库联调。未触碰服务器其他监听服务或现有数据。

真实 Go1、相机、超声波设备未接入，控制/SDK 未重编译或运行；
前端路线 API 本就处于预留状态，此次不新增设备控制业务。
CUDA 可用，图片/批量/短视频推理已实际验证；长视频和真实摄像头流未做性能测试。

## Git 状态与提交建议

本机 `docs/git-status.txt` 是迁移完成时的 Git 状态快照，已被忽略；当前状态请执行
`git status --short --branch` 查看。
工作树包含旧 backend 路径删除、新目标路径未跟踪和此次配置文档修改，
这是未暂存的目录迁移呈现；对应业务文件已在新位置确认存在。
没有暂存、commit 或 push。

建议 commit message：

```text
refactor: integrate robot dog services into weather monorepo
```

提交前按目录查看迁移差异；不要强制加入 .env、权重、target、运行数据或 Python 环境。
