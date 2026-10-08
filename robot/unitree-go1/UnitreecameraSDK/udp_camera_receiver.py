import cv2
import numpy as np
import os
from datetime import datetime
import time

class UDPCameraReceiver:
    def __init__(self, ip_last_segment: str, cam_index: int):
        """
        Initialize the UDP Camera Receiver.

        :param ip_last_segment: The last segment of the IP address (e.g., "15" for "192.168.123.15").
        :param cam_index: The index of the camera to connect to (1-based index).
        """
        self.ip_last_segment = ip_last_segment
        self.cam_index = cam_index
        self.udp_ports = [9201, 9202, 9203, 9204, 9205]  # Predefined UDP ports for cameras
        self.gst_pipeline = self._build_gst_pipeline()

    def _build_gst_pipeline(self) -> str:
        """
        Build the GStreamer pipeline string for the specified camera.

        :return: GStreamer pipeline string.
        """
        base_ip = f"192.168.123.{self.ip_last_segment}"
        port = self.udp_ports[self.cam_index - 1]
        print(f"Build camera pipeline address={base_ip} port={port}")
        pipeline = (
            f"udpsrc address={base_ip} port={port} ! "
            f"application/x-rtp, media=video, encoding-name=H264 ! "
            f"rtph264depay ! h264parse ! avdec_h264 ! videoconvert ! "
            f"appsink sync=false drop=true"
        )
        return pipeline

    def start_stream(self):
        """
        Start the camera stream and display frames in a window.
        """
        print("123")
        cap = cv2.VideoCapture(self.gst_pipeline, cv2.CAP_GSTREAMER)
        if not cap.isOpened():
            print("Error: Unable to open the camera stream.")
            return

        print("Camera stream started. Press 'q' to exit.")

        while True:
            ret, frame = cap.read()
            if not ret or frame is None:
                print("Error: Unable to read frame.")
                break

            cv2.imshow("UDP Camera Stream", frame)
            if cv2.waitKey(20) & 0xFF == ord('q'):
                break

        cap.release()
        cv2.destroyAllWindows()

    def start_dual_stream(self, second_cam_index: int):
        """
        Start and display streams from two cameras side-by-side.

        :param second_cam_index: The index of the second camera to connect to (1-based index).
        """
        cap1 = cv2.VideoCapture(self.gst_pipeline, cv2.CAP_GSTREAMER)
        if not cap1.isOpened():
            print("Error: Unable to open the primary camera stream.")
            return

        second_pipeline = UDPCameraReceiver(self.ip_last_segment, second_cam_index)._build_gst_pipeline()
        cap2 = cv2.VideoCapture(second_pipeline, cv2.CAP_GSTREAMER)
        if not cap2.isOpened():
            print("Error: Unable to open the secondary camera stream.")
            return

        print("Dual camera streams started. Press 'q' to exit.")

        while True:
            ret1, frame1 = cap1.read()
            ret2, frame2 = cap2.read()

            if not ret1 or frame1 is None or not ret2 or frame2 is None:
                print("Error: Unable to read frames from one or both cameras.")
                break

            combined_frame = cv2.hconcat([frame1, frame2])
            cv2.imshow("Dual UDP Camera Streams", combined_frame)

            if cv2.waitKey(20) & 0xFF == ord('q'):
                break

        cap1.release()
        cap2.release()
        cv2.destroyAllWindows()

    def init_cap(self):
        """
        Initializes and returns the VideoCapture object using the GStreamer pipeline.
        :return: cv2.VideoCapture object if successfully opened, otherwise None.
        """
        print("1234")
        self.cap = cv2.VideoCapture(self.gst_pipeline, cv2.CAP_GSTREAMER)
        if not self.cap.isOpened():
            print("Error: Unable to open the camera stream.")
            return None
        print(f"Inite camera successed!!!")
        return self.cap

    def get_frame(self, is_save=False, path=None):
        """
        Captures a single frame from the camera and rotates it by 180 degrees.
        :return: Tuple (ret, frame), where ret is a boolean indicating success,
                and frame is the rotated image or None on failure.
        """
        ret, frame = self.cap.read()
        if not ret or frame is None:
            print("Error: Unable to capture frame.")
            return None, None
        else:
            # Rotate the frame by 180 degrees
            frame = cv2.resize(frame,(int(224 / frame.shape[0] * frame.shape[1]), 224), interpolation=cv2.INTER_CUBIC)
            rotated_frame = cv2.rotate(frame, cv2.ROTATE_180)
            if is_save:
                if path:
                    # Save the rotated_frame to the specified path
                    cv2.imwrite(path, rotated_frame)
                    #print(f"Frame saved to {path}.")
                else:
                    # Create the 'images' folder if it doesn't exist
                    os.makedirs('images', exist_ok=True)
                    # Generate a timestamp-based filename
                    time = datetime.now().strftime('%Y%m%d_%H%M%S')
                    port = self.udp_ports[self.cam_index - 1]
                    path = f'images/{port}_{time}.jpg'
                    # Save the rotated_frame with a generated filename
                    cv2.imwrite(path, rotated_frame)
                    #print(f"Frame saved to {path}.")
            return ret, rotated_frame



    def release_cap(self):
        """
        Releases the VideoCapture object if initialized.
        """
        if hasattr(self, 'cap') and self.cap is not None:
            self.cap.release()
            print("Camera stream resources released.")

    def save_frame(self, path=None):
        """
        Captures a single frame and saves it to the specified path.
        If no path is provided, saves the frame in the 'images' folder with a timestamped filename.
        :param path: File path to save the frame (e.g., 'frame.jpg').
        :return: True if frame is successfully saved, False otherwise.
        """
        cap = cv2.VideoCapture(self.gst_pipeline, cv2.CAP_GSTREAMER)
        if not cap.isOpened():
            print("Error: Unable to open the camera stream.")
            return

        
        for i in range(10):
            ret, frame = cap.read()
            if not ret or frame is None:
                print("Error: Unable to read frame.")
                break

            # Create the 'images' folder if it doesn't exist
            os.makedirs('images', exist_ok=True)
            
            # Generate a timestamp-based filename
            port = self.udp_ports[self.cam_index - 1]
            time_s = datetime.now().strftime('%Y%m%d_%H%M%S')
            path = f"images/{port}_{time_s}.jpg"
            
            # Save the frame with a generated filename
            img = cv2.resize(frame,(int(224 / frame.shape[0] * frame.shape[1]), 224), interpolation=cv2.INTER_CUBIC)
            #img = cv2.rotate(img, cv2.ROTATE_180)
            cv2.imwrite(path, img)
            print(f"Frame saved to {path}.")
            time.sleep(1)
        cap.release()
        return True

