import os
import sys
import time
import argparse
import json
import numpy as np
import cv2
import imageio_ffmpeg
from pathlib import Path

try:
    from metadrive import MetaDriveEnv
    from metadrive.policy.idm_policy import IDMPolicy
except ImportError as exc:
    print(
        f"CRITICAL: MetaDrive import failed in {sys.executable}: {exc}. "
        "Install the simulation dependencies in the backend Python environment.",
        file=sys.stderr,
    )
    sys.exit(1)


# ---------------------------------------------------------------------------
# Panda3D world → image-pixel projection
# ---------------------------------------------------------------------------

def _get_annotation_camera(env):
    """
    Return (cam_np, lens, render_np) for the camera that actually rendered
    the last frame.  MetaDrive's main rendering is done by Panda3D's built-in
    camera (engine.cam / engine.camera), NOT by a named sensor.
    Falls back gracefully so callers can check `if cam_np is None`.
    """
    try:
        cam_np   = env.engine.cam          # Panda3D NodePath of the active camera
        lens     = cam_np.node().getLens()
        render_np = env.engine.render      # root of the scene graph (world origin)
        # Quick sanity – make sure the lens has a valid FOV
        fov = lens.getFov()
        print(f"INFO: Annotation camera ready. FOV={fov[0]:.1f}×{fov[1]:.1f}")
        return cam_np, lens, render_np
    except Exception as e:
        print(f"WARNING: Could not get annotation camera: {e}")
        return None, None, None


def _project_point(world_xyz, cam_np, render_np, lens, W, H):
    """
    Project a 3-D world point to pixel coordinates (px, py).
    Returns None if the point is behind the camera or outside valid range.
    """
    from panda3d.core import Point3, Point2
    pt3 = Point3(float(world_xyz[0]), float(world_xyz[1]), float(world_xyz[2]))
    # Transform from world (render_np) space to camera local space
    cam_space = cam_np.getRelativePoint(render_np, pt3)
    p2d = Point2()
    if not lens.project(cam_space, p2d):
        return None                         # behind camera
    px = int((p2d.x + 1) / 2 * W)
    py = int((1 - p2d.y) / 2 * H)          # Panda3D Y is bottom-up → flip
    return (px, py)


def _vehicle_screen_bbox(vehicle, cam_np, render_np, lens, W, H):
    """
    Project a vehicle's 3-D bounding-box corners (4 ground + 4 roof) onto
    the image plane and return the axis-aligned pixel rect (x1,y1,x2,y2).
    Returns None if fewer than 2 corners project onto the image.
    """
    try:
        corners_2d = vehicle.bounding_box          # list of 4 (x, y) world pts
        vh = float(getattr(vehicle, "HEIGHT", 1.5) or 1.5)

        pixels = []
        for (x, y) in corners_2d:
            for z in (0.0, vh):
                pt = _project_point((x, y, z), cam_np, render_np, lens, W, H)
                if pt is not None:
                    # accept points slightly outside frame (will be clamped)
                    if -W <= pt[0] <= 2 * W and -H <= pt[1] <= 2 * H:
                        pixels.append(pt)

        if len(pixels) < 2:
            return None

        xs = [p[0] for p in pixels]
        ys = [p[1] for p in pixels]
        x1 = max(0, min(xs));  y1 = max(0, min(ys))
        x2 = min(W, max(xs));  y2 = min(H, max(ys))

        if x2 - x1 < 4 or y2 - y1 < 4:           # too small
            return None
        if (x2 - x1) > W * 0.95 and (y2 - y1) > H * 0.95:  # fills whole frame
            return None

        return (x1, y1, x2, y2)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Vehicle enumeration
# ---------------------------------------------------------------------------

