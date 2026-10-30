# Traffic 智能体接入与维护

Traffic 工作台通过 Weather 后端访问服务器模型。Inspection 工作台继续使用原有本地会话模式，本次没有接入第二模型或修改巡检后端。

## 配置与启动

沿用现有 Weather Python 环境和 `requests`、`python-dotenv`、Pydantic 1.x，无需安装 OpenAI SDK、LiteLLM、PyTorch 新版本或新的 Conda 环境。

在 `backend/weather-api/.env` 中填写个人配置。已有密钥不要覆盖，也不要复制到文档、前端或命令行参数。

```dotenv
LLM_ENABLED=true
LLM_BASE_URL=http://127.0.0.1:4000/v1
LLM_API_KEY=
LLM_MODEL=qwen3-vl-8b-thinking
LLM_TIMEOUT_SECONDS=300
LLM_MAX_TOKENS=4096
LLM_TOOLS_ENABLED=true
LLM_ALLOWED_ROLES=admin
```

`LLM_API_KEY` 必须在本机文件中填写真实值。地址以实际 SSH 隧道为准：当前本地接入使用 `4000`；如果隧道映射到 `14000`，改为 `http://127.0.0.1:14000/v1`。HTTP 仅允许回环地址，远端直连必须使用 HTTPS。

兼容已有的三项配置：没有 `LLM_ENABLED` 时，仅在 `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL` 均已填写时启用。显式 `LLM_ENABLED=false` 始终关闭功能；示例文件默认关闭。没有配置、配置错误或网关离线都不会影响原有服务启动。环境变量优先于 `.env`；修改连接配置后建议重启 Weather 后端。

仓库目前只定义了 `admin` 角色，因此默认只有管理员能使用 Traffic Agent。确有其他业务角色时，在 `LLM_ALLOWED_ROLES` 中以逗号分隔显式授权。当前权限为整个 Traffic 数据域的只读权限，尚无按设备、区域或租户授权的既有规则；加入这类业务规则时，应同时扩展可信工具上下文和查询过滤条件。

启动已有 SSH 隧道及服务器网关后，按原来的方法启动 Weather 和前端：

```powershell
conda activate weather
cd E:\system\weather\backend\weather-api
python run_server.py
```

```powershell
cd E:\system\weather\frontend
npm.cmd run dev
```

登录后访问 `/agent/traffic`。首次显示“已配置”只表示后端配置有效；成功完成问答后显示“已连接”。“重新检查服务”刷新身份和配置状态，不会向模型发送探测提示词。

## 接口与会话

- `GET /api/v1/agent/status`：需要 Weather Bearer Token，返回是否启用、模型名、工具开关、超时和输入长度上限，不返回密钥或上游地址。
- `POST /api/v1/agent/chat`：需要相同的登录身份和允许角色。仅接收 `workspace=traffic`、`clientRequestId`、可选 `conversationId`、`message`、可选 `history`。
- 单条消息最多 4000 字；历史最多 12 条、合计 16000 字，仅允许 `user` / `assistant` 文本。客户端不能指定系统提示、工具结果、模型、URL、SQL、用户身份或权限。
- 响应为 `conversationId`、`requestId`、`message`、`agentType`、`model`、`toolsUsed`、`latencyMs`、`truncated`、`warning`。不返回模型思考过程；不完整的最终文本带明确提示。
- 错误使用 `detail.code` 和 `detail.message`。用户未登录为 401、权限不足为 403；网关 401/403 转换为 502 `upstream_auth_error`，避免触发前端退出 Weather 登录。

会话及草稿仍按已验证的用户 ID 保存在浏览器明文存储。每次问答发送有限历史；后端不保存会话，`conversationId` 只是关联编号，不提供读取历史的权限。模型输出和客户端历史都不是可信权限来源。登录身份变化时清空内存状态并取消浏览器请求；迟到回复不会写入其他用户或被删除的会话。

失败后保留用户消息，可手动重试最新失败消息并复用 `clientRequestId`；没有自动重试。该编号用于关联与审计，本阶段不提供跨进程幂等缓存，网关已执行但客户端未收到结果时，手动重试可能再次消耗额度。

## 工具与扩展

后端统一注册四个只读工具：

