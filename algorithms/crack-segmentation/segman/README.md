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

视频结果为 H.264 / yuv420p 编码的 MP4，启用 faststart 供浏览器播放。
编码使用 `requirements-base.txt` 中的 `imageio-ffmpeg`（Linux wheel 自带 FFmpeg），
升级已有环境时需重新安装该依赖。奇数尺寸会在右侧或底部补一个像素以满足编码要求。

`/upload_video` 保持 MP4 响应体，在 `X-Segmentation-Metadata` 响应头中返回 JSON：
`average_width`、`min_width`、`max_width`、`width_unit`（px）、`type`、`crack_pixels`、`frame_count`。
平均宽度采用裂缝区域各像素到背景距离的两倍，按所有视频帧中的裂缝像素加权平均；
背景和无裂缝帧不参与。达到 `SEGMAN_DANGER_WIDTH_PX`（默认 20 px）判为危险裂缝，
其余有裂缝的视频为普通裂缝，无裂缝视频不生成告警。此处不统计独立裂缝条数。
最小、最大宽度分别取视频所有有裂缝帧中的实际极值，空白帧不参与；
无裂缝视频的三个宽度值均为零。图片的 `min_width` 同样返回实际最小值。

上传时可附加 `?progress_id=<32 位随机小写十六进制 ID>`，然后通过
`GET /video_progress/<ID>` 查询该请求的真实进度。响应包含 `stage`
（preparing/processing/encoding/completed/error）、`processed_frames`、
`total_frames` 和 `percent`。未知总帧数时后两项为 null，不估算百分比；
帧处理完成后单独报告编码阶段，结果可返回时才标记 completed。
省略 progress_id 时保持原有 MP4 上传接口兼容。进度保存在当前服务进程内，
终态保留约十分钟供查询，最多跟踪 128 个请求；重启后不保留进度。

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
