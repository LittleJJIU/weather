from metadrive import MetaDriveEnv
from metadrive.policy.idm_policy import IDMPolicy
import cv2
import numpy as np
import os
import time
import mss

# ==================== 视频配置 ====================
TOTAL_FRAMES = 1800             # 总帧数
FPS = 60                        # 帧率 (1800帧 / 60fps = 30秒)
VIDEO_WIDTH = 800               # 视频宽度
VIDEO_HEIGHT = 600              # 视频高度

# ==================== 保存路径配置 ====================
VIDEO_DIR = r"D:\vs-code\project\vedio\meta\metadrive\output\vedio"
FRAMES_DIR = r"D:\vs-code\project\vedio\meta\metadrive\output\vedio_frame"
VIDEO_FILENAME = "city_traffic_3rd_person.avi"
OUTPUT_FILE = os.path.join(VIDEO_DIR, VIDEO_FILENAME)

# ==================== 图像帧保存配置 ====================
SAVE_FRAMES = True              # 是否保存每一帧图像
FRAME_FORMAT = "png"            # 图像格式: "png"(无损) 或 "jpg"(有损但更小)
FRAME_PREFIX = "frame"          # 图像文件名前缀

# ==================== 窗口位置（默认屏幕中央）====================
SCREEN_WIDTH = 1920             # 屏幕宽度
SCREEN_HEIGHT = 1080            # 屏幕高度
WINDOW_LEFT = (SCREEN_WIDTH - VIDEO_WIDTH) // 2
WINDOW_TOP = (SCREEN_HEIGHT - VIDEO_HEIGHT) // 2

# ==================== 环境配置（所有可调参数）====================
config = dict(
    # ========== 渲染设置 ==========
    use_render=True,
    window_size=(VIDEO_WIDTH, VIDEO_HEIGHT),
    
    # ========== 第三人称相机设置 ==========
    camera_dist=7.0,            # 相机距离车辆的距离（越大看得越远）
    camera_height=3.5,          # 相机高度（越大俯视角度越大）
    camera_smooth=True,         # 相机平滑跟随
    
    # ========== 时间同步设置 ==========
    decision_repeat=1,          # 每个step执行1次物理仿真（确保时间同步）
    physics_world_step_size=1/60,  # 每次物理仿真1/60秒
    
    # ========== 取消步数限制 ==========
    horizon=None,               # 取消最大步数限制
    
    # ========== 地图设置 ==========
    map="STSCSTSCS",  # 加长城市道路
    # # 城市繁忙
    # map="SXTXSXTS", traffic_density=0.4
    # # 高速公路
    # map="SSSSSSSSSS", traffic_density=0.2
    # # 环岛场景
    # map="SSrSS", traffic_density=0.3
    # # 复杂城市
    # map="SCXTXCSXC", traffic_density=0.35
    # # 山路弯道
    # map="CCCCCCC", traffic_density=0.1
    # ========== 场景设置 ==========
    num_scenarios=1,            # 场景数量
    start_seed=42,              # 随机种子（相同种子=相同场景）    
    # ========== 交通设置 ==========
    traffic_density=0.2,       # 交通密度 (0.0-1.0)
    random_traffic=True,        # 随机交通流
    need_inverse_traffic=True,  # 开启对向车流
    
    # ========== 智能驾驶 ==========
    agent_policy=IDMPolicy,     # IDM策略：自动跟车、避障、车道保持
    
    # ========== 车辆配置 ==========
    vehicle_config=dict(
        show_navi_mark=True,    # 显示导航标记
        show_dest_mark=True,    # 显示目的地标记
    ),
       
    # ========== 终止条件（全部禁用）==========
    crash_vehicle_done=False,   # 撞车后不结束
    crash_object_done=False,    # 撞物体后不结束
    out_of_road_done=False,     # 驶出道路不结束
    out_of_route_done=False,    # 偏离路线不结束
    
    # ========== 显示设置 ==========
    show_fps=False,             # 关闭FPS显示
    show_interface=False,       # 关闭界面信息
    show_logo=False,            # 关闭logo
)

# ==================== 创建保存目录 ====================
print("创建保存目录...")

# 创建视频目录
os.makedirs(VIDEO_DIR, exist_ok=True)
print(f"  视频目录: {VIDEO_DIR}")

# 创建图像帧目录
if SAVE_FRAMES:
    os.makedirs(FRAMES_DIR, exist_ok=True)
    print(f"  图像帧目录: {FRAMES_DIR}")
    
    # 验证目录是否创建成功
    if os.path.exists(FRAMES_DIR):
        print(f"  ✓ 图像帧目录创建成功")
    else:
        print(f"  ✗ 图像帧目录创建失败")
        SAVE_FRAMES = False

# ==================== 创建环境 ====================
print("\n创建环境...")
env = MetaDriveEnv(config)
obs, info = env.reset()

# 预热渲染
print("预热渲染中...")
for _ in range(60):
    env.step([0, 0])
obs, info = env.reset()

# 等待窗口稳定
time.sleep(2)

# ==================== 截图区域 ====================
window_region = {
    'left': WINDOW_LEFT,
    'top': WINDOW_TOP,
    'width': VIDEO_WIDTH,
    'height': VIDEO_HEIGHT,
}

