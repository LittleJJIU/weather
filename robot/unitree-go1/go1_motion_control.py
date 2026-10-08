#!/usr/bin/python
print("初始化开始。。。。。")
import time
import math
import sys

# Append the path for the robot SDK
sys.path.append('/home/unitree/lmhnav/unitree_go1/unitree_legged_sdk-go1/lib/python/arm64')  # Update based on your architecture
import robot_interface as sdk
sys.path.append('/home/unitree/lmhnav/unitree_go1/unitree_ultrasonic_sdk')
from ultrasonic_receiver import UltrasonicReceiver 

class Go1MotionControl:
    def __init__(self, ip="192.168.123.161", port_send=8082, port_recv=8080):
        HIGHLEVEL = 0xee
        LOWLEVEL = 0xff
        self.udp = sdk.UDP(HIGHLEVEL, port_recv, ip, port_send)
        self.cmd = sdk.HighCmd()
        self.state = sdk.HighState()
        self.udp.InitCmdData(self.cmd)
        # Ultrasonic-related attributes
        self.ultrasonic_receiver = UltrasonicReceiver(host="192.168.123.15", port=9301)
        self.avoidance_enabled = False
        self.avoidance_threshold = 0.25  # Default threshold for obstacle detection (meters)
        self.is_syc = True

    def set_avoidance(self, enabled, threshold=0.25):
        """
        Enable or disable obstacle avoidance.
        :param enabled: True to enable, False to disable.
        :param threshold: The distance threshold for obstacle detection (meters).
        """
        self.avoidance_enabled = enabled
        self.avoidance_threshold = threshold
        print(f"Obstacle avoidance {'enabled' if enabled else 'disabled'} with threshold {threshold}m.")

    def can_move(self, velocity_x, velocity_y, yaw_speed):
        """
        Check if the robot can move based on ultrasonic sensor data.
        :param velocity_x: Forward/backward speed (m/s).
        :param velocity_y: Left/right strafe speed (m/s).
        :param yaw_speed: Rotational speed (rad/s).
        :return: True if the movement is allowed, False otherwise.
        """
        # Retrieve latest ultrasonic data
        ultrasonic_data = self.ultrasonic_receiver.receive_data()
        stamp, front, right, left, back = ultrasonic_data
        #print(stamp, front, right, left, back)

        # Apply avoidance logic
        if self.avoidance_enabled:
            if velocity_x > 0 and front < self.avoidance_threshold:
                print("Obstacle detected in front! Forward movement blocked.")
                return False
            if velocity_x < 0 and back < self.avoidance_threshold:
                print("Obstacle detected at the back! Backward movement blocked.")
                return False
            if velocity_y > 0 and left < self.avoidance_threshold:
                print("Obstacle detected on the left! Left movement blocked.")
                return False
            if velocity_y < 0 and right < self.avoidance_threshold:
                print("Obstacle detected on the right! Right movement blocked.")
                return False
            if yaw_speed > 0 and (front < self.avoidance_threshold or left < self.avoidance_threshold):
                print("Obstacle detected on the front-left! Counterclockwise rotation blocked.")
                return False
            if yaw_speed < 0 and (front < self.avoidance_threshold or right < self.avoidance_threshold):
                print("Obstacle detected on the front-right! Clockwise rotation blocked.")
                return False
        return True

    def move(self, velocity_x=0.0, velocity_y=0.0, yaw_speed=0.0, duration=1.0, body_height=0.0, foot_raise_height=0.08):
        """
        Generalized motion control.
        :param velocity_x: Forward/backward speed (m/s).
        :param velocity_y: Left/right strafe speed (m/s).
        :param yaw_speed: Rotational speed (rad/s).
        :param duration: Duration of motion (seconds).
        :param body_height: Vertical adjustment of the robot body.
        :param foot_raise_height: Swing foot height adjustment.
        """
        if not self.can_move(velocity_x, velocity_y, yaw_speed):
            print("Movement blocked due to obstacle.")
            return
        print("开始")
        self.cmd.mode = 2  # Walking mode
        self.cmd.gaitType = 1  # Trot walking
        self.cmd.velocity = [velocity_x, velocity_y]
        self.cmd.yawSpeed = yaw_speed
        self.cmd.bodyHeight = body_height
        self.cmd.footRaiseHeight = foot_raise_height

        if self.is_syc:
            start_time = time.time()
            print(start_time)
            while time.time() - start_time < duration:
                self.udp.Recv()
                self.udp.GetRecv(self.state)
                self.udp.SetSend(self.cmd)
                self.udp.Send()
                time.sleep(0.002)  # 500 Hz control frequency
            
            # Stop the robot after the motion
            self.stop()
        else:
            self.udp.Recv()
            self.udp.GetRecv(self.state)
            self.udp.SetSend(self.cmd)
            self.udp.Send()
    def stop(self):
        """
        Stops the robot by setting all velocities to zero.
        """
        self.cmd.mode = 0  # Idle mode
        self.cmd.velocity = [0.0, 0.0]
        self.cmd.yawSpeed = 0.0
        self.udp.SetSend(self.cmd)
        self.udp.Send()

    def forward(self, speed=0.2, duration=1.0):
        """
        Moves the robot forward at a given speed for a specified duration.
        """
        self.move(velocity_x=speed, duration=duration)

    def backward(self, speed=0.2, duration=1.0):
        """
        Moves the robot backward at a given speed for a specified duration.
        """
        self.move(velocity_x=-speed, duration=duration)

    def left(self, speed=0.2, duration=1.0):
        """
        Strafes the robot to the left at a given speed for a specified duration.
        """
        self.move(velocity_y=speed, duration=duration)

    def right(self, speed=0.2, duration=1.0):
        """
        Strafes the robot to the right at a given speed for a specified duration.
        """
        self.move(velocity_y=-speed, duration=duration)

    def turn_left(self, yaw_speed=0.5, duration=1.0):
        """
        Rotates the robot to the left (counterclockwise) at a given yaw speed for a specified duration.
        """
        self.move(yaw_speed=yaw_speed, duration=duration)

    def turn_right(self, yaw_speed=0.5, duration=1.0):
        """
        Rotates the robot to the right (clockwise) at a given yaw speed for a specified duration.
        """
        self.move(yaw_speed=-yaw_speed, duration=duration)

    def left_forward(self, speed=0.25, yaw_speed=math.pi/6, duration=1.0):
        self.move(velocity_x=speed, yaw_speed=yaw_speed, duration=duration)
    
    def right_forward(self, speed=0.25, yaw_speed=math.pi/6, duration=1.0):
        self.move(velocity_x=speed, yaw_speed=-yaw_speed, duration=duration)

    def move_distance(self, distance, speed=0.2):
        """
        Moves the robot forward or backward for a specified distance.
        :param distance: Distance to move (meters). Positive for forward, negative for backward.
        :param speed: Speed of movement (m/s).
        """
        duration = abs(distance / speed)
        if distance > 0:
            self.forward(speed=speed, duration=duration)
        else:
            self.backward(speed=speed, duration=duration)

    def rotate_angle(self, angle, yaw_speed=0.5):
        """
        Rotates the robot by a specified angle.
        :param angle: Angle to rotate (radians). Positive for counterclockwise, negative for clockwise.
        :param yaw_speed: Rotational speed (rad/s).
        """
        duration = abs(angle / yaw_speed)
        if angle > 0:
            self.turn_left(yaw_speed=yaw_speed, duration=duration)
        else:
            self.turn_right(yaw_speed=yaw_speed, duration=duration)
    
    def __del__(self):
        """
        Ensure the UltrasonicReceiver is closed properly when the object is destroyed.
        """
        self.ultrasonic_receiver.close()

if __name__ == "__main__":
    # Initialize the Go1 motion control
    go1 = Go1MotionControl()

    try:
        # Example usage
        # go1.forward(speed=0.3, duration=2.0)
        # go1.rotate_angle(angle=math.pi / 2, yaw_speed=0.5)
        # go1.move_distance(distance=-1.0, speed=0.2)
        # go1.stop()
        print("开始forward。。。。。")
        go1.forward(speed=0.3, duration=1.0)
        print("结束forward。。。。。")
        go1.stop()
        time.sleep(0.5)
        go1.backward(speed=0.3, duration=1.0)
        go1.stop()
        time.sleep(0.5)
        go1.left(speed=0.3, duration=1.0)
        go1.stop()
        time.sleep(0.5)
        go1.right(speed=0.3, duration=1.0)
        go1.stop()
        time.sleep(0.5)
        go1.turn_left(yaw_speed=math.pi / 2, duration=1.0)
        go1.stop()
        time.sleep(0.5)
        go1.turn_right(yaw_speed=math.pi / 2, duration=1.0)

    except KeyboardInterrupt:
        go1.stop()