def _get_scene_vehicles(env):
    """
    Return list of (role, vehicle_object) for all vehicles visible in
    the scene.  Tries every known MetaDrive API path defensively.
    """
    seen   = set()
    result = []

    def _add(role, v):
        vid = id(v)
        if vid not in seen and hasattr(v, "bounding_box") and hasattr(v, "position"):
            seen.add(vid)
            result.append((role, v))

    # ---- ego / controllable agents -----------------------------------------
    try:
        _add("ego", env.agent)
    except Exception:
        pass
    try:
        for v in env.agents.values():
            _add("ego", v)
    except Exception:
        pass

    # ---- traffic vehicles: try several API paths ---------------------------
    for path_fn in [
        lambda: env.engine.traffic_manager.spawned_objects.values(),
        lambda: env.engine.traffic_manager.vehicles,
        lambda: env.engine._spawned_objects.values(),
        lambda: env.engine.object_manager.objects.values(),
    ]:
        try:
            for v in path_fn():
                _add("traffic", v)
            if len(result) > 1:
                break
        except Exception:
            continue

    return result


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------

def _draw_annotations(frame, annotations):
    """
    Draw bounding boxes + labels onto *frame* (BGR uint8) in-place.
    *annotations*: list of dicts with keys role, bbox, speed_kmh, class_name.
    """
    EGO_COLOR     = (0, 220, 100)    # green
    TRAFFIC_COLOR = (0, 200, 255)    # cyan
    BRACKET       = 8

    for ann in annotations:
        bbox = ann.get("bbox")
        if bbox is None:
            continue
        x1, y1, x2, y2 = bbox
        role  = ann.get("role", "traffic")
        color = EGO_COLOR if role == "ego" else TRAFFIC_COLOR

        # Semi-transparent fill
        overlay = frame.copy()
        cv2.rectangle(overlay, (x1, y1), (x2, y2), color, -1)
        cv2.addWeighted(overlay, 0.07, frame, 0.93, 0, frame)

        # Solid border
        cv2.rectangle(frame, (x1, y1), (x2, y2), color, 1)

        # Corner brackets
        for cx, cy in [(x1, y1), (x2, y1), (x1, y2), (x2, y2)]:
            dx = BRACKET if cx == x1 else -BRACKET
            dy = BRACKET if cy == y1 else -BRACKET
            cv2.line(frame, (cx, cy), (cx + dx, cy), color, 2)
            cv2.line(frame, (cx, cy), (cx, cy + dy), color, 2)

        # Label
        speed     = ann.get("speed_kmh")
        cls_name  = "EGO" if role == "ego" else ann.get("class_name", "CAR").upper()
        label     = f"{cls_name}  {speed:.0f}km/h" if speed is not None else cls_name

        font       = cv2.FONT_HERSHEY_SIMPLEX
        fscale     = 0.38
        (tw, th), _ = cv2.getTextSize(label, font, fscale, 1)
        lx = x1
        ly = max(y1 - 3, th + 3)
        cv2.rectangle(frame, (lx, ly - th - 3), (lx + tw + 6, ly + 2), color, -1)
        cv2.putText(frame, label, (lx + 3, ly - 1), font, fscale,
                    (0, 0, 0), 1, cv2.LINE_AA)

    return frame


# ---------------------------------------------------------------------------
# Per-frame annotation record for JSON export
# ---------------------------------------------------------------------------

def _build_frame_record(frame_id, timestamp, vehicles_data, W, H):
    record = {"frame_id": frame_id, "time": round(timestamp, 4), "annotations": []}
    for idx, (role, v, bbox) in enumerate(vehicles_data):
        if bbox is None:
            continue
        x1, y1, x2, y2 = bbox
        cx_n = round((x1 + x2) / 2 / W, 6)
        cy_n = round((y1 + y2) / 2 / H, 6)
        w_n  = round((x2 - x1) / W, 6)
        h_n  = round((y2 - y1) / H, 6)
        try:
            speed = round(float(getattr(v, "speed_km_h", 0) or 0), 2)
            pos   = [round(float(v.position[0]), 4), round(float(v.position[1]), 4)]
            hdg   = round(float(getattr(v, "heading_theta", 0)) * 180 / 3.14159, 2)
        except Exception:
            speed, pos, hdg = 0.0, [0.0, 0.0], 0.0

        record["annotations"].append({
            "id":          idx,
            "class":       "car",
            "class_id":    0,
            "role":        role,
            "bbox":        [x1, y1, x2, y2],           # [x1,y1,x2,y2] absolute pixels
            "bbox_norm":   [cx_n, cy_n, w_n, h_n],     # YOLO [cx,cy,w,h] normalised
            "speed_kmh":   speed,
            "world_pos":   pos,
            "heading_deg": hdg,
        })
    return record


