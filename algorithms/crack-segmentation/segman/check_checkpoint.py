"""Validate the deploy checkpoint without importing CUDA-only SegMAN modules."""

import os
import sys

import torch


DEFAULT_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "models",
    "best_IoU.crack_iter_36000.pth",
)


def main() -> int:
    checkpoint_path = (
        sys.argv[1] if len(sys.argv) > 1
        else os.environ.get("SEGMAN_MODEL_PATH", DEFAULT_PATH)
    )
    if not os.path.isabs(checkpoint_path):
        checkpoint_path = os.path.join(os.path.dirname(__file__), checkpoint_path)
    try:
        try:
            checkpoint = torch.load(
                checkpoint_path, map_location="cpu", weights_only=False
            )
        except TypeError:
            checkpoint = torch.load(checkpoint_path, map_location="cpu")
    except Exception as exc:
        print(f"invalid checkpoint: {exc}", file=sys.stderr)
        return 1

    if not isinstance(checkpoint, dict) or "state_dict" not in checkpoint:
        print("invalid checkpoint: missing state_dict", file=sys.stderr)
        return 1

    state_dict = checkpoint["state_dict"]
    required = {
        "backbone.patch_embed.0.weight": (32, 3, 3, 3),
        "backbone.layers.0.blocks.0.token_mixer.qkv.weight": (192, 64, 1, 1),
        "decode_head.conv_seg.weight": (2, 144, 1, 1),
    }
    errors = []
    for key, expected_shape in required.items():
        value = state_dict.get(key)
        if value is None:
            errors.append(f"missing {key}")
        elif tuple(value.shape) != expected_shape:
            errors.append(
                f"{key}: expected {expected_shape}, got {tuple(value.shape)}"
            )

    meta = checkpoint.get("meta", {})
    classes = tuple(meta.get("CLASSES", ()))
    if classes and classes != ("background", "crack"):
        errors.append(f"unexpected classes: {classes}")

    if errors:
        print("invalid SegMAN-S checkpoint: " + "; ".join(errors), file=sys.stderr)
        return 1

    elements = sum(
        value.numel() for value in state_dict.values() if hasattr(value, "numel")
    )
    print(
        f"ok: SegMAN-S, classes={classes or ('background', 'crack')}, "
        f"state_entries={len(state_dict)}, tensor_elements={elements}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
