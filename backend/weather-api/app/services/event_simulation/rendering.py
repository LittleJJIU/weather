"""Bounded three-view MetaDrive export using frozen Weather vehicle states."""
import time


def render_views(context, output, target_ids, progress, max_frames=None):
    # Imports stay in the owned worker process, outside the FastAPI process.
    import cv2
    import numpy as np
    from app.reconstruction.media import DiagnosticWriter, probe_video
    from app.reconstruction.presentation.data import load_config
    from app.reconstruction.presentation.scene import PresentationScene
    from app.reconstruction.replay.runtime import open_replay, read_actors
    from app.reconstruction.road.reconstruction import reconstruct

    output.mkdir(exist_ok=False)
    config = load_config()
    config["preferred_track_id"] = int(target_ids[0]) if target_ids else 0
    scenario = context["scenario"]
    scenario["metadata"]["event_target_ids"] = list(target_ids)
    model, surface, metadata = reconstruct(context, output / "road")
    cv2.imwrite(str(output / "reference_surface.png"), surface)
    env, writers = None, {}
    started = time.monotonic()
    total = scenario["length"] if max_frames is None else min(max_frames, scenario["length"])
    try:
        env = open_replay(scenario, context["fps"], True)
        scene = PresentationScene(env, scenario, config, output / "reference_surface.png",
                                  metadata["bounds_m"], model)
        env.video_replay_buffer.setActive(False)
        for name, size in (("oblique", (1280, 720)), ("overview", (640, 360)), ("follow", (640,
                                                                                           360))):
            writers[name] = DiagnosticWriter(output / (name + ".partial.mp4"), size, context["fps"])
        actor_count = 0
        for index in range(total):
            if time.monotonic() - started > config["export_time_limit_seconds"]:
                raise TimeoutError("Three-view rendering exceeded its bounded runtime")
            if index:
                env.step({})
            actors = read_actors(env, scenario, index)
            actor_count += len(actors)
            scene.update(actors, config["preferred_track_id"])
            images = scene.images()
            for name, writer in writers.items():
                image = images[name].copy()
                cv2.putText(
                    image, f'EVENT REPLAY | {index / context["fps"]:.2f}s | {len(actors)} vehicles',
                    (12, 24), cv2.FONT_HERSHEY_SIMPLEX, .55, (235, 240, 245), 1, cv2.LINE_AA)
                if scene.last_camera_state.get("event_target_missing"):
                    cv2.putText(image, "EVENT TARGET NOT VISIBLE", (12, 48),
                                cv2.FONT_HERSHEY_SIMPLEX, .55, (70, 200, 255), 1, cv2.LINE_AA)
                writer.write(image)
            if index % 30 == 0 or index == total - 1:
                progress("rendering", 85 + int(14 * (index + 1) / total),
                         f"正在生成三维视角：{index + 1}/{total}帧")
        for writer in writers.values():
            writer.close()
        writers.clear()
        for name in ("oblique", "overview", "follow"):
            partial = output / (name + ".partial.mp4")
            info = probe_video(partial)
            if info["frame_count"] != total or abs(info["fps"] - context["fps"]) > .001:
                raise ValueError("Rendered video changed the reconstruction timeline")
            partial.replace(output / (name + ".mp4"))
        return {
            "frames": total,
            "actor_states_checked": actor_count,
            "fps": context["fps"],
            "vehicle_states_modified": False
        }
    finally:
        for writer in writers.values():
            writer.close()
        if env is not None:
            env.close()
