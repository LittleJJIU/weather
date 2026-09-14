import cv2
import threading
import time
import numpy as np
from typing import Optional, List, Dict
import logging

logger = logging.getLogger(__name__)

class BaseController:
    """
    Base class for simulation controllers to ensure a consistent interface.
    """
    def __init__(self, config: Dict = None):
        self.config = config or {}
        self.env = None
        self.running = False
        self.latest_frame = np.zeros((600, 800, 3), dtype=np.uint8)
        self.lock = threading.Lock()

    def start(self):
        raise NotImplementedError

    def stop(self):
        self.running = False
        if self.env and self.env != "MOCK":
            self.env.close()
            self.env = None
            logger.info("MetaDrive environment stopped.")

    def step(self, *args, **kwargs):
        raise NotImplementedError

    def get_latest_frame(self) -> np.ndarray:
        with self.lock:
            return self.latest_frame.copy() if self.latest_frame is not None else np.zeros((600, 800, 3), dtype=np.uint8)


class SimController(BaseController):
    """
    Manages a standard 'Sim-to-Detect' MetaDrive simulation.
    Now enhanced for 'Simulation Data Factory' capabilities.
    """

    def __init__(self, config: Dict = None):
        super().__init__(config)
        from app.core.detection import AIInference
        self.detector = AIInference()
        # Factory Configs
        self.weather = config.get("weather", "Sunny")
        self.time_of_day = config.get("time_of_day", "Day")
        self.corner_case_active = False

    def start(self):
        if self.env: return
        try:
            from metadrive.envs.metadrive_env import MetaDriveEnv
            sim_config = {
                "use_render": False,
                "traffic_density": self.config.get("traffic_density", 0.1),
                "start_seed": np.random.randint(0, 1000),
                "offscreen_render": True,
                # Mock config mapping for now
                "environment_num": 1
            }
            self.env = MetaDriveEnv(sim_config)
            self.env.reset()
            self.running = True
            logger.info(f"SimController started. Weather: {self.weather}, Time: {self.time_of_day}")
        except ImportError:
            logger.warning("MetaDrive not installed. Using Mock Environment.")
            self.running = True
            self.env = "MOCK"
        except Exception as e:
            logger.error(f"Failed to start SimController: {e}")
            raise

    def trigger_corner_case(self, case_type="accident"):
        """
        Force a chaotic event in the simulation.
        """
        logger.info(f"Triggering Corner Case: {case_type}")
        self.corner_case_active = True
        # In real implementation, this would manipulate vehicle trajectory
        # For mock, we just set a flag to draw specific visuals
        time.sleep(3) # Effect duration
        self.corner_case_active = False

    def step(self) -> Optional[np.ndarray]:
        if not self.running: return None
        
        frame = None
        
        if self.env == "MOCK":
            frame = np.zeros((600, 800, 3), dtype=np.uint8)
            # Draw Dynamic Background based on Weather
            bg_color = (60, 60, 60) if self.time_of_day == "Night" else (100, 100, 100)
            cv2.rectangle(frame, (0, 0), (800, 600), bg_color, -1)
            
            # Draw Road
            cv2.fillPoly(frame, [np.array([[200, 600], [350, 300], [450, 300], [600, 600]])], (50, 50, 50))
            
            # Draw Weather Effects
            if self.weather == "Rain":
                for _ in range(100):
                    x, y = np.random.randint(0, 800), np.random.randint(0, 600)
                    cv2.line(frame, (x, y), (x-2, y+10), (200, 200, 255), 1)
            
            # Corner Case Visuals
            if self.corner_case_active:
                cv2.putText(frame, "CRASH ENACTED!", (250, 300), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (0, 0, 255), 4)

            t = int(time.time() * 100)
            x = int((t*2) % 800)
            # Mock Car
            cv2.rectangle(frame, (x, 480), (x + 60, 520), (0, 255, 255), -1)
            
            cv2.putText(frame, f"SIM FACTORY: {self.weather} / {self.time_of_day}", (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
        else:
            try:
                o, r, d, i = self.env.step([0, 1]) 
                frame = self.env.render(mode="rgb_array")
            except Exception as e:
                logger.error(f"Error steps: {e}")
                self.stop()
                return None
            except Exception as e:
                logger.error(f"Error during Detection in SimController: {e}")
                # Fallback to returning raw frame if detection fails
                with self.lock:
                    self.latest_frame = frame
                return frame
                
        return None


class RealToSimController(BaseController):
    """
    Manages a 'Real-to-Sim' digital twin environment.
    """
    def start(self):
        if self.env: return
        try:
            from metadrive.envs.metadrive_env import MetaDriveEnv
            sim_config = {
                "use_render": False,
                "traffic_density": 0.0, # No spontaneous traffic
                "start_seed": np.random.randint(0, 1000),
                "offscreen_render": True,
            }
            self.env = MetaDriveEnv(sim_config)
            self.env.reset()
            self.running = True
            logger.info("RealToSimController started MetaDrive environment.")
        except ImportError:
            logger.warning("MetaDrive not installed. Using Mock Environment for RealToSim.")
            self.running = True
            self.env = "MOCK"
        except Exception as e:
            logger.error(f"Failed to start RealToSimController: {e}")
            raise
            
    def update_scene(self, detections: List[Dict]):
        """
        Updates the simulation based on detected objects from a video frame.
        """
        if not self.running or not self.env or self.env == "MOCK":
            if self.env == "MOCK":
                frame = np.zeros((600, 800, 3), dtype=np.uint8)
                cv2.rectangle(frame, (0, 250), (800, 350), (50, 50, 50), -1)
                for det in detections:
                    box = det['box']
                    x1, y1, x2, y2 = map(int, box)
                    cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
                cv2.putText(frame, "MOCK REAL-TO-SIM", (50, 50), cv2.FONT_HERSHEY_SIMPLEX, 1, (255, 255, 255), 2)
                with self.lock:
                    self.latest_frame = frame
            return

        try:
            # This is a conceptual implementation. Actual MetaDrive API may differ.
            # It requires clearing old vehicles and spawning new ones.
            traffic_manager = self.env.engine.traffic_manager
            
            # Clear previously spawned "twin" vehicles
            traffic_manager.clear_traffic_vehicles() # Hypothetical method
            
            vehicles_to_spawn = []
            for det in detections:
                # Convert bbox to a position in the simulator
                # This is a VERY simplified conversion and the hardest part of a real system.
                # It assumes camera perspective is somewhat aligned with simulator coordinates.
                box = det['box']
                center_x = (box[0] + box[2]) / 2
                
                # Map screen X to a lateral position and screen Y to longitudinal
                # This needs calibration based on the camera view.
                position = [ (center_x - 400), (400 - box[3]) * 0.5 ] # Example mapping
                
                vehicles_to_spawn.append({
                    "type": "DefaultVehicle", 
                    "position": position,
                    "heading": 0, # Assuming all cars are heading along the road
                })

            # Spawn new vehicles based on detections
            traffic_manager.generate_traffic_vehicles(vehicles_to_spawn) # Hypothetical method

            # Just render the current state, don't step the physics engine forward
            frame = self.env.render(mode="rgb_array")
            with self.lock:
                self.latest_frame = frame

        except Exception as e:
            logger.error(f"Error during RealToSimController.update_scene: {e}")

    def step(self):
        # The 'step' for this controller is just rendering the latest state
        # The scene is driven by 'update_scene' calls
        if not self.running: return None
        return self.get_latest_frame()
