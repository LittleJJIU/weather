import argparse
import base64
import io
import os
import sys
import threading
import time
from pathlib import Path

import cv2
import numpy as np
import torch
import uvicorn
from fastapi import FastAPI, File, HTTPException, UploadFile
from PIL import Image


# ============================================================
# 项目路径
# ============================================================

SERVICE_ROOT = Path(__file__).resolve().parent
WEATHER_ROOT = SERVICE_ROOT.parent.parent

REIN_ROOT = Path(
    os.getenv(
        "REIN_ROOT",
        SERVICE_ROOT / "Rein"
    )
).resolve()

MODEL_DIR = WEATHER_ROOT / "backend" / "models" / "segmentation"

DEFAULT_CONFIG = MODEL_DIR / "rein_config.py"
DEFAULT_CHECKPOINT = MODEL_DIR / "citys2acdc_40k_rein_head.pth"
DEFAULT_BACKBONE = MODEL_DIR / "dinov2_converted_1024x1024.pth"


if not REIN_ROOT.exists():
    raise RuntimeError(
        f"REIN source not found: {REIN_ROOT}\n"
        "Run:\n"
        "git submodule update --init --recursive"
    )


# 让 Python 能找到：
# services/rein_seg/Rein/rein/
sys.path.insert(0, str(REIN_ROOT))


# ============================================================
# REIN / MMSeg imports
# ============================================================

# 必须 import rein，注册自定义 backbone / segmentor
import rein  # noqa: F401

from mmengine.config import Config
from mmengine.registry import init_default_scope
from mmengine.runner.checkpoint import _load_checkpoint

from mmseg.apis import inference_model
from mmseg.registry import MODELS
from mmseg.utils import get_classes, get_palette


# ============================================================
# FastAPI
# ============================================================

app = FastAPI(
    title="REIN Semantic Segmentation Service",
    version="1.0.0",
)


MODEL = None
MODEL_INFO = {}

DEVICE = "cuda:0"

MODEL_LOCK = threading.Lock()

CLASSES = get_classes("cityscapes")
PALETTE = get_palette("cityscapes")


# ============================================================
# checkpoint helpers
# ============================================================

def unwrap_state_dict(checkpoint):
    """
    同时兼容：

    1.
    {
        "state_dict": {...}
    }

    2.
    OrderedDict(
        backbone.reins.xxx=...
        decode_head.xxx=...
    )
    """

    if (
        isinstance(checkpoint, dict)
        and "state_dict" in checkpoint
        and isinstance(checkpoint["state_dict"], dict)
    ):
        return checkpoint["state_dict"]

    return checkpoint


