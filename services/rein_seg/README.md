# REIN Semantic Segmentation Service

本服务将 REIN 语义分割模型封装为独立 HTTP 服务，供 `weather` 后端调用。

当前模型：

```text
DINOv2-L
+
REIN
+
Mask2Former
```

训练设置：

```text
Cityscapes → ACDC
```

任务：

```text
19-class semantic segmentation
```

默认端口：

```text
8001
```

---

## Architecture

系统中的调用关系：

```text
Video Frame
    ↓
weather backend
    ↓
PerceptionEngine
    ↓
HTTP POST /segment
    ↓
REIN Service :8001
    ↓
DINOv2-L + REIN + Mask2Former
    ↓
Semantic Segmentation Mask
    ↓
weather backend
    ↓
WebSocket
    ↓
Frontend
```

REIN 与检测服务相互独立：

```text
YOLO detection service   :8000
REIN segmentation service:8001
weather backend          :8002
Vue frontend             :5173
```

---

# 1. Directory Structure

```text
services/rein_seg/
├── Rein/
├── rein_server.py
├── download_weights.sh
├── requirements-extra.txt
└── README.md
```

模型权重与配置位于：

```text
backend/models/segmentation/
├── rein_config.py
├── citys2acdc_40k_rein_head.pth
└── dinov2_converted_1024x1024.pth
```

---

# 2. REIN Source Code

## Recommended Deployment

正式部署时建议通过 Git submodule 获取官方 REIN：

```bash
git submodule update --init --recursive
```

如果首次 clone 项目：

```bash
git clone --recurse-submodules <weather-repository-url>
```

REIN 源码应位于：

```text
services/rein_seg/Rein
```

---

## Local Development Mode

如果当前服务器网络异常，或者已经存在可正常运行的 REIN 工程，可以直接复用已有目录。

例如：

```text
/DATACENTER2/zhengying.xian/projects/Rein
```

启动前设置：

```bash
export REIN_ROOT=/DATACENTER2/zhengying.xian/projects/Rein
```

然后启动服务：

```bash
python services/rein_seg/rein_server.py
```

`rein_server.py` 会优先读取：

```text
REIN_ROOT
```

如果未设置，则默认读取：

```text
services/rein_seg/Rein
```

因此：

```text
本地开发：
REIN_ROOT=/DATACENTER2/.../projects/Rein

正式部署：
services/rein_seg/Rein
```

两种方式都支持。

---

# 3. Python Environment

推荐使用独立 Python / Conda 环境运行 REIN。

当前开发环境示例：

```bash
conda activate rein
```

REIN 本身依赖：

```text
PyTorch
MMEngine
MMSegmentation
MMDetection
xFormers
timm
einops
numpy
...
```

HTTP 服务额外需要：

```text
FastAPI
Uvicorn
python-multipart
```

安装额外依赖：

```bash
pip install -r services/rein_seg/requirements-extra.txt
```

如果当前环境已经安装，可以先检查：

```bash
python - <<'PY'
import fastapi
import uvicorn
import multipart

print("fastapi:", fastapi.__version__)
print("uvicorn:", uvicorn.__version__)
print("python-multipart: OK")
PY
```

---

# 4. Model Weights

运行时需要：

```text
backend/models/segmentation/citys2acdc_40k_rein_head.pth
backend/models/segmentation/dinov2_converted_1024x1024.pth
```

权重不会提交到 Git。

---

## Download Automatically

网络正常时执行：

```bash
bash services/rein_seg/download_weights.sh
```

该脚本会：

```text
1. 下载 REIN Cityscapes → ACDC checkpoint
2. 下载 DINOv2 ViT-L/14 pretrained checkpoint
3. 转换 DINOv2 checkpoint
4. 将结果保存到 backend/models/segmentation/
```

---

## Reuse Existing Weights

如果服务器已有权重，可以直接创建软链接：

```bash
ln -sf \
/DATACENTER2/zhengying.xian/projects/Rein/checkpoints/citys2acdc_40k_rein_head.pth \
backend/models/segmentation/citys2acdc_40k_rein_head.pth
```

