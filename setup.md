# 项目快速配置与启动

本文聚焦 backend/weather-api 的 Windows 配置；全系统架构、机器狗服务与统一启动方法见 [README](README.md)。

适用环境：Windows 10/11、PowerShell、Miniconda、MySQL 8.0、Node.js 18+。

Traffic 智能体复用本页配置的 Weather 环境，无需新建模型环境或安装 SDK。
已有环境接入服务器模型时，见 [Traffic 智能体配置与验证](docs/traffic-agent.md)。

项目目录示例：

```text
E:\system\weather
```

## 1. 创建 Conda 环境

```powershell
conda create -n weather python=3.10 pip -y
conda activate weather
```

如果 PowerShell 无法识别 Conda，以当前安装位置为例：

```powershell
& "E:\Miniconda3\Scripts\conda.exe" init powershell
```

重新打开终端后再次执行 `conda activate weather`。

## 2. 安装后端与 YOLO 推理依赖

项目现在直接使用 `backend/weather-api/models/2Ddetect/best.pt`，不再安装或加载 Faster R-CNN。
`detector` 目录仅作为原始模型交付包保留，后端运行不再依赖它，可以删除。
为避免 `ultralytics` 自动安装错误的 PyTorch 构建，必须先安装 PyTorch，
再安装 `backend/weather-api/requirements.txt`。

```powershell
conda activate weather
cd E:\system\weather\backend\weather-api
python -m pip install --upgrade pip setuptools wheel
```

### 2.1 NVIDIA GPU（推荐）

模型训练环境使用 PyTorch 2.14、Torchvision 0.29 和 CUDA 13.0；Python 3.10
可直接使用这一组合，无需把整个项目升级到 Python 3.11：

```powershell
python -m pip install torch==2.14.0 torchvision==0.29.0 --index-url https://download.pytorch.org/whl/cu130
```

如果驱动不支持 CUDA 13.0，请在 PyTorch 官方安装选择器中选择驱动支持的
CUDA 构建，不要另外安装系统 CUDA Toolkit 来覆盖 PyTorch 自带运行时。

### 2.2 仅使用 CPU

```powershell
python -m pip install torch==2.14.0 torchvision==0.29.0 --index-url https://download.pytorch.org/whl/cpu
```

### 2.3 安装其余依赖

```powershell
cd E:\system\weather\backend\weather-api
python -m pip install -r requirements.txt
```

Weather 后端、YOLO 推理、仿真支持和自动测试依赖统一维护在这一份清单中；重复的 NumPy、OpenCV 和 FFmpeg 约束只保留一份。沿用现有 `weather` 环境，仍需先按上节安装匹配的 PyTorch。MetaDrive 本地引擎按第 2.4 节安装。

`requirements.txt` 已包含 YOLO 推理所需的最小直接依赖：

- `ultralytics==8.4.156`
- `opencv-python==4.11.0.86`
- `numpy==1.26.4`
- `PyYAML==6.0.3`

这里使用 OpenCV 4.11，而不是训练机上的 OpenCV 5。OpenCV 5 会强制安装
NumPy 2，而本项目还包含 MetaDrive 等旧组件；推理并不依赖 OpenCV 5 的新特性，
因此这个组合变更更小、兼容面更稳。

验证运行环境和权重文件：

```powershell
python -c "import torch, cv2, ultralytics; from pathlib import Path; print('torch:', torch.__version__); print('cuda:', torch.cuda.is_available()); print('opencv:', cv2.__version__); print('ultralytics:', ultralytics.__version__); print('weights:', Path('models/2Ddetect/best.pt').resolve().is_file())"
```

### 2.4 可选：安装 MetaDrive

```powershell
cd E:\system\weather
python -m pip install -e .\metadrive-main
```

## 3. 配置 MySQL

参考教程：https://blog.csdn.net/m0_52559040/article/details/121843945

安装并启动 MySQL 8.0，默认端口使用 `3306`。

