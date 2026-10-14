#!/usr/bin/env python3
"""Opt-in, video-only Pi bridge. Does not import Unitree SDK or motion programs."""
import argparse
import os
import queue
import signal
import sys
import threading
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'backend/weather-api'))
from app.robot_video.capture import CaptureWorker


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--camera-id', required=True)
    parser.add_argument('--udp-port', type=int, required=True, help='Old receive ports: front 9201/chin 9202/left 9203/right 9204/bottom 9205')
    parser.add_argument('--bind-address', default='0.0.0.0', help='Must be a local Pi interface address')
    parser.add_argument('--fps', type=float, default=8)
    parser.add_argument('--payload-type', type=int, default=96)
    parser.add_argument('--clock-rate', type=int, default=90000)
    parser.add_argument('--frame-timeout', type=float, default=8)
    parser.add_argument('--probe', action='store_true', help='Only receive/count decoded frames for 15s; no upload')
    args = parser.parse_args()
    base = os.getenv('ROBOT_BRIDGE_URL', '').rstrip('/')
    token = os.getenv('ROBOT_BRIDGE_TOKEN', '')
    if not args.probe and (not base.startswith(('http://', 'https://')) or len(token)<32):
        parser.error('Set ROBOT_BRIDGE_URL and random >=32 character ROBOT_BRIDGE_TOKEN')
    if not 1<=args.fps<=20 or args.frame_timeout<2 or not 1024<=args.udp_port<=65535 or not 0<=args.payload_type<=127 or not 1<=args.clock_rate<=1000000:
        parser.error('Invalid fps, timeout, UDP port, payload type or RTP clock rate')
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    source = {'sourceType': '_edge-rtp', 'sourceConfig': {'port': args.udp_port, 'bindAddress': args.bind_address,
              'payloadType': args.payload_type, 'clockRate': args.clock_rate}}
    worker = None
    frames, last_frame, started = 0, time.monotonic(), time.monotonic()
    with requests.Session() as http:
        http.trust_env = False
        try:
            while not stop.is_set():
                if args.probe and time.monotonic()-started>=15:
                    print(f'Decoded frames: {frames}; video availability: {"verified" if frames else "NOT verified"}')
                    return 0 if frames else 1
                if worker is None:
                    worker = CaptureWorker(source, args.fps)
                    last_frame = time.monotonic()
                try:
                    item = worker.slot.get(timeout=.2)
                    kind, stamp, jpeg = item[:3]
                except queue.Empty:
                    if not worker.process.is_alive() or time.monotonic()-last_frame>args.frame_timeout:
                        print('Video unavailable; restarting decoder (no motion commands)', flush=True)
                        worker.close(); worker=None; stop.wait(2)
                    continue
                if kind!='frame':
                    print('Decoder cannot receive video; check GStreamer and UDP reachability', flush=True)
                    stop.wait(1)
                    continue
                last_frame=time.monotonic(); frames+=1
                if args.probe:
                    continue
                try:
                    # Each request is one bounded frame; decoder slot drops old frames while HTTP is busy.
                    from urllib.parse import quote
                    response=http.post(base+'/robot-video/bridge/'+quote(args.camera_id,safe='')+'/frames',
                        data=jpeg, headers={'Authorization': 'Bearer '+token, 'Content-Type': 'image/jpeg'}, timeout=(2,3))
                    if response.status_code not in (200,429):
                        print(f'Bridge rejected frame (HTTP {response.status_code}); check camera config / token',flush=True)
                        stop.wait(2)
                except requests.RequestException:
                    print('A6000 video endpoint unreachable; retrying',flush=True)
                    stop.wait(2)
        finally:
            if worker:
                worker.close()
    return 0


if __name__=='__main__':
    raise SystemExit(main())
