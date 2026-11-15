---
doc_type: crack # 另外两个分别为 crack、sop
knowledge_status: verified
allow_import: true
id: kb-crack-segmentation-guide
source_type: project-implementation
system: weather
model: SegMAN-S
language: zh-CN
version: "1.0-draft"
updated_at: "2026-11-04"
project_repo: "https://github.com/LittleJJIU/weather"
project_commit: "7ce337d101e0a73cc53aa1386572ccc72f4e773f"
review_status: "技术初稿；现场阈值、相机标定与告警规则待审核"
topics: [裂缝分割, SegMAN-S, 宽度, 告警, 实时视频, 图片上传, 误检漏检, 指标]
---

# weather 裂缝识别与告警结果说明

> **文档目的**：解释机器狗巡检项目当前裂缝分割服务的输入、输出、宽度计算、告警等级、实时视频行为及使用限制，供 RAG 解答“模型是什么、结果怎么解释、为什么没有告警”等问题。
>
> **事实层级**：`【源码事实】` 可从当前 commit 核对；`【解释】` 是对算法/字段的定义；`【建议】` 为后续审核方案，不能作为已上线能力。本文不把研发实验模型、个人评估结果与已部署的 SegMAN-S 服务混为一谈。

## 1. 当前系统用什么模型

- **当前部署服务**：`algorithms/crack-segmentation/segman/`，模型是 **SegMAN-S**，用于像素级二分类语义分割，类别为 `background` 与 `crack`。【源码事实】
- **模型输入**：推理时处理为 `256×256`；输出裂缝类别标签，应用端将二值结果恢复至输入图像的显示分辨率，再绘制掩码、红色覆盖图并计算像素宽度。【源码事实】
- **默认配置**：`configs/segman_s_omi30k.py`；默认 checkpoint 路径 `models/best_IoU.crack_iter_36000.pth`。**权重不在 Git 中**，以当前运行进程加载的本机文件为准。【源码事实】
- **模型来源**：SegMAN 官方开源项目，项目 README 记录了用于复现的固定上游代码版本；不等同于声称 weather 的全部算法都是原创。【源码事实】
- **依赖**：项目文档要求 Linux + NVIDIA CUDA，推理依赖 NATTEN、selective-scan 等算子；macOS/CPU 环境不能按当前服务说明直接启动。【源码事实】

### 1.1 处理流水线

```text
上传图片/视频  或  机器人/演示摄像头视频帧
                 ↓
          SegMAN-S 前向推理
                 ↓
     crack / background 二值标签
                 ↓
掩码显示、红色叠加、裂缝像素计数、宽度估算
                 ↓
图片/视频上传分析：显示类别 + 可选人工同步告警
实时预览：显示带 cameraId/frameId 的推理结果（不自动生成告警）
```

**重要区分**：实时画面“出现红色裂缝区域” ≠ 系统已有持久化裂缝告警；“模型识别出裂缝” ≠ 经过人工确认的真实病害。【源码事实 + 解释】

## 2. 已实现的分析入口与结果

| 入口 | HTTP/API | 主要结果 | 是否自动写入告警 |
| --- | --- | --- | --- |
| 单图上传 | SegMAN `POST /upload_image`，字段 `file` | 分割叠加图、类型、像素宽度等 | 不应将一次推理直接视为已入库；前端另有同步流程 |
| 批量图片 | `POST /upload_batch`，重复字段 `files` | `results` 列表，逐图结果 | 不由该算法接口直接写告警 |
| 视频上传 | `POST /upload_video`，字段 `file` | 分割后 MP4，元数据在响应头 | 前端上传分析可按业务接口同步结果；无裂缝不生成告警 |
| 实时视频帧 | `POST /realtime/frame`（内部受保护接口） | 对应帧的 mask、overlay、crack_pixels | **不自动写告警** |
| 告警数据查询 | Spring `GET /api/getAlarms` | 已持久化业务告警的分页记录 | 只读查询 |

【源码事实】系统的上传分析界面见 `frontend/src/components/robot-patrol/UploadAnalysis.vue`；实际是否同步成功，应依据后端响应/数据库记录，不依据页面显示出分割结果推断。

### 2.1 图片分析返回字段

源码 `build_result()` 的典型字段：

