"""Weather video reconstruction: timing."""
import numpy as np


def frame_mapping(timestamps, fps):
    """Hold frames on an aligned time grid; reject dropped or mistimed evidence."""
    stamps = np.asarray(timestamps, float)
    if stamps.ndim != 1 or len(stamps) < 2 or (not np.isfinite(stamps).all()) or (abs(
            stamps[0]) > 1e-06) or np.any(
                np.diff(stamps) <= 0) or (type(fps) is not int) or (not 1 <= fps <= 60):
        raise ValueError('Invalid source timeline or target FPS')
    grid = np.rint(stamps * fps).astype(int)
    if np.max(np.abs(grid / fps - stamps)) > 0.001 or np.any(np.diff(grid) <= 0):
        raise ValueError('Target grid cannot preserve every source frame and timestamp')
    return np.searchsorted(grid, np.arange(grid[-1] + 1), side='right') - 1
