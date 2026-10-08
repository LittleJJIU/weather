"""
MetaDrive 子进程 Worker
========================
在独立子进程中运行 MetaDrive，通过 multiprocessing.Queue 向父进程传送视频帧。

这样 Panda3D / MetaDrive 完全隔离在子进程中，不会影响 FastAPI 主进程的
asyncio 事件循环或信号处理。

子进程通信协议：
    父 → 子 (cmd_queue):
        {"cmd": "start", "config": {...}}   — 启动仿真
        {"cmd": "stop"}                      — 停止仿真
        {"cmd": "exit"}                      — 终止子进程

    子 → 父 (frame_queue):
        {"type": "frame", "data": bytes}     — JPEG 字节
        {"type": "status", "msg": str}       — 状态消息
        {"type": "error", "msg": str}        — 错误消息
"""

import multiprocessing as mp
import sys
import os
import time
import traceback


def _metadrive_worker(cmd_queue: mp.Queue, frame_queue: mp.Queue):
    """
    子进程主函数。
    不能抛出未捕获异常，否则子进程会静默退出。
    """
    import signal as _signal

    # 子进程内屏蔽所有信号（让父进程处理 Ctrl+C）
    try:
        _signal.signal(_signal.SIGINT, _signal.SIG_IGN)
    except Exception:
        pass

    # 注入 metadrive 路径
    _here = os.path.dirname(os.path.abspath(__file__))
    _metadrive_root = os.path.normpath(
        os.path.join(_here, "../../../../../metadrive-main")
    )
    if _metadrive_root not in sys.path:
        sys.path.insert(0, _metadrive_root)

    frame_queue.put({"type": "status", "msg": "Worker process started"})

    env = None
    running = False

    while True:
        try:
            # 等待命令
            try:
                msg = cmd_queue.get(timeout=0.5)
            except Exception:
                # 没有命令，若正在运行则推进仿真
                if running and env is not None:
                    _step_and_send(env, frame_queue)
                continue

            cmd = msg.get("cmd")

            if cmd == "exit":
                frame_queue.put({"type": "status", "msg": "Worker exiting"})
                break

            elif cmd == "stop":
                if env is not None:
                    try:
                        env.close()
                    except Exception:
                        pass
                    env = None
                running = False
                frame_queue.put({"type": "status", "msg": "Simulation stopped"})

            elif cmd == "start":
                # 先停旧的
                if env is not None:
                    try:
                        env.close()
                    except Exception:
                        pass
                    env = None
                running = False

                config = msg.get("config", {})
                frame_queue.put({"type": "status", "msg": "Launching MetaDrive..."})

                env, ok = _launch(config, frame_queue)
                if ok:
                    running = True
                    frame_queue.put({"type": "status", "msg": "MetaDrive running"})
                else:
                    frame_queue.put({"type": "error", "msg": "MetaDrive launch failed"})

        except Exception as e:
            frame_queue.put({"type": "error", "msg": f"Worker exception: {e}"})
            traceback.print_exc()

    # 清理
    if env is not None:
        try:
            env.close()
        except Exception:
            pass


def _launch(user_config: dict, frame_queue: mp.Queue):
    """在子进程中启动 MetaDrive，返回 (env, success)"""
    try:
        import signal as _signal
        from panda3d.core import loadPrcFileData
        loadPrcFileData("", "window-type offscreen")
        loadPrcFileData("", "console-signal-handler 0")
    except ImportError:
        pass

    try:
        from metadrive.envs.metadrive_env import MetaDriveEnv
        from metadrive.component.sensors.rgb_camera import RGBCamera
    except ImportError as e:
        frame_queue.put({"type": "error", "msg": f"MetaDrive import failed: {e}"})
        return None, False

    import random

    density = float(user_config.get("density", 0.1))
    base_config = dict(
        use_render=False,
        image_observation=True,
        traffic_density=density,
        num_scenarios=1,
        start_seed=random.randint(0, 9999),
        sensors=dict(rgb_camera=(RGBCamera, 640, 360)),
        vehicle_config=dict(image_source="rgb_camera"),
        image_on_cuda=False,
    )

    try:
        env = MetaDriveEnv(base_config)
        env.reset()
        return env, True
    except Exception as e:
        frame_queue.put({"type": "error", "msg": f"MetaDrive init error: {e}"})
        traceback.print_exc()
        return None, False


def _step_and_send(env, frame_queue: mp.Queue):
    """推进一步仿真并将帧放入队列"""
    try:
        import cv2
        import numpy as np

        # 随机动作（自动驾驶）
        obs, reward, terminated, truncated, info = env.step([0, 0])

        # 取相机图像
        img = env.vehicle.image_sensors["rgb_camera"].perceive(
            env.vehicle, clip=False
        )
        if img is None:
            return

        # img 可能是 numpy array (H,W,C) BGR or RGB
        frame = np.array(img)
        if frame.ndim == 3 and frame.shape[2] == 4:
            frame = frame[:, :, :3]  # 去 alpha

        # MetaDrive 返回 RGB，转 BGR for cv2
        frame = cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)

        _, buffer = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
        frame_queue.put({"type": "frame", "data": buffer.tobytes()})

        if terminated or truncated:
            env.reset()

        time.sleep(0.033)  # ~30fps

    except Exception as e:
        frame_queue.put({"type": "error", "msg": f"Step error: {e}"})
