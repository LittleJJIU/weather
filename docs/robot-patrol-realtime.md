# 机器狗视频与模拟巡检（2026-10-13）

当前界面按后续需求调整：摄像头通过画面两侧箭头循环切换，右上角显示设备名称和摄像头位置；页面不再显示 DEMO 或视频源类型标签。工具栏左侧仅保留分割切换按钮与“重连视频”，摄像头信息自动刷新。默认显示原始画面，点击“开启分割”订阅推理并显示叠加画面，点击“关闭分割”释放推理订阅并恢复原始画面；已移除掩码下拉选项和 AI 复选框。后端仍保留 sourceType/isDemo 的区分，连接状态和离线原因仍据实际数据展示。下文有关 DEMO 标签和三种显示模式的验收描述记录的是初版界面。

## 实施基线和安全边界

实际基线：`main` / `f79a754`，工作分支：`feature/robot-patrol-realtime-simulation`。使用当前统一仓库增量开发，未使用旧项目搭建页面。

开始时已有 `.gitignore`、README、天气仿真代码、Simulation.vue、dev.sh、stop.sh 和天气启动脚本等未提交修改。本次保留这些修改；dev.sh / stop.sh / 天气仿真不是本次新增改动。未自动提交、推送；未向机器人发送运动命令、启动旧巡线程序、改动远端环境或应用生产数据库 migration。

X/Y 始终是 `SCHEMATIC` 示意坐标；speed/action 仅保存配置。模拟任务只演示点序和停留，不模拟实际拍照成功、不触发裂缝告警、不控制机器人。真实 dispatch 返回 `accepted:false` / `REAL_DISABLED`。`FutureGo1MotionAdapter` 永远抛出“未启用”，不注册为运行适配器；运行路径只使用无 I/O 的 `MockMotionAdapter`。

## 架构和数据流

```mermaid
flowchart LR
  UI[现有 Vue 巡检页 :5173] -->|路线 / 任务 / 脱敏设备| JAVA[Inspection Spring Boot :8081]
  JAVA --> DB[(独立新增巡检表)]
  VIDEO[本地 DEMO / HTTP MJPEG / RTSP / TCP JPEG] --> WORKER[独立 Python 解码进程]
  PI[Pi 可选 RTP 视频桥接] -->|认证 JPEG 帧| PY[Weather 内的 robot_video :8002]
  GO1[Go1 example_tcpJpegStream] -->|SSH -L 长度前缀 JPEG| WORKER
  WORKER -->|每路容量 1| PY
  JAVA -->|仅服务凭据可读的视频源配置| PY
  PY -->|全局单线程 / 限 FPS / 最新帧| SEG[已有 SegMAN-S 单例 :5001]
  SEG -->|cameraId + frameId + mask + overlay| PY
  PY -->|一次性认证票据 / WebSocket| UI
```

- 与交通 `StreamManager`、交通 WebSocket 和 YOLO 分离，不改变其输入、订阅或分析行为。
- 新模块在现有 Weather lifespan 内启停，无新增常驻服务或端口；离线摄像头、元数据不可达不阻止 Weather 启动。
- 摄像头配置由 Spring Boot / MySQL 管理。浏览器不接收 `sourceConfig`、流地址、设备凭据或内部文件路径。
- 按预览订阅启动解码进程。每路进程 Queue `maxsize=1`，Python 内存只留最新 JPEG；最后一个订阅离开时停止、必要时终止解码进程。
- 演示源使用可配置本地文件循环；默认生成明确标注 DEMO 的小型测试视频，不依赖 GPU、Go1 SDK 或实际相机。左右源可以配置不同文件。
- 真实源支持后端解码 RTSP / HTTP MJPEG、Go1 `tcp-jpeg`（SSH 转发后的长度前缀 JPEG），或使用 Pi 上传的 JPEG。原始 RTP/UDP/RTSP/TCP 从不成为浏览器 video src。
- 实时推理全局只有一个处理中请求，默认 2 FPS；其他摄像头可以原始预览，但会显示 AI busy。没有推理待处理队列，不积压历史帧。
- SegMAN 复用 `get_service()` / `infer_array()` 及原锁。实时请求遇到上传占用返回 429，不等待模型锁；不创建每路模型。
- 原始视频独立于推理。分割 / 叠加显示服务端生成的完整对应画面，携带 cameraId/frameId/timestamp，不在新原始帧上套旧掩码。
- 切换后丢弃旧 in-flight 响应；AI 关闭、页面卸载、上传模式均释放相应订阅。WebSocket 最长 30 分钟，关闭后界面提示重连。
- 输入 FPS 是实际解码帧率（桥接源是接收帧率）；推理 FPS 是最近 5 秒实际完成率。短窗口因模型冷启动波动可能与限频值不同；请求开始间隔仍受限频。推理耗时和端到端 frame age 分别统计。
- 机器人 online 不从 DEMO 摄像头推出。未订阅相机显示“尚未订阅视频”，属于没有在线证据；断流超过配置超时显示离线。