def load_rein_model(
    config_path: Path,
    checkpoint_path: Path,
    backbone_path: Path,
    device: str,
):
    """
    构建：

        DINOv2-L
            +
        REIN
            +
        Mask2Former

    不调用官方 init_model.py，
    因为 release 的 citys2acdc checkpoint
    本身就是 OrderedDict，没有外层 state_dict。
    """

    global MODEL
    global MODEL_INFO
    global DEVICE

    DEVICE = device

    for path in (
        config_path,
        checkpoint_path,
        backbone_path,
    ):
        if not path.exists():
            raise FileNotFoundError(str(path))

    print("=" * 70)
    print("[REIN Server] Loading model")
    print(f"config     : {config_path}")
    print(f"checkpoint : {checkpoint_path}")
    print(f"backbone   : {backbone_path}")
    print(f"device     : {device}")
    print("=" * 70)

    # --------------------------------------------------------
    # 1. config
    # --------------------------------------------------------

    cfg = Config.fromfile(str(config_path))

    # 禁止 config 自己再加载 backbone
    if "init_cfg" in cfg.model.backbone:
        cfg.model.backbone.init_cfg = None

    if "pretrained" in cfg.model:
        cfg.model.pretrained = None

    cfg.model.train_cfg = None

    if "test_pipeline" not in cfg:
        cfg.test_pipeline = [
            dict(
                type="LoadImageFromFile",
            ),
            dict(
                type="Resize",
                scale=(1920, 1080),
                keep_ratio=True,
            ),
            dict(
                type="PackSegInputs",
            ),
        ]

    init_default_scope(
        cfg.get("default_scope", "mmseg")
    )

    # --------------------------------------------------------
    # 2. build model architecture
    # --------------------------------------------------------

    model = MODELS.build(cfg.model)

    # --------------------------------------------------------
    # 3. REIN + Mask2Former head
    # --------------------------------------------------------

    rein_checkpoint = torch.load(
        str(checkpoint_path),
        map_location="cpu",
    )

    rein_state = unwrap_state_dict(
        rein_checkpoint
    )

    # --------------------------------------------------------
    # 4. DINOv2 backbone
    # --------------------------------------------------------

    backbone_checkpoint = _load_checkpoint(
        str(backbone_path),
        map_location="cpu",
    )

    backbone_state = unwrap_state_dict(
        backbone_checkpoint
    )

    # --------------------------------------------------------
    # 5. merge
    # --------------------------------------------------------

    full_state = dict(rein_state)

    for key, value in backbone_state.items():

        if key.startswith("backbone."):
            full_key = key
        else:
            full_key = f"backbone.{key}"

        full_state[full_key] = value

    missing_keys, unexpected_keys = model.load_state_dict(
        full_state,
        strict=False,
    )

    print(
        f"[REIN Server] missing keys: "
        f"{len(missing_keys)}"
    )

    print(
        f"[REIN Server] unexpected keys: "
        f"{len(unexpected_keys)}"
    )

    if unexpected_keys:
        print(
            "[REIN Server] first unexpected keys:",
            unexpected_keys[:10],
        )

    # --------------------------------------------------------
    # 6. metadata
    # --------------------------------------------------------

    model.dataset_meta = {
        "classes": CLASSES,
        "palette": PALETTE,
    }

    model.cfg = cfg

    # --------------------------------------------------------
    # 7. GPU
    # --------------------------------------------------------

    model.to(device)
    model.eval()

    MODEL = model

    MODEL_INFO = {
        "name": "REIN-DINOv2-L-Mask2Former",
        "task": "semantic_segmentation",
        "classes": len(CLASSES),
        "device": device,
    }

    print("[REIN Server] Model loaded successfully")
    print("=" * 70)


# ============================================================
# mask visualization
# ============================================================

def colorize_mask(
    sem_seg: torch.Tensor,
) -> np.ndarray:

    sem_seg = (
        sem_seg.data
        .squeeze(0)
        .detach()
        .cpu()
    )

    height, width = sem_seg.shape

    output = torch.zeros(
        (height, width, 3),
        dtype=torch.uint8,
    )

    ids = torch.unique(
        sem_seg
    ).tolist()

    for class_id in ids:

        class_id = int(class_id)

        if not 0 <= class_id < len(CLASSES):
            continue

        color = torch.tensor(
            PALETTE[class_id],
            dtype=torch.uint8,
        )

        output[
            sem_seg == class_id
        ] = color

    return output.numpy()


def png_base64(
    image: np.ndarray,
) -> str:

    pil_image = Image.fromarray(
        image.astype(np.uint8),
        mode="RGB",
    )

    buffer = io.BytesIO()

    pil_image.save(
        buffer,
        format="PNG",
        optimize=True,
    )

    encoded = base64.b64encode(
        buffer.getvalue()
    ).decode("utf-8")

    return (
        "data:image/png;base64,"
        + encoded
    )


# ============================================================
# API
# ============================================================

@app.get("/health")
def health():

    return {
        "status": (
            "ok"
            if MODEL is not None
            else "not_loaded"
        ),
        "model": MODEL_INFO,
    }


