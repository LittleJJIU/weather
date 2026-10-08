# Weather 交通感知服务 Windows 配置

本说明保留原 weather 服务的详细配置流程，目录已更新到 backend/weather-api。
完整智能感知与机器狗巡检系统的结构和启动顺序见 [根 README](../README.md)。

项目采用前后端分离架构，实现本地视频/RTSP 视频接入、二维与三维目标检测、多目标跟踪、交通异常规则判定、实时告警、数据统计和 MetaDrive 仿真。

本文档给出从空白 Windows 环境到完整启动服务的配置流程。推荐使用 **Windows 10/11 + PowerShell + Miniconda + Python 3.10 + MySQL 8.0 + Node.js 18+**。

## 1. 项目组成

```text
weather/
├── backend/weather-api/                   FastAPI 主服务、推理服务和数据库脚本
│   ├── app/main.py            FastAPI 应用入口
│   ├── inference_server.py    二维目标检测服务
│   ├── models/                按推理任务分类的模型目录
│   │   └── 2Ddetect/          YOLO 权重、类别表和校验值
│   ├── run_server.py          主后端启动脚本
│   ├── create_db.py           创建 MySQL 数据库
│   ├── init_admin.py          创建默认管理员
│   ├── generate_demo_data.py  生成演示统计和事件
│   ├── requirements.txt       Python 基础依赖
│   └── .env                   本地服务配置，不应提交真实密码
├── frontend/                  Vue 3 + TypeScript + Vite 前端
│   ├── src/
│   ├── public/videos/         内置 demo1.mov ~ demo4.mov
│   └── package.json
├── metadrive-main/            MetaDrive 仿真引擎源码
└── README.md
```

默认端口：

- 二维推理服务：`8000`
- 主后端服务：`8002`
- 可选 MonoDINO 服务：`8003`
- 前端开发服务：`5173`
- MySQL：`3306`
- Redis：`6379`

## 2. 必需软件

基础演示必须安装：

- Miniconda
- MySQL 8.0
- Node.js 18 或更高版本
- 支持的浏览器（推荐 Chrome 或 Edge）

可选软件：

- NVIDIA 显卡和驱动：用于 GPU 推理
- Redis：用于缓存和跨进程统计；当前 Redis 订阅默认关闭
- go2rtc/FFmpeg：接入真实 RTSP 流时使用
- MonoDINO 服务：使用三维检测模式时使用，本仓库仅包含客户端 SDK

## 3. 安装并初始化 Miniconda

安装 Miniconda 后，建议从开始菜单打开 `Anaconda PowerShell Prompt (Miniconda3)`。

如果普通 PowerShell 无法识别 `conda`，以安装在 `E:\Miniconda3` 为例执行：

```powershell
& "E:\Miniconda3\Scripts\conda.exe" init powershell
```

如果 PowerShell 提示禁止运行配置脚本：

```powershell
Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned
```

关闭并重新打开 VS Code/Cursor，验证：

```powershell
conda --version
conda info --base
```

首次使用 Anaconda 默认软件源时，Conda 可能要求接受服务条款。阅读并接受后执行：

```powershell
conda tos accept --override-channels --channel https://repo.anaconda.com/pkgs/main
conda tos accept --override-channels --channel https://repo.anaconda.com/pkgs/r
conda tos accept --override-channels --channel https://repo.anaconda.com/pkgs/msys2
```

如果不使用 Anaconda 默认源，可在创建环境时使用：

```powershell
conda create -n weather python=3.10 pip -y --override-channels -c conda-forge
```

## 4. 创建 Python 环境

使用默认源创建环境：

```powershell
conda create -n weather python=3.10 pip -y
conda activate weather
```

验证：

```powershell
python --version
where.exe python
```

应看到 Python 3.10，解释器路径类似：

```text
E:\Miniconda3\envs\weather\python.exe
```

在 VS Code/Cursor 中按 `Ctrl+Shift+P`，执行 `Python: Select Interpreter`，选择上述解释器。

## 5. 安装 PyTorch 和后端依赖

推理服务使用 `backend/weather-api/models/2Ddetect/best.pt`。先安装适合当前机器的 PyTorch，避免
`ultralytics` 自动选择错误的 CPU/GPU 构建。