首次配置时将 `backend/weather-api/.env.example` 复制为 `backend/weather-api/.env`，再编辑本机配置；已有 `.env` 不要覆盖。每人用下面的命令生成自己的 `SECRET_KEY`，不要把 `.env` 提交到 Git：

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

路径相对于项目根目录解析。`INFERENCE_DEVICE` 留空时会自动选择 CUDA 设备 0，
没有 CUDA 时使用 CPU；也可显式填写 `0` 或 `cpu`。未填写其他推理配置时会使用
上述默认值。`STREAM_FPS` 控制智能监控 WebSocket 画面刷新上限；默认 `8`，不建议
设置得高于模型实际推理速度。`TRACKER_TYPE=bytetrack` 为每台摄像头启用独立的
ByteTrack；`TRACK_BUFFER_FRAMES` 控制轨迹丢失后可重新关联的推理帧数。旧的
`TRACK_MAX_LOST_FRAMES` 只在 ByteTrack 依赖不可用并回退到简易跟踪器时生效。

检查 MySQL：

```powershell
Test-NetConnection localhost -Port 3306
```

## 4. 初始化数据库

```powershell
conda activate weather
cd E:\system\weather\backend\weather-api

python -m scripts.admin.create_db
python -c "from app.core.database import init_db; init_db()"
python -m scripts.admin.init_admin
```

默认账号：

```text
用户名：admin
密码：admin
```

## 5. 安装前端依赖

确认 Node.js：

```powershell
node --version
npm.cmd --version
```

如果 Node.js 安装在 `E:\software\nodejs` 且终端无法识别：

```powershell
$env:Path = "E:\software\nodejs;$env:Path"
```

安装前端依赖：

```powershell
cd E:\system\weather\frontend
npm.cmd ci
```

## 6. 启动项目

启动时保持三个终端持续运行。

### 终端一：推理服务

```powershell
conda activate weather
cd E:\system\weather\backend\weather-api
python inference_server.py --host 127.0.0.1 --port 8000
```

检查：`http://127.0.0.1:8000/health`

未进行第一次推理时，健康检查返回 `status: not_loaded` 属于正常状态；同时应看到
`model_exists: true`。第一次请求才会把模型加载到 CPU/GPU。

测试一张图片：

```powershell
curl.exe -X POST `
  "http://127.0.0.1:8000/v1/infer/detection?conf=0.25" `
  -F "file=@E:\path\to\test.jpg"
```

现有 `/detect`、`/detect/upload`、`/detect/base64`、`/detect/annotated` 和
`/detect/visualize` 接口继续保留。新代码建议调用版本化接口
`POST /v1/infer/detection`。

统一响应中的每个目标始终包含：

```json
{
  "bbox": [420.0, 260.0, 610.0, 470.0],
  "class_id": 2,
  "class_name": "car",
  "score": 0.912345
}
```

后续分割推理可在目标上增加 `segmentation`，3D 检测可增加 `bbox_3d`，但不应
删除上述公共字段。服务级响应使用 `schema_version`、`task`、
`coordinate_space` 和 `image` 描述协议及坐标空间。

### 终端二：主后端

普通模式：

```powershell
conda activate weather
cd E:\system\weather\backend\weather-api
python run_server.py
```

演示模式：

```powershell
conda activate weather
cd E:\system\weather\backend\weather-api
$env:DEMO_MODE = "1"
python run_server.py
```

检查：

```text
http://127.0.0.1:8002
http://127.0.0.1:8002/docs
```

### 终端三：前端

```powershell
cd E:\system\weather\frontend
$env:Path = "E:\software\nodejs;$env:Path"
npm.cmd run dev
```

访问：`http://127.0.0.1:5173`

## 7. 启动演示

登录后进入：

```text
数据中心 → 设备管理 → 添加设备
```

添加演示设备：

```text
名称：Demo Camera 1
类型：Camera
状态：在线
IP：192.168.1.101
AI 调度：开启
模型：2D 夜间检测
视频源：本地文件 → demo1
```

还可绑定 `demo2`、`demo3` 和 `demo4` 创建更多设备。

