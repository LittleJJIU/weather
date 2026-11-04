# 智能体工作台

## 当前 Traffic 接入

Traffic 已通过 `api/agent/traffic.ts` 调用 Weather 的统一后端 Agent 接口，支持文本问答、有限历史、只读工具、事件智能复核、视频/图片/文本附件和手动重试。请求只发送至 `/api/v1/agent/*`，模型 Key 不进入前端。当前会话仍保存在本机，附件二进制私有暂存在后端；身份切换或删除会话后的迟到回复会被丢弃。

首页事件详情的“智能复核”仅通过事件 ID 创建可编辑草稿，用户点击发送才调用模型。`shared/AgentAttachmentList.vue` 仅展示附件并发出预览事件；Traffic 页面独立使用 `TrafficMediaPreview.vue` 获取受保护的 Blob，支持证据时间点跳转。共享输入组件通过可选 Props 开启上传，Inspection 保持原有行为。附件、草稿和证据清单按会话、用户隔离，浏览器只保存编号与必要元数据。

Traffic视频复核按步长2保留真实采样点，经原生视频帧序列分段分析，默认使用独立600秒预算；普通问答超时不变。响应携带规则来源、快照编号、实际分析数量和全部采样点，初始只展示12个时间按钮，展开后可回看其他时刻。页面刷新不会丢掉高密度采样清单，任何中断都显示已覆盖数量和未完成提示。

Inspection 已通过 Weather 后端接入 Qwen vLLM，支持模型问答、对话历史和失败重试。会话记录保存在本机，问题及必要上下文发送至后端，模型 Key 不进入前端。公共组件同时支持 Traffic 和 Inspection。

验证命令：`npm run test:agent`、`npm run build`；前者覆盖请求超时、失败重试、身份隔离、删除会话和 Inspection 回归。

入口：`/agent` 重定向至 `/agent/inspection`。两个具体路由沿用现有全局登录守卫。

## 当前接入

共享 UI 使用单一输入接口：`remote`、`sending`、`ready`、`placeholder`；Workbench 额外接收
`sendEnabled` 和统一的 `error`。Inspection 页面显式传 `remote=true`，将 Store 的 `pending`
映射为 `sending`、`requestError` 映射为 `error`，已确认用户身份后允许发送。Traffic 页面将
`busy` 映射为 `sending`、`canSend` 映射为 `sendEnabled`，并独立提供服务重新检查入口。
两个页面各自提供 placeholder。`modelStatus` 只负责可选状态展示，不决定远程模式或发送权限。

Workbench 每次只渲染一个 AgentComposer，组件内只有一个 textarea；发送和消息重试统一受
`ready && sendEnabled && !sending` 约束。两个工作空间都使用最新失败用户消息旁的重试按钮，
不再保留巡检专用的第二套重试/错误 Props。Store、API、请求生命周期及按用户和工作空间隔离的会话仍独立。

Inspection 已通过 Weather FastAPI 调用 Qwen3-8B 的 OpenAI-compatible 聊天接口。浏览器只请求 `POST /api/v1/agent/inspection/chat`，复用 `utils/request.ts` 的 Bearer 认证拦截器，单次聊天超时 120 秒，全局超时仍为 5 秒。Traffic 独立调用 `/api/v1/agent/chat`，模型配置从 `/api/v1/agent/status` 获取；两者不共用请求状态。

- `inspection/InspectionAgent.vue`、`inspectionConfig.ts`：Inspection 页面及推荐问题。
- `../../api/agent/inspection.ts`：真实请求、响应校验和错误提示。
- `../../store/agent/inspection.ts`：给会话状态注入 Inspection transport。
- `../../store/agent/conversationState.ts`：已有会话存储及可选的远端发送、pending、错误、重试处理；Traffic 不注入 transport。
- `shared/AgentWorkbench.vue`、`AgentComposer.vue`：通过 props 接收连接状态、pending、错误信息，通过事件发送和重试。没有业务 API 调用。
- `shared/AgentChat.vue`、`AgentMessage.vue`：保留原有滚动及安全文本展示，不解析模型输出为 HTML。
- `backend/weather-api/app/api/v1/inspection_agent.py`：路由、现有 `get_current_user` 鉴权和严格请求校验。
- `backend/weather-api/app/services/inspection_llm.py`：独立的 OpenAI-compatible 服务适配层。

页面保留发送等待状态和请求失败提示，已移除模型连接徽标、工作空间副标题、Inspection 能力说明及本地存储和快捷键提示。重命名与删除确认弹窗沿用系统的深蓝渐变、青色边框和按钮样式。

等待时禁用同一会话的再次发送，但可以编辑草稿或切换会话。请求失败只更新用户消息的 error 状态，不创建伪造的 assistant 回答。可以重试当前会话最后一条失败消息，复用原消息与 clientRequestId，成功后只追加一条 assistant 消息。后端无聊天持久化或操作副作用，requestId 用于关联请求，不表示跨客户端的服务端幂等缓存。

删除会话或切换登录身份后，丢弃原请求的迟到结果。刷新时将 Inspection 遗留的 pending 恢复为可重试的 error；不会自动重新请求模型。新建、重命名、删除、各会话草稿及工作空间隔离继续使用原逻辑。