```powershell
conda activate weather
cd E:\system\weather\backend\weather-api

python -m pip install --upgrade pip setuptools wheel
```

`requirements.txt` 已固定以下兼容版本，避免 Passlib 与 bcrypt 5.x 冲突：

```text
passlib[bcrypt]==1.7.4
bcrypt==4.0.1
```

## 6. 安装 PyTorch

### 6.1 NVIDIA GPU

先检查驱动：

```powershell
nvidia-smi
```

如果 `nvidia-smi` 显示驱动最高支持 CUDA 13.0 或更高，可安装当前已验证的 CUDA 13.0 组合：

```powershell
python -m pip install torch==2.14.0 torchvision==0.29.0 --index-url https://download.pytorch.org/whl/cu130
```

`nvidia-smi` 中的 CUDA 版本表示驱动最高支持版本，不需要与 PyTorch 内置 CUDA 运行时完全相同。其他驱动版本请根据 PyTorch 官方安装选择器选用对应构建。

验证 GPU：

```powershell
python -c "import torch; print('PyTorch:', torch.__version__); print('CUDA:', torch.version.cuda); print('Available:', torch.cuda.is_available()); print('GPU:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU')"
```

### 6.2 仅使用 CPU

```powershell
python -m pip install torch==2.14.0 torchvision==0.29.0 --index-url https://download.pytorch.org/whl/cpu
```

随后安装后端及 YOLO 直接依赖：

```powershell
cd E:\system\weather\backend\weather-api
python -m pip install -r requirements.txt
```

`requirements.txt` 固定 Ultralytics 8.4.156、OpenCV 4.11、NumPy 1.26.4 和
PyYAML 6.0.3。详细兼容性说明见 [setup.md](../setup.md)。

## 7. 安装可选仿真依赖

安装项目内置 MetaDrive：

```powershell
conda activate weather
cd E:\system\weather
python -m pip install -e .\metadrive-main
```

验证：

```powershell
python -c "import metadrive; print('MetaDrive import OK')"
```

说明：默认二维检测器为 `backend/weather-api/models/2Ddetect/best.pt`。MonoDINO 服务端仍需单独部署。

## 8. 安装和配置 MySQL

安装 MySQL Community Server 8.0，建议配置：

- 端口：`3306`
- 用户：`root`
- 字符集：`utf8mb4`
- 注册为 Windows 服务并自动启动

检查端口：

```powershell
Test-NetConnection localhost -Port 3306
```

`TcpTestSucceeded` 应为 `True`。

测试 root 账号（路径按实际 MySQL 安装位置调整）：

```powershell
& "C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe" -h localhost -u root -p
```

## 9. 配置 backend/weather-api/.env

首次配置时复制 `backend/weather-api/.env.example` 为 `backend/weather-api/.env`（已有文件不要覆盖），再填写本机配置。生成随机 JWT 密钥：

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

```dotenv
MYSQL_USER=root
MYSQL_PASSWORD=替换为实际MySQL密码
MYSQL_HOST=localhost
MYSQL_PORT=3306
MYSQL_DB=metaweb

REDIS_HOST=localhost
REDIS_PORT=6379

INFERENCE_SERVER_URL=http://127.0.0.1:8000
INFERENCE_PROVIDER=yolo
INFERENCE_MODEL_PATH=backend/weather-api/models/2Ddetect/best.pt
INFERENCE_CLASSES_PATH=backend/weather-api/models/2Ddetect/classes.yaml
INFERENCE_DEVICE=
INFERENCE_CONF_THRESHOLD=0.25
INFERENCE_IMAGE_SIZE=1280
INFERENCE_IOU=0.7
INFERENCE_MAX_DETECTIONS=300
STREAM_FPS=8
TRACKER_TYPE=bytetrack
TRACK_BUFFER_FRAMES=30
TRACK_MAX_LOST_FRAMES=3
MONODINO_SERVER_URL=http://127.0.0.1:8003
SECRET_KEY=替换为上述命令生成的随机字符串
```

注意事项：

