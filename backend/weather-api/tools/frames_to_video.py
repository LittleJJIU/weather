#!/usr/bin/env python3
"""
将帧图像文件夹合并成视频文件

用法:
    python frames_to_video.py <input_folder> <output_video> [fps] [codec]

示例:
    python frames_to_video.py ./dataset/video1 output.mp4 30
    python frames_to_video.py ./dataset/video1 output.avi 24 XVID
"""

import cv2
import os
import sys
import glob
import re
from pathlib import Path


def natural_sort_key(s):
    """自然排序：frame_1.jpg, frame_2.jpg, ..., frame_10.jpg"""
    return [int(text) if text.isdigit() else text.lower()
            for text in re.split('([0-9]+)', str(s))]


def frames_to_video(input_folder, output_path, fps=30, codec='mp4v'):
    """
    将文件夹中的帧图像合并成视频

    Args:
        input_folder (str): 包含帧图像的文件夹路径
        output_path (str): 输出视频路径
        fps (int): 视频帧率
        codec (str): 视频编码器 ('mp4v', 'XVID', 'H264', 'avc1')
    """

    if not os.path.exists(input_folder):
        print(f"错误: 文件夹不存在: {input_folder}")
        return False

    # 支持的图像格式
    image_extensions = ['*.jpg', '*.jpeg', '*.png', '*.bmp', '*.tiff']

    # 收集所有图像文件
    image_files = []
    for ext in image_extensions:
        image_files.extend(glob.glob(os.path.join(input_folder, ext)))
        image_files.extend(glob.glob(os.path.join(input_folder, ext.upper())))

    if not image_files:
        print(f"错误: 文件夹中没有找到图像文件: {input_folder}")
        return False

    # 自然排序（确保 frame_1, frame_2, ..., frame_10 的顺序正确）
    image_files.sort(key=natural_sort_key)

    print(f"找到 {len(image_files)} 张图像")
    print(f"第一张: {os.path.basename(image_files[0])}")
    print(f"最后一张: {os.path.basename(image_files[-1])}")

    # 读取第一张图像获取尺寸
    first_frame = cv2.imread(image_files[0])
    if first_frame is None:
        print(f"错误: 无法读取图像: {image_files[0]}")
        return False

    height, width, _ = first_frame.shape
    print(f"图像尺寸: {width}x{height}")
    print(f"输出帧率: {fps} fps")
    print(f"视频时长: {len(image_files) / fps:.2f} 秒")

    # 创建视频写入器
    fourcc = cv2.VideoWriter_fourcc(*codec)
    out = cv2.VideoWriter(output_path, fourcc, fps, (width, height))

    if not out.isOpened():
        print(f"错误: 无法创建视频文件: {output_path}")
        print(f"尝试使用其他编码器，如: 'XVID', 'H264', 'avc1'")
        return False

    # 写入所有帧
    print(f"正在生成视频...")
    for i, img_path in enumerate(image_files):
        frame = cv2.imread(img_path)

        if frame is None:
            print(f"警告: 跳过无法读取的图像: {img_path}")
            continue

        # 确保所有帧尺寸一致
        if frame.shape[:2] != (height, width):
            frame = cv2.resize(frame, (width, height))

        out.write(frame)

        # 进度显示
        if (i + 1) % 100 == 0 or (i + 1) == len(image_files):
            print(f"进度: {i + 1}/{len(image_files)} ({(i + 1) / len(image_files) * 100:.1f}%)")

    out.release()

    # 验证输出文件
    if os.path.exists(output_path):
        file_size = os.path.getsize(output_path) / (1024 * 1024)  # MB
        print(f"\n成功! 视频已保存到: {output_path}")
        print(f"文件大小: {file_size:.2f} MB")
        return True
    else:
        print(f"\n错误: 视频文件创建失败")
        return False


def batch_process(dataset_folder, output_folder, fps=30, codec='mp4v'):
    """
    批量处理：将数据集中的所有文件夹转换为视频

    Args:
        dataset_folder (str): 数据集根目录
        output_folder (str): 输出视频目录
        fps (int): 视频帧率
        codec (str): 视频编码器
    """

    if not os.path.exists(dataset_folder):
        print(f"错误: 数据集文件夹不存在: {dataset_folder}")
        return

    # 创建输出目录
    os.makedirs(output_folder, exist_ok=True)

    # 获取所有子文件夹
    subfolders = [f for f in os.listdir(dataset_folder)
                  if os.path.isdir(os.path.join(dataset_folder, f))]

    if not subfolders:
        print(f"错误: 数据集中没有找到子文件夹: {dataset_folder}")
        return

    print(f"找到 {len(subfolders)} 个视频文件夹")
    print("=" * 60)

    success_count = 0
    for i, folder_name in enumerate(sorted(subfolders), 1):
        input_path = os.path.join(dataset_folder, folder_name)
        output_path = os.path.join(output_folder, f"{folder_name}.mp4")

        print(f"\n[{i}/{len(subfolders)}] 处理: {folder_name}")
        print("-" * 60)

        if frames_to_video(input_path, output_path, fps, codec):
            success_count += 1

    print("\n" + "=" * 60)
    print(f"批量处理完成: {success_count}/{len(subfolders)} 个视频生成成功")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        print("\n批量处理模式:")
        print("    python frames_to_video.py --batch <dataset_folder> <output_folder> [fps]")
        print("\n示例:")
        print("    python frames_to_video.py ./dataset/video1 output.mp4 30")
        print("    python frames_to_video.py --batch ./dataset ./videos 30")
        sys.exit(1)

    # 批量处理模式
    if sys.argv[1] == "--batch":
        if len(sys.argv) < 4:
            print("错误: 批量模式需要指定数据集文件夹和输出文件夹")
            sys.exit(1)

        dataset_folder = sys.argv[2]
        output_folder = sys.argv[3]
        fps = int(sys.argv[4]) if len(sys.argv) > 4 else 30
        codec = sys.argv[5] if len(sys.argv) > 5 else 'mp4v'

        batch_process(dataset_folder, output_folder, fps, codec)

    # 单个文件夹处理模式
    else:
        input_folder = sys.argv[1]
        output_path = sys.argv[2]
        fps = int(sys.argv[3]) if len(sys.argv) > 3 else 30
        codec = sys.argv[4] if len(sys.argv) > 4 else 'mp4v'

        frames_to_video(input_folder, output_path, fps, codec)
