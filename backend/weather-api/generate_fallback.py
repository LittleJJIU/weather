import cv2
import numpy as np
import time
import os
import argparse
import json

def generate_fallback(output_path, duration=20):
    """
    Generates a high-tech 'Simulation Interrupted' or 'Safe Mode' visualization
    using pure OpenCV. Robust fallback for when the Physics Engine crashes.
    """
    width, height = 800, 600
    fps = 30
    total_frames = duration * fps
    
    fourcc = cv2.VideoWriter_fourcc(*'mp4v')
    writer = cv2.VideoWriter(output_path, fourcc, fps, (width, height))
    
    # Grid Setup
    grid_size = 40
    
    for i in range(total_frames):
        # Dark tech background
        frame = np.zeros((height, width, 3), dtype=np.uint8)
        frame[:] = (10, 10, 20) # Deep blue/black
        
        t = i / float(fps)
        
        # Draw Animated Grid (Moving forward)
        offset_y = int((i * 2) % grid_size)
        
        # Perspective lines
        cv2.line(frame, (width//2, 0), (0, height), (30, 30, 60), 1)
        cv2.line(frame, (width//2, 0), (width, height), (30, 30, 60), 1)
        cv2.line(frame, (width//2, 0), (200, height), (30, 30, 60), 1)
        cv2.line(frame, (width//2, 0), (width-200, height), (30, 30, 60), 1)
        
        # Horizontal lines (scrolling)
        for y in range(offset_y, height, grid_size):
            alpha = y / height
            color = (int(30 + 100 * alpha), int(30 + 100 * alpha), int(60 + 150 * alpha))
            cv2.line(frame, (0, y), (width, y), color, 1)

        # Scanning Radar Effect
        center = (width//2, height//2)
        radius = 200
        angle = (i * 5) % 360
        end_x = int(center[0] + radius * np.cos(np.radians(angle)))
        end_y = int(center[1] + radius * np.sin(np.radians(angle)))
        cv2.line(frame, center, (end_x, end_y), (0, 255, 0), 2)
        cv2.circle(frame, center, radius, (0, 100, 0), 1)
        
        # Pulsing HUD Overlay
        pulse = abs(np.sin(t * 2))
        cv2.rectangle(frame, (50, 50), (width-50, height-50), (0, int(255 * pulse), 255), 2)
        
        # Text Info
        cv2.putText(frame, "SIMULATION ENGINE: OFFLINE", (60, 90), 
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (100, 100, 255), 2)
        cv2.putText(frame, "SAFE MODE / FALLBACK VISUALIZATION", (60, 130), 
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (200, 200, 200), 1)
        cv2.putText(frame, f"TIME: {t:.2f}s", (width - 200, height - 80), 
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2)
                    
        # Fake "Detected Objects"
        if i % 60 < 30:
            box_x = 300 + int(np.sin(t)*100)
            box_y = 400
            cv2.rectangle(frame, (box_x, box_y), (box_x+50, box_y+30), (0, 0, 255), 1)
            cv2.putText(frame, "GHOST_OBJ", (box_x, box_y-10), cv2.FONT_HERSHEY_PLAIN, 1.0, (0,0,255), 1)

        writer.write(frame)
        
        # Save Thumbnail on first frame
        if i == 0:
            thumb_path = output_path.replace('.mp4', '.jpg')
            cv2.imwrite(thumb_path, frame)

    writer.release()
    return output_path

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output_path", type=str)
    parser.add_argument("--duration", type=int, default=20)
    args = parser.parse_args()
    
    try:
        generate_fallback(args.output_path, args.duration)
        print("SUCCESS")
    except Exception as e:
        print(f"FALLBACK_ERROR: {e}")
