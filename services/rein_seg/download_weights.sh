#!/usr/bin/env bash

set -e

SERVICE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

WEATHER_ROOT="$(cd "${SERVICE_DIR}/../.." && pwd)"

MODEL_DIR="${WEATHER_ROOT}/backend/models/segmentation"

REIN_ROOT="${SERVICE_DIR}/Rein"

mkdir -p "${MODEL_DIR}"


echo "========================================"
echo "Downloading REIN Cityscapes -> ACDC"
echo "========================================"

wget -c \
https://github.com/w1oves/Rein/releases/download/Cityscapes/citys2acdc_40k_rein_head.pth \
-O "${MODEL_DIR}/citys2acdc_40k_rein_head.pth"


echo "========================================"
echo "Downloading DINOv2 ViT-L"
echo "========================================"

wget -c \
https://dl.fbaipublicfiles.com/dinov2/dinov2_vitl14/dinov2_vitl14_pretrain.pth \
-O "${MODEL_DIR}/dinov2_vitl14_pretrain.pth"


echo "========================================"
echo "Converting DINOv2 checkpoint"
echo "========================================"

python \
"${REIN_ROOT}/tools/convert_models/convert_dinov2.py" \
"${MODEL_DIR}/dinov2_vitl14_pretrain.pth" \
"${MODEL_DIR}/dinov2_converted_1024x1024.pth" \
--height 1024 \
--width 1024


echo "========================================"
echo "Done"
echo "========================================"

echo "${MODEL_DIR}/citys2acdc_40k_rein_head.pth"
echo "${MODEL_DIR}/dinov2_converted_1024x1024.pth"