- 不要把真实密码或 `SECRET_KEY` 提交到版本管理系统；只提交 `.env.example`。
- `INFERENCE_DEVICE` 留空时自动选择 CUDA 设备 0，没有 CUDA 时回退到 CPU。
- 当前数据库代码直接拼接 SQLAlchemy URL。若密码包含 `@`、`:`、`/`、`#` 或 `%`，应改用 SQLAlchemy `URL.create()`，否则 URL 可能解析失败。
- 基础演示不启动 Redis 和 MonoDINO 也可以运行。

## 10. 初始化数据库

确保 MySQL 服务已启动且 `.env` 密码正确，然后执行：

```powershell
conda activate weather
cd E:\system\weather\backend\weather-api

python create_db.py
python -c "from app.core.database import init_db; init_db()"
python init_admin.py
```

预期输出包括：

```text
Database 'metaweb' created successfully.
Database tables initialized.
Admin user created. username=admin password=admin
```

默认登录账号：

```text
用户名：admin
密码：admin
```

首次登录后请立即修改默认密码。

如果出现 MySQL 错误 `1045 Access denied`，先用 MySQL 客户端验证密码，再修正 `.env`。

如果 `init_admin.py` 报 `password cannot be longer than 72 bytes`，执行：

```powershell
python -m pip install --force-reinstall "bcrypt==4.0.1"
```

## 11. 安装前端依赖

安装 Node.js 18 或更高版本后验证：

```powershell
node --version
npm.cmd --version
```

如果 Node.js 安装在自定义目录且当前终端未刷新 PATH，以 `E:\software\nodejs` 为例：

```powershell
$env:Path = "E:\software\nodejs;$env:Path"
node --version
npm.cmd --version
```

安装前端依赖：

```powershell
cd E:\system\weather\frontend
npm.cmd ci
```

如果之前安装失败并留下不完整的 `node_modules`：

```powershell
cd E:\system\weather\frontend
Remove-Item -LiteralPath ".\node_modules" -Recurse -Force
npm.cmd cache verify
npm.cmd ci
```

若删除时提示 `EBUSY` 或 `EPERM`，停止占用该目录的 Node/Vite 进程后重试。

## 12. 启动完整项目

需要三个终端，并保持三个进程持续运行。

### 12.1 终端一：二维推理服务

```powershell
conda activate weather
cd E:\system\weather\backend\weather-api

python inference_server.py --host 127.0.0.1 --port 8000
```

健康检查：

```text
http://127.0.0.1:8000/health
```

推理服务同时支持：

```text
POST /v1/infer/detection
POST /detect
POST /detect/upload
POST /detect/base64
POST /detect/annotated
POST /detect/visualize
```

模型在第一次检测请求时从本地延迟加载，不再下载 Faster R-CNN 权重。

### 12.2 终端二：FastAPI 主后端

普通模式：

```powershell
conda activate weather
cd E:\system\weather\backend\weather-api

Remove-Item Env:DEMO_MODE -ErrorAction SilentlyContinue
python run_server.py
```

演示模式（模拟统计并定期生成告警）：

```powershell
conda activate weather
cd E:\system\weather\backend\weather-api

$env:DEMO_MODE = "1"
python run_server.py
```

主服务地址：

```text
http://127.0.0.1:8002
http://127.0.0.1:8002/docs
http://127.0.0.1:8002/api/v1/health
```

Redis 未启动时出现缓存连接警告可暂时忽略。

### 12.3 终端三：Vue 前端

```powershell
cd E:\system\weather\frontend

$env:Path = "E:\software\nodejs;$env:Path"
npm.cmd run dev
```

访问：

```text
http://127.0.0.1:5173
```

## 13. 基础接口测试

后端健康检查：

```powershell
Invoke-RestMethod http://127.0.0.1:8002/api/v1/health
```

管理员登录测试：

```powershell
Invoke-RestMethod `
  -Method Post `
  -Uri "http://127.0.0.1:8002/api/v1/auth/login" `
  -ContentType "application/x-www-form-urlencoded" `
  -Body "username=admin&password=admin"
```

成功时会返回 `access_token`。

## 14. 启动内置演示

前端登录后进入：

```text
数据中心 → 设备管理 → 添加设备
```

添加第一路演示设备：

