"""All media paths are generated and confined to a private runtime directory."""
from pathlib import Path
from fastapi import HTTPException
from app.core.paths import RUNTIME_ROOT

ROOT = RUNTIME_ROOT / 'tunnel'


def media_path(relative):
    candidate = (ROOT / relative).resolve()
    if not candidate.is_relative_to(ROOT.resolve()):
        raise HTTPException(404, '文件不存在')
    return candidate


def existing_file(relative):
    path = media_path(relative)
    if not path.is_file():
        raise HTTPException(404, '文件不存在')
    return path