# Example Usage
if __name__ == "__main__":
    # base_ip = f"192.168.123.15"
    # gst_pipeline = "v4l2src device=/dev/video0 ! videoconvert ! appsink"
    # pipeline = (
    #         f"udpsrc address={base_ip} port={9205} ! "
    #         f"application/x-rtp, media=video, encoding-name=H264 ! "
    #         f"rtph264depay ! h264parse ! avdec_h264 ! videoconvert ! "
    #         f"appsink sync=false drop=true"
    #     )
    # # cap = cv2.VideoCapture(gst_pipeline, cv2.CAP_GSTREAMER)
    # cap = cv2.VideoCapture(1)

    # ret, frame = cap.read()
    # cv2.imwrite('15image.jpg', frame)
    print("11111111111111111111111")


    ip_last_segment = "15"  # Replace with the last segment of your IP
    cam_index = 1  # Primary camera index

    receiver = UDPCameraReceiver(ip_last_segment, cam_index)
    # Start single stream
    # receiver.start_stream()

    # Start dual stream (uncomment to test dual camera)
    # receiver.start_dual_stream(second_cam_index=2)
    # receiver.start_stream()
    # receiver.save_frame()

    receiver.init_cap()
    for i in range(10):
        ret, frame = receiver.get_frame(is_save=True)
        #print(path)
        time.sleep(1)
    receiver.release_cap()
