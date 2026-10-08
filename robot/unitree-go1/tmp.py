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

inference_url = 'http://127.0.0.1:5002/upload'
save_dir = 'infer_output'


def initialize_camera():
    """初始化摄像头并返回视频捕获对象"""
    cap = cv2.VideoCapture("/dev/came0")
    if not cap.isOpened():
        print("Error: Unable to open video stream.")
        return None
    return cap

def save_video():
    # 打开摄像头
    cap = initialize_camera()
    if not cap:
        return
    
    # 获取视频流的帧宽和帧高
    frame_width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    frame_height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    # 设置视频保存的编解码器（使用 XVID 编码）
    fourcc = cv2.VideoWriter_fourcc(*'XVID')

    # 创建 VideoWriter 对象，输出文件名为 'output.avi'，帧率为 20.0，分辨率为摄像头捕获的分辨率
    out = cv2.VideoWriter('output.avi', fourcc, 20.0, (frame_width, frame_height))

    i = 0
    while i < 1000:
        try:
            # 尝试获取视频帧
            ret, frame = cap.read()

            if not ret:
                raise Exception("Failed to capture frame")

            frame = cv2.resize(frame,(int(448 / frame.shape[0] * frame.shape[1]), 448), interpolation=cv2.INTER_CUBIC)
            i += 1
            print(f"保存帧 {i}")

            # 写入帧到视频文件
            out.write(frame)

        except Exception as e:
            print(f"Error: {e}. Attempting to reconnect...")
            
            # 释放当前摄像头资源
            cap.release()
            # # 等待一段时间然后重新连接摄像头
            # time.sleep(5)

            cap = initialize_camera()  # 重新连接摄像头
            
            if not cap:
                time.sleep(5)
                cap = initialize_camera()

                print("Error: Unable to reconnect to the camera. Exiting.")
                continue

        # finally:
        #     # 确保每次循环时检查是否按下 'q' 键退出
        #     if cv2.waitKey(1) & 0xFF == ord('q'):
        #         break

    # 释放资源
    cap.release()
    out.release()
    # cv2.destroyAllWindows()

def task1():
    print("开始抽帧。。。。。")
    cap = cv2.VideoCapture(2)

    print("11111111111111111111111")
    for i in range(100):
        print("................")
        ret, frame = cap.read()
        frame = cv2.resize(frame,(int(448 / frame.shape[0] * frame.shape[1]), 448), interpolation=cv2.INTER_CUBIC)
        print(ret)
        time = datetime.now().strftime('%Y%m%d_%H%M%S')
        path = f'images_hk/{time}.jpg'
        # Save the rotated_frame with a generated filename
        cv2.imwrite(path, frame)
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
           
        # time.sleep(1)



def task2(go1: Go1MotionControl):
    print("开始forward。。。。。")
    go1.forward(speed=0.2, duration=20.0)
    go1.stop()
    print("结束forward。。。。。")

def infer():
    from vedio_infer import VideoInference
    input_video_path = 'output.avi'  # 输入视频文件路径
    output_video_path = 'infer_video.avi'  # 输出视频文件路径
    inference_url = 'http://127.0.0.1:5002/upload'  # 替换为你的推理服务 URL

    video_inference = VideoInference(input_video_path, output_video_path, inference_url)
    video_inference.process_video()

if __name__ == "__main__":

    thread1 = threading.Thread(target=task1, args=())
    thread1.start()

    time.sleep(8)
    

    # Initialize the Go1 motion control
    # go1 = Go1MotionControl()

    # thread2 = threading.Thread(target=task2, args=(go1,))
    # thread2.start()

    # # thread1.join()
    # thread2.join()
    thread1.join()
    # 视频推理，模型推理服务
    

    

    print("结束")
    
    

    

    