## 后端配置与启动

在 `backend/weather-api/.env` 配置（示例见同目录 `.env.example`）：

```dotenv
INSPECTION_LLM_BASE_URL=http://127.0.0.1:18080/v1
INSPECTION_LLM_MODEL=inspection-qwen3-8b
```

服务端优先使用 `INSPECTION_LLM_API_KEY`；未设置或为空时，只解析运行后端用户的 `~/.config/inspection-vllm/vllm.env` 中的 `VLLM_API_KEY`。不执行文件，不向前端返回密钥，也不记录上游异常内容。不要将密钥加入 `VITE_` 变量或浏览器存储。未来可以修改 BASE_URL、MODEL、API Key 指向 LiteLLM 的 OpenAI-compatible 端点；当前没有引入 LiteLLM。

从项目根目录启动后端：

```bash
WEATHER_PYTHON=/DATACENTER2/zhengying.xian/software/miniconda3/envs/weather/bin/python \
  bash deploy/scripts/start-weather-backend.sh
```

另一个终端启动前端：

```bash
cd frontend
npm run dev -- --host 0.0.0.0 --port 5173
```

默认代理到 `http://127.0.0.1:8002`。若该端口被其他服务占用，为 Weather 选择空闲端口，并用 `VITE_WEATHER_API_BASE_URL=http://127.0.0.1:<端口>` 启动前端；不要覆盖其他服务。后端已安装原有 requirements 的环境即可运行，无新增运行依赖。

## 协议与边界

请求示例（Authorization 使用已有 Weather 登录 token）：

```json
{
  "message": "我刚才说的巡检点叫什么？",
  "history": [
    {"role": "user", "content": "巡检点叫银杏桥"},
    {"role": "assistant", "content": "已记住巡检点名称。"}
  ],
  "conversationId": "后端首次返回的ID，首次可省略",
  "clientRequestId": "本条用户消息的请求ID"
}
```

成功返回 `message`、`conversationId`、`requestId`、`model`。前端本地会话 `id` 不替换，单独保存 `backendConversationId`。后端无服务端会话记录，conversationId 只用于关联；每次都必须提交需要的上下文。

后端只接受 user/assistant 历史，拒绝额外字段（包括 user_id、system 和客户端模型配置）；system prompt 仅由后端创建。阶段一新增只读 `get_recent_alarms` 工具，查询经过授权的 Spring 裂缝告警，仍不能操作设备或运行裂缝分割。未指定时间时后端查询最近 7 天，并先询问用户时间范围、再说明默认查询、最后给出真实结果。历史最多 20 条，单条及当前消息最多 4000 字符，合计最多 5000 字符。前端按同样上限选取最近历史，过滤 system、非文本、pending 和 error 消息。当前部署的上下文为 8192 tokens；字符数并不等于 token 数，超出模型限制时会明确提示缩短消息或新建对话。

未登录返回 401；输入校验或上游拒绝当前请求（例如上下文过长）422；上游连接失败 503；超时 504；上游认证失败或其他异常 502（上游忙碌 503）。错误位于 `detail`，含 `code`、`message`、`requestId`。上游 401 不转为 Weather 401，以免错误退出当前用户。服务端 HTTP 连接/读取超时分别为 3/100 秒，不自动重试。

## 本地存储与验证

保持版本 1 和原结构，按 `/api/v1/auth/me` 的用户 ID 与工作空间隔离：

`weather:agent:v1:user:<编码后的用户ID>:<traffic|inspection>`

保存会话、当前选择和独立草稿，只在当前浏览器内生效。无法确认身份时仅保留在内存中，损坏数据和配额不足仍使用原降级提示。

```bash
cd frontend
npm run build
```

后端协议与故障测试（先在后端环境安装原有 `requirements-test.txt`）：

```bash
cd backend/weather-api
python -m unittest discover -s tests -p 'test_inspection_agent*.py' -v
```

浏览器检查 `/agent/inspection` 的真实回答、多轮记忆、pending、错误后重试、刷新恢复、会话操作及隔离；检查 `/agent/traffic` 仍仅本地保存且不发起聊天请求。断开上游后应提示模型不可用，不应追加 assistant 消息。

阶段一 Tool Calling 实现、配置与真实联调状态见 [实验报告](../../../../docs/experiments/inspection-agent-phase1.md)。本阶段没有引入 RAG、多 Agent、真实上传或新的数据库表。以下记录为此前纯聊天阶段的验证历史。

本次验证：`npm run build`、Agent 模块严格 TypeScript 检查、12 项后端测试通过。浏览器经真实 Weather 鉴权和本地 vLLM 完成“你好”、连续追问记忆、pending 防重复发送、失败重试、会话操作与隔离、删除及身份切换后的迟到回复丢弃、v1 历史和中断请求恢复验证。Traffic 保持无模型请求。构建仍有原有的大包体积提示。

联调时 8002 被 LocateAnything 占用，因此 Weather 临时使用 18002，前端为 5173；项目默认端口配置未改动。停服场景通过测试后端连接不可达上游地址验证（真实连接拒绝、页面显示不可用、没有伪造回答），未关闭现有 vLLM。临时测试进程已退出。