@app.post("/segment")
def segment(
    file: UploadFile = File(...),
):

    if MODEL is None:
        raise HTTPException(
            status_code=503,
            detail="REIN model is not loaded",
        )

    try:

        # ----------------------------------------------------
        # image decode
        # ----------------------------------------------------

        image_bytes = file.file.read()

        if not image_bytes:
            raise HTTPException(
                status_code=400,
                detail="Empty image",
            )

        array = np.frombuffer(
            image_bytes,
            dtype=np.uint8,
        )

        frame = cv2.imdecode(
            array,
            cv2.IMREAD_COLOR,
        )

        if frame is None:
            raise HTTPException(
                status_code=400,
                detail="Invalid image",
            )

        original_h, original_w = (
            frame.shape[:2]
        )

        # ----------------------------------------------------
        # inference
        # ----------------------------------------------------

        if DEVICE.startswith("cuda"):
            torch.cuda.synchronize()

        started_at = time.perf_counter()

        # 一张 GPU 同时只处理一个请求
        with MODEL_LOCK:

            with torch.inference_mode():

                result = inference_model(
                    MODEL,
                    frame,
                )

        if DEVICE.startswith("cuda"):
            torch.cuda.synchronize()

        inference_ms = (
            time.perf_counter()
            - started_at
        ) * 1000

        # ----------------------------------------------------
        # class-id mask
        # ----------------------------------------------------

        pred_ids = (
            result.pred_sem_seg.data
            .squeeze(0)
            .detach()
            .cpu()
            .numpy()
        )

        # ----------------------------------------------------
        # color mask
        # ----------------------------------------------------

        mask_rgb = colorize_mask(
            result.pred_sem_seg
        )

        # 防止模型输出尺寸和输入尺寸不同
        if (
            mask_rgb.shape[0] != original_h
            or mask_rgb.shape[1] != original_w
        ):

            mask_rgb = cv2.resize(
                mask_rgb,
                (
                    original_w,
                    original_h,
                ),
                interpolation=cv2.INTER_NEAREST,
            )

        # ----------------------------------------------------
        # 当前图片出现了哪些类别
        # ----------------------------------------------------

        classes_present = []

        for class_id in np.unique(pred_ids):

            class_id = int(class_id)

            if (
                0 <= class_id
                < len(CLASSES)
            ):

                classes_present.append(
                    {
                        "id": class_id,
                        "name": CLASSES[class_id],
                    }
                )

        # ----------------------------------------------------
        # response
        # ----------------------------------------------------

        return {
            "schema_version": "1.0",

            "task": "segmentation",

            "model": MODEL_INFO["name"],

            "image": {
                "width": original_w,
                "height": original_h,
            },

            "segmentation": {
                "format": "png_base64",

                "width": original_w,
                "height": original_h,

                "mask": png_base64(
                    mask_rgb
                ),
            },

            "classes_present":
                classes_present,

            "inference_ms":
                round(inference_ms, 1),
        }

    except HTTPException:
        raise

    except Exception as exc:

        print(
            "[REIN Server] Error:",
            repr(exc),
        )

        raise HTTPException(
            status_code=500,
            detail=str(exc),
        ) from exc


# ============================================================
# main
# ============================================================

def parse_args():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG),
    )

    parser.add_argument(
        "--checkpoint",
        default=str(DEFAULT_CHECKPOINT),
    )

    parser.add_argument(
        "--backbone",
        default=str(DEFAULT_BACKBONE),
    )

    parser.add_argument(
        "--device",
        default="cuda:0",
    )

    parser.add_argument(
        "--host",
        default="127.0.0.1",
    )

    parser.add_argument(
        "--port",
        type=int,
        default=8001,
    )

    return parser.parse_args()


if __name__ == "__main__":

    args = parse_args()

    load_rein_model(
        Path(args.config),
        Path(args.checkpoint),
        Path(args.backbone),
        args.device,
    )

    print(
        f"[REIN Server] "
        f"http://{args.host}:{args.port}"
    )

    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        workers=1,
    )