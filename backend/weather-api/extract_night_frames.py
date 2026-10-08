import cv2
import os
import random
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent
src = str(BACKEND_ROOT.parents[1] / "frontend/public/videos/night_3_MVI_40771_detected.mp4")
dst_dir = str(BACKEND_ROOT / "app/static/events")
os.makedirs(dst_dir, exist_ok=True)

cap = cv2.VideoCapture(src)
total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
print(f"Total frames: {total}")

# 均匀抽取 6 帧，避开开头结尾
positions = [int(total * p) for p in [0.15, 0.25, 0.35, 0.50, 0.65, 0.80]]

for i, pos in enumerate(positions):
    cap.set(cv2.CAP_PROP_POS_FRAMES, pos)
    ret, frame = cap.read()
    if ret:
        # 缩放到 640x360
        frame = cv2.resize(frame, (640, 360))
        out = os.path.join(dst_dir, f"night_event_{i+1}.jpg")
        cv2.imwrite(out, frame, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
        print(f"Saved: {out}")

cap.release()
print("Done!")
