"""Internal attachment limits and prepared model-input containers."""
from dataclasses import dataclass, field

VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".webm"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
TEXT_EXTENSIONS = {".txt", ".md", ".csv", ".json"}


@dataclass(frozen=True)
class MediaLimits:
    max_files: int = 3
    max_file_bytes: int = 200 * 1024 * 1024
    max_user_bytes: int = 200 * 1024 * 1024
    max_user_files: int = 100
    ttl_seconds: int = 24 * 3600
    max_video_seconds: int = 180
    frame_stride: int = 2
    max_sampled_frames: int = 600
    max_decoded_bytes: int = 128 * 1024 * 1024
    max_image_pixels: int = 24_000_000
    max_text_chars: int = 8000


@dataclass
class MediaBatch:
    content: list
    options: dict
    frame_refs: list


@dataclass
class PreparedMedia:
    common: list
    batches: list
    evidence: list
    target_motion: dict = field(default_factory=dict)
