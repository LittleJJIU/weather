"""
Receive JPEG frames from example_tcpJpegStream via SSH port forward.

This is a local debug viewer. The Weather robot-video module uses the same
length-prefixed JPEG protocol as sourceType tcp-jpeg.

PC PowerShell first:
  ssh -J pi@192.168.12.1 -L 5611:127.0.0.1:5611 unitree@192.168.123.14

On robot (other SSH session):
  ./bins/example_tcpJpegStream 0 5611 60

Then on PC:
  python receive_tcp_jpeg.py
  python receive_tcp_jpeg.py --host 127.0.0.1 --port 5611
"""

import argparse
import socket
import struct
import sys

import cv2
import numpy as np


def recv_exact(sock: socket.socket, n: int) -> bytes:
    data = bytearray()
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise ConnectionError("connection closed")
        data.extend(chunk)
    return bytes(data)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5611)
    args = parser.parse_args()

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    print(f"Connecting to {args.host}:{args.port} ...")
    sock.connect((args.host, args.port))
    print("Connected. Press q in the window to quit.")

    try:
        while True:
            (length,) = struct.unpack("!I", recv_exact(sock, 4))
            if length == 0 or length > 20_000_000:
                print(f"invalid frame length: {length}")
                break
            payload = recv_exact(sock, length)
            img = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                continue
            cv2.imshow("Go1 camera (TCP JPEG)", img)
            if cv2.waitKey(1) & 0xFF == ord("q"):
                break
    except (ConnectionError, OSError) as e:
        print(f"stopped: {e}")
    finally:
        sock.close()
        cv2.destroyAllWindows()
    return 0


if __name__ == "__main__":
    sys.exit(main())