| 字段 | 含义 |
| --- | --- |
| `segmented_image` | 原图叠加红色分割区域的 PNG Data URL |
| `max_width` | 当前二值裂缝区域的最大估计宽度，**px** |
| `min_width` | 当前二值裂缝区域的最小估计宽度，**px** |
| `average_width` | 当前裂缝像素的平均估计宽度，**px** |
| `width_unit` | 当前固定为 `px` |
| `type` | `无裂缝` / `普通裂缝` / `危险裂缝` |
| `crack_pixels` | 二值分割掩码中的裂缝像素数 |
| `mask` | 部分内部调用在 `include_mask=true` 时返回的二值掩码 |

**示意数据，非真实告警**：

```json
{
  "type": "普通裂缝",
  "max_width": 12.4,
  "min_width": 2.0,
  "average_width": 5.8,
  "width_unit": "px",
  "crack_pixels": 217,
  "segmented_image": "data:image/png;base64,..."
}
```

上述数值仅演示字段格式，不能作为系统统计结果、设备测量结果或真实案例。

### 2.2 视频分析返回字段

视频 HTTP 响应体为可播放的 H.264 MP4；关键统计由 `X-Segmentation-Metadata` 响应头返回，包含：

- `average_width`、`min_width`、`max_width`、`width_unit`（像素）；
- `type`（无裂缝/普通裂缝/危险裂缝）；
- `crack_pixels`（所有已分析帧中的裂缝像素总量）；
- `frame_count`（实际处理帧数）。

视频中无裂缝时三个宽度字段为 `0`，类型为 `无裂缝`；**这只表示当前输入与模型阈值下未检出，不等于现场一定没有裂缝**。【源码事实 + 解释】

视频分析支持可选的 `progress_id` 进度查询；进度仅保存在当前模型服务进程内，不能视为持久化任务历史。【源码事实】

## 3. 裂缝宽度怎么计算

当前服务实现采用对**二值裂缝掩码**做欧氏距离变换（`cv2.distanceTransform`），对掩码内每个裂缝像素计算：

```text
局部估计宽度（px）≈ 2 × 该裂缝像素到背景的距离（px）
```

在原图边缘之外补背景边界；再统计最大、最小、平均值。图片返回三个值，视频按所有含裂缝帧中的裂缝像素对平均值加权，最大/最小取各帧极值。【源码事实】

### 3.1 这些宽度不是毫米

- 结果单位是 **pixel（px）**，并非 mm 或 cm；没有相机标定参数、拍摄距离和几何换算模型，就不能把 `20 px` 直接解释为 `20 mm`。【解释】
- 模型输入缩放、相机分辨率、画面距离、角度、遮挡和分割误差，都会影响像素测量；同一真实裂缝在不同拍摄距离下可能显示不同像素宽度。【解释】
- 当前距离变换是区域几何估计，不是专门的工程裂缝测宽仪器；`min_width` 也可能受末端/噪点影响，不能直接当成最窄物理裂缝宽度。【解释】
- 若以后需要 mm 测量，应另加相机内参、目标平面尺度/深度、畸变处理、设备标定和误差验收，且显式输出 `mm`，不能覆盖现有 `px` 字段。【建议】

## 4. 业务分类和危险阈值：图片与视频不同

源码默认环境变量为：

```dotenv
SEGMAN_DANGER_WIDTH_PX=20
```

这是**当前应用软件的默认像素阈值**，不是宇树官方标准、行业病害标准或已审核的结构安全阈值。部署时可用环境变量覆盖，应以运行环境配置为准。【源码事实】

| 输入 | 判定依据（当前代码） | 判定逻辑 |
| --- | --- | --- |
| **单图/逐图** | `max_width` | 无裂缝像素 → 无裂缝；否则最大宽度 ≥ 阈值 → 危险裂缝；否则普通裂缝 |
| **视频整体** | `average_width` | 无裂缝像素 → 无裂缝；否则跨帧加权平均宽度 ≥ 阈值 → 危险裂缝；否则普通裂缝 |

【源码事实】因此图片和视频可能针对类似画面给出不同等级：单张图中很宽的局部裂缝可触发“危险”，但整段视频的平均宽度不一定达到阈值。不能把两种口径混为一谈。

**示意：** 图片最大宽度 `21 px`、平均宽度 `8 px`，按现有规则为“危险裂缝”；若同样的平均宽度出现在整段视频统计中，则视频整体不因其中某帧最大 `21 px` 就必然被判危险。这是算法示例，不是现场结论。

## 5. 业务数据库中的裂缝类型与字段

业务数据由 **Inspection Spring Boot** 管理。类型编码是：

| `type_code` | 中文展示 | 使用说明 |
| --- | --- | --- |
| `NONE` | 无裂缝 | 无裂缝结果；正常情况下不自动生成裂缝告警 |
| `NORMAL` | 普通裂缝 | 软件规则判定的普通类别，仍需要业务复核 |
| `DANGER` | 危险裂缝 | 软件规则判定的危险类别，**不等于结构安全鉴定** |

