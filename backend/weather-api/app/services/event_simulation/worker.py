"""One isolated, bounded reconstruction job; no imports from research packages."""
import argparse
from pathlib import Path
import traceback

from .source import file_hash, runtime_signature
from .storage import ARTIFACTS, atomic_json, job_folder, process_lock, read_json


def run(job_id):
    folder = job_folder(job_id)
    inputs = read_json(folder / "input.json")
    if inputs.get("job_id") != job_id:
        raise ValueError("Job input identity mismatch")

    def publish(stage, percent, message, *, status="running", result=None):
        if (folder / "cancel.json").exists() and status == "running":
            raise InterruptedError("Reconstruction was cancelled")
        atomic_json(
            folder / "progress.json", {
                "job_id": job_id,
                "fingerprint": inputs["fingerprint"],
                "status": status,
                "stage": stage,
                "progress": percent,
                "message": message,
                "result": result
            })

    with process_lock("execution") as available:
        if not available:
            raise RuntimeError("Reconstruction execution lock is occupied")
        try:
            publish("initializing", 2, "正在初始化重建环境")
            if runtime_signature()[0] != inputs["runtime_signature"]:
                raise ValueError("Reconstruction code, settings or model changed after submission")
            source = Path(inputs["video"])
            if file_hash(source) != inputs["source_sha256"]:
                raise ValueError("Evidence video changed after submission")
            sidecar = source.with_suffix(".json")
            if (file_hash(sidecar) if sidecar.is_file() else None) != inputs["manifest_sha256"]:
                raise ValueError("Evidence timing manifest changed after submission")
            # Establish native DLL initialization order before importing OpenCV/NumPy.
            import torch
            from app.reconstruction import tracking
            from app.reconstruction.camera_calibration import load_inputs, write_json
            from app.reconstruction.paths import CONFIG_ROOT
            from app.reconstruction.pipeline.inputs import prepare
            from app.reconstruction.pipeline.calibration import resolve
            from app.reconstruction.pipeline.reconstruction import build
            from .rendering import render_views
            from .target_matching import match_target

            import cv2
            cv2.setNumThreads(2)
            prepared, preparation = prepare(source, folder / "input", duration=30.)
            if (preparation["original_sha256"] != inputs["source_sha256"]
                    or preparation["source_manifest_sha256"] != inputs["manifest_sha256"]):
                raise ValueError("Evidence content or timing changed during preparation")
            if not preparation["full_source_selected"]:
                publish("needs_evidence", 0, "请使用30秒内可完整读取的事件录像，系统未截取部分视频继续重建。",
                        status="needs_evidence")
                return
            sample = folder / "sample.json"
            write_json(sample, {"video": str(prepared), "classes": ["car", "bus", "truck"]})
            publish("tracking", 8, "正在检测车辆并建立视频轨迹")
            tracking.run(sample,
                         device=inputs["device"],
                         time_limit=600,
                         output_dir=folder / "tracking",
                         on_model_ready=lambda: publish("tracking", 12, "检测模型已就绪，正在处理录像"))
            loaded = load_inputs(folder / "tracking")
            publish("calibration", 30, "正在估计道路平面与相机几何")
            geometry, scale = resolve(loaded, preparation, folder / "calibration")
            config = read_json(CONFIG_ROOT / "pipeline" / "defaults.json")
            publish("reconstruction", 45, "正在估计车辆尺寸、位置与朝向")
            reconstructed = build(loaded,
                                  geometry,
                                  folder / "reconstruction",
                                  config,
                                  scale_override=scale)
            manual = inputs.get('source_kind') == 'upload'
            publish("target_matching", 80, "正在整理车辆轨迹" if manual else "正在关联事件目标车辆")
            size = [loaded[1]["source"]["width"], loaded[1]["source"]["height"]]
            target = ({'status': 'not_requested', 'vehicle_ids': [], 'note': ''} if manual else
                      match_target(inputs["guidance"], loaded[4], reconstructed["vehicles"], size))
            target["event_source_track_id"] = inputs.get("source_target_id")
            write_json(folder / "reconstruction" / "event_target.json", target)
            context = {
                "folder": folder / "reconstruction",
                "video": loaded[2],
                "fps": loaded[1]["source"]["fps"],
                "background": folder / "reconstruction" / "background_visual.jpg",
                "scenario": reconstructed["scenario"],
                "vehicles": reconstructed["vehicles"],
                "calibration": geometry,
                "ground_scope": reconstructed["scope"],
                "summary": {
                    "stage": 18,
                    "scale_m_per_relative_unit": reconstructed["scale"],
                    "source": loaded[1]["source"],
                    "experimental_policy": reconstructed["policy"]
                }
            }
            publish("rendering", 85, "正在生成三维仿真视频")
            rendering = render_views(context, folder / "presentation", target["vehicle_ids"],
                                     publish)
            artifacts = {}
            for name, filename in ARTIFACTS.items():
                path = folder / "presentation" / filename
                artifacts[name] = {"sha256": file_hash(path), "bytes": path.stat().st_size}
            if runtime_signature()[0] != inputs["runtime_signature"]:
                raise ValueError("Reconstruction configuration changed during execution")
            warnings = ["三维位置、尺寸、速度和距离为视频估计结果。"]
            if not manual and target["status"] != "matched":
                warnings.append(target["note"])
            if not reconstructed["policy"]["calibration_checks_passed"]:
                warnings.append("相机标定的部分一致性检查未通过，当前结果用于估计回放。")
            publish("completed",
                    100,
                    "事件三维重建已完成",
                    status="completed",
                    result={
                        "target": target,
                        "artifacts": artifacts,
                        "warnings": warnings,
                        "rendering": rendering
                    })
        except InterruptedError:
            publish("cancelled", 0, "任务已取消", status="cancelled")
        except Exception as exc:
            traceback.print_exc()
            from app.reconstruction.pipeline.calibration import NeedsEvidence
            evidence = isinstance(exc, NeedsEvidence)
            publish("needs_evidence" if evidence else "failed",
                    0,
                    "当前录像不足以完成可靠标定或轨迹重建。" if evidence else "重建失败，可重试或查看后台任务日志。",
                    status="needs_evidence" if evidence else "failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-id", required=True)
    run(parser.parse_args().job_id)


if __name__ == "__main__":
    main()
