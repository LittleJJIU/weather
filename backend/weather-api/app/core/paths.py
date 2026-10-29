"""Shared project paths and compatibility helpers for migrated local data."""

import shutil
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_ROOT.parent.parent
RUNTIME_ROOT = PROJECT_ROOT / ".runtime" / "weather-api"
CONFIG_ROOT = RUNTIME_ROOT / "config"


def runtime_config_path(filename: str) -> Path:
    """Return an orderly runtime config path, migrating the old root file once."""
    if Path(filename).name != filename:
        raise ValueError("runtime config filename must not contain a directory")

    target = CONFIG_ROOT / filename
    legacy = BACKEND_ROOT / filename
    target.parent.mkdir(parents=True, exist_ok=True)

    if not target.exists() and legacy.is_file():
        try:
            legacy.replace(target)
        except FileNotFoundError:
            # Another service process may have completed the same migration.
            if not target.exists():
                raise
        except OSError:
            # Cross-volume moves are uncommon but possible in development setups.
            try:
                shutil.copy2(legacy, target)
                legacy.unlink()
            except FileNotFoundError:
                if not target.exists():
                    raise
    return target


def migrated_backend_path(value: str) -> str:
    """Relocate missing old-repository paths without changing URLs or DB rows."""
    if not value or value == "simulation" or "://" in value:
        return value
    path = Path(value).expanduser()
    if path.exists():
        return value
    if path.is_absolute():
        try:
            relative = path.relative_to(PROJECT_ROOT / "backend")
        except ValueError:
            return value
    elif path.parts[0] == "backend":
        relative = Path(*path.parts[1:])
    else:
        return value
    if not relative.parts or relative.parts[0] in {"weather-api", "inspection-api"}:
        return value
    migrated = BACKEND_ROOT / relative
    return str(migrated) if migrated.exists() else value