## 数据库增量迁移

文件：`database/inspection/migrations/20261013_robot_patrol.sql`。

新增 `robot_device`、`robot_camera`、`patrol_route`、`patrol_waypoint`、`patrol_task`，不改 alarm/crack_type/sys_user。主键、明确 camera ownership、每台机器狗的 camera position 唯一约束、点顺序、时间、任务状态、错误信息都独立保存。

任务保存完整路线快照，因此修改/删除路线后仍能读历史；有活动任务的路线拒绝删除。服务重启时将遗留 RUNNING/PAUSED 模拟任务标记 INTERRUPTED，避免伪装持续执行。loop 模拟会不断循环，需主动取消；零秒停留最少一个 250ms tick。

先备份目标数据库，再由有权限的维护者显式执行以下非破坏性增量 SQL（本次没有代为执行）：

```bash
mysql -h 127.0.0.1 -P 13306 -u <inspection-user> -p crack \
  < database/inspection/migrations/20261013_robot_patrol.sql
```

脚本可重复执行，初始种子只插入缺失记录，不覆盖已有摄像头配置。种子 `go1-01` 的机器狗状态 offline；左/右是 demo；前/下巴禁用并标注 Nano 1 离线，腹部禁用并标注 Nano 3 待修复。增加其他机器狗时增加独立 robot_device 行及专属 camera 行，现有 API 和 UI 按 robotId 读取。

数据库未迁移时旧告警/上传仍可用，新业务返回“巡检数据库不可用或 migration 尚未应用”。实际 MySQL 13306 的 migration 与集成运行尚待维护者应用后验收；自动化测试使用隔离 H2 MySQL 模式，未触碰现有数据。

## 配置与启动

新增配置已同步到各服务 `.env.example`，只在本机 `.env` 填写，勿放到 VITE_* 或提交真实凭据。

| 文件 | 变量 | 默认 / 用途 |
| --- | --- | --- |
| Weather `.env` | ROBOT_METADATA_URL | `http://127.0.0.1:8081/api/robots/video-sources` |
| Weather + Inspection `.env` | ROBOT_VIDEO_SERVICE_TOKEN | 相同随机值，至少 32 字符；保护完整源配置 |
| Inspection `.env` | WEATHER_AUTH_URL | `http://127.0.0.1:8002/api/v1/auth/me`，验证浏览器现有登录 |
| Weather `.env` | ROBOT_SEGMAN_URL | `http://127.0.0.1:5001` |
| Weather + SegMAN `.env` | SEGMAN_REALTIME_TOKEN | 相同随机值，至少 32 字符；仅实时帧接口 |
| Weather + Pi 环境 | ROBOT_BRIDGE_TOKEN | 相同随机值，至少 32 字符；真实桥接才需要 |
| Weather `.env` | ROBOT_DEMO_VIDEO | 空值使用项目 `.runtime/robot/demo.mp4` |
| Weather `.env` | ROBOT_GENERATE_DEMO | `true`，缺少默认演示文件时生成 DEMO；自定义 sourceConfig.path 不自动生成 |
| Weather `.env` | ROBOT_PREVIEW_FPS | `10`，范围限制 1–20 |
| Weather `.env` | ROBOT_INFERENCE_FPS | `2`，范围限制 0.1–10 |
| Weather `.env` | ROBOT_FRAME_TIMEOUT | `5` 秒，最少 2 秒 |
| Frontend `.env` | VITE_ROBOT_VIDEO_BASE_URL | `http://127.0.0.1:8002`，仅 Vite 服务端代理目标 |
| Frontend `.env` | VITE_ROBOT_ROUTE_API_ENABLED | `true`；已有本机 `.env` 若为 false，需手动改为 true；false 仍保留本地草稿但不能模拟 |
| Pi 环境 | ROBOT_BRIDGE_URL | 实际可达的 `https://<A6000-or-gateway>`，可含反向代理前缀 |

