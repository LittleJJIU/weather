"""Bounded, read-only browser replay data from the frozen reconstruction artifacts.

The public format contains no source paths, calibration internals or credentials.
It also supports completed jobs created before interactive playback was added.
"""
import math

from .storage import read_json

MAX_FRAMES = 3600
MAX_TRACKS = 300
MAX_STATES = 240000


def finite(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("Non-finite replay value")
    return float(value)


def rectangles(values):
    if not isinstance(values, list) or len(values) > 12000:
        raise ValueError("Road surface exceeds browser replay limits")
    result = []
    for value in values:
        if len(value) != 4:
            raise ValueError("Invalid road rectangle")
        row = [round(finite(v), 4) for v in value]
        if max(abs(v) for v in row) > 100000:
            raise ValueError("Invalid road extent")
        if row[2] > row[0] and row[3] > row[1]:
            result.append(row)
    return result


def load_playback(folder, *, job_id, event_id, target_ids):
    scenario = read_json(folder / "reconstruction" / "scenario.json", limit=32 * 1024 * 1024)
    times = scenario["metadata"]["ts"]
    tracks = scenario["tracks"]
    if (not 1 < len(times) <= MAX_FRAMES or scenario["length"] != len(times)
            or not 0 < len(tracks) <= MAX_TRACKS or len(times) * len(tracks) > MAX_STATES):
        raise ValueError("Reconstruction exceeds browser replay limits")
    times = [finite(t) for t in times]
    if times[0] < 0 or times[-1] - times[0] > 30.1 or any(
            b <= a for a, b in zip(times, times[1:])):
        raise ValueError("Invalid reconstruction timeline")
    origin = times[0]
    times = [round(t - origin, 6) for t in times]
    repeated = set(scenario["metadata"].get("repeat_frame_indices", []))
    vehicles, points = [], []
    target_ids = {str(v) for v in target_ids}
    for ident, track in tracks.items():
        ident = str(ident)
        if len(ident) > 64:
            raise ValueError("Invalid track identifier")
        state = track["state"]
        if any(len(state[key]) != len(times) for key in (
                "valid", "position", "heading", "velocity", "width", "length", "height")):
            raise ValueError("Misaligned replay states")
        valid = [i for i, flag in enumerate(state["valid"]) if flag]
        if not valid:
            continue
        first = valid[0]
        dimensions = {key: round(finite(state[key][first]), 4)
                      for key in ("width", "length", "height")}
        if any(not .1 <= value <= 40 for value in dimensions.values()):
            raise ValueError("Invalid vehicle dimensions")
        samples = []
        for index, flag in enumerate(state["valid"]):
            if not flag:
                samples.append(None)
                continue
            x, y = [finite(v) for v in state["position"][index][:2]]
            heading = finite(state["heading"][index])
            vx, vy = [finite(v) for v in state["velocity"][index][:2]]
            if max(abs(x), abs(y)) > 100000:
                raise ValueError("Invalid replay extent")
            speed = math.hypot(vx, vy)
            # A corrupt velocity must not become a plausible-looking measurement.
            samples.append([round(x, 4), round(y, 4), round(heading, 6),
                            round(speed, 4) if speed <= 100 and index not in repeated else None])
            points.append((x, y))
        # The reconstruction stores zero velocity for duplicated source frames.
        # That is not evidence of stopping. Estimate speed only inside a short,
        # continuously valid run bracketed by two independent velocity samples.
        for index in sorted(repeated):
            if not 0 <= index < len(samples) or samples[index] is None:
                continue
            left, right = index - 1, index + 1
            while left >= 0 and left in repeated and samples[left] is not None:
                left -= 1
            while right < len(samples) and right in repeated and samples[right] is not None:
                right += 1
            if left < 0 or right >= len(samples):
                continue
            a, b = samples[left], samples[right]
            if (a is None or b is None or a[3] is None or b[3] is None
                    or times[right] - times[left] > .5):
                continue
            fraction = (times[index] - times[left]) / (times[right] - times[left])
            samples[index][3] = round(a[3] + (b[3] - a[3]) * fraction, 4)
        metadata = track.get("metadata", {})
        vehicles.append({"id": ident, "class_name": metadata.get("detected_class", "vehicle"),
                         "dimensions_m": dimensions, "is_event_target": ident in target_ids,
                         "samples": samples})
    if not vehicles:
        raise ValueError("No supported browser replay states")
    bounds = [[round(min(p[axis] for p in points) - 8, 4) for axis in (0, 1)],
              [round(max(p[axis] for p in points) + 8, 4) for axis in (0, 1)]]
    road = {"surfaces": [], "context": []}
    path = folder / "presentation" / "road" / "model.json"
    if path.is_file():
        model = read_json(path)
        road["surfaces"] = rectangles(model.get("surface_rectangles_m", []))
        for layer in model.get("layout", {}).get("context_layers", [])[:8]:
            if layer.get("kind") in {"schematic_paving", "schematic_edge", "image_supported_green"}:
                road["context"].append({"kind": layer["kind"],
                                        "rectangles": rectangles(layer.get("rectangles_m", []))})
        if len(road["surfaces"]) + sum(len(layer["rectangles"]) for layer in road["context"]) > 12000:
            raise ValueError("Road geometry exceeds browser replay limits")
    return {"schema_version": 1, "job_id": job_id, "event_id": event_id,
            "coordinate_system": "x_right_y_up_ground_m", "times": times,
            "duration_seconds": times[-1], "bounds_m": bounds, "vehicles": vehicles,
            "road": road, "estimation": {"metric_validated": False,
            "speed_source": "reconstructed_ground_velocity",
            "repeated_frame_speed_policy": "interpolate_bracketed_continuous_valid_run_at_most_0.5s",
            "distance_source": "reconstructed_ground_oriented_footprints",
            "note": "速度与距离由单目视频重建估计，未经实测尺度标定；包络重叠不等于实际碰撞。"}}
