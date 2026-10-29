import sys
import random
import time
import cv2
import numpy as np
from pathlib import Path

# Ensure metadrive is in path
PROJECT_ROOT = Path(__file__).resolve().parents[4]
sys.path.append(str(PROJECT_ROOT / "metadrive-main"))

try:
    from metadrive.envs.metadrive_env import MetaDriveEnv
    from metadrive.component.sensors.rgb_camera import RGBCamera
    print("SUCCESS: MetaDrive imported successfully.")
except ImportError as e:
    print(f"CRITICAL: Failed to import MetaDrive: {e}")
    sys.exit(1)

def main():
    print("INFO: Initializing MetaDrive Standalone Test...")
    
    env_config = dict(
        use_render=False, # Headless mode (fixes GSG error on some Windows drivers)
        image_observation=True,
        traffic_density=0.1,
        start_seed=random.randint(0, 1000),
        sensors=dict(rgb_camera=(RGBCamera, 640, 360)),
        vehicle_config=dict(image_source="rgb_camera"),
    )
    
    try:
        env = MetaDriveEnv(env_config)
        print("INFO: Env Created. Resetting...")
        
        obs, info = env.reset()
        print("INFO: Reset Complete. Starting Loop...")
        
        for i in range(500):
            # Step with auto-pilot-ish action
            obs, reward, terminated, truncated, info = env.step([0.0, 0.05])
            
            if "image" in obs:
                img_data = obs["image"]
                # FORCE PRINT
                print(f"DEBUG: Frame received. Shape: {img_data.shape}")
                
                frame = (img_data * 255).astype(np.uint8)
                
                # Robust 4D handling
                if len(frame.shape) == 4:
                    # Shape is (H, W, C, Stack) -> (360, 640, 3, 3)
                    # We want the latest frame in the stack
                    frame = frame[..., -1]
                
                # Check 3D shape
                # Frame is now (H, W, C) -> (360, 640, 3)
                
                # Interactive corrections
                if not hasattr(env, 'flip_v'): env.flip_v = True # Default to True based on previous upside-down
                if not hasattr(env, 'flip_h'): env.flip_h = False
                
                if env.flip_v:
                    frame = cv2.flip(frame, 0)
                if env.flip_h:
                    frame = cv2.flip(frame, 1)
                
                # Convert RGB to BGR
                frame = cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)
                
                # Overlay status
                cv2.putText(frame, f"Flip V: {env.flip_v} (press 'v')", (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
                cv2.putText(frame, f"Flip H: {env.flip_h} (press 'h')", (10, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)

                cv2.imshow("Sim Output (OpenCV)", frame)
                
                key = cv2.waitKey(1) & 0xFF
                if key == ord('q'):
                    break
                elif key == ord('v'):
                    env.flip_v = not env.flip_v
                    print(f"DEBUG: Toggled Vertical Flip to {env.flip_v}")
                elif key == ord('h'):
                    env.flip_h = not env.flip_h
                    print(f"DEBUG: Toggled Horizontal Flip to {env.flip_h}")
                
                # Save just once
                if i == 50:
                    cv2.imwrite("debug_frame_step50.jpg", frame)
                    print("DEBUG: Saved debug_frame_step50.jpg")

            if terminated or truncated:
                env.reset()
                
            if i % 50 == 0:
                print(f"INFO: Heartbeat Step {i}")
            
            # env.render() is automatic with use_render=True usually, but lets call it to be safe
            env.render()
            
        print("INFO: Test Complete. Closing...")
        env.close()
        cv2.destroyAllWindows()
        
    except Exception as e:
        print(f"CRITICAL ERROR: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    main()
