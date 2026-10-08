#!/usr/bin/env bash
set -euo pipefail

SEGMAN_SERVICE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SEGMAN_REPOSITORY="https://github.com/yunxiangfu2001/SegMAN.git"
SEGMAN_COMMIT="9ced66ab27f23b0dbc1b0a2fe0ba42e133c55ac8"
NATTEN_WHEELS="https://shi-labs.com/natten/wheels/"

cd "${SEGMAN_SERVICE_DIR}"
python -m pip install --upgrade pip
python -m pip install torch==2.1.2 torchvision==0.16.2 --index-url https://download.pytorch.org/whl/cu121
python -m pip install -r requirements-base.txt
python -m pip install openmim==0.3.9
python -m mim install "mmcv-full==1.7.2"
python -m pip install "natten==0.17.3+torch210cu121" -f "${NATTEN_WHEELS}"
python -m pip install "mmsegmentation @ git+${SEGMAN_REPOSITORY}@${SEGMAN_COMMIT}#subdirectory=segmentation"
python -m pip install "selective-scan @ git+${SEGMAN_REPOSITORY}@${SEGMAN_COMMIT}#subdirectory=kernels/selective_scan"
