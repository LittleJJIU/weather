---
doc_type: robot # 另外两个分别为 crack、sop
knowledge_status: verified
allow_import: true
id: kb-go1-edu-guide
source_type: vendor-and-project
robot_model: Unitree Go1 EDU
language: zh-CN
version: "1.0-draft"
updated_at: "2026-11-04"
project_repo: "https://github.com/LittleJJIU/weather"
project_commit: "7ce337d101e0a73cc53aa1386572ccc72f4e773f"
review_status: "待设备管理员/导师审核，非宇树原版说明书"
topics: [Go1 EDU, SDK, 网络, 摄像头, 视频接入, 安全, 故障排查]
---

# Go1 EDU 使用与开发参考手册（机器狗巡检知识库版）

> **适用范围**：本实验项目的 Unitree Go1 EDU，供技术人员检索与排障。本文是依据宇树官方开发资料和 weather 仓库整理的项目版参考文档，**不是**厂家原版安全手册，也不等于设备已完成现场验收。
>
> **可信度约定**：`【官方参考】` 表示宇树发布的通用资料；`【仓库已实现】` 表示当前代码存在该能力，不代表真机已联通；`【待现场验证】` 表示尚缺设备证据；`【操作建议】` 表示项目拟采用的安全流程。现场硬件状态以实测为准。

## 1. 设备组成和用途

- **型号**：Unitree Go1 EDU，是 Go1 的教育/开发版本，非 Go2；不能默认使用 Go2 专属 SDK 或接口。【官方参考】
- **本项目用途**：通过图像/视频采集获取巡检区域画面，将画面送入裂缝分割服务；后续拟实现受控自主巡检。当前业务的路线执行仅为模拟，真实运动派发被禁用。【仓库已实现】
- **控制层次**：运动主机、主控板和感知计算板职责不同，登录到某一块板卡不表示已连通其他板卡或已取得摄像头数据。【官方参考】

### 1.1 厂家公布的典型板卡与内网地址

| 组件 | 厂家资料中的典型内网地址 | 用途 |
| --- | --- | --- |
| 主控板 MCU | `192.168.123.10` | 底层控制与状态通信 |
| 运动控制主机 Raspberry Pi 4B | `192.168.123.161` | 运动程序与相关开发环境 |
| 头部 Nano | `192.168.123.13` | 前方、下巴相机 |
| 机身 Nano | `192.168.123.14` | 左、右相机 |
| 机身 Nano/NX | `192.168.123.15` | 腹部相机等 |

【官方参考】以上是**典型有线内网地址**，不是云服务地址；Wi-Fi、直连网线、SSH 跳转和各板卡可达性必须分别检查。真实设备可能经过修改。

## 2. 连接方式与版本核查

### 2.1 通信链路

- **手机 APP**：可用于设备遥控及查看厂家 APP 提供的画面。APP 能看到画面，只能证明 APP 对应的链路可用，**不能**证明外部 PC/A6000 能接收官方相机 SDK 的 RTP/视频流。【操作建议】
- **Wi-Fi**：设备可能提供本机热点；`192.168.12.1` 是官方 Go1 EDU 文档中用于访问运动主机的典型热点地址。连接设备热点后互联网可能不可用，不等于机器人故障。【官方参考】
- **有线设备网**：官方资料使用 `192.168.123.0/24` 网络；外部电脑、机器人各板卡要在可路由网络中，不能把手机画面当成 PC 互通证据。【官方参考】
- **SSH**：可在授权环境下使用 `ssh pi@192.168.12.1`（热点路径）或经实际可达地址登录运动主机。账号、密码以实验室授权配置为准，**不要把默认密码、SN 或账号密钥写入知识库**。【官方参考 + 操作建议】

### 2.2 检查运动程序与 SDK 版本

官方给出的运动程序查询方式（登录运动主机之后执行；路径须以设备实际安装位置为准）：