print(f"窗口位置: left={WINDOW_LEFT}, top={WINDOW_TOP}")

# ==================== 视频写入器 ====================
fourcc = cv2.VideoWriter_fourcc(*'XVID')
video_writer = cv2.VideoWriter(OUTPUT_FILE, fourcc, FPS, (VIDEO_WIDTH, VIDEO_HEIGHT))

# ==================== 开始录制 ====================
print(f"\n{'='*50}")
print(f"开始录制")
print(f"{'='*50}")
print(f"总帧数: {TOTAL_FRAMES}")
print(f"视频时长: {TOTAL_FRAMES/FPS:.1f} 秒")
print(f"驾驶模式: IDM 智能驾驶（自动跟车、避障）")
print(f"地图: {config['map']}")
print(f"步数限制: {'无' if config['horizon'] is None else config['horizon']}")
print(f"视频保存: {OUTPUT_FILE}")
print(f"图像帧保存: {'是 (' + FRAMES_DIR + ')' if SAVE_FRAMES else '否'}")
print(f"\n请不要遮挡或移动 MetaDrive 窗口！\n")

written_count = 0
saved_frames_count = 0
speed_log = []
reset_count = 0

with mss.mss() as sct:
    for frame_count in range(TOTAL_FRAMES):
        # IDM 策略自动控制
        obs, reward, terminated, truncated, info = env.step([0, 0])
        
        # 记录速度
        try:
            velocity = info.get('velocity', [0, 0])
            if isinstance(velocity, (list, np.ndarray)) and len(velocity) >= 2:
                current_speed = np.sqrt(velocity[0]**2 + velocity[1]**2)
                speed_log.append(current_speed)
        except:
            pass
        
        # 截图
        screenshot = sct.grab(window_region)
        img = np.array(screenshot)[:, :, :3]
        
        if img.shape[0] != VIDEO_HEIGHT or img.shape[1] != VIDEO_WIDTH:
            img = cv2.resize(img, (VIDEO_WIDTH, VIDEO_HEIGHT))
        
        # 写入视频
        video_writer.write(img)
        written_count += 1
        
        # 保存图像帧
        if SAVE_FRAMES:
            frame_filename = os.path.join(FRAMES_DIR, f"{FRAME_PREFIX}_{frame_count:06d}.{FRAME_FORMAT}")
            success = cv2.imwrite(frame_filename, img)
            if success:
                saved_frames_count += 1
        
        # 场景重置
        if terminated or truncated:
            reset_count += 1
            print(f"  第 {frame_count + 1} 帧：场景重置（第 {reset_count} 次）")
            obs, info = env.reset()
        
        # 打印进度
        if (frame_count + 1) % 60 == 0:
            avg_speed = np.mean(speed_log[-60:]) if speed_log else 0
            print(f"进度: {frame_count + 1}/{TOTAL_FRAMES} | 速度: {avg_speed:.1f} m/s ({avg_speed*3.6:.1f} km/h) | 已保存帧: {saved_frames_count}")

# ==================== 清理 ====================
video_writer.release()
env.close()

# ==================== 输出结果 ====================
print(f"\n{'='*50}")
print(f" 录制完成！")
print(f"{'='*50}")

# 视频统计
if os.path.exists(OUTPUT_FILE) and os.path.getsize(OUTPUT_FILE) > 1000:
    size_mb = os.path.getsize(OUTPUT_FILE) / 1024 / 1024
    avg_speed = np.mean(speed_log) if speed_log else 0
    
    print(f"\n 视频信息:")
    print(f"   文件: {OUTPUT_FILE}")
    print(f"   帧数: {written_count}")
    print(f"   时长: {written_count/FPS:.1f} 秒")
    print(f"   大小: {size_mb:.2f} MB")
    print(f"   平均速度: {avg_speed:.1f} m/s ({avg_speed*3.6:.1f} km/h)")
    print(f"   场景重置次数: {reset_count}")
else:
    print("\n 视频保存失败")

# 图像帧统计
if SAVE_FRAMES:
    frame_files = [f for f in os.listdir(FRAMES_DIR) if f.startswith(FRAME_PREFIX) and f.endswith(f".{FRAME_FORMAT}")]
    actual_frame_count = len(frame_files)
    
    if actual_frame_count > 0:
        # 计算图像帧总大小
        total_size = sum(os.path.getsize(os.path.join(FRAMES_DIR, f)) for f in frame_files)
        total_size_mb = total_size / 1024 / 1024
        
        print(f"\n 图像帧信息:")
        print(f"   目录: {FRAMES_DIR}")
        print(f"   数量: {actual_frame_count}")
        print(f"   格式: {FRAME_FORMAT}")
        print(f"   总大小: {total_size_mb:.2f} MB")
        print(f"   命名: {FRAME_PREFIX}_000000.{FRAME_FORMAT} ~ {FRAME_PREFIX}_{actual_frame_count-1:06d}.{FRAME_FORMAT}")
    else:
        print(f"\n 图像帧保存失败，目录 {FRAMES_DIR} 中没有找到图像文件")