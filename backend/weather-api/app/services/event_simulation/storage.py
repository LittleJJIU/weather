"""Private task folders, atomic status interchange and cross-process exclusion."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re

from app.core.paths import RUNTIME_ROOT

ROOT = RUNTIME_ROOT / "event-simulations"
JOB_ID = re.compile(r"^[0-9a-f]{32}$")
ARTIFACTS = {"oblique": "oblique.mp4", "overview": "overview.mp4", "follow": "follow.mp4"}


def job_folder(job_id: str) -> Path:
    if not JOB_ID.fullmatch(job_id):
        raise ValueError("Invalid reconstruction job identifier")
    return ROOT / "jobs" / job_id


def atomic_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding="utf8")
    temporary.replace(path)


def read_json(path: Path, limit: int = 8 * 1024 * 1024):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError("Invalid reconstruction metadata")
    return json.loads(path.read_text(encoding="utf8"))


@contextmanager
def process_lock(name: str):
    """Yield availability; the operating system releases a crashed process's lock."""
    if name not in {"dispatcher", "execution", "submission"}:
        raise ValueError("Invalid task lock")
    ROOT.mkdir(parents=True, exist_ok=True)
    handle = (ROOT / (name + ".lock")).open("a+b")
    locked = False
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError:
            pass
        yield locked
    finally:
        if locked:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()