```bash
ln -sf \
/DATACENTER2/zhengying.xian/projects/Rein/checkpoints/dinov2_converted_1024x1024.pth \
backend/models/segmentation/dinov2_converted_1024x1024.pth
```

---

# 5. Start Service

进入项目根目录：

```bash
cd /DATACENTER2/zhengying.xian/workspace/weather
```

激活 REIN 环境：

```bash
conda activate rein
```

如果使用已有 REIN 工程：

```bash
export REIN_ROOT=/DATACENTER2/zhengying.xian/projects/Rein
```

启动：

```bash
python services/rein_seg/rein_server.py
```

默认监听：

```text
http://127.0.0.1:8001
```

正常情况下终端会显示：

```text
[REIN Server] Loading model
...
[REIN Server] Model loaded successfully
...
Uvicorn running on http://127.0.0.1:8001
```

---

# 6. Health Check

另开终端：

```bash
curl http://127.0.0.1:8001/health
```

正常返回示例：

```json
{
  "status": "ok",
  "model": {
    "name": "REIN-DINOv2-L-Mask2Former",
    "task": "semantic_segmentation",
    "classes": 19,
    "device": "cuda:0"
  }
}
```

---

# 7. Single Image Inference

接口：

```text
POST /segment
```

请求类型：

```text
multipart/form-data
```

示例：

```bash
curl -X POST \
-F "file=@test.png" \
http://127.0.0.1:8001/segment \
-o /tmp/rein_result.json
```

返回格式示例：

```json
{
  "schema_version": "1.0",
  "task": "segmentation",
  "model": "REIN-DINOv2-L-Mask2Former",
  "image": {
    "width": 1920,
    "height": 1080
  },
  "segmentation": {
    "format": "png_base64",
    "width": 1920,
    "height": 1080,
    "mask": "data:image/png;base64,..."
  },
  "classes_present": [
    {
      "id": 0,
      "name": "road"
    },
    {
      "id": 13,
      "name": "car"
    }
  ],
  "inference_ms": 123.4
}
```

---

# 8. API Fields

### `task`

固定：

```text
segmentation
```

### `model`

当前：

```text
REIN-DINOv2-L-Mask2Former
```

### `segmentation.mask`

Cityscapes palette 彩色语义分割 mask。

格式：

```text
data:image/png;base64,...
```

前端可以直接作为 `<img>` 的 `src` 使用。

### `classes_present`

当前帧预测中出现的语义类别。

例如：

```text
road
sidewalk
building
vegetation
sky
car
person
```

### `inference_ms`

单张图像模型推理时间，单位：

```text
ms
```

---

# 9. Integration with weather Backend

`weather` 后端通过环境变量配置 REIN 服务：

```dotenv
SEGMENTATION_SERVER_URL=http://127.0.0.1:8001
SEGMENTATION_TIMEOUT=10
```

调用关系：

```text
backend/app/core/perception.py
        ↓
POST http://127.0.0.1:8001/segment
        ↓
REIN Server
```

返回的：

```text
segmentation.mask
```

随后由：

```text
streamer.py
```

通过 WebSocket 发送到前端。

---

# 10. Notes

## Do not start multiple workers

REIN / DINOv2-L 模型显存占用较大。

服务应保持：

```text
workers = 1
```

不要启动：

```text
uvicorn --workers 4
```

否则每个 worker 都会单独加载一份模型，显存占用会成倍增加。

## Model loading

模型只在服务启动时加载一次：

```text
Start Server
    ↓
Load REIN once
    ↓
Keep model in GPU memory
    ↓
Process frame 1
Process frame 2
Process frame 3
...
```

不会每次请求重新加载 checkpoint。

## Current development fallback

如果 GitHub 网络不可用，可以继续使用：

```bash
export REIN_ROOT=/DATACENTER2/zhengying.xian/projects/Rein
```

不影响 `weather` 系统开发。

网络恢复后再补充：

```text
services/rein_seg/Rein
```

submodule 即可。