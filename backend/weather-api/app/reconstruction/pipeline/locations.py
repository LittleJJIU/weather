"""Weather video reconstruction: pipeline.locations."""
from pathlib import Path


def output_root(value, project_root):
    """Resolve an explicit result parent without overwriting existing runs."""
    project_root = Path(project_root).resolve()
    path = Path(
        value).expanduser() if value is not None else project_root / 'results' / 'video_to_sim'
    path = (path if path.is_absolute() else project_root / path).resolve()
    if not path.is_relative_to(project_root):
        raise ValueError('Output directory must be inside the project workspace')
    relative = path.relative_to(project_root)
    if relative.parts and relative.parts[0].lower() in ('.git', '.agents', '.codex', '.aws'):
        raise ValueError('Output directory cannot use repository or credential metadata')
    return path


def stage_output(value, project_root):
    path = output_root(value, project_root)
    if path == Path(project_root).resolve():
        raise ValueError('A stage must use its own new output directory')
    return path
