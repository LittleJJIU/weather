from go1_motion_control import Go1MotionControl
from UnitreecameraSDK.udp_camera_receiver import UDPCameraReceiver
import threading
import requests
import os
import time
import cv2
import requests
from PIL import Image
from io import BytesIO
from datetime import datetime
import base64

url = 'http://127.0.0.1/upload'

def task1(receiver: UDPCameraReceiver):
    print("开始抽帧。。。。。")
    receiver.init_cap()
    for i in range(100):
        ret, frame = receiver.get_frame(is_save=True)
        #print(path)
        if ret:
            print(f"Frame {i} captured successfully")

            # 将图像转换为字节流以便传递给推理服务
            _, img_encoded = cv2.imencode('.jpg', frame)  # 使用 OpenCV 编码图像
            image_bytes = img_encoded.tobytes()  # 转为字节流
            
            try:
                # 上传图片到推理服务
                files = {'file': ('frame.jpg', image_bytes, 'image/jpeg')}
                response = requests.post(inference_url, files=files)
                
                if response.status_code == 200:
                    result_data = response.json()
                    segmented_image_base64 = result_data.get('segmented_image')
                    
                    # 将 Base64 字符串转换回图片
                    img_data = base64.b64decode(segmented_image_base64.split(',')[1])
                    img = Image.open(BytesIO(img_data))
                    
                    # 保存推理后的结果图像
                    result_image_path = os.path.join(save_dir, f"frame_{i:03d}_result.png")
                    img.save(result_image_path)
                    print(f"Result saved to {result_image_path}")
                else:
                    print(f"推理失败，状态码: {response.status_code}")
            except Exception as e:
                print(f"推理过程中出现异常: {e}")
           
        time.sleep(1)
    receiver.release_cap()



def task2():
    print("开始forward。。。。。")
    go1.forward(speed=0.2, duration=20.0)
    go1.stop()
    print("结束forward。。。。。")


if __name__ == "__main__":
     # Initialize the Go1 motion control
    go1 = Go1MotionControl()

    ip_last_segment = "15"  # Replace with the last segment of your IP
    cam_index = 5  # Primary camera index

    receiver = UDPCameraReceiver(ip_last_segment, cam_index)
    # Start single stream
    # receiver.start_stream()

    # Start dual stream (uncomment to test dual camera)
    # receiver.start_dual_stream(second_cam_index=2)
    # receiver.start_stream()
    # receiver.save_frame()
    thread1 = threading.Thread(target=task1, args=(receiver,))
    thread1.start()

    thread2 = threading.Thread(target=task2)
    thread2.start()

    thread1.join()
    thread2.join()

    print("结束")
    
    

    

    