生成独立随机凭据（每种用途分别生成一次）：

```bash
python -c 'import secrets; print(secrets.token_urlsafe(32))'
```

完整 sourceConfig 读取只允许服务身份；Spring 新业务 API 接受 Weather Bearer 登录，源配置修改要求 admin 或服务身份。Weather 摄像头查询及 ticket 需要现有登录；ticket 一次性、30秒有效，最多 1024 个等待票据，媒体 URL 不带登录 token。桥接上传拒绝未认证请求、非 JPEG、超 1MiB 和超过预览 FPS 的帧。

配置并迁移后直接 `./dev.sh`，沿用 Weather 8002、Inspection 8081、SegMAN 5001、前端 5173；`./stop.sh`、现有 PID/日志机制覆盖全部新模块，无需改 dev.sh 或 stop.sh。无 GPU 时 Weather DEMO 和 Spring 模拟仍可用，SegMAN / dev.sh 可能报告模型服务不就绪；进入巡检页可保持 AI 关闭。不要为无 GPU 测试安装 Go1 SDK。

新视频模块日志在 `.runtime/logs/weather-api.log`；源 URL 的底层解码错误只在服务日志，浏览器显示脱敏原因。

## API 契约与示例

Spring 新 API 都返回 `{code,message,data}`，业务校验错误 code=400；未登录 HTTP 401。以下浏览器示例使用已登录的 Weather token；服务器 CLI 使用环境变量，不写明文。

| 方法 | 路径（Spring） | 内容 |
| --- | --- | --- |
| GET | `/api/robots` | 机器狗列表 |
| GET | `/api/robots/{robotId}/cameras` | 脱敏静态摄像头元数据 |
| PUT | `/api/robots/{robotId}/cameras/{cameraId}` | 管理员完整源配置保存；响应脱敏 |
| GET | `/api/robots/video-sources` | 服务身份专用完整配置 |
| GET / PUT | `/api/robots/{robotId}/patrol-route` | 兼容已有最新路线 / 保存路线 |
| GET | `/api/robots/{robotId}/patrol-routes` | 多路线列表 |
| GET / DELETE | `/api/robots/{robotId}/patrol-routes/{routeId}` | 详情 / 删除路线（保留历史快照） |
| POST | `/api/robots/{robotId}/patrol/dispatch` | 永远拒绝真实执行 |
| POST | `/api/robots/{robotId}/patrol/simulate` | `{routeId}` 创建 SIMULATION |
| GET | `/api/robots/{robotId}/patrol/tasks` | 最近 100 条任务历史 |
| GET | `/api/robots/{robotId}/patrol/tasks/{taskId}` | 任务详情 |
| POST | `/api/robots/{robotId}/patrol/tasks/{taskId}/{pause\|resume\|cancel}` | 控制模拟任务 |

保存路线：不传 id 创建新路线，传 id 更新已有路线，robotId 必须匹配 URL；mode/speed/action 沿用原契约。

```http
PUT /robot-api/robots/go1-01/patrol-route
Authorization: Bearer <Weather-token>
Content-Type: application/json

{"robotId":"go1-01","name":"A区示意路线","mode":"once","speed":"normal",
 "waypoints":[{"id":"p1","name":"点1","x":0,"y":0,"action":"inspect","dwellSeconds":2},
              {"id":"p2","name":"点2","x":1,"y":0,"action":"crack-detect","dwellSeconds":3}]}
```

```json
{"code":200,"message":"ok","data":{"id":"<route-uuid>","robotId":"go1-01","name":"A区示意路线","mode":"once","speed":"normal","coordinateSystem":"SCHEMATIC","updatedAt":"<ISO8601>","waypoints":["<完整途经点列表>"]}}
```

```http
POST /robot-api/robots/go1-01/patrol/simulate
Authorization: Bearer <Weather-token>
Content-Type: application/json

{"routeId":"<route-uuid>"}
```

