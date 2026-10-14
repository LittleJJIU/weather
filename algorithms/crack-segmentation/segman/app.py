import base64
import io
import json
import os
import re
import tempfile
import threading
import time
import hmac
from typing import Any, Dict, Tuple

import cv2
import imageio_ffmpeg
import numpy as np
from flask import Flask, jsonify, request, send_file
from flask_cors import CORS
from werkzeug.utils import secure_filename


SERVICE_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_PATH = os.environ.get(
    "SEGMAN_MODEL_PATH",
    os.path.join(SERVICE_DIR, "models", "best_IoU.crack_iter_36000.pth"),
)
CONFIG_PATH = os.environ.get(
    "SEGMAN_CONFIG_PATH",
    os.path.join(SERVICE_DIR, "configs", "segman_s_omi30k.py"),
)
# Relative overrides are service-relative, independent of the caller's cwd.
if not os.path.isabs(MODEL_PATH):
    MODEL_PATH = os.path.join(SERVICE_DIR, MODEL_PATH)
if not os.path.isabs(CONFIG_PATH):
    CONFIG_PATH = os.path.join(SERVICE_DIR, CONFIG_PATH)
DEVICE = os.environ.get("SEGMAN_DEVICE", "cuda:0")
INPUT_SIZE = 256
POSITIVE_CLASS = int(os.environ.get("SEGMAN_POSITIVE_CLASS", "1"))
DANGER_WIDTH_PX = float(os.environ.get("SEGMAN_DANGER_WIDTH_PX", "20"))
MAX_BATCH_SIZE = int(os.environ.get("SEGMAN_MAX_BATCH_SIZE", "10"))

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = (
    int(os.environ.get("SEGMAN_MAX_UPLOAD_MB", "200")) * 1024 * 1024
)
CORS(app, expose_headers=["Content-Disposition", "X-Segmentation-Metadata"])

_service = None
_load_error = None
_service_lock = threading.Lock()
_video_progress = {}
_video_progress_lock = threading.Lock()


def register_video_progress(progress_id):
    if progress_id is None:
        return
    if not re.fullmatch(r"[0-9a-f]{32}", progress_id):
        raise ValueError("Invalid video progress ID")
    now = time.monotonic()
    with _video_progress_lock:
        for key, value in list(_video_progress.items()):
            ttl = 600 if value["stage"] in ("completed", "error") else 3600
            if now - value["updated_at"] > ttl:
                del _video_progress[key]
        if progress_id in _video_progress:
            raise FileExistsError("Video progress ID already exists")
        if len(_video_progress) >= 128:
            raise BlockingIOError("Too many tracked video requests")
        _video_progress[progress_id] = {
            "stage": "preparing", "processed_frames": 0, "total_frames": None,
            "percent": None, "updated_at": now,
        }


def update_video_progress(progress_id, **values):
    if progress_id is None:
        return
    with _video_progress_lock:
        state = _video_progress[progress_id]
        state.update(values, updated_at=time.monotonic())
        total = state["total_frames"]
        state["percent"] = round(min(1, state["processed_frames"] / total) * 100, 1) if total else None


@app.get("/video_progress/<progress_id>")
def video_progress(progress_id):
    with _video_progress_lock:
        state = _video_progress.get(progress_id)
        if state is None:
            response = jsonify({"error": "Video progress is not available"})
            response.status_code = 404
        else:
            response = jsonify({key: value for key, value in state.items() if key != "updated_at"})
    response.headers["Cache-Control"] = "no-store"
    return response


def decode_image(image_bytes: bytes) -> np.ndarray:
    encoded = np.frombuffer(image_bytes, dtype=np.uint8)
    image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("The uploaded file is not a readable image")
    return image


def estimate_widths(binary_mask: np.ndarray) -> Tuple[float, float, float]:
    if not np.any(binary_mask):
        return 0.0, 0.0, 0.0
    # Treat the area outside the image as background, including all-crack masks.
    padded = cv2.copyMakeBorder(binary_mask, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0)
    distance = cv2.distanceTransform(padded, cv2.DIST_L2, 5)[1:-1, 1:-1]
    widths = distance[binary_mask > 0] * 2.0
    return (
        round(float(np.max(widths)), 2),
        round(float(np.min(widths)), 2),
        float(np.mean(widths, dtype=np.float64)),
    )


def render_overlay(image_bgr: np.ndarray, binary_mask: np.ndarray) -> str:
    overlay = image_bgr.copy()
    overlay[binary_mask > 0] = (0, 0, 255)
    blended = cv2.addWeighted(image_bgr, 0.65, overlay, 0.35, 0)
    ok, encoded = cv2.imencode(".png", blended)
    if not ok:
        raise ValueError("Failed to encode segmentation result")
    payload = base64.b64encode(encoded.tobytes()).decode("ascii")
    return f"data:image/png;base64,{payload}"


