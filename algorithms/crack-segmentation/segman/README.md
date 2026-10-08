# SegMAN-S inference service

本服务已纳入 weather；从仓库根目录执行 `./deploy/scripts/start-segman.sh`，
脚本会进入本目录、加载本目录 .env、检查 checkpoint 并启动默认 5001 端口。
相对 SEGMAN_MODEL_PATH 和 SEGMAN_CONFIG_PATH 都相对本目录解析，
check_checkpoint.py 同样读取 SEGMAN_MODEL_PATH（命令行参数优先）。

本目录是系统当前使用的裂缝分割服务，模型为 SegMAN-S，接口与此前保持兼容：

- `GET /health`
- `POST /upload_image`，multipart 字段 `file`
- `POST /upload_batch`，重复的 multipart 字段 `files`
- `POST /upload_video`，multipart 字段 `file`

## 运行环境

SegMAN 官方实现的 NATTEN 与 selective-scan 算子依赖 NVIDIA CUDA。建议使用与训练 checkpoint 一致的 Linux、Python 3.10、PyTorch 2.1.2 和 CUDA 12.1 环境；macOS、MPS 与纯 CPU 不能运行此模型。

```bash
cd algorithms/crack-segmentation/segman
python3.10 -m venv .venv
source .venv/bin/activate
./install_gpu.sh
cp .env.example .env
set -a
source .env
set +a
python check_checkpoint.py
python app.py
```

默认 checkpoint 为 `models/best_IoU.crack_iter_36000.pth`，配置为
`configs/segman_s_omi30k.py`。模型输入为 `256×256`，类别顺序为
`background`、`crack`。

服务沿用原有响应字段与红色叠加图，因此前端无需修改。裂缝宽度单位仍是像素；转换成物理宽度需要相机标定。

模型实现安装自 [SegMAN 官方仓库](https://github.com/yunxiangfu2001/SegMAN)，并固定到 `9ced66ab27f23b0dbc1b0a2fe0ba42e133c55ac8` 以保证部署可复现。