添加设备后，可执行一次：

```powershell
conda activate weather
cd E:\system\weather\backend\weather-api
python -m scripts.data.generate_demo_data
```

刷新前端即可查看视频、统计和事件数据。

## 8. 快速排错

推理健康检查显示 `missing_model`：确认
`E:\system\weather\backend\weather-api\models\2Ddetect\best.pt` 存在，或修改
`INFERENCE_MODEL_PATH`。该运行时权重已被 `.gitignore` 例外规则纳入版本控制；
其 SHA-256 记录在 `backend/weather-api/models/2Ddetect/SHA256SUMS`。

推理时报类别不一致：确认权重类别与
`backend/weather-api/models/2Ddetect/classes.yaml` 完全一致。服务会主动拒绝加载类别表不匹配的权重，
避免把类别 ID 错误映射到异常规则。

显存不足：降低 `INFERENCE_IMAGE_SIZE`（例如 `640`），或暂时设置
`INFERENCE_DEVICE=cpu`。

MySQL 报 `1045 Access denied`：检查 `backend/weather-api/.env` 中的 root 密码。

bcrypt 报 72 字节错误：

```powershell
python -m pip install --force-reinstall "bcrypt==4.0.1"
```

`vite` 不是命令：说明前端依赖没有安装成功，重新执行：

```powershell
cd E:\system\weather\frontend
Remove-Item -LiteralPath ".\node_modules" -Recurse -Force
npm.cmd ci
```

停止服务：在对应终端按 `Ctrl+C`。

更完整的说明和故障处理见 `README.md`。

## 9. 接入 Go1 摄像头（TCP JPEG）

巡检页实时画面走 Weather 的 `/robot-video`。浏览器不直接打开 SDK 或 `/dev/video*`。

`ROBOT_VIDEO_SERVICE_TOKEN` 不是登录密码，是 Weather 向 Inspection 拉取摄像头配置的服务口令。两边 `.env` 必须填同一串且至少 32 字符：

- `backend/weather-api/.env`
- `backend/inspection-api/.env`

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

登录网页仍用天气库账号（默认 `admin` / `admin`）。

本机巡检库在 **MySQL 3306 的 `crack`**（不要用文档示例里的 13306，除非你自己起了 Docker）。Windows 下 `java -jar` **不会**自动读 Inspection 的 `.env`，启动前必须先导入环境变量。
增量 SQL（按顺序执行；后一条把 Both 推流的上半/下半拆到左/右相机）：

```powershell
Get-Content d:\weather\database\inspection\migrations\20261013_robot_patrol.sql | mysql -h 127.0.0.1 -P 3306 -u root -p crack
Get-Content d:\weather\database\inspection\migrations\20261029_go1_tcp_jpeg.sql | mysql -h 127.0.0.1 -P 3306 -u root -p crack
Get-Content d:\weather\database\inspection\migrations\20261029_go1_tcp_jpeg_split.sql | mysql -h 127.0.0.1 -P 3306 -u root -p crack
```

密码用仓库根目录 `.env` 的 `MYSQL_ROOT_PASSWORD`。没有 `crack` 库时先建库再跑上述脚本，或先执行 `database/inspection/minimal_crack.sql`。


### 9.1 只看网页真机画面：开 5 个终端（顺序固定）

推流必须先于 SSH 转发，否则转发窗口会刷 `Connection refused`，网页会掉回 DEMO。

树莓派：`pi@192.168.12.1`。有相机的 Nano 实测为 **`192.168.123.14`**（`.13` 不通，不要用 `-J unitree@192.168.123.13`）。

**终端 1 — Inspection :8081**

```powershell
cd d:\weather\backend\inspection-api
Get-Content .env | ForEach-Object {
  $line = $_.Trim()
  if (-not $line -or $line.StartsWith('#') -or $line -notmatch '=') { return }
  $i = $line.IndexOf('=')
  Set-Item -Path ("Env:" + $line.Substring(0,$i)) -Value $line.Substring($i+1).Trim().Trim("'").Trim('"')
}
& "C:\Users\ppxy\AppData\Local\Programs\Eclipse Adoptium\jdk-17.0.20.101-hotspot\bin\java.exe" -jar inspection-main\target\inspection-main-1.0.jar
```

