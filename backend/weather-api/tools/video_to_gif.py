import cv2
from PIL import Image
import os
import sys

def convert_video_to_gif(video_path, output_path, start_time=0, end_time=None, target_width=None, target_fps=10):
    """
    Converts a segment of a video file to an optimized GIF.
    
    Args:
        video_path (str): Path to input video.
        output_path (str): Path to save GIF.
        start_time (float): Start time in seconds.
        end_time (float): End time in seconds. If None, goes to end.
        target_width (int): Width to resize to. If None or 0, keeps original size.
        target_fps (int): Frame rate of the output GIF.
    """
    
    if not os.path.exists(video_path):
        print(f"Error: Video file not found: {video_path}")
        return

    cap = cv2.VideoCapture(video_path)
    
    # Video Stats
    orig_fps = cap.get(cv2.CAP_PROP_FPS)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    duration = total_frames / orig_fps
    
    if orig_fps <= 0:
        print("Error: Could not read FPS.")
        return

    print(f"INFO: Input Video: {duration:.1f}s @ {orig_fps:.1f} fps")
    
    # Calculate Range
    start_frame = int(start_time * orig_fps)
    if end_time is None:
        end_frame = total_frames
    else:
        end_frame = min(int(end_time * orig_fps), total_frames)
        
    if start_frame >= end_frame:
        print("Error: Start time is after end time.")
        return

    # Frame skipping for FPS reduction
    step = max(1, int(orig_fps / target_fps))
    
    frames = []
    
    print(f"INFO: Processing segment {start_time}s -> {end_time if end_time else 'End'}s...")
    cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)
    
    current_frame_idx = start_frame
    
    while True:
        ret, frame = cap.read()
        if not ret or current_frame_idx >= end_frame:
            break
            
        # Only keep frames according to step to match target_fps
        if (current_frame_idx - start_frame) % step == 0:
            
            # Resize Logic (Only if target_width is set)
            if target_width and target_width > 0:
                h, w = frame.shape[:2]
                aspect = w / h
                new_w = target_width
                new_h = int(new_w / aspect)
                frame = cv2.resize(frame, (new_w, new_h))
            
            # Convert BGR (OpenCV) -> RGB (Pillow)
            frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            pil_img = Image.fromarray(frame_rgb)
            frames.append(pil_img)
            
        current_frame_idx += 1
        
    cap.release()
    
    if not frames:
        print("Error: No frames extracted.")
        return
        
    print(f"INFO: Saving GIF ({len(frames)} frames) to {output_path}...")
    
    # Save GIF
    frame_duration_ms = int(1000 / target_fps)
    
    frames[0].save(
        output_path,
        format='GIF',
        append_images=frames[1:],
        save_all=True,
        duration=frame_duration_ms,
        loop=0,
        optimize=True
    )
    print(f"SUCCESS: GIF Generated at {output_path}")

if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: python video_to_gif.py <input> <output> [start] [end] [width]")
        print("Example: python video_to_gif.py demo.mp4 demo.gif 0 5 0")
        print("  (width=0 means keep original size)")
    else:
        v_in = sys.argv[1]
        v_out = sys.argv[2]
        t_start = float(sys.argv[3]) if len(sys.argv) > 3 else 0
        t_end = float(sys.argv[4]) if len(sys.argv) > 4 else None
        t_width = int(sys.argv[5]) if len(sys.argv) > 5 else None
        
        convert_video_to_gif(v_in, v_out, t_start, t_end, t_width)
