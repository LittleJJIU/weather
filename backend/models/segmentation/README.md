# Semantic Segmentation Models

本目录用于存放语义分割模型的配置文件与权重文件。

当前默认模型：

- Backbone: DINOv2-L
- Adaptation: REIN
- Decoder: Mask2Former
- Training domain: Cityscapes
- Target / evaluation domain: ACDC
- Number of classes: 19

---

## Directory Structure

```text
backend/models/segmentation/
├── rein_config.py
├── citys2acdc_40k_rein_head.pth
├── dinov2_converted_1024x1024.pth
└── README.md
```

其中：

### `rein_config.py`

REIN 官方 Cityscapes → ACDC 40k 配置文件。

### `citys2acdc_40k_rein_head.pth`

REIN 官方发布的参数高效微调权重，主要包含：

```text
backbone.reins.*
decode_head.*
```

即：

```text
REIN
+
Mask2Former segmentation head
```

该 checkpoint 不包含完整 DINOv2 backbone。

### `dinov2_converted_1024x1024.pth`

DINOv2 ViT-L/14 backbone 权重，已转换为 REIN 1024×1024 推理所需格式。

---

## Model Weights

模型权重体积较大，不提交到 Git 仓库。

项目 `.gitignore` 已忽略：

```text
*.pth
*.pt
```

因此部署时需要单独准备权重。

如果网络正常，可以执行：

```bash
bash services/rein_seg/download_weights.sh
```

脚本会下载：

```text
citys2acdc_40k_rein_head.pth
dinov2_vitl14_pretrain.pth
```

并将 DINOv2 权重转换为：

```text
dinov2_converted_1024x1024.pth
```

---

## Local Development

如果服务器已经存在可正常运行的 REIN 工程，例如：

```text
/DATACENTER2/zhengying.xian/projects/Rein
```

可以直接复用已有权重，而无需重复下载。

例如创建软链接：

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

检查：

```bash
ls -lh backend/models/segmentation
```

---

## Inference Service

本目录只负责保存模型资源。

实际 REIN 推理服务位于：

```text
services/rein_seg/
```

启动方式：

```bash
python services/rein_seg/rein_server.py
```

默认服务地址：

```text
http://127.0.0.1:8001
```

健康检查：

```bash
curl http://127.0.0.1:8001/health
```

单图语义分割接口：

```text
POST /segment
```

详细使用方式见：

```text
services/rein_seg/README.md
```