def build_result(image_bgr: np.ndarray, label_map: np.ndarray, include_mask=False) -> Dict[str, Any]:
    binary = (label_map == POSITIVE_CLASS).astype(np.uint8)
    binary = cv2.resize(
        binary,
        (image_bgr.shape[1], image_bgr.shape[0]),
        interpolation=cv2.INTER_NEAREST,
    )
    max_width, min_width, average_width = estimate_widths(binary)
    if max_width == 0:
        crack_type = "无裂缝"
    elif max_width >= DANGER_WIDTH_PX:
        crack_type = "危险裂缝"
    else:
        crack_type = "普通裂缝"
    result = {
        "segmented_image": render_overlay(image_bgr, binary),
        "max_width": max_width,
        "min_width": min_width,
        "average_width": average_width,
        "width_unit": "px",
        "type": crack_type,
        "crack_pixels": int(np.count_nonzero(binary)),
    }
    if include_mask:
        ok, encoded = cv2.imencode('.png', binary * 255)
        if not ok:
            raise ValueError('Failed to encode mask')
        result['mask'] = 'data:image/png;base64,' + base64.b64encode(encoded.tobytes()).decode('ascii')
    return result


def decode_rendered_image(data_url: str) -> np.ndarray:
    try:
        payload = data_url.split(",", 1)[1]
        encoded = np.frombuffer(base64.b64decode(payload), dtype=np.uint8)
        image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    except (IndexError, ValueError) as exc:
        raise ValueError("Invalid rendered segmentation image") from exc
    if image is None:
        raise ValueError("Failed to decode rendered segmentation image")
    return image


class SegMANService:
    def __init__(self, config_path: str, model_path: str, device: str):
        import torch

        if not os.path.isfile(config_path):
            raise FileNotFoundError(
                f"SegMAN config not found: {config_path}. Set SEGMAN_CONFIG_PATH."
            )
        if not os.path.isfile(model_path):
            raise FileNotFoundError(
                f"SegMAN checkpoint not found: {model_path}. Copy "
                "best_IoU.crack_iter_36000.pth into models/ or set "
                "SEGMAN_MODEL_PATH."
            )
        if not device.startswith("cuda"):
            raise RuntimeError(
                "SegMAN-S requires an NVIDIA CUDA device because its official "
                "NATTEN and selective-scan operators are CUDA extensions."
            )
        if not torch.cuda.is_available():
            raise RuntimeError(
                "SEGMAN_DEVICE requests CUDA, but PyTorch cannot access a CUDA GPU."
            )

        try:
            from mmseg.apis import inference_segmentor, init_segmentor
        except (ImportError, OSError) as exc:
            raise RuntimeError(
                "SegMAN runtime dependencies are unavailable. Run "
                "./install_gpu.sh in algorithms/crack-segmentation/segman on a CUDA host."
            ) from exc

        self.model_path = os.path.abspath(model_path)
        self.config_path = os.path.abspath(config_path)
        self.device = device
        self.input_size = INPUT_SIZE
        self._inference_segmentor = inference_segmentor
        self._infer_lock = threading.Lock()
        self.model = init_segmentor(
            self.config_path,
            self.model_path,
            device=self.device,
            CLASSES=("background", "crack"),
            PALETTE=[[0, 0, 0], [255, 0, 0]],
        )

    def infer_array(self, original: np.ndarray, include_mask=False, blocking=True) -> Dict[str, Any]:
        model_image = cv2.resize(
            original,
            (self.input_size, self.input_size),
            interpolation=cv2.INTER_LINEAR,
        )
        if not self._infer_lock.acquire(blocking=blocking):
            raise BlockingIOError('Model is busy with another request')
        try:
            output = self._inference_segmentor(self.model, model_image)
        finally:
            self._infer_lock.release()
        if not output:
            raise RuntimeError("SegMAN returned no segmentation result")
        label_map = np.asarray(output[0], dtype=np.uint8)
        if label_map.ndim != 2:
            raise RuntimeError(
                f"Unexpected SegMAN output shape: {label_map.shape}"
            )
        return build_result(original, label_map, include_mask)

    def infer(self, image_bytes: bytes) -> Dict[str, Any]:
        return self.infer_array(decode_image(image_bytes))

    def runtime_info(self) -> Dict[str, Any]:
        return {
            "backend": "pytorch-mmseg",
            "architecture": "SegMAN-S",
            "device": self.device,
            "config": self.config_path,
            "input_size": [self.input_size, self.input_size],
        }


def get_service() -> SegMANService:
    global _service, _load_error
    if _service is None:
        with _service_lock:
            if _service is None:
                try:
                    _service = SegMANService(CONFIG_PATH, MODEL_PATH, DEVICE)
                    _load_error = None
                except Exception as exc:
                    _load_error = str(exc)
                    raise
    return _service


