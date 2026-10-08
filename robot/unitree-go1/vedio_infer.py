import cv2
import requests
import numpy as np
import time
import io
import base64

class VideoInference:
    def __init__(self, input_video_path, output_video_path, inference_url):
        """
        初始化 VideoInference 类
        :param input_video_path: 输入视频文件的路径
        :param output_video_path: 输出视频文件的路径
        :param inference_url: 推理服务的 URL 地址
        """
        self.input_video_path = input_video_path
        self.output_video_path = output_video_path
        self.inference_url = inference_url

        # 打开视频文件
        self.cap = cv2.VideoCapture(self.input_video_path)

        # 获取视频的基本信息
        self.frame_width = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        self.frame_height = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        self.frame_rate = self.cap.get(cv2.CAP_PROP_FPS)

        # 设置视频保存的编解码器
        self.fourcc = cv2.VideoWriter_fourcc(*'XVID')
        self.out = cv2.VideoWriter(self.output_video_path, self.fourcc, self.frame_rate, 
                                   (self.frame_width, self.frame_height))

    def inference(self, frame):
        """
        将每一帧图像发送到推理服务并获取推理结果
        :param frame: 输入图像（视频帧）
        :return: 推理后的图像
        """
        # 将图片转换为 JPEG 格式的字节流
        _, img_encoded = cv2.imencode('.jpg', frame)
        img_bytes = img_encoded.tobytes()

        # 发送 POST 请求到推理服务
        files = {'file': ('image.jpg', io.BytesIO(img_bytes), 'image/jpeg')}
        try:
            response = requests.post(self.inference_url, files=files)
            if response.status_code == 200:
                # 获取推理结果，假设返回的是图像文件
                result = response.json()
                img_str = result.get('segmented_image')
                img_data = io.BytesIO(base64.b64decode(img_str.split(',')[1]))  # 解码 Base64 图片
                result_image = cv2.imdecode(np.frombuffer(img_data.read(), np.uint8), cv2.IMREAD_COLOR)
                return result_image
            else:
                print(f"推理服务返回错误：{response.status_code}")
                return frame  # 如果推理失败，返回原图
        except Exception as e:
            print(f"推理请求失败: {e}")
            return frame  # 如果出现异常，返回原图

    def process_video(self):
        """
        处理视频文件，逐帧进行推理并保存结果
        """
        frame_count = 0
        while self.cap.isOpened():
            ret, frame = self.cap.read()
            if not ret:
                break

            frame_count += 1
            print(f"处理帧 {frame_count}")

            # 将当前帧发送到推理服务并获取推理结果
            result_frame = self.inference(frame)

            # 将推理结果写入输出视频
            self.out.write(result_frame)


            # 如果按下 'q' 键则退出
            if cv2.waitKey(1) & 0xFF == ord('q'):
                break

        # 释放资源
        self.cap.release()
        self.out.release()


# 使用示例
if __name__ == "__main__":
    input_video_path = 'input_video.mp4'  # 输入视频文件路径
    output_video_path = 'output_video.avi'  # 输出视频文件路径
    inference_url = 'http://your-inference-service-url/upload'  # 替换为你的推理服务 URL

    video_inference = VideoInference(input_video_path, output_video_path, inference_url)
    video_inference.process_video()
