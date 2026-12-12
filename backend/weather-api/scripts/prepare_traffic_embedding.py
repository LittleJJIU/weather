"""Prepare the pinned, local-only Traffic embedding model in a fresh checkout."""
import hashlib
from pathlib import Path

from huggingface_hub import snapshot_download


def main():
    target = Path(__file__).resolve().parents[3] / ".runtime/traffic-models/bge-small-zh-v1.5"
    snapshot_download(
        repo_id="BAAI/bge-small-zh-v1.5", revision="7999e1d3359715c523056ef9478215996d62a620",
        local_dir=target, allow_patterns=["*.json", "vocab.txt", "model.safetensors"],
    )
    digest = hashlib.sha256()
    with (target / "model.safetensors").open("rb") as weights:
        for block in iter(lambda: weights.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != "354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026":
        raise RuntimeError("BGE model checksum mismatch")
    print(f"Verified Traffic embedding model in {target}")


if __name__ == "__main__":
    main()