def error_response(exc: Exception, status: int = 500):
    app.logger.exception("SegMAN request failed")
    return jsonify({"error": str(exc)}), status


@app.get("/health")
def health():
    try:
        service = get_service()
        return jsonify(
            {
                "status": "ok",
                "model": service.model_path,
                **service.runtime_info(),
            }
        )
    except Exception as exc:
        return jsonify({"status": "not_ready", "error": str(exc)}), 503


# Only the Python robot-video worker uses this endpoint; legacy uploads retain their contract.
_realtime_gate = threading.Lock()


def realtime_authorized():
    token = os.getenv('SEGMAN_REALTIME_TOKEN', '')
    return len(token) >= 32 and hmac.compare_digest(request.headers.get('Authorization', ''), 'Bearer ' + token)


@app.get('/realtime/status')
def realtime_status():
    if not realtime_authorized():
        return jsonify({'status': 'unauthorized', 'message': 'Service identity required'}), 401
    return jsonify({'status': 'ready' if _service is not None else 'not_ready' if _load_error else 'not_loaded',
                    'architecture': 'SegMAN-S', 'device': DEVICE})


@app.post('/realtime/frame')
def realtime_frame():
    if not realtime_authorized():
        return jsonify({'status': 'unauthorized', 'message': '实时推理服务身份无效'}), 401
    if request.content_length is not None and request.content_length > 1100000:
        return jsonify({'status': 'invalid_input', 'message': '实时帧请求过大'}), 413
    if not _realtime_gate.acquire(blocking=False):
        return jsonify({'status': 'busy', 'message': '模型正在处理其他帧'}), 429
    try:
        file = request.files.get('file')
        camera_id, frame_id = request.form.get('cameraId', ''), request.form.get('frameId', '')
        if file is None or not camera_id or not frame_id or len(camera_id)>64 or len(frame_id)>100:
            return jsonify({'status': 'invalid_input', 'message': '需要 file、cameraId、frameId、timestamp'}), 400
        timestamp = float(request.form['timestamp'])
        if not np.isfinite(timestamp) or abs(time.time()-timestamp)>60:
            raise ValueError('Invalid frame timestamp')
        data = file.read(1024*1024+1)
        if len(data)>1024*1024:
            return jsonify({'status': 'invalid_input', 'message': 'JPEG 帧最大 1 MiB'}), 413
        frame = decode_image(data)
        if max(frame.shape[:2])>1920:
            raise ValueError('Realtime frame dimensions too large')
        started = time.perf_counter()
        service = get_service()
        result = service.infer_array(frame, include_mask=True, blocking=False)
        return jsonify({'cameraId': camera_id, 'frameId': frame_id, 'timestamp': timestamp,
                        'inferenceMs': round((time.perf_counter()-started)*1000, 2),
                        'mask': result['mask'], 'overlay': result['segmented_image'],
                        'crack_pixels': result['crack_pixels']})
    except BlockingIOError:
        return jsonify({'status': 'busy', 'message': '模型正在处理上传分析'}), 429
    except (ValueError, KeyError):
        return jsonify({'status': 'invalid_input', 'message': '无效视频帧或时间戳'}), 400
    except Exception as exc:
        app.logger.exception('Realtime inference unavailable')
        text = str(exc).lower()
        status = 'cuda_unavailable' if 'cuda' in text or 'gpu' in text else 'not_ready'
        return jsonify({'status': status, 'message': 'SegMAN 模型未就绪；检查模型、CUDA 和服务日志'}), 503
    finally:
        _realtime_gate.release()


@app.post("/upload_image")
def upload_image():
    file = request.files.get("file")
    if file is None or not file.filename:
        return jsonify({"error": "multipart field 'file' is required"}), 400
    try:
        return jsonify(get_service().infer(file.read()))
    except ValueError as exc:
        return error_response(exc, 400)
    except Exception as exc:
        return error_response(exc)


@app.post("/upload_batch")
def upload_batch():
    files = request.files.getlist("files")
    if not files:
        return jsonify({"error": "multipart field 'files' is required"}), 400
    if len(files) > MAX_BATCH_SIZE:
        return jsonify({"error": f"At most {MAX_BATCH_SIZE} images are allowed"}), 400
    try:
        results = []
        service = get_service()
        for file in files:
            result = service.infer(file.read())
            result["image"] = result.pop("segmented_image")
            result["filename"] = file.filename
            results.append(result)
        return jsonify({"results": results})
    except ValueError as exc:
        return error_response(exc, 400)
    except Exception as exc:
        return error_response(exc)