**终端 2 — Weather :8002**

```powershell
conda activate weather
cd d:\weather\backend\weather-api
python run_server.py
```

**终端 3 — 前端 :5173**

```powershell
conda activate weather
cd d:\weather\frontend
npm.cmd run dev
```

**终端 4 — 狗上推流（在 Nano 上跑，先于转发）**

本机：

```bat
ssh pi@192.168.12.1
```

树莓派上再进 Nano：

```bash
ssh unitree@192.168.123.14
```

释放摄像：
sudo pkill -f example_tcpJpegStream 2>/dev/null
sudo fuser -k 5000/tcp 5611/tcp 2>/dev/null
bash ~/UnitreecameraSDK-main/kill-camera.sh 2>/dev/null

```bash
cd ~/UnitreecameraSDK-main
./bins/example_tcpJpegStreamBoth 5611 50
```

看到 `Waiting TCP clients` 再开终端 5。

单路测试可用 `./bins/example_tcpJpegStream 0 5611 60`（只要 `/dev/video0`）。`Both` 为上 video0、下 video1。

**终端 5 — 本机端口转发（推流起来后再开）**

```bat
ssh -L 5611:192.168.123.14:5611 pi@192.168.12.1
```

登录后不要再输入命令。刷 `Connection refused` 说明 Nano 上 5611 没有在听。

`example_tcpJpegStreamBoth` 上半是 video0、下半是 video1。当前映射：左相机 `bottom-left`，右相机 `top-left`（每路一张图）。

## 隧道防护

SCI 增强已纳入 Weather 后端，权重位于 `backend/weather-api/models/tunnel/sci/`，
无需下载项目根目录的 SCI 源码或安装新环境。使用原有方式重启 8002 后端，刷新前端后进入“隧道防护”。

`backend/weather-api/.env` 可按需配置 `TUNNEL_SCI_DEVICE=auto`、`TUNNEL_YOLO_DEVICE=auto`（默认自动选择 CUDA / CPU），或设为 `cpu`。修改设备参数后重启后端。网页“接入配置 → 检测设置”支持实时调整检测置信度，默认 25%；接口未传阈值时使用 `TUNNEL_YOLO_CONFIDENCE=0.25`，网页选择优先。
界面支持视频、图片和摄像头，点击“开始增强”使用真实后端推理。
YOLO26s 权重已独立存放于 `backend/weather-api/models/tunnel/yolo26s/best.pt`，识别人员、安全帽和反光衣，不依赖训练目录。选择视频源后，可直接点击“开始检测”，也可单独启停增强。检测器始终输入原始帧；仅检测时跳过 SCI，停止增强不会停止检测。监测页在对应画面显示检测框，接入配置页的增强对照不显示检测框。首次检测会按需加载模型。
实现组织、接口限制与验证方式见 [隧道防护说明](docs/tunnel-protection.md)。

环境监测复用现有业务数据库。重启 8002 后端后自动创建区段、测点和读数表，管理员在“接入配置 → 环境设备”配置并上报实际读数；没有读数时显示“暂无数据”。数据格式与权限见 [隧道环境监测](docs/tunnel-environment.md)。

“防护监测”支持最多9路后台视频源、独立调度和正式告警。默认两列四格，新增来源后向下滚动查看；“接入配置”集中管理视频源、处理参数、区域规则、调度和环境设备，不重复放置监测画面。重启后端自动创建 `tunnel_cameras`、`tunnel_alerts`；管理员为隧道单独登记 RTSP 或上传视频后可逐路启动，不使用数据中心的智能监控设备。任务与证据不依赖前端持续打开，配置和运行意图持久保存。沿用单个 Weather API 进程启动方式，详见 [隧道多路监测与正式告警](docs/tunnel-monitoring.md)。
