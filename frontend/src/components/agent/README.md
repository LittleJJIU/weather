# 智能体工作台

Traffic 和 Inspection 使用统一的聊天组件，业务接口、模型配置和请求状态各自独立。模型调用与密钥管理均在 Weather 后端，前端通过已有登录身份访问业务接口。

## 文件职责

- `shared/`：工作台布局、会话列表、输入、消息及附件展示；不直接请求模型。
- `traffic/`：Traffic 页面、推荐问题和受保护媒体预览。
- `inspection/`：Inspection 页面及推荐问题。
- `frontend/src/api/agent/`：两个智能体各自的 HTTP 接口、响应校验和错误转换。
- `frontend/src/store/agent/traffic.ts`：Traffic 身份校验、请求、附件上传、事件复核及取消处理。
- `frontend/src/store/agent/conversationState.ts`：Traffic 本地会话、草稿和证据清单的持久化。
- `frontend/src/store/agent/inspection.ts`、`inspectionState.ts`：Inspection 服务端会话、历史与请求状态。
- `frontend/src/components/media/EvidenceVideo.vue`：事件详情和附件预览共用的证据播放器。
- `frontend/src/utils/evidenceTracking.ts`：目标框与视频时间同步及画面尺寸换算。

入口为 `/agent/traffic` 和 `/agent/inspection`；`/agent` 重定向至 Inspection，沿用全局登录守卫。

## Traffic 事件复核

事件详情的“智能复核”仅传事件编号到后端，创建新会话和可编辑草稿；用户点击发送后才调用模型。通用上传支持视频、图片和文本，文件格式与大小以后端能力接口为准。

`AgentAttachmentList.vue` 负责展示附件并发出预览事件，`TrafficMediaPreview.vue` 获取带鉴权的 Blob 并管理释放。模型返回纯文本展示，不作为 HTML 执行。证据清单展示实际采样时间、规则来源及分析覆盖，点击时间点可回看原视频。目标框在浏览器按录像时间绘制，原片和下载文件保持原始内容。

Traffic 会话按用户保存在当前浏览器；附件内容暂存在后端，浏览器只保存编号及必要元数据。切换身份、删除会话或取消请求后，迟到回复不会追加到新的会话中。

后端的采样、规则投影、轨迹测量、权限、超时与 Token 配置统一见 [Traffic 智能体说明](../../../../docs/traffic-agent.md)。后端模块职责见 [Weather API 目录说明](../../../../backend/weather-api/README.md)。

## Inspection

Inspection 会话与完整消息保存在后端 MySQL，Redis、Chroma 用于受控记忆与查询。前端通过独立 API 和 Store 管理会话，不套用 Traffic 本地聊天存储或媒体复核流程。

配置、会话协议、权限、迁移与验证以 [Inspection Agent 阶段二说明](../../../../docs/inspection-agent-phase2.md) 为准；历史实验记录位于 [阶段一实验报告](../../../../docs/experiments/inspection-agent-phase1.md)。

## 共享组件约定

Workbench 只渲染一个 Composer。页面通过 `remote`、`ready`、`sending`、`sendEnabled`、`error` 和事件控制请求；共享组件不持有 API Key，也不决定业务权限。上传能力由可选 Props 开启。

失败消息可以手动重试，刷新后不自动重发。两类智能体的会话生命周期与身份隔离保持独立。

## 验证

在 `frontend` 目录执行：

```powershell
npm.cmd run test:agent
npm.cmd run test:inspection
npm.cmd run test:tracking
npm.cmd run build
```

测试复用 Node 内置测试工具及已安装依赖。可选浏览器验证入口为 `tests/traffic-review-browser.cjs` 与 `tests/inspection-browser.cjs`，需要按各脚本要求显式启用，截图输出至 `.runtime/qa/`。
