"""Local stand-in for example_tcpJpegStream. No robot or SSH required.

Weather sourceType tcp-jpeg should point at 127.0.0.1:5611.

  python fake_tcp_jpeg.py
  python fake_tcp_jpeg.py --port 5611 --fps 10
"""
import argparse
import socket
import struct
import time

import cv2
import numpy as np


def frame_jpeg(index: int, quality: int) -> bytes:
    left = np.full((360, 480, 3), (40, 70, 30), dtype=np.uint8)
    right = np.full((360, 480, 3), (30, 40, 80), dtype=np.uint8)
    cv2.putText(left, "FAKE LEFT", (20, 50), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (220, 220, 220), 2)
    cv2.putText(right, "FAKE RIGHT", (20, 50), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (220, 220, 220), 2)
    cv2.putText(left, f"frame {index:05d}  no robot", (20, 320), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (180, 220, 80), 2)
    cv2.putText(right, "tcp-jpeg mock", (20, 320), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (180, 220, 80), 2)
    x = 40 + (index * 6) % 400
    cv2.circle(left, (x, 180), 18, (0, 200, 255), -1)
    ok, buf = cv2.imencode(".jpg", cv2.hconcat([left, right]), [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError("JPEG encode failed")
    return buf.tobytes()


def send_all(sock: socket.socket, data: bytes) -> None:
    view = memoryview(data)
    while view:
        n = sock.send(view)
        if n <= 0:
            raise ConnectionError("send failed")
        view = view[n:]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5611)
    parser.add_argument("--fps", type=float, default=10)
    parser.add_argument("--quality", type=int, default=70)
    args = parser.parse_args()
    if not 1 <= args.fps <= 30 or not 1024 <= args.port <= 65535:
        parser.error("fps must be 1-30 and port 1024-65535")

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((args.host, args.port))
    server.listen(1)
    print(f"Fake Go1 TCP JPEG on {args.host}:{args.port}  (Ctrl+C to stop)")
    index = 0
    try:
        while True:
            client, addr = server.accept()
            print(f"client {addr} connected")
            try:
                with client:
                    interval = 1 / args.fps
                    while True:
                        payload = frame_jpeg(index, args.quality)
                        send_all(client, struct.pack("!I", len(payload)) + payload)
                        index += 1
                        time.sleep(interval)
            except (ConnectionError, OSError):
                print("client disconnected; waiting for next")
    except KeyboardInterrupt:
        print("stopped")
    finally:
        server.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
