"""Bounded local media decoding and model-input encoding; no storage or LLM calls."""
import base64
import io
import math
import os
import re
import subprocess

from PIL import Image, ImageDraw, ImageOps, UnidentifiedImageError

from app.llm.errors import AgentError


def media_error(code="invalid_attachment", message="附件无效或格式不受支持。", status=400):
    return AgentError(code, message, status)


def run_ffmpeg(arguments, *, timeout):
    import imageio_ffmpeg
    try:
        return subprocess.run(
            [imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-hide_banner", *arguments],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            timeout=max(.1, timeout), check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except subprocess.TimeoutExpired:
        raise media_error("media_timeout", "附件解析超时，请使用更短或更小的视频。", 422) from None
    except (OSError, RuntimeError):
        raise media_error("media_unavailable", "视频解析组件不可用，请检查现有 FFmpeg 配置。", 503) from None


def read_text(path, limits):
    if path.stat().st_size > limits.max_text_chars * 4:
        raise media_error(message="文本附件最多 8000 字，请缩小文件。")
    try:
        value = path.read_text(encoding="utf-8-sig")
    except UnicodeError:
        raise media_error(message="文本附件需要使用 UTF-8 编码。") from None
    if not value.strip() or len(value) > limits.max_text_chars or "\x00" in value:
        raise media_error(message="文本附件为空、过长或包含无效字符，最多 8000 字。")
    return value


def read_image(path, limits, verify_only=False):
    try:
        with Image.open(path) as original:
            if original.format not in {"JPEG", "PNG", "WEBP"} or original.width * original.height > limits.max_image_pixels:
                raise media_error(message="图片格式不受支持或分辨率过大，最多 2400 万像素。")
            if verify_only:
                original.verify()
                return
            image = ImageOps.exif_transpose(original).convert("RGB")
            image.thumbnail((960, 960))
            output = io.BytesIO()
            image.save(output, format="JPEG", quality=80)
            return output.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise media_error(message="图片无法读取，请检查文件是否损坏。") from None


def video_info(path, limits, timeout):
    result = run_ffmpeg(["-protocol_whitelist", "file,pipe", "-probesize", "5000000",
                      "-analyzeduration", "3000000", "-threads", "1", "-i", str(path)], timeout=timeout)
    info = result.stderr.decode("utf-8", errors="replace")
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", info)
    if not match or "Video:" not in info:
        raise media_error(message="视频尚未生成完成或无法读取，请稍后重试。", status=422)
    hours, minutes, seconds = map(float, match.groups())
    duration = hours * 3600 + minutes * 60 + seconds
    if not math.isfinite(duration) or not 0 < duration <= limits.max_video_seconds:
        raise media_error(message="视频时长最多 180 秒，请截取事件片段后上传。", status=422)
    stream = next((line for line in info.splitlines() if "Video:" in line), "")
    fps_match = re.search(r"\b(\d+(?:\.\d+)?) fps\b", stream)
    fps = float(fps_match[1]) if fps_match else 30.0
    if not 0 < fps <= 240:
        raise media_error(message="视频帧率无效。", status=422)
    return {"duration": duration, "fps": fps}


def label_frame(image, number, index, timestamp, source_index):
    labelled = Image.new("RGB", (image.width, image.height + 28), "#182533")
    labelled.paste(image, (0, 0))
    ImageDraw.Draw(labelled).text((6, image.height + 6),
        f"A{number}-F{index:04d} | {timestamp:.6f}s | source {source_index}", fill="white")
    output = io.BytesIO(); labelled.save(output, "JPEG", quality=90)
    return output.getvalue()


def image_part(data):
    return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")}}