【源码事实】稳定编码由 `backend/weather-api/app/services/inspection_agent/alarm_contract.py` 定义。Agent 裂缝告警工具只统计 `NORMAL`/`DANGER` 类别，不把 `NONE` 计入裂缝告警数量。

### 5.1 已持久化告警的主要字段

| 数据库字段 / 对应 Agent 字段 | 含义与限制 |
| --- | --- |
| `type_code` / `type_code` | 稳定业务分类编码 |
| `min_width` / `min_width_px` | 可用时给出最小估计宽度（px） |
| `max_width` / `max_width_px` | 可用时给出最大估计宽度（px） |
| `avg_width_px` / `avg_width_px` | 可用时给出平均估计宽度（px）；旧图像记录可能为空 |
| `location_desc` / `location_desc` | 录入的文字地点，不是 GPS 定位 |
| `distance_m` / `distance_m` | 若人工明确提供，表示距巡检起点的米数；缺失不能推算 |
| `createTime`（API/工具） | 业务告警创建时间，查询时要明确时区和范围 |

【源码事实】缺失宽度、距离或位置时应回答“未知/未记录”，**不能用文件名、示意坐标或模型像素估算补齐**。`size`、`position` 已从当前告警数据库契约移除；分页参数 `size` 是另一回事。

### 5.2 Agent 能查询什么

- 当前 Inspection Agent 提供授权的**只读**工具 `get_recent_alarms`，通过 Spring `/api/getAlarms` 查询持久化裂缝告警；请求由当前登录身份和授权角色决定，工具不会直接执行任意 SQL 或写入业务告警。【源码事实】
- 用户问“最近三天危险裂缝有多少”时，应先按时间与 `DANGER` 类型查询并使用真实返回的 `total`；接口超时/鉴权失败时回答“无法获取”，**绝不能替换为 0**。【源码事实】
- 这个工具不是 SegMAN 推理器，不会因为聊天里输入“分析这张照片”就自动读取用户本地文件进行分割。【源码事实】

## 6. 实时视频与告警之间的边界

- 前端可显示原始视频或开启分割叠加；画面来源可能是 `demo`、RTSP、HTTP MJPEG、TCP JPEG 或受控桥接，必须区分**演示画面**与**真实设备画面**。【源码事实】
- Weather 通过内部受保护接口向 SegMAN 推送帧，默认推理限频配置 `ROBOT_INFERENCE_FPS=2`，不代表真实稳定完成 2 FPS；在模型忙、离线或没有可用 GPU 时，应显示相应状态而不是臆造推理成功。【源码事实】
- 推理结果包含 `cameraId`、`frameId` 与时间信息，目的是保持叠加图与采样帧对应；不能将旧分割掩码叠到新帧当作同步结果。【源码事实】
- **当前实时视频的分割结果不自动转为数据库告警**。需要持久化告警时须另行定义可靠的抽帧、去重、复核、位置来源、入库规则，并完成业务测试。【源码事实 + 建议】

## 7. 如何理解误检、漏检和评价指标

### 7.1 常见错误

- **误检（False Positive）**：阴影、接缝、纹理、水渍或反光被模型错误分为裂缝；误检区域不一定是真实病害。【解释】
- **漏检（False Negative）**：真实裂缝未被模型分出，尤其可能出现在细、弱对比、被遮挡或模糊区域。【解释】
- **边界偏差**：分割区域比人工标注更宽/更窄，导致宽度统计及像素指标变化。【解释】
- **视频时序不稳定**：同一位置不同帧输出不同，不能只凭单帧稳定性作出持续告警结论。【解释】

### 7.2 常用分割指标（离线评估）

| 指标 | 含义 | 使用限制 |
| --- | --- | --- |
| Precision | 预测裂缝像素中真正是裂缝的比例 | 高 Precision 不说明没有漏检 |
| Recall | 真实裂缝像素中被找出的比例 | 高 Recall 不说明没有误检 |
| F1 / Dice | Precision 与 Recall 的调和指标（常见二分类定义） | 必须说明阈值、集合/逐图聚合口径 |
| IoU | 预测与标注区域的交并比 | 应说明是裂缝类 IoU 还是含背景的 mIoU |
| mIoU | 各参与类别 IoU 的平均 | 不能与裂缝类别 IoU 直接混写 |
| ODS / OIS | 常用于边缘/分割的阈值评估：全数据集最优阈值 / 每图最优阈值相关 F 度量 | **不是**当前 `/upload_image` API 自动返回的字段 |
| BF1 | 边界位置匹配质量 | 需要指定容差像素与实现规则 |

