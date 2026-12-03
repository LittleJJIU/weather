# 隧道防护界面

采用“防护监测、接入配置、告警记录”三个页面。仅监测页显示多路画面；配置页管理视频源和环境设备；告警页核对正式记录与录像。运行时不依赖 training、experiments 或 artifacts。

- `TunnelProtection.vue`：页面导航、区段选择与服务状态。
- `live/LiveMonitoring.vue`：两列视频流、默认四个通道、垂直滚动、最近告警与调度入口。
- `live/CameraTile.vue`：等比例预览、同帧检测框、独立全屏及可见性控制。离开可视范围暂停预览，不停止后台检测。
- `live/SourceList.vue`：来源、区段、处理模式、帧率、区域与运行控制列表。
- `live/CameraEditor.vue`、`live/editor.css`：接入信息、处理设置、区域规则的分组弹窗，保存与取消、键盘焦点及错误定位。
- `live/preview.ts`：读取本地视频原始帧用于区域编辑，完成或取消后释放媒体资源。
- `live/useSources.ts`、`live/api.ts`、`live/types.ts`：独立隧道来源及调度、正式告警的请求与状态。
- `live/AlertRecords.vue`：告警筛选、证据播放、人工处理与删除。
- `TunnelOverlay.vue`、`TunnelRules.vue`：归一化区域显示与防护规则编辑。
- `TunnelDetections.vue`：同帧人员、安全帽、反光衣三色检测框。
- `api.ts`、`types.ts`：服务状态、共享图像结果类型与区域校验。
- `environment/`：环境区段、测点、读数导入和历史趋势。
- `tunnel.css`：通用配色、导航及区域规则；`live/live.css`：监测、列表及告警布局。

旧单文件调参页面及对应媒体采样、浏览器摄像头、重复设置组件已移除。后台视频源支持独立 RTSP 与上传视频。前端卸载仅停止观看，不停止后台任务；增强与检测独立控制，检测固定使用原始帧。详见 [隧道多路监测](../../../../docs/tunnel-monitoring.md)。
