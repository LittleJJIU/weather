# 项目快速配置与启动

适用环境：Windows 10/11、PowerShell、Miniconda、MySQL 8.0、Node.js 18+。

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

## 2. 安装后端依赖

```powershell
conda activate weather
cd E:\system\weather\backend

python -m pip install --upgrade pip setuptools wheel
python -m pip install -r requirements.txt
python -m pip install numpy opencv-python pillow
```

### NVIDIA GPU

根据实际 CUDA 版本安装pytorch：

```powershell
python -m pip install torch==2.13.0 torchvision==0.28.0 --index-url https://download.pytorch.org/whl/cu130
```

验证：

```powershell
python -c "import torch; print(torch.__version__); print(torch.cuda.is_available()); print(torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU')"
```

### 可选依赖

YOLOv8：

```powershell
python -m pip install ultralytics
```

MetaDrive：

```powershell
cd E:\system\weather
python -m pip install -e .\metadrive-main
```

## 3. 配置 MySQL

参考教程：https://blog.csdn.net/m0_52559040/article/details/121843945

安装并启动 MySQL 8.0，默认端口使用 `3306`。

首次配置时将 `backend/.env.example` 复制为 `backend/.env`，再编辑本机配置；已有 `.env` 不要覆盖。每人用下面的命令生成自己的 `SECRET_KEY`，不要把 `.env` 提交到 Git：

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

INFERENCE_SERVER_URL=http://localhost:8000
MONODINO_SERVER_URL=http://localhost:8003
SECRET_KEY=替换为上述命令生成的随机字符串
```

检查 MySQL：

```powershell
Test-NetConnection localhost -Port 3306
```

## 4. 初始化数据库

```powershell
conda activate weather
cd E:\system\weather\backend

python create_db.py
python -c "from app.core.database import init_db; init_db()"
python init_admin.py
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
cd E:\system\weather\backend
python inference_server.py --host 127.0.0.1 --port 8000
```

检查：`http://127.0.0.1:8000/health`

### 终端二：主后端

普通模式：

```powershell
conda activate weather
cd E:\system\weather\backend
python run_server.py
```

演示模式：

```powershell
conda activate weather
cd E:\system\weather\backend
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
cd E:\system\weather\backend
python generate_demo_data.py
```

刷新前端即可查看视频、统计和事件数据。

## 8. 快速排错

MySQL 报 `1045 Access denied`：检查 `backend/.env` 中的 root 密码。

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