```json
{"code":200,"message":"ok","data":{"id":"<task-uuid>","robotId":"go1-01","routeId":"<route-uuid>","executionMode":"SIMULATION","status":"RUNNING","currentWaypoint":0,"waypointElapsedMs":0,"elapsedMs":0,"completedLoops":0,"progress":0,"route":{"name":"A区示意路线","waypoints":["<路线快照>"]}}}
```

```http
POST /robot-api/robots/go1-01/patrol/tasks/<task-uuid>/pause
POST /robot-api/robots/go1-01/patrol/tasks/<task-uuid>/resume
POST /robot-api/robots/go1-01/patrol/tasks/<task-uuid>/cancel
```

真实 dispatch 示例响应：

```json
{"code":200,"message":"ok","data":{"accepted":false,"executionMode":"REAL_DISABLED","message":"真实控制未启用；当前路线仅使用示意坐标，请使用模拟巡检"}}
```

Weather 新接口：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/robot-video/cameras/{robotId}` | 登录；动态状态 / lastFrameAt / FPS / 不可用原因 |
| POST | `/robot-video/tickets` | 登录；body `{robotId,cameraId,ai}`，返回 `{ticket,expiresIn:30}` |
| WS | `/robot-video/ws?ticket=...` | 一次性票据；控制 `{type:"ai",enabled:true}` 或 `{type:"reconnect"}` |
| POST | `/robot-video/bridge/{cameraId}/frames` | 桥接 Bearer，body 单张 JPEG，返回 accepted / receivedAt |

动态摄像头响应示例（lastFrameAt 和 timestamp 为秒级 Unix 时间）：

```json
{"cameras":[{"id":"go1-left","robotId":"go1-01","name":"左相机 · 演示","position":"left","sourceType":"demo","enabled":true,"isDemo":true,"status":"online","lastFrameAt":1791870000.123,"inputFps":12,"displayUrl":"/robot-video/ws","unavailableReason":""}],"error":""}
```

WebSocket frame 示例，原始和推理结果分别标识帧：

```json
{"type":"frame","cameraId":"go1-left","frameId":"1791870000123-42","timestamp":1791870000.123,"sourceType":"demo","status":"online","original":"data:image/jpeg;base64,...","inputFps":12,
 "model":{"status":"ready","message":"SegMAN-S 实时推理可用"},
 "inference":{"cameraId":"go1-left","frameId":"1791870000100-41","timestamp":1791870000.100,"inferenceMs":220,"latencyMs":305,"segmentationFps":1.93,"mask":"data:image/png;base64,...","overlay":"data:image/png;base64,...","crack_pixels":0}}
```

SegMAN 新增服务身份接口 `GET /realtime/status`、`POST /realtime/frame`（multipart file/cameraId/frameId/timestamp）；不改变 `/health`、`/upload_image`、`/upload_batch`、`/upload_video`。模型可能显示 not_loaded/not_ready/cuda_unavailable/busy/algorithm_offline；没有成功响应时不能显示“推理成功”。实时结果不自动写告警；原上传图片检测为“无裂缝”或 crack_pixels=0 时也不自动同步告警。

视频源配置示例（admin 登录或服务身份；完整覆盖该 camera 的配置）：

```http
PUT /robot-api/robots/go1-01/cameras/go1-left
Authorization: Bearer <admin-token>
Content-Type: application/json

{"id":"go1-left","robotId":"go1-01","name":"左相机 · 演示","position":"left","sourceType":"demo","sourceConfig":{"path":"/absolute/server/path/left-demo.mp4"},"enabled":true}
```

本地 path 是 Weather 服务器的文件路径。RTSP 示例 sourceType=rtsp、sourceConfig={"url":"rtsp://<device>/..."}，HTTP MJPEG 同理。Go1 机身相机（Windows 本机经 SSH 转发）使用：

```json
{"id":"go1-front","robotId":"go1-01","name":"前方相机 · TCP JPEG","position":"front",
 "sourceType":"tcp-jpeg","sourceConfig":{"host":"127.0.0.1","port":5611,"crop":"full"},"enabled":true}