【解释】本文件**不提供任何模型实测 mIoU、ODS、F1 数值**，因为当前仓库的推理服务文档不足以证明某一个测试集、checkpoint、阈值和评估脚本下的统一成绩。需要发布指标时，应附测试集、权重哈希、输入尺寸、阈值、评估脚本和日期。【建议】

## 8. 使用与复核建议

1. 上传前记录图像来源、相机/视频、拍摄时间、地点、分辨率和是否为演示数据；视频来源不得冒充机器人实时采集。【建议】
2. 检查分割区域是否与裂缝的几何形状一致；涉及阴影、拼缝、纹理时人工复核；无裂缝结果仍不能替代现场检查。【建议】
3. 显示分类时注明“模型判定”与像素单位；不要自动生成毫米或结构承载能力结论。【建议】
4. 同步告警时以 Spring 接口返回与已持久化记录为准，发生接口失败不得宣称保存成功。【建议】
5. 任何“危险裂缝”应按项目经批准的人工复核/处置 SOP 执行；自动等级只应作为筛查线索。【建议】

## 9. 常见问答（供 RAG 检索）

**Q：weather 裂缝识别用什么算法？**
A：当前部署的是 SegMAN-S 像素级二分类分割服务，输入 256×256，类别是 background/crack；运行 checkpoint 来自本地权重配置。

**Q：危险裂缝的判断阈值是 20 毫米吗？**
A：不是。当前默认值是 **20 像素**；单图根据最大像素宽度，整段视频根据平均像素宽度判断。它不是物理测量或国家标准。

**Q：为什么图片和视频对同一裂缝给出不同等级？**
A：当前源码的等级口径不同：图片按最大宽度，视频按跨帧平均宽度；二者不应直接比较。

**Q：为什么模型检测到裂缝，Agent 却查询不到告警？**
A：模型输出和业务告警入库是不同流程；实时分割不会自动生成告警。应核实是否执行了上传分析后的告警同步，以及同步接口是否成功。

**Q：零条危险告警是否意味着现场安全？**
A：不能。零条只可能说明给定数据源、时间范围和查询条件下业务库没有符合条件的告警；不能证明环境中不存在危险裂缝。

**Q：mIoU 和 F1 能从这份资料直接查出吗？**
A：不能。必须查询明确实验报告及对应权重、评估数据集与阈值；当前推理 API 不直接给出离线 mIoU/ODS 等指标。

## 10. 可追溯来源与待审项

### weather 固定版本源码

- [SegMAN 模型服务 README](https://github.com/LittleJJIU/weather/blob/7ce337d101e0a73cc53aa1386572ccc72f4e773f/algorithms/crack-segmentation/segman/README.md)
- [SegMAN Flask 推理、距离变换与分类源码](https://github.com/LittleJJIU/weather/blob/7ce337d101e0a73cc53aa1386572ccc72f4e773f/algorithms/crack-segmentation/segman/app.py)
- [前端上传分析](https://github.com/LittleJJIU/weather/blob/7ce337d101e0a73cc53aa1386572ccc72f4e773f/frontend/src/components/robot-patrol/UploadAnalysis.vue)
- [当前告警字段与数据库约定](https://github.com/LittleJJIU/weather/blob/7ce337d101e0a73cc53aa1386572ccc72f4e773f/docs/inspection-alarm-contract.md)
- [Agent 只读告警查询实现](https://github.com/LittleJJIU/weather/blob/7ce337d101e0a73cc53aa1386572ccc72f4e773f/backend/weather-api/app/services/inspection_agent/tools/alarms.py)
- [实时视频与模拟巡检说明](https://github.com/LittleJJIU/weather/blob/7ce337d101e0a73cc53aa1386572ccc72f4e773f/docs/robot-patrol-realtime.md)
- 上游模型：<https://github.com/yunxiangfu2001/SegMAN>

### 技术审核清单

- [ ] 核验实际生产/实验环境所用 checkpoint SHA256、服务模型版本与运行阈值。
- [ ] 明确 `20 px` 是否仅为演示分类阈值，是否允许对外展示为“危险”；必要时重新定义经授权的业务规则。
- [ ] 确认 image/video 分类口径不一致是否为有意设计。
- [ ] 现场标定后才能提供毫米级宽度；未标定时仅保留 px。
- [ ] 明确上传入库审核责任、误报复核流程、真实摄像头图像质量要求。
