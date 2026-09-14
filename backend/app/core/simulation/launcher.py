import time
import random
import threading
import sys
import builtins
import traceback
import signal

# [CRITICAL] Monkey Patch signal.signal to avoid "signal only works in main thread"
# Panda3D's direct.task.Task tries to set signal handlers.
_original_signal = signal.signal

def _safe_signal(signum, handler):
    if threading.current_thread() is not threading.main_thread():
        print(f"DEBUG: [Launcher] Suppressed signal.signal({signum}) in background thread.")
        return None
    return _original_signal(signum, handler)

signal.signal = _safe_signal

# [CRITICAL] Apply Panda3D Config BEFORE importing MetaDrive
try:
    from panda3d.core import loadPrcFileData
    # Disable Panda3D's custom signal handling (Ctrl+C interception)
    loadPrcFileData("", "console-signal-handler 0") 
    loadPrcFileData("", "window-type offscreen") # Force offscreen by default just in case
    print("DEBUG: [Launcher] Panda3D Signal Handler Disabled (Pre-Import).")
except ImportError:
    pass

try:
    from metadrive.envs.metadrive_env import MetaDriveEnv
    from metadrive.engine.engine_utils import close_engine
    from metadrive.component.sensors.rgb_camera import RGBCamera
    METADRIVE_AVAILABLE = True
except ImportError as e:
    print(f"CRITICAL: MetaDrive not found: {e}")
    METADRIVE_AVAILABLE = False
    MetaDriveEnv = None
    close_engine = None

def apply_patches():
    # Deprecated: Logic moved to top-level
    pass

def _force_cleanup():
    """
    Aggressively cleanup Panda3D state to prevent 'Multiple ShowBase instances' errors.
    """
    print("DEBUG: [Cleanup] Executing Force Cleanup...")
    
    # 1. Standard Close
    if close_engine:
        try:
            close_engine()
        except:
            pass

    # 2. Destroy Singleton 'base'
    try:
        if hasattr(builtins, 'base'):
            print("DEBUG: [Cleanup] Destroying builtins.base...")
            builtins.base.destroy()
            del builtins.base
    except Exception as e:
        print(f"WARN: [Cleanup] Failed to destroy base: {e}")

    # 3. Clear AssetLoader Cache
    try:
        from metadrive.engine.asset_loader import AssetLoader
        if AssetLoader.loader is not None:
             print("DEBUG: [Cleanup] Clearing AssetLoader cache...")
             AssetLoader.loader = None
    except ImportError:
        pass
    except Exception as e:
        print(f"WARN: [Cleanup] Failed to clear AssetLoader: {e}")

def _apply_loader_patch():
    """
    Monkey-patch direct.showbase.Loader.Loader to avoid BaseObject generic crash.
    """
    try:
        import direct.showbase.Loader
        if not hasattr(direct.showbase.Loader.Loader, 'loader'):
                print("DEBUG: [Patch] Applying Loader.loader patch...")
                direct.showbase.Loader.Loader.loader = "Patch"
        else:
                pass
                # print("DEBUG: [Patch] Loader already patched.")
    except Exception as e:
        print(f"WARN: [Patch] Failed to patch Loader: {e}")

def launch_metadrive(user_config):
    """
    Robustly launch MetaDriveEnv with retry logic (CUDA -> CPU).
    Returns: (env, success_bool)
    """
    if not METADRIVE_AVAILABLE:
        return None, False

    apply_patches()

    # 1. Configuration Setup
    density = float(user_config.get("density", 0.1))
    
    # Check CuPy
    try:
        import cupy
        cupy_available = True
        print("INFO: CuPy detected! CUDA Optimization Available.")
    except ImportError:
        cupy_available = False
        print("WARN: CuPy not detected. CPU Mode only.")

    base_config = dict(
        use_render=False,
        image_observation=True,
        traffic_density=density,
        num_scenarios=1,
        start_seed=random.randint(0, 1000),
        sensors=dict(rgb_camera=(RGBCamera, 640, 360)),
        vehicle_config=dict(image_source="rgb_camera"),
    )

    configs_to_try = []
    if cupy_available:
        cuda_conf = base_config.copy()
        cuda_conf["image_on_cuda"] = True
        configs_to_try.append(("CUDA Mode", cuda_conf))
    
    cpu_conf = base_config.copy()
    cpu_conf["image_on_cuda"] = False
    configs_to_try.append(("CPU Mode", cpu_conf))

    # 2. Launch Loop
    env = None
    last_error = None

    for name, config in configs_to_try:
        print(f"DEBUG: [Launch] Attempting start in *{name}*...")
        
        try:
            # PRE-LAUNCH CLEANUP & PATCHING
            _force_cleanup()
            _apply_loader_patch()

            # INIT
            print(f"DEBUG: [Launch] Initializing Env ({name})...")
            env = MetaDriveEnv(config)
            
            # RESET (Lazy Init Trigger)
            print("DEBUG: [Launch] Resetting...")
            time.sleep(1.0)
            env.reset()
            
            print(f"INFO: Simulation Launched Successfully in {name}!")
            return env, True

        except Exception as e:
            print(f"WARN: Launch failed in {name}. Error: {e}")
            traceback.print_exc()
            last_error = e
            
            # Post-failure cleanup
            if env:
                try: env.close()
                except: pass
            env = None
    
    print(f"CRITICAL: All Launch Attempts Failed. Last Error: {last_error}")
    return None, False
