# Weather 正式视频重建核心

本包提供 `traffic_geometry_v2` 的应用侧实现，运行时不依赖研究目录、历史批次或实验脚本。业务鉴权、任务和文件发布放在 `app/services/event_simulation/`，本包只计算和展示受控的本地输入。

## 数值链路

`tracking.py`使用项目现有YOLO及ByteTrack适配器，`tracking_ledger.py`保存原图坐标观测与身份；`camera_calibration.py`组织道路相对几何估计与数据序列化。相机、尺寸和朝向算法分别位于`calibration/`、`scale/`、`multiframe/`、`orientation/`。

`pipeline/reconstruction.py`负责尺度与固定尺寸初始化；`pipeline/optimization.py`依次执行图像方向、运动辅助线段角色、短时结构、时序检查与共同运动/截断框修正。所有车辆使用相同规则，候选失败时整车回退。相机、尺度和初始化后的尺寸不在位姿修正中重新拟合。

`coverage/`管理观测支持和有限地面外推，`road/`估计展示路面与环境，`replay/`保存冻结车辆状态及MetaDrive运动学适配，`presentation/`负责通用车辆外观、自动镜头与场景。展示层不会调整车辆轨迹来隐藏相交，不执行碰撞动力学。

## 配置与产物

数值默认值集中于`config/`，路径由`paths.py`统一提供。配置目录不写入运行产物。私有输入、状态、视频及缓存均由业务任务分配到`.runtime/weather-api/event-simulations/`。

轨迹在原视频时间轴上输出，保留独立采集、重复和补帧信息；位置采用估计米制地面XY坐标，Z向上，朝向弧度从+X逆时针计，车长沿朝向，尺寸顺序为宽/长/高。米制尺度、车型尺寸、朝向和位置仍是估计；内部一致性检查不构成独立三维精度验证。

业务关联通过`scenario.metadata.event_target_ids`传入显示目标。三维轮廓和标签仅是视觉节点，不改变原生车辆尺寸或位姿。白色地面车道标记不绘制，黄色观测标记按原规则保留。

包内的数据版本字段与阶段编号用于明确产物格式；实际计算必须传入本任务的路径，不扫描或自动复用其他视频结果。
