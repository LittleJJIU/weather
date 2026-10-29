# 智能体工作台

## 当前 Traffic 接入

Traffic 已通过 `api/agent/traffic.ts` 调用 Weather 的统一后端 Agent 接口，支持文本问答、有限历史、只读工具和手动重试。请求只发送至 `/api/v1/agent/*`，模型 Key 不进入前端。当前会话仍保存在本机，只有问答所需上下文发送到后端；身份切换或删除会话后的迟到回复会被丢弃。

Inspection 保持原有仅本地发送。下文中“当前无模型请求”“仅本地发送”和 EchoMind 待接入描述适用于 Inspection，Traffic 以 [统一说明](../../../../docs/traffic-agent.md) 为准。公共组件通过可选 Props 扩展，Inspection 的默认行为不变。

验证命令：`npm run test:agent`、`npm run build`；前者覆盖请求超时、失败重试、身份隔离、删除会话和 Inspection 回归。

入口：`/agent` 重定向至 `/agent/inspection`。两个具体路由沿用现有全局登录守卫。

## 文件职责与后续接入

- `shared/AgentWorkbench.vue`：布局、会话操作事件和确认对话框。
- `shared/AgentSidebar.vue`：会话列表；`AgentWorkspaceSwitch.vue`：路由切换。
- `shared/AgentChat.vue`：欢迎页、推荐问题、消息滚动。
- `shared/AgentMessage.vue`：安全文本展示；`AgentComposer.vue`：多行输入、IME、发送与待接入附件入口。
- `shared/agent.css`：工作台公共样式，使用现有全局设计变量。
- `traffic/TrafficAgent.vue`、`traffic/trafficConfig.ts`：Traffic 页面与业务配置。
- `inspection/InspectionAgent.vue`、`inspection/inspectionConfig.ts`：Inspection 页面与业务配置。
- `../../store/agent/traffic.ts`、`inspection.ts`：独立 Pinia Store。
- `../../store/agent/conversationState.ts`：可复用会话处理与临时本地存储。
- `../../types/agent.ts`：消息、会话与前端内部请求/响应协议。
- `../../api/agent/traffic.ts`、`inspection.ts`：独立服务适配边界；当前无聊天 HTTP 调用。

Traffic 开发者在 Traffic 页面、配置、API、Store 中接入专有逻辑；Inspection 开发者在对应 Inspection 文件中扩展。公共 UI 只接收 Props 并发出 Events，不直接访问业务 API。

当前发送只创建 `role: user, status: local` 的消息。每条消息预先保存 `clientRequestId`，后续重试应复用该值。将来由各业务 Store 调用自己的 API 适配器，更新该消息状态并追加真实响应。不要把现有本地发送行为视为模型请求成功。

前端会话 `id` 和 `backendConversationId` 独立。后续首次服务响应填写后者，再作为 `AgentChatRequest.conversationId` 发送。Inspection 模块包含 EchoMind 协议与响应字段映射；实际服务地址以后通过环境变量或服务端代理配置。`user_id` 必须绑定可信登录身份，API Key 只在服务端保存。专业 Agent 路由、意图识别、RAG 和工具调用属于未来后端，与前端 Traffic / Inspection 切换无关。

## 本地存储

按已有 `/api/v1/auth/me` 的用户 `id` 与工作空间隔离，Key 格式：

`weather:agent:v1:user:<编码后的用户ID>:<traffic|inspection>`

保存带版本号的会话、当前会话 ID，以及每个会话和未创建会话的独立草稿。新会话在第一条消息发送时落库；切换历史不会清除草稿。删除当前会话后优先选择剩余最近的会话，最后一条删除后回到欢迎页。读入时验证结构、工作空间、唯一 ID 和消息类型；损坏时显示提示并安全回到空状态，后续保存重建记录。存储写入失败时保留内存数据并提示。

无法确认用户身份时，**不使用共享匿名存储**，仅在内存中保存并明确提示刷新会丢失。此方案只在当前浏览器、同源内生效，不跨设备同步。聊天结构不包含 Token、API Key 或身份凭据；用户输入本身仍是本地明文。未来应将通用会话处理中的读写部分替换为服务端会话存储，并按版本导入现有本地数据。

## 验证

在 `frontend` 执行 `npm run build`。手动或浏览器检查：

1. 未登录访问具体 Agent 路由跳转登录；`/agent` 默认进入 Inspection，刷新具体路由保持空间。
2. 两空间导航高亮、新建、选择、重命名、取消/确认删除、折叠侧边栏。
3. 推荐问题只填入输入框；空白禁止发送；Enter 发送；Shift + Enter 换行；IME 确认不发送。
4. 会话、当前选择和草稿在切换空间及刷新后独立恢复；不同用户 ID 隔离。
5. 上翻历史时新增消息不强制滚动；底部阅读时跟随新消息；点击“回到最新消息”。
6. 损坏记录、存储配额失败和身份接口不可用时安全降级。
7. 窄屏无导航重叠、外层滚动或输入框溢出；原有页面可访问。
8. 网络面板无聊天/模型请求，没有自动 AI 回复，附件入口明确为待接入。

本阶段不含模型、多 Agent、意图识别、RAG、Tool Calling、真实上传、SSE / WebSocket 或后端会话持久化。EchoMind 指定本地目录在此次环境不存在；接口设计依据任务中提供的协议，未迁移后端代码。

本次验证结果：`npm run build`、新增 Agent 模块严格 TypeScript 检查通过；Chromium 浏览器使用模拟登录身份接口完成上述交互及降级测试。检查了 390、768、1024、1280、1366、1440、1536、1600、1920 像素宽度，无导航重叠或工作台外层多余滚动。原有六个页面入口完成基础访问检查（业务接口使用测试响应，不代表后端联调通过）。构建仍有主包体积警告。未修改项目依赖，测试工具与截图仅保存在临时目录。
