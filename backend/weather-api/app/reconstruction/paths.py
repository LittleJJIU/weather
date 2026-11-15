"""Explicit configuration and private output paths for Weather reconstruction."""
from pathlib import Path
from app.core.paths import BACKEND_ROOT, PROJECT_ROOT, RUNTIME_ROOT

PACKAGE_ROOT = Path(__file__).resolve().parent
CONFIG_ROOT = PACKAGE_ROOT / 'config'
OUTPUT_ROOT = RUNTIME_ROOT / 'event-simulations'


def project_path(value):
    """Resolve an application-generated path against the Weather workspace."""
    path = Path(value)
    return (path if path.is_absolute() else PROJECT_ROOT / path).resolve()