- `list_traffic_devices`：最多 50 个设备的名称、类型、状态、位置和 AI 开关，不含 IP、视频地址或连接凭据。
- `get_traffic_events`：近 1 至 168 小时、最多 30 条事件，可按设备和级别过滤。只返回时间、标准事件分类、级别和状态；自由文本标题、描述、车牌、扩展元数据和证据路径不进入模型。
- `get_traffic_summary`：近 1 至 1440 分钟的采样数、车辆采样均值、速度均值、拥堵程度及最新采样时间。没有数据时返回空值；采样均值不能解释为累计过车量。
- `list_traffic_simulations`：最多 20 条已有仿真结果概要，不触发仿真，不读取媒体文件。

数据源是 Weather 业务数据的固定查询适配器，位于 `app/agent/tools/traffic.py`，使用现有 SQLAlchemy 模型。没有任意 SQL、任意 HTTP、文件路径或数据库执行工具。查询连接池独立，最多两个连接，连接超时 3 秒、读写超时 5 秒；不会占用原有业务连接池。应用只执行固定 SELECT；当前复用 Weather 数据库账号，没有另行变更数据库账号权限。

新工具按以下方式扩展：

1. 在 `app/agent/tools/` 中按业务域添加适配器和禁止额外字段的 Pydantic 参数模型。
2. 通过 `ToolRegistry.register(Tool(...))` 声明名称、说明、参数类型、所需权限及处理函数。名称必须唯一。
3. 根据后端已验证身份生成权限，不从模型参数或浏览器接收权限。需要资源范围时在每个查询中强制过滤。
4. 处理函数仅返回必要字段，限制查询时间、数量和输出大小，并补充越权、参数注入及脱敏测试。

每个请求最多两轮工具调用、合计四次调用；工具结果最多 24KB。`LLM_TOOLS_ENABLED=false` 可切换为普通文本问答。需要工具的服务端必须实际支持 OpenAI `tool_calls`；调整 vLLM 参数后应重新验证，不通过自由文本猜测工具调用。

## 资源、日志与兼容性

模型与工具编排使用独立的两个工作线程；每个用户同时最多一个请求，每进程每用户每分钟最多 10 次。多进程部署时此限制按进程生效，统一额度应由 LiteLLM/网关控制。连接和每轮调用共享本次请求的时间预算，上限 300 秒；前端单独使用后端预算加 10 秒，其他接口仍保留原有超时。

客户端取消不会中断已经发送到上游的推理或正在进行的数据库请求，后端仍保留工作名额直到调用完成或超时，避免取消请求绕过并发限制。

工具及请求审计通过现有 Uvicorn 日志输出用户 ID、请求编号、注册工具名、结果码和耗时；不记录 Key、用户问题、历史、工具参数、业务结果或原始异常。网关端的日志策略独立管理。

Qwen Thinking 的思考和最终文本共享输出预算，默认 `LLM_MAX_TOKENS=4096`。可在现有配置中调整到 128–8192，无需升级环境。只有思考、没有最终文本时返回预算不足错误；已有部分最终回答时保留文本，并以 `truncated=true` 和 `warning` 标明不完整，前端刷新后仍保留此提示。被截断的工具请求始终不执行。不进行自动重试，也不把思考过程当作最终回答。

## 短时验证

在 `backend/weather-api` 执行以下测试，不启动完整应用、数据库迁移、视频采集或 YOLO：

```powershell
python -B -m unittest discover -s tests -p "test_llm_client.py" -v
python -B -m unittest discover -s tests -p "test_agent*.py" -v
```

测试使用标准库 unittest、临时 SQLite 和 ASGI 调用，不依赖尚未安装的 httpx/pytest。保持现有 `requirements-test.txt` 的兼容范围，勿为新 SDK 连带升级 FastAPI/Pydantic。

在 `frontend` 执行：

```powershell
npm.cmd run test:agent
npm.cmd run build
```

前端逻辑测试使用 Node 自带测试工具和 Vite 已有的 esbuild，不引入新依赖。

使用真实后端 `.env` 做合成短请求验证（会消耗少量模型额度，不访问业务数据库）：

```powershell
python -B -m scripts.maintenance.check_llm --tools --timeout 30
```

输出只包含模型名和文本/工具往返是否成功，不打印密钥、提示词或模型原文。默认先验证普通问答；`--tools` 再验证“工具请求 → 合成结果 → 最终回答”。单个阶段超时为 5–60 秒。业务数据联调仍需要本机 Weather MySQL 可用及相应表存在。
