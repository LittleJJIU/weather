"""Read legacy backend file references after the service-directory migration."""

from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_ROOT.parent.parent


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