```

`crop` 可为 `full`、`left`、`right`（双目并排图取左半或右半）。凭据只存在后端配置与保护后的内部接口。URL/路径由维护者授权配置，不开放公共源 URL 提交。

增量 SQL `database/inspection/migrations/20261029_go1_tcp_jpeg.sql` 只会把仍是种子状态（禁用的 `udp-bridge`）的 `go1-front` 改成上述 TCP JPEG 配置；已手工改过的摄像头不会被覆盖。

## 开发和生产代理

保留 `/robot-api`、`/robot-algorithm`、`/robot-uploads`、`/ws`，仅新增 `/robot-video`（HTTP + WebSocket，转发 Weather 8002，路径不改写）。浏览器只访问页面同源，不会把浏览器 localhost 当服务器地址。

生产 Nginx 示例（结合现有路由追加；算法服务和元数据配置端点应只开放给内部服务）：

```nginx
# 放在 http 内
map $http_upgrade $robot_connection_upgrade { default upgrade; '' close; }

# 放在现有 server 内
location /robot-video/ {
    proxy_pass http://127.0.0.1:8002;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection $robot_connection_upgrade;
    proxy_set_header Host $host;
    proxy_set_header Authorization $http_authorization;
    proxy_buffering off;
    proxy_read_timeout 1900s;
    client_max_body_size 1m;
}
```

`/robot-algorithm/realtime/*` 不需要暴露给浏览器，可由网关禁用该外部路径，已有 upload_* 路由继续转发；Spring `/api/robots/video-sources` 即使外部访问仍要求服务身份。真正跨网桥接应使用 HTTPS/受控 VPN 和源 IP 防火墙；不要把 Pi 自动改成实验室网络。

## 模拟和自动化验收

A：无机器狗 / 无 GPU：

1. 应用独立 SQL，配置元数据 token、保持 AI 关闭、Frontend 本机 .env 开启路线 API。
2. `./dev.sh`，使用已有 Weather 账号登录，打开 `/robot-patrol`。
3. 左/右循环 DEMO 能切换；三路禁用相机显示离线原因；机器狗本体仍 offline；断流可重连。
4. 点击机器狗打开原路线弹窗，保存，再点击“模拟巡检”；暂停/继续/取消，关闭重开查历史。单次完成显示“模拟完成（非真实执行）”。真实执行按钮禁用。
5. 按服务环境运行：

```bash
cd frontend
npm run build
cd ../backend/weather-api
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
cd ../inspection-api
./mvnw -pl inspection-main -am package
cd ../../algorithms/crack-segmentation/segman
python -m unittest discover -s tests -v
```

Weather TestClient 的测试依赖 `httpx>=0.24,<0.25`，与现有 Starlette 0.27 匹配；不增加运行时依赖。本次将其装到隔离 `.runtime/robot-test-deps` 验证，没有改已有 Conda 运行依赖。

可生成自己的测试视频：

```bash
cd backend/weather-api
python tools/robot_video_smoke.py --generate-demo /absolute/path/demo.mp4
```

使用现有登录 token 验证运行中的视频系统（此脚本不访问任何运动 API）：

```bash
export WEATHER_ACCESS_TOKEN='<现有登录得到的token>'
python backend/weather-api/tools/robot_video_smoke.py --seconds 20
python backend/weather-api/tools/robot_video_smoke.py --seconds 30 --ai
```

B：SegMAN GPU：在 segman Python 环境中从仓库根执行：

```bash
python algorithms/crack-segmentation/segman/tools/verify_realtime_gpu.py --seconds 60
# 可加长持续运行，检查实际 FPS、延迟及每路有限 slot / 单路推理约束：
python algorithms/crack-segmentation/segman/tools/verify_realtime_gpu.py --seconds 600
```

GPU 验收脚本加载真实已有权重一次，验证 realtime 帧、已有 image/batch/video 上传，然后用临时本地 HTTP 端口、两个 DEMO 解码 worker 顺序持续推理，检查 FPS 上限、摄像头对齐、没有积压队列、算法离线仍有原始视频、释放 worker。测试端口与临时视频在结束时清理，不增加常驻服务。

C：Go1 真机网络验收见下一节，尚未执行。

## Nano 2 视频接入与 Pi 桥接（待真机联调）

旧映射是接收端口，不等于 A6000 可达：front 9201、chin 9202、left 9203、right 9204、bottom 9205。旧 SDK receiver 使用 RTP/H.264 解码；必须确认实际 sender 的目标地址、RTP payload type、clock rate。当前默认 payload=96 / clock=90000 只是可配置的候选值，不证明真实流存在。GStreamer `udpsrc` 的 timeout 只发送超时消息，桥接另用进程 watchdog 负责重连，参见 [官方 udpsrc 文档](https://gstreamer.freedesktop.org/documentation/udp/udpsrc.html)。

缺少的条件：Nano 2 sender 实际运行且发往可接收的 Pi 地址；Pi 对 192.168.123.x 的机器人网接口可达；Pi 有 A6000 的回程路径/VPN/受控双网口；防火墙允许视频 HTTP(S)；本机 OpenCV 支持 GStreamer；本次未登录 Pi/Nano、未检查相机 UDP 实际帧。

Pi 上只部署该视频脚本和 Python 依赖，不运行任何 motion 示例、不调整自启动。维护者可先检查：

```bash
ip -br address
ip route get 192.168.123.15
ip route get <A6000-实际地址>
# 有相应权限时被动检查 UDP 包；接收程序尚未启动时执行 probe。
sudo tcpdump -ni <robot-interface> udp port 9203 -c 20
python3 -c "import cv2; print(cv2.getBuildInformation())"
```

Pi 常用依赖安装（只作为部署说明，本次未在远端执行）：

```bash
sudo apt-get install python3-opencv python3-requests gstreamer1.0-tools \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad \
  gstreamer1.0-libav
```

用 Pi 系统 Python 的 OpenCV，不用不含 GStreamer 的 pip wheel。单次 15 秒被动解码测试：

```bash
python3 robot/unitree-go1/video_bridge/bridge.py \
  --camera-id go1-left --udp-port 9203 --probe
```

这个 probe 会绑定接收 UDP 端口，勿与已经使用该端口的 receiver 同时运行。0帧退出码1，仅说明未验证；不启动 sender、机器人巡线或 SDK 控制。

将左源配置改为真实桥接：

```json
{"id":"go1-left","robotId":"go1-01","name":"左相机 · Nano 2","position":"left","sourceType":"udp-bridge","sourceConfig":{},"enabled":true}
```

Pi 手动启动（左右用两个终端；不是额外 A6000 服务）：

```bash
export ROBOT_BRIDGE_URL='https://<A6000-可达网关>'
export ROBOT_BRIDGE_TOKEN='<独立随机桥接凭据>'
python3 robot/unitree-go1/video_bridge/bridge.py --camera-id go1-left --udp-port 9203
python3 robot/unitree-go1/video_bridge/bridge.py --camera-id go1-right --udp-port 9204
```

可选 `--bind-address <Pi本地机器人网地址>`、`--payload-type 96`、`--clock-rate 90000`、`--fps 8`、`--frame-timeout 8`。HTTP 请求失败后重试，解码器超过超时无帧则终止并重启；队列仍只一帧。SIGINT/SIGTERM 释放进程和端口。停止一个相机桥接后应在超时内显示离线，另一相机仍可预览；恢复桥接后下一帧恢复状态。请在真实网络条件满足时完成该验收。

Nano 1 下巴与 Nano 3 腹部默认仍禁用。Windows 本机接入 Go1 画面不必走 Pi 桥接：在机器人上运行 `example_tcpJpegStream`，PC 上 SSH 转发 `5611`，Weather 按 `tcp-jpeg` 拉流。Nano 3 恢复后只需把 `go1-bottom` sourceType 配为 udp-bridge、enabled=true、更新离线原因并配置 Pi `--camera-id go1-bottom --udp-port 9205`；若采用 RTSP/HTTP/TCP JPEG 则仅修改对应 sourceConfig。Vue、模型和运动服务都不需修改。

## 实际验证与限制

- Vue 生产构建通过（现有大 bundle 提示保留）。
- Weather 全部 36 项 unittest 通过，包括 5 项新增视频测试：单槽丢旧帧、断流状态、真实 DEMO 解码、关闭 worker、认证/票据复用拒绝、单路 AI、切换后旧响应丢弃。
- Spring Maven package 与 6 项 H2/MockMvc 测试通过：增量 SQL 可重复执行、路线重读与点序、任务暂停/继续/取消/循环/历史快照/重启中断、摄像头归属与配置脱敏、认证接口和真实 dispatch 拒绝。
- SegMAN 4 项无 GPU 单元测试通过；真实 RTX A6000 加载已有 SegMAN-S checkpoint 并连续处理 12 帧，image/batch/video 原接口回归通过。
- 60 秒真实视频 + HTTP + GPU 验证：左 299 raw / 58 AI 帧，右 298 raw / 58 AI 帧；各约 1.93 AI FPS；解码约 11.97 FPS；平均端到端延迟约 312 / 304ms，最大约 416 / 449ms。单槽/单路推理约束及算法掉线时原始预览通过。
- Chromium 浏览器验收通过：真实 DEMO 视频与真实 GPU 分割叠加、左/右切换、腹部离线占位、AI 关闭、原始/掩码/叠加切换、模拟暂停/继续/取消、上传无裂缝不生成告警，无 JavaScript 异常。业务 API 使用隔离夹具；数据库逻辑另由 H2/MockMvc 验证。截图保存在 `.runtime/robot-patrol-overlay.png` 和 `.runtime/robot-patrol-simulation.png`，测试服务已停止。
- 本次不是数小时压力测试；提供可延长 GPU 脚本。真实 MySQL 集成、Nano 2 包接收、Pi 实机桥接启停与掉线恢复仍待联调；未将这些标记为通过。
- 目前通过管理员 API 配置源，未新增复杂设备配置页面。模型配置、权重、训练代码完全未改。

## 本次实际修改/新增文件

现有文件：

- `frontend/src/components/RobotPatrol.vue`
- `frontend/src/components/robot-patrol/RobotVisionPanel.vue`
- `frontend/src/components/robot-patrol/RobotRouteDialog.vue`
- `frontend/src/components/robot-patrol/UploadAnalysis.vue`（无裂缝告警判断）
- `frontend/src/api/robotPatrol.ts`
- `frontend/vite.config.mts`
- `frontend/.env.example`
- `backend/weather-api/app/main.py`
- `backend/weather-api/.env.example`
- `backend/inspection-api/inspection-main/pom.xml`
- `backend/inspection-api/.env.example`
- `algorithms/crack-segmentation/segman/app.py`
- `algorithms/crack-segmentation/segman/.env.example`
- `README.md`（追加本说明入口；保留原修改）

新增文件：

- `backend/weather-api/app/robot_video/__init__.py`
- `backend/weather-api/app/robot_video/api.py`
- `backend/weather-api/app/robot_video/capture.py`
- `backend/weather-api/app/robot_video/manager.py`
- `backend/weather-api/requirements.txt`（现统一包含测试依赖）
- `backend/weather-api/tests/test_robot_video.py`
- `backend/weather-api/tools/robot_video_smoke.py`
- `backend/inspection-api/inspection-main/src/main/java/com/swjtu/inspection/patrol/PatrolModels.java`
- `backend/inspection-api/inspection-main/src/main/java/com/swjtu/inspection/patrol/PatrolService.java`
- `backend/inspection-api/inspection-main/src/main/java/com/swjtu/inspection/patrol/PatrolController.java`
- `backend/inspection-api/inspection-main/src/main/java/com/swjtu/inspection/patrol/PatrolAuthConfig.java`
- `backend/inspection-api/inspection-main/src/main/java/com/swjtu/inspection/patrol/MotionAdapter.java`
- `backend/inspection-api/inspection-main/src/main/java/com/swjtu/inspection/patrol/MockMotionAdapter.java`
- `backend/inspection-api/inspection-main/src/main/java/com/swjtu/inspection/patrol/FutureGo1MotionAdapter.java`
- `backend/inspection-api/inspection-main/src/test/java/com/swjtu/inspection/patrol/PatrolServiceTest.java`
- `backend/inspection-api/inspection-main/src/test/resources/logback-test.xml`
- `database/inspection/migrations/20261013_robot_patrol.sql`
- `algorithms/crack-segmentation/segman/tests/test_realtime.py`
- `algorithms/crack-segmentation/segman/tools/verify_realtime_gpu.py`
- `robot/unitree-go1/video_bridge/bridge.py`
- `robot/unitree-go1/video_bridge/requirements.txt`
- `docs/robot-patrol-realtime.md`

建议 commit message：

```text
feat(robot-patrol): add authenticated camera streaming, SegMAN realtime segmentation and persisted simulation tasks
```

提交时仅选择本功能文件，不把开始时已有的天气仿真/启动脚本改动混入本功能提交；本次没有自动提交。
