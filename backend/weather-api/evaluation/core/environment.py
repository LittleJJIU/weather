import hashlib
import platform
import subprocess
from pathlib import Path


def _git(*args):
    result = subprocess.run(["git", *args], check=False, text=True, capture_output=True)
    return result.stdout.strip() if result.returncode == 0 else None


def file_sha256(path):
    path = Path(path)
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def environment_metadata(config, dataset):
    root = Path(__file__).resolve().parents[2]
    prompt = root / "app/services/inspection_agent/intent_recognizer.py"
    return {
        "git_commit": _git("rev-parse", "HEAD"),
        "git_dirty": bool(_git("status", "--porcelain")),
        "python": platform.python_version(),
        "mode": config["mode"],
        "components": dict(config["components"]),
        "model_configuration": {key: config[key] for key in
                                ("model", "models", "judge_model", "thinking_enabled")
                                if key in config},
        "dataset_id": dataset.dataset_id,
        "dataset_version": dataset.version,
        "dataset_sha256": dataset.sha256,
        "prompt_source_sha256": file_sha256(prompt),
    }
