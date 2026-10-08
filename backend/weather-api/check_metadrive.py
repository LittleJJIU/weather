import os
import sys

# Setup Paths
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
METADRIVE_PATH = os.path.abspath(os.path.join(BASE_DIR, "../../metadrive-main"))
if os.path.exists(METADRIVE_PATH) and METADRIVE_PATH not in sys.path:
    sys.path.append(METADRIVE_PATH)

print(f"PYTHON: {sys.version}")
print(f"PLATFORM: {sys.platform}")

try:
    from panda3d.core import loadPrcFileData
    # Force OpenGL and enable detailed logging
    loadPrcFileData("", "notify-level-glgsg debug")
    loadPrcFileData("", "notify-level-display debug")
    # Try forcing offscreen buffer
    loadPrcFileData("", "window-type offscreen") 
    loadPrcFileData("", "audio-library-name null") # Disable audio
    print("Panda3D Configured.")
except ImportError:
    print("Panda3D not found directly.")

try:
    from metadrive import MetaDriveEnv
    print("MetaDrive Imported.")
except ImportError as e:
    print(f"MetaDrive Import Failed: {e}")
    sys.exit(1)

def test_init():
    print("Initializing MetaDriveEnv with Valid Config...")
    
    # Needs explicit sensor definition to avoid KeyError in 0.4.x
    config = dict(
        use_render=False,
        image_observation=True, 
        image_on_cuda=False,
        window_size=(800, 600),
        
        # Valid Sensor Config
        sensors=dict(main_camera=dict(
            type="rgb_camera",
            image_height=600,
            image_width=800,
        )),
        vehicle_config=dict(image_source="main_camera"),
    )
    
    try:
        env = MetaDriveEnv(config)
        print("Env Created. Resetting...")
        env.reset()
        print("Env Reset Success.")
        
        print("Stepping...")
        o, r, d, t, i = env.step([0, 1])
        print("Step Success.")
        
        if 'image' in o:
            print(f"Image Observation Shape: {o['image'].shape}")
        else:
            print("WARNING: No image in observation!")
            
        env.close()
        print("Env Closed.")
        
    except Exception as e:
        print(f"CRITICAL ERROR: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    test_init()