# ---------------------------------------------------------------------------
# Daytime post-processing (replaces render_pipeline on unsupported hardware)
# ---------------------------------------------------------------------------

def _apply_daytime_lut(img: np.ndarray, daytime: str) -> np.ndarray:
    """
    Apply a color-grade LUT to simulate time-of-day lighting.
    img: BGR uint8 (H, W, 3)
    daytime: "HH:MM" string
    """
    try:
        hour = int(daytime.split(":")[0])
    except Exception:
        hour = 12

    img = img.astype(np.float32)

    if hour < 6 or hour >= 22:
        # 夜晚：大幅降低亮度，偏蓝黑
        img *= 0.18
        img[:, :, 0] *= 1.4   # B channel boost
        img[:, :, 2] *= 0.6   # R channel suppress
        # 加轻微噪点模拟低照度
        noise = np.random.normal(0, 4, img.shape).astype(np.float32)
        img = img + noise
    elif hour < 8:
        # 清晨：偏冷蓝，低对比度，亮度略低
        img *= 0.65
        img[:, :, 0] *= 1.15  # B
        img[:, :, 1] *= 1.05  # G
        img[:, :, 2] *= 0.85  # R
    elif hour >= 18:
        # 黄昏：偏橙红暖色，亮度中等
        img *= 0.75
        img[:, :, 0] *= 0.7   # B suppress
        img[:, :, 1] *= 0.9   # G
        img[:, :, 2] *= 1.3   # R boost
    # else: 正午 (8-18)，不做处理

    return np.clip(img, 0, 255).astype(np.uint8)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def run_simulation(config):
    """
    Execute MetaDrive in Offscreen Mode and capture frames.
    Optionally draws per-vehicle bounding boxes and exports a label JSON.
    """
    VIDEO_WIDTH   = 800
    VIDEO_HEIGHT  = 600
    FPS           = 30
    duration      = config.get("duration", 20)
    TOTAL_FRAMES  = duration * FPS
    view_mode     = config.get("view",            "main")
    annotate      = config.get("annotate",        False)
    export_labels = config.get("export_labels",   False)
    daytime       = config.get("daytime",         "12:00")
    render_pipeline = config.get("render_pipeline", False)
    inverse_traffic = config.get("inverse_traffic", False)
    accident_prob   = float(config.get("accident_prob", 0.0))

    # Camera config (drives MetaDrive's chase camera position via global_config)
    if view_mode == "top":
        cam_config = dict(type="rgb_camera", image_height=VIDEO_HEIGHT,
                          image_width=VIDEO_WIDTH, location=(0, 0, 50.0), hpr=(0, -90, 0))
    else:
        cam_config = dict(type="rgb_camera", image_height=VIDEO_HEIGHT,
                          image_width=VIDEO_WIDTH, location=(0, 5.0, 5.0), hpr=(0, 0, 0))

    env_config = dict(
        use_render=False,
        image_observation=True,
        image_on_cuda=False,
        window_size=(VIDEO_WIDTH, VIDEO_HEIGHT),
        sensors=dict(main_camera=cam_config),
        vehicle_config=dict(image_source="main_camera"),
        decision_repeat=5,
        physics_world_step_size=1 / 60,
        horizon=None,
        map=config.get("map", "S"),
        traffic_density=config.get("density", 0.1),
        random_traffic=True,
        need_inverse_traffic=inverse_traffic,
        accident_prob=accident_prob,
        agent_policy=IDMPolicy,
        start_seed=config.get("time", 42),
        # Lighting / environment (only effective when render_pipeline=True)
        render_pipeline=render_pipeline,
        daytime=daytime,
    )

    try:
        from panda3d.core import loadPrcFileData
        loadPrcFileData("", "window-type offscreen")
        loadPrcFileData("", "audio-library-name null")
        loadPrcFileData("", "gl-debug false")
        if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
            loadPrcFileData("", "load-display p3headlessgl")
    except Exception:
        pass

    backend_root = Path(__file__).resolve().parents[2]
    static_dir = backend_root / "app" / "static" / "videos" / "generated"
    static_dir.mkdir(parents=True, exist_ok=True)

    ts       = int(time.time())
    filename = f"sim_{view_mode}_{ts}.mp4"
    output_path = str(static_dir / filename)

    print(f"INFO: Initializing MetaDrive  annotate={annotate}  export_labels={export_labels}")

    env    = None
    writer = None
    written_frames = 0

    try:
        env = MetaDriveEnv(env_config)
        env.reset()

        # ------------------------------------------------------------------
        # Annotation setup: get the camera AFTER env.reset() so Panda3D
        # has finished setting up the scene graph.
        # ------------------------------------------------------------------
        cam_np, lens, render_np = None, None, None
        if annotate or export_labels:
            cam_np, lens, render_np = _get_annotation_camera(env)
            if cam_np is None:
                print("WARNING: Cannot access Panda3D camera — annotations disabled.")

        # OpenCV wheels may not include an H.264 encoder. Use the bundled
        # FFmpeg, as event evidence does, for browser-compatible output.
        writer = imageio_ffmpeg.write_frames(
            output_path,
            (VIDEO_WIDTH, VIDEO_HEIGHT),
            fps=FPS,
            codec="libx264",
            pix_fmt_in="bgr24",
            pix_fmt_out="yuv420p",
            macro_block_size=2,
            ffmpeg_log_level="error",
            output_params=["-preset", "veryfast", "-crf", "23", "-movflags", "+faststart"],
        )
        writer.send(None)

        print(f"INFO: Rendering {TOTAL_FRAMES} frames …")

        save_thumb   = True
        all_frames   = []        # for JSON label export

        for i in range(TOTAL_FRAMES):
            o, r, terminated, truncated, info = env.step([0, 1.0])

            if terminated or truncated:
                env.reset()

            if "image" not in o:
                continue

            img = o["image"]
            if len(img.shape) == 4:
                img = img[..., -1]
            if img.dtype != np.uint8:
                img = (img * 255).clip(0, 255).astype(np.uint8)
            img = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
            if img.shape[:2] != (VIDEO_HEIGHT, VIDEO_WIDTH):
                img = cv2.resize(img, (VIDEO_WIDTH, VIDEO_HEIGHT))

            # ------------------------------------------------------------------
            # Annotation
            # ------------------------------------------------------------------
            if (annotate or export_labels) and cam_np is not None:
                scene_vehicles = _get_scene_vehicles(env)
                vehicles_data  = []
                draw_list      = []

                for role, v in scene_vehicles:
                    bbox = _vehicle_screen_bbox(v, cam_np, render_np, lens,
                                                VIDEO_WIDTH, VIDEO_HEIGHT)
                    vehicles_data.append((role, v, bbox))
                    try:
                        speed = float(getattr(v, "speed_km_h", 0) or 0)
                        cname = type(v).__name__
                    except Exception:
                        speed, cname = 0.0, "car"
                    draw_list.append({"role": role, "bbox": bbox,
                                      "speed_kmh": speed, "class_name": cname})

                if annotate:
                    img = _draw_annotations(img, draw_list)

                if export_labels:
                    all_frames.append(
                        _build_frame_record(i, i / FPS, vehicles_data,
                                            VIDEO_WIDTH, VIDEO_HEIGHT)
                    )

                # Debug: once every 60 frames, report how many boxes drawn
                if i % 60 == 0:
                    n_boxes = sum(1 for d in draw_list if d["bbox"] is not None)
                    print(f"  [ann] frame {i}: {len(draw_list)} vehicles, "
                          f"{n_boxes} projected boxes")

            # ------------------------------------------------------------------
            img = _apply_daytime_lut(img, daytime)
            writer.send(np.ascontiguousarray(img))
            written_frames += 1

            if save_thumb and i > 10:
                thumb_path = output_path.replace(".mp4", ".jpg")
                cv2.imwrite(thumb_path, img)
                save_thumb = False

            if i % 30 == 0:
                print(f"PROGRESS: {i}/{TOTAL_FRAMES}")

        print("INFO: Rendering complete.")

        # Export labels JSON
        labels_path = None
        if export_labels and all_frames:
            labels_path = output_path.replace(".mp4", "_labels.json")
            label_doc = {
                "version":    "1.0",
                "source":     "metadrive_simulation",
                "video_file": filename,
                "width":      VIDEO_WIDTH,
                "height":     VIDEO_HEIGHT,
                "fps":        FPS,
                "class_names": ["car"],
                "total_frames": len(all_frames),
                "frames":     all_frames,
            }
            with open(labels_path, "w", encoding="utf-8") as f:
                json.dump(label_doc, f, ensure_ascii=False, separators=(",", ":"))
            print(f"INFO: Labels → {labels_path}")

    except Exception as e:
        print(f"CRITICAL: Simulation failed: {e}")
        import traceback
        traceback.print_exc()
        raise
    finally:
        try:
            if writer is not None: writer.close()
        finally:
            if env: env.close()

    file_size = os.path.getsize(output_path) if os.path.exists(output_path) else 0
    if written_frames == 0 or file_size == 0:
        raise RuntimeError("Simulation produced no video frames")
    return {
        "status":         "success",
        "video_path":     output_path,
        "thumbnail_path": output_path.replace(".mp4", ".jpg"),
        "labels_path":    labels_path,
        "size_bytes":     file_size,
        "created_at":     ts,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--density",        type=float, default=0.1)
    parser.add_argument("--map",            type=str,   default="S")
    parser.add_argument("--duration",       type=int,   default=20)
    parser.add_argument("--time",           type=int,   default=42,  help="start_seed for map generation")
    parser.add_argument("--view",           type=str,   default="main")
    parser.add_argument("--daytime",        type=str,   default="12:00", help="Time of day HH:MM (requires --render-pipeline)")
    parser.add_argument("--render-pipeline", action="store_true",    help="Enable render pipeline for day/night lighting")
    parser.add_argument("--inverse-traffic", action="store_true",    help="Add oncoming traffic")
    parser.add_argument("--accident-prob",  type=float, default=0.0, help="Probability of road obstacles/accidents (0-1)")
    parser.add_argument("--annotate",       action="store_true",     help="Draw bounding boxes on video frames")
    parser.add_argument("--export-labels",  action="store_true",     help="Export per-frame YOLO/COCO JSON label file")

    args   = parser.parse_args()
    config = {
        "density":         args.density,
        "map":             args.map,
        "duration":        args.duration,
        "time":            args.time,
        "view":            args.view,
        "daytime":         args.daytime,
        "render_pipeline": args.render_pipeline,
        "inverse_traffic": args.inverse_traffic,
        "accident_prob":   args.accident_prob,
        "annotate":        args.annotate,
        "export_labels":   args.export_labels,
    }

    try:
        result = run_simulation(config)
        print("JSON_START")
        print(json.dumps(result))
        print("JSON_END")
    except Exception:
        sys.exit(1)