```text
设备名称：Demo Camera 1
设备类型：Camera
运行状态：在线
IP 地址：192.168.1.101
安装位置：演示路口 1
AI 调度：开启
检测模型：2D 夜间检测
视频源：本地文件 → demo1
```

可继续添加：

```text
Demo Camera 2 → demo2 → 192.168.1.102
Demo Camera 3 → demo3 → 192.168.1.103
Demo Camera 4 → demo4 → 192.168.1.104
```

设备保存后主后端会自动重载流，不需要重启。

摄像头设备的操作列中提供“规则区域”按钮。编辑器会读取当前视频参考帧，只需绘制车道区域、
每条车道的合法方向，以及禁止跨越的实线。坐标按画面宽高比例保存，不绑定固定分辨率。
所有车道的并集用于车流、拥堵和违规分析，车道默认禁停；系统根据车道和方向自动生成隐藏的
计数截面，同一摄像头只统计总流量，无需手工绘制入口、出口或计数线。

添加设备后，可注入一次演示统计和历史事件：

```powershell
conda activate weather
cd E:\system\weather\backend\weather-api
python generate_demo_data.py
```

不要反复执行，否则会重复写入演示数据。脚本提示未找到事件截图源时，统计和事件数据仍可以生成。

建议演示顺序：

1. 智能监控：多路视频、检测框、实时统计和告警。
2. 智能感知：摄像头视频检测和场景处理。
3. 数据中心/综合分析：流量、速度、拥堵和违规统计。
4. 数据中心/事件管理：异常事件查询、确认和忽略。
5. 数据中心/设备管理：本地视频、RTSP 和检测模型切换。
6. 仿真工厂：安装 MetaDrive 后测试真实仿真生成。

## 15. 停止服务

在每个运行服务的终端中按：

```text
Ctrl+C
```

退出 Conda 环境：

```powershell
conda deactivate
```

## 16. 常见问题

### conda 无法识别

```powershell
& "E:\Miniconda3\Scripts\conda.exe" init powershell
```

完全退出并重新打开 VS Code/Cursor。

### PowerShell 禁止加载 profile.ps1

```powershell
Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned
```

### node 或 npm.cmd 无法识别

```powershell
$env:Path = "E:\software\nodejs;$env:Path"
```

### npm 安装时提示 node 不是命令

仅通过完整路径运行 `npm.cmd` 不够，必须先把 Node 目录加入当前终端 PATH，因为 npm 子进程也会查找 `node.exe`。

### vite 不是内部或外部命令

说明 `npm ci`/`npm install` 尚未成功。清理不完整的 `node_modules` 后重新执行 `npm.cmd ci`。

### MySQL 1045 Access denied

说明 `.env` 中用户名或密码与 MySQL 实际账号不一致。先通过 `mysql.exe -u root -p` 验证。

### 推理服务显示 not_loaded

模型采用延迟加载，第一次调用检测接口后才会载入。健康检查还应返回
`model_exists: true`；若为 `missing_model`，检查 `backend/weather-api/models/2Ddetect/best.pt`。

### 页面能打开但没有摄像头

数据库没有在线设备。进入“数据中心 → 设备管理”，绑定 `frontend/public/videos/` 中的演示视频并将状态设为在线。

### 端口被占用

```powershell
Get-NetTCPConnection -LocalPort 8000,8002,5173 -ErrorAction SilentlyContinue
```

停止占用端口的旧服务，或调整相应配置后重新启动。

## 17. 当前功能边界

- 巡检数据库的 Compose 位于 `database/inspection/docker-compose.yml`；本文聚焦 weather 服务。
- YOLO 运行时权重位于 `backend/weather-api/models/2Ddetect/best.pt`，本机保留但不提交 Git；其他环境需提供权重，`detector` 原始交付目录不是运行依赖。
- MonoDINO 仅提供客户端 SDK，需要单独部署三维推理服务。
- Redis 订阅默认关闭，基础演示无需 Redis。
- 真实 RTSP 转换需要额外部署 go2rtc 或 FFmpeg。
- `tasks.py` 和 `sync.py` 已存在，但当前未注册到主 FastAPI 路由；对应页面接口需要后续补全。

完成以上配置后，基础演示所需的运行进程为：推理服务 `8000`、主后端 `8002` 和前端 `5173`。