@app.post("/upload_video")
def upload_video():
    progress_id = request.args.get("progress_id")
    try:
        register_video_progress(progress_id)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except FileExistsError as exc:
        return jsonify({"error": str(exc)}), 409
    except BlockingIOError as exc:
        return jsonify({"error": str(exc)}), 503
    try:
        file = request.files.get("file")
    except Exception:
        update_video_progress(progress_id, stage="error")
        raise
    if file is None or not file.filename:
        update_video_progress(progress_id, stage="error")
        return jsonify({"error": "multipart field 'file' is required"}), 400

    safe_name = secure_filename(file.filename) or "inspection_video.mp4"
    stem, suffix = os.path.splitext(safe_name)
    input_suffix = suffix or ".mp4"
    download_name = f"{stem or 'inspection_video'}_segmented.mp4"

    try:
        with tempfile.TemporaryDirectory(prefix="segman-video-") as temp_dir:
            input_path = os.path.join(temp_dir, f"input{input_suffix}")
            output_path = os.path.join(temp_dir, "segmented.mp4")
            file.save(input_path)

            capture = cv2.VideoCapture(input_path)
            if not capture.isOpened():
                raise ValueError("The uploaded file is not a readable video")

            width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
            height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
            fps = capture.get(cv2.CAP_PROP_FPS)
            frame_count = capture.get(cv2.CAP_PROP_FRAME_COUNT)
            total_frames = int(frame_count) if np.isfinite(frame_count) and frame_count > 0 else None
            if width <= 0 or height <= 0:
                capture.release()
                raise ValueError("The uploaded video has invalid dimensions")
            if not np.isfinite(fps) or fps <= 0:
                fps = 25.0

            # H.264/yuv420p requires even dimensions. Pad only the final row or
            # column so the segmentation stays aligned with the source image.
            pad_right, pad_bottom = width % 2, height % 2
            writer = None
            processed_frames = 0
            crack_pixels = 0
            width_sum = 0.0
            min_width = float("inf")
            max_width = 0.0
            update_video_progress(progress_id, stage="processing", total_frames=total_frames)
            try:
                writer = imageio_ffmpeg.write_frames(
                    output_path,
                    (width + pad_right, height + pad_bottom),
                    fps=float(fps),
                    codec="libx264",
                    pix_fmt_in="bgr24",
                    pix_fmt_out="yuv420p",
                    macro_block_size=2,
                    ffmpeg_log_level="error",
                    output_params=["-preset", "veryfast", "-crf", "23", "-movflags", "+faststart"],
                )
                writer.send(None)
                service = get_service()
                while True:
                    ok, frame = capture.read()
                    if not ok:
                        break
                    result = service.infer_array(frame)
                    frame_pixels = result["crack_pixels"]
                    width_sum += result["average_width"] * frame_pixels
                    crack_pixels += frame_pixels
                    if frame_pixels:
                        min_width = min(min_width, result["min_width"])
                        max_width = max(max_width, result["max_width"])
                    segmented_frame = decode_rendered_image(
                        result["segmented_image"]
                    )
                    if pad_right or pad_bottom:
                        segmented_frame = cv2.copyMakeBorder(
                            segmented_frame, 0, pad_bottom, 0, pad_right,
                            cv2.BORDER_REPLICATE,
                        )
                    writer.send(np.ascontiguousarray(segmented_frame))
                    processed_frames += 1
                    update_video_progress(progress_id, processed_frames=processed_frames)
                update_video_progress(progress_id, stage="encoding", total_frames=processed_frames)
            finally:
                capture.release()
                if writer is not None:
                    writer.close()

            if processed_frames == 0:
                raise ValueError("The uploaded video contains no readable frames")
            with open(output_path, "rb") as output_file:
                video_bytes = output_file.read()

        average_width = round(width_sum / crack_pixels, 2) if crack_pixels else 0.0
        metadata = {
            "average_width": average_width,
            "min_width": min_width if crack_pixels else 0.0,
            "max_width": max_width,
            "width_unit": "px",
            "type": "无裂缝" if not crack_pixels else (
                "危险裂缝" if average_width >= DANGER_WIDTH_PX else "普通裂缝"
            ),
            "crack_pixels": crack_pixels,
            "frame_count": processed_frames,
        }
        response = send_file(
            io.BytesIO(video_bytes),
            mimetype="video/mp4",
            as_attachment=True,
            download_name=download_name,
        )
        response.headers["X-Segmentation-Metadata"] = json.dumps(metadata, separators=(",", ":"))
        update_video_progress(progress_id, stage="completed")
        return response
    except ValueError as exc:
        update_video_progress(progress_id, stage="error")
        return error_response(exc, 400)
    except Exception as exc:
        update_video_progress(progress_id, stage="error")
        return error_response(exc)


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "5001")),
        debug=False,
    )