```bash
cd ~/Unitree/autostart/02sportMode
./bin/Legged_sport -v
```

该命令是**只读版本查询示例**；如果路径不存在，先定位实际文件，不要覆盖程序或重装固件。

- Go1 应参考 [`unitree_legged_sdk`](https://github.com/unitreerobotics/unitree_legged_sdk/tree/go1) 的 **Go1 分支/适配发行版**。厂家 SDK README 提到 Go1 和高/低层通信；官方发布记录中 v3.8.0 支持 Python 接口。【官方参考】
- 本项目历史设备盘点记录为：运动程序显示 `Legged_sport 0.1.45`，本地 SDK 约为 `v3.8.0-9`、Python 3.8 `robot_interface` 可导入；这些属于**历史盘点，不是本次现场重新读取的结果**。【待现场复核】
- 官方 Go1 下载页列出的软件依赖为 `Sport Mode >= 1.36.0` 等；`0.1.45` 与该版本体系**不能直接认定相容**。请向厂家/售后核实具体固件、运动程序与 SDK 版本映射，未经核验不得刷机、替换 SDK 或发送运动指令。【官方参考 + 待现场验证】
- SDK 库有 `arm64` 与 `amd64` 变体；平台架构必须匹配。**能导入模块 ≠ 真机运动控制安全可用**。【官方参考】

## 3. Go1 SDK 能做什么、不能假定什么

### 3.1 高层控制和通信

官方 Go1 SDK 提供 UDP 通信接口、`HighCmd`、`HighState` 等；高层可描述速度、转向等运动意图，状态中包含机器人反馈。`LowCmd` 是更底层控制接口，风险更高，项目普通巡检流程不使用。【官方参考】

本仓库路径 `robot/unitree-go1/go1_motion_control.py` 包含 `Go1MotionControl`、`move/stop/forward/backward/turn_*` 等旧控制逻辑，使用 `robot_interface`、高层 UDP、超声波输入。这只是**仓库中存在的旧代码**，不是当前网页真实巡检调用链；该代码含历史绝对路径、网络地址和避障阈值，移植前必须审查。【仓库已实现，未验收真机控制】

**当前系统明确限制**：Spring Boot 的 `POST /api/robots/{robotId}/patrol/dispatch` 返回 `accepted: false`、`executionMode: REAL_DISABLED`；运行使用 `MockMotionAdapter`，不向真机发送运动命令。【仓库已实现】

### 3.2 路线坐标与定位

- 当前巡检路线的坐标系标记为 `SCHEMATIC`，即**前端示意坐标**；不是地图坐标、里程计坐标或 SLAM 定位结果。【仓库已实现】
- SDK 有控制和状态字段不等于自动拥有可靠全局定位；目前没有经过实测验收的「自主到达指定巡检点 A」能力。【待现场验证】
- 要实现真机自主路线，仍需另行设计定位/地图或标志物定位、路径规划、障碍避让、通信失联保护、现场接管与验收，不可把“模拟完成”作为“真机已到达”。【操作建议】

## 4. 摄像头及视频接口

### 4.1 相机位置与官方接收端口

宇树 Go1 EDU 开发资料列出五组双目鱼眼相机与参考端口如下；它们是**厂家示例端口映射**，不保证当前机器正在向此端口发送流。【官方参考】

| 相机位置 | 计算板 | 相机 dev ID | 厂家参考端口 |
| --- | --- | ---: | ---: |
| 前方 `front` | 头部 Nano `192.168.123.13` | 1 | `9201` |
| 下巴 `chin` | 头部 Nano `192.168.123.13` | 0 | `9202` |
| 左侧 `left` | 机身 Nano `192.168.123.14` | 0 | `9203` |
| 右侧 `right` | 机身 Nano `192.168.123.14` | 1 | `9204` |
| 腹部 `bottom` | 机身 Nano/NX `192.168.123.15` | 0 | `9205` |

官方参考相机参数包括双目 RGB `1856×800`、标称 `30 FPS`；本系统预览和推理实际帧率由链路、解码、配置与计算能力决定，**不得写成稳定 30 FPS**。【官方参考】

### 4.2 官方相机 SDK 与流获取

- 官方参考实现：[`UnitreecameraSDK`](https://github.com/unitreerobotics/UnitreecameraSDK)，包含原始帧、校正图、深度帧、标定参数，以及 `example_putImagetrans`（发送）/ `example_getimagetrans`（接收）示例。【官方参考】
- 发送端、接收端、目标 IP、端口、视频编码、RTP 参数都要一致；**能 ping 或看到 UDP 包，不等于能解码视频帧**。【操作建议】
- 厂家文档介绍了释放相机占用进程的方法，**本项目禁止为了测试而直接照抄批量 kill 命令**：停止系统摄像头服务可能破坏已有 APP 画面。应先确认当前服务、采集独占要求和恢复方法，再由设备管理员批准。【操作建议】

### 4.3 weather 当前视频链路

```text
相机 / 测试视频
   ├── demo 本地视频
   ├── RTSP / HTTP MJPEG / TCP JPEG（需真实源）
   └── Pi RTP 接收 → 授权 JPEG 桥接（需真机网络）
                    ↓
       Weather FastAPI robot_video（订阅与状态）
                    ↓
       可选 SegMAN 实时推理（mask / overlay）
                    ↓
       浏览器 /robot-patrol 预览
```

- Spring Boot 保留摄像头元数据及视频源配置；Weather 使用受控解码工作进程和 WebSocket 预览；SegMAN 实时推理与原始视频预览可分开工作。【仓库已实现】
- 种子配置中 `go1-left`/`go1-right` 为 `demo` 源，前方、下巴、腹部最初被标记禁用/待联调。实际数据库可能被管理员后续修改，**以接口实时状态为准**。【仓库已实现】
- `robot/unitree-go1/video_bridge/bridge.py` 支持 **仅视频** 的 Pi 桥接与 15 秒 `--probe` 被动验证。示例 `--udp-port 9203` 是左相机候选接收端口；需实际 sender 向该地址推流，否则 0 帧只能判为“未验证”。【仓库已实现，待真机联调】
- 其他方案如 Go1 `example_tcpJpegStream` + SSH 本地端口转发亦在项目文档中说明；不能由此推断设备当前已开放 TCP JPEG 服务。【仓库已实现，待真机联调】

### 4.4 视频问题的判定边界

| 观察 | 能说明什么 | 不能说明什么 |
| --- | --- | --- |
| 手机 APP 能看到某相机 | APP 所依赖的视频链路当时可用 | 外部 UDP 接收、Web 页面、SegMAN 都可用 |
| 能 SSH 到运动主机 | 该主机 SSH 连接可用 | Nano 相机板一定在线 |
| `bridge.py --probe` 收到并解码帧 | 该测试时段、该链路的视频帧可解码 | 其他相机和长期稳定性也合格 |
| 浏览器显示 DEMO 画面 | 本地演示视频链路有效 | 真机相机在线、机器人已运动 |
| 没有接收到帧 | 当前路径未验证取流 | 一定是相机硬件损坏 |

**故障排查优先顺序**：【操作建议】确认正在测试的相机位置和源类型 → 确认板卡网络与摄像头是否被现有进程占用 → 确认 sender 存在和实际目标 → 被动测试收包/解码 → 检查后端日志与 WebSocket 状态 → 记录证据后联系售后。未经测试不能判定硬件损坏。

## 5. 操作安全与维护要求

1. **不允许由 LLM、RAG 检索结果或聊天命令直接调用真机运动接口**。任何将来放开执行的功能，应先有权限控制、操作员确认、急停/接管方案及现场验收。【操作建议】
2. 真机测试前应清空运动空间、确认平整地面、设备状态与电量、人员安全距离及现场监护。低层关节控制、固件升级、修改自启动项和杀死关键进程仅由授权人员在厂家指导下进行。【操作建议】
3. 网络与日志不得泄漏账号、密码、设备 SN、内部服务 Token；不要将设备视频推流暴露到公共互联网。摄像头/视频桥接应通过授权 VPN、HTTPS 或受控内网。【操作建议】
4. 断流、姿态异常、运动异常或障碍识别不可靠时，先停止试验并由现场人员处理；**不要假定纯软件 stop 调用等于物理急停**。【操作建议】
5. 未核验硬件/软件版本时，**不要自行升级固件或复制厂家升级步骤执行**。厂家明确提醒不匹配的早期固件可能导致无法站立等问题。【官方参考】

## 6. 常见问答（供 RAG 检索）

**Q：Go1 EDU 能不能通过 Python 控制？**
A：官方 Go1 SDK 支持 Python 接口；本仓库也有 `robot_interface` 调用示例。但当前网页端真实控制被禁用，SDK 能导入不等于真机已安全联调。

**Q：为什么手机能看到左右视频，系统却看不到？**
A：手机 APP 的链路与自建网络接收/转发链路不同。应检查 sender、目的地址、端口和解码过程，不能直接据此判定摄像头损坏。

**Q：Go1 的 `9203/9204` 是什么？**
A：厂家示例中的左/右相机视频接收端口；它们不是必须始终在外部服务器开放的通用视频 API。

**Q：目前可以命令机器狗自动巡检到 A 点吗？**
A：不可以。项目仅支持 `SCHEMATIC` 示意路线与 `SIMULATION` 任务，真机 dispatch 为 `REAL_DISABLED`。

**Q：可以直接照搬官方的 SDK 版本和固件升级方法吗？**
A：不可以。必须核对本机运动程序/硬件/固件/SDK 版本；发现版本号体系不一致时先咨询宇树技术支持。

## 7. 来源与审核项

### 厂家资料

- 宇树 Go1 官方下载与版本依赖：<https://www.unitree.com/download/go1/>
- 宇树支持团队 Go1 EDU 开发资料：<https://github.com/UnitreeSupport/Unitree_Docs/blob/master/docs/get_started/Go1_Edu.md>
- 官方 Go1 运动 SDK：<https://github.com/unitreerobotics/unitree_legged_sdk/tree/go1>
- 官方相机 SDK：<https://github.com/unitreerobotics/UnitreecameraSDK>

### weather 项目源码（固定到 2026-11-04 main 快照）

- [机器人运动控制旧代码](https://github.com/LittleJJIU/weather/blob/7ce337d101e0a73cc53aa1386572ccc72f4e773f/robot/unitree-go1/go1_motion_control.py)
- [机器人视频桥接代码](https://github.com/LittleJJIU/weather/blob/7ce337d101e0a73cc53aa1386572ccc72f4e773f/robot/unitree-go1/video_bridge/bridge.py)
- [视频与模拟巡检开发说明](https://github.com/LittleJJIU/weather/blob/7ce337d101e0a73cc53aa1386572ccc72f4e773f/docs/robot-patrol-realtime.md)
- [Spring 路线真实派发禁用逻辑](https://github.com/LittleJJIU/weather/blob/7ce337d101e0a73cc53aa1386572ccc72f4e773f/backend/inspection-api/inspection-main/src/main/java/com/swjtu/inspection/patrol/PatrolController.java)

### 设备管理员审核清单（当前未核验）

- [ ] 现场实测 SN（不录入公开 RAG）、型号、硬件版本与 Sport Mode/SDK 版本，并与厂家核实兼容性。
- [ ] 确认头部/机身/腹部计算板是否在线，逐相机记录解码证据与故障现象。
- [ ] 确认设备急停手段、人员接管流程、相机服务恢复流程和现场负责人。
- [ ] 核实本手册中网络、端口、执行权限与实际部署是否一致后批准使用。
