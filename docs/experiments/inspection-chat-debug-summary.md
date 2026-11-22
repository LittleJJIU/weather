# 管理员 ChatResponse 调试摘要实验

日期：2026-11-22。分支：`feat/inspection-agent-intent`。

本次仅为新执行的管理员聊天请求增加 HTTP `debug` 摘要，不新增 Trace API、持久化、Monitor 或前端页面。

## 实现与边界

- `backend/weather-api/app/services/inspection_agent/chat_debug.py`：独立的 `build_debug_summary(outcome)` 纯数据转换函数及 Pydantic 模型。Agent、状态、工具、执行模式、知识状态、Composer 模式均使用枚举白名单；错误码限制为最多 64 字符的小写标识符，异常内容替换为固定错误码。
- `backend/weather-api/app/api/v1/inspection_agent.py`：ChatResponse 新增可选 `debug`；先以原业务字典调用 `memory.commit_turn()`，之后在新的响应字典中附加摘要，避免缓存或持久化层保留的原对象被修改。
- `backend/weather-api/.env.example`：新增默认关闭的 `INSPECTION_CHAT_DEBUG_SUMMARY_ENABLED=false`。没有修改实际 `.env` 或生产配置。
- `backend/weather-api/tests/test_inspection_chat_debug.py`：18 项独立测试。
- 本文件：验证范围、响应样例及后续工作。

`primary_agent`、`supporting_agents`、`execution_mode` 来自 routing；`agent_statuses` 来自 AgentResult 和 agent_execution 事件（包括 skipped）；`tool_executions` 只投影现有 tool_execution 事件的六个字段；`tools_used` 仅含 Handler 实际执行，或 success=true 的有效缓存命中，去重保序。Handler 执行失败仍属于实际使用，但 success=false；仅请求或被拒绝且未执行的工具不进入 tools_used。

`knowledge_state` 只读 KnowledgeAgent 的 knowledge_execution.state；无检索证据为 NOT_SEARCHED，无知识任务为 null；不根据答复文字或 sources 推断。FOUND、EMPTY、FAILED、NOT_SEARCHED 均有测试。`composer_mode` 来自 OrchestrationResult。

没有返回原始 Trace、原始问题、Prompt、模型内部响应、工具参数、业务数据、Chunk 正文、Token 或附件内容。没有修改编排器事件采集、ToolRuntime、AgentProfile、工具白名单、IntentRecognizer、CollaborationResolver、Composer、RAG 或 SegMAN。

## 如何查看及权限验证

部署者在测试环境显式设置 `INSPECTION_CHAT_DEBUG_SUMMARY_ENABLED=true` 后重启该后端，以数据库角色为 admin 的账号正常发送新请求，在浏览器 Network → `/api/v1/agent/inspection/chat` → Response 查看 debug。无需也不接受客户端 debug 参数。默认关闭时保持原响应格式，不返回 debug:null。

沿用 inspection_identity → get_current_user，从数据库重新读取当前用户及角色；不信任请求体或 JWT 的角色声明。测试覆盖：管理员+开启有摘要；管理员+关闭/缺省/非 true 无摘要；普通用户+开启无摘要；匿名 401；请求体伪造 role/user_id/debug 为 422；普通用户 JWT 声称 admin 仍无摘要；管理员数据库角色撤销后，原 JWT 的新请求也无摘要。

**调试摘要仅对新执行的管理员请求可用；历史回放不保证包含调试数据。** 当前实现回放直接返回原业务回执，不重新识别意图、不重新编排、不调用业务工具；权限撤销后也不能通过回放取回旧摘要。

## 回执隔离、异常与兼容

测试检查实际 SQL InspectionTurn.response、Redis receipts 哈希中的 response 和历史会话消息均无 debug；Redis 命中回放和清除 Redis 后的 SQL 回放均不再次执行 Agent。长期记忆继续读取业务会话，调试数据未进入其输入。

SQL 使用临时文件 SQLite，Redis 使用 fakeredis/Lua，均与生产数据隔离。真实 MySQL 随机测试库预检未通过（无法连接或创建独立测试库），故真实 MySQL 联调未运行，未写业务数据库。不能将 SQLite 验证报告为真实 MySQL 已通过；MySQL 写入边界与 SQLite 共用现有 ConversationRepository.commit 路径，本次未改持久化逻辑。

routing disabled 时只执行旧路径，不返回 debug；摘要生成异常被捕获，已成功业务请求仍为 HTTP 200、回执仍 completed；失败聊天保持现有错误状态（测试 timeout 为 504），不附加摘要。被选中但未执行的 Agent 不标成功；工具失败、缓存、Agent 部分失败、Composer fallback 均按证据展示。

## 本地验证

新增 18 项：10.163 秒，0 failure、0 error。A–D 使用真实编排器/执行循环与隔离 ToolRuntime，模型和业务 Handler 为 mock；E–F 使用真实认证、临时 SQLite 和 fakeredis；G 包括真实 ToolRuntime 缓存命中、真实编排工具失败及 Agent 部分失败，另有 API/纯投影故障注入测试。

相关会话、记忆、多 Agent、调试回归 93 项：86.482 秒，0 failure、0 error（该次回归含当时 17 项新测试；后来新增的真实缓存测试另行通过，最终独立文件共 18 项通过）。测试中预期故障注入会输出 Redis 不可用/摘要不可用日志；测试框架存在 AnyIO ResourceWarning，未造成失败。首次运行旧会话测试时未关闭多 Agent 开关，测试未能使用其旧路径 mock；已中止并按旧测试约定设置开关后运行，以上为修正后的结果。

```bash
cd backend/weather-api
PYTHONPATH=.:tests python -m unittest test_inspection_chat_debug
INSPECTION_MULTI_AGENT_ENABLED=false PYTHONPATH=.:tests python -m unittest \
  test_inspection_conversations test_inspection_memory \
  test_inspection_multi_agent test_inspection_chat_debug
```

摘要转换没有新增任何模型或工具调用，只读取既有 outcome。所有 live 验证调用都是本次验证发起的请求，不是新增产品执行步骤。

## 实际测试响应样例

以下 JSON 来自测试运行输出；mock 告警数量不代表现场业务数据。A–D/G 摘要是实际编排结果的投影，HTTP 认证与回执隔离另由 API 测试验证。复合任务的 Composer 被测试替身固定为 fallback，用于验证如实展示该模式。

### A：普通聊天

```json
{
  "primary_agent": "general_agent",
  "supporting_agents": [],
  "execution_mode": "single",
  "agent_statuses": {
    "general_agent": "success"
  },
  "tools_used": [],
  "tool_executions": [],
  "composer_mode": "single",
  "knowledge_state": null
}
```

### B：单知识问题，未检索

```json
{
  "primary_agent": "knowledge_agent",
  "supporting_agents": [],
  "execution_mode": "single",
  "agent_statuses": {
    "knowledge_agent": "success"
  },
  "tools_used": [],
  "tool_executions": [],
  "composer_mode": "single",
  "knowledge_state": "NOT_SEARCHED"
}
```

### C：实时告警查询（mock Handler）

```json
{
  "primary_agent": "inspection_agent",
  "supporting_agents": [],
  "execution_mode": "single",
  "agent_statuses": {
    "inspection_agent": "success"
  },
  "tools_used": [
    "get_recent_alarms"
  ],
  "tool_executions": [
    {
      "agent_name": "inspection_agent",
      "tool_name": "get_recent_alarms",
      "success": true,
      "handler_executed": true,
      "cached": false,
      "error_code": ""
    }
  ],
  "composer_mode": "single",
  "knowledge_state": null
}
```

### D：告警+SOP，实际调用知识工具

```json
{
  "primary_agent": "inspection_agent",
  "supporting_agents": [
    "knowledge_agent"
  ],
  "execution_mode": "sequential",
  "agent_statuses": {
    "inspection_agent": "success",
    "knowledge_agent": "success"
  },
  "tools_used": [
    "get_recent_alarms",
    "search_inspection_knowledge"
  ],
  "tool_executions": [
    {
      "agent_name": "inspection_agent",
      "tool_name": "get_recent_alarms",
      "success": true,
      "handler_executed": true,
      "cached": false,
      "error_code": ""
    },
    {
      "agent_name": "knowledge_agent",
      "tool_name": "search_inspection_knowledge",
      "success": true,
      "handler_executed": true,
      "cached": false,
      "error_code": ""
    }
  ],
  "composer_mode": "fallback",
  "knowledge_state": "FOUND"
}
```

### D：同一复合任务，知识 Agent 未调用 RAG

```json
{
  "primary_agent": "inspection_agent",
  "supporting_agents": [
    "knowledge_agent"
  ],
  "execution_mode": "sequential",
  "agent_statuses": {
    "inspection_agent": "success",
    "knowledge_agent": "success"
  },
  "tools_used": [
    "get_recent_alarms"
  ],
  "tool_executions": [
    {
      "agent_name": "inspection_agent",
      "tool_name": "get_recent_alarms",
      "success": true,
      "handler_executed": true,
      "cached": false,
      "error_code": ""
    }
  ],
  "composer_mode": "fallback",
  "knowledge_state": "NOT_SEARCHED"
}
```

### G：工具失败与 Agent 部分失败（真实编排）

```json
{
  "primary_agent": "inspection_agent",
  "supporting_agents": [
    "knowledge_agent"
  ],
  "execution_mode": "parallel",
  "agent_statuses": {
    "inspection_agent": "failed",
    "knowledge_agent": "success"
  },
  "tools_used": [
    "get_recent_alarms",
    "search_inspection_knowledge"
  ],
  "tool_executions": [
    {
      "agent_name": "inspection_agent",
      "tool_name": "get_recent_alarms",
      "success": false,
      "handler_executed": true,
      "cached": false,
      "error_code": "alarm_timeout"
    },
    {
      "agent_name": "knowledge_agent",
      "tool_name": "search_inspection_knowledge",
      "success": true,
      "handler_executed": true,
      "cached": false,
      "error_code": ""
    }
  ],
  "composer_mode": "fallback",
  "knowledge_state": "FOUND"
}
```

### G：有效缓存命中（真实 ToolRuntime）

```json
{
  "primary_agent": "knowledge_agent",
  "supporting_agents": [],
  "execution_mode": "single",
  "agent_statuses": {
    "knowledge_agent": "success"
  },
  "tools_used": [
    "search_inspection_knowledge"
  ],
  "tool_executions": [
    {
      "agent_name": "knowledge_agent",
      "tool_name": "search_inspection_knowledge",
      "success": true,
      "handler_executed": false,
      "cached": true,
      "error_code": ""
    }
  ],
  "composer_mode": "single",
  "knowledge_state": "FOUND"
}
```

### E/F/G：HTTP 行为样例

| 场景 | 实际验证结果 |
| --- | --- |
| admin + 开关开启，新执行 | HTTP 200，有 debug |
| admin + 开关关闭、普通用户 + 开关开启 | HTTP 200，无 debug，原业务字段保持 |
| 普通用户请求体伪造 role/user_id/debug | HTTP 422，无 debug |
| 普通用户 JWT 伪造 admin | HTTP 200，无 debug |
| 未认证 | HTTP 401，无 debug，不执行 Agent |
| Redis 回放、SQL 回放、角色撤销后回放 | HTTP 200，无 debug，不重复执行 Agent |
| routing disabled | HTTP 200，无 debug，只执行旧路径 |
| 摘要生成异常 | HTTP 200，无 debug，成功回执保持 completed |
| 编排失败 timeout | HTTP 504，无 debug，保持原错误行为 |

故障及缓存组合的 API 实际响应（由固定的服务端 OrchestrationResult 测试替身提供）：

```json
{
  "message": "业务回答",
  "conversationId": "d564a6d0-d308-59e1-a4b7-0af547f88aab",
  "requestId": "709fa54f1cb79985",
  "model": "mock-qwen",
  "sources": [],
  "debug": {
    "primary_agent": "inspection_agent",
    "supporting_agents": [
      "knowledge_agent"
    ],
    "execution_mode": "sequential",
    "agent_statuses": {
      "inspection_agent": "failed",
      "knowledge_agent": "success"
    },
    "tools_used": [
      "get_recent_alarms",
      "search_inspection_knowledge"
    ],
    "tool_executions": [
      {
        "agent_name": "inspection_agent",
        "tool_name": "get_recent_alarms",
        "success": false,
        "handler_executed": true,
        "cached": false,
        "error_code": "alarm_timeout"
      },
      {
        "agent_name": "knowledge_agent",
        "tool_name": "search_inspection_knowledge",
        "success": true,
        "handler_executed": false,
        "cached": true,
        "error_code": ""
      }
    ],
    "composer_mode": "fallback",
    "knowledge_state": "FOUND"
  }
}
```

## 真实 Qwen 补充验证

隔离 TestClient + SQLite + fakeredis，真实 Qwen；临时 admin 账号通过真实认证，未创建生产会话，未修改服务器配置。输入“你好。”，耗时 9.041 秒，HTTP 200。SQL 和 Redis 回执均无 debug。只验证普通聊天；没有宣称真实告警服务或真实复合 SOP 请求已验收。

```json
{
  "message": "你好！有什么我可以帮助你的吗？",
  "conversationId": "f03721ec-d118-5bfe-889f-53a8cc38890f",
  "requestId": "isolated-qwen-debug-summary",
  "model": "inspection-qwen3-8b",
  "sources": [],
  "debug": {
    "primary_agent": "general_agent",
    "supporting_agents": [],
    "execution_mode": "single",
    "agent_statuses": {
      "general_agent": "success"
    },
    "tools_used": [],
    "tool_executions": [],
    "composer_mode": "single",
    "knowledge_state": null
  }
}
```

临时原始验证产物位于 `.runtime/qa/inspection-chat-debug/`（不提交）：mock-samples.json、mock-test-result.json、live-qwen.json、mysql-verification.json。此目录是本地测试结果，不是运行时 Trace 存储。

## 后续 Trace / Monitor 阶段

按 requestId 的持久化查询、历史执行检索、保留期限、多进程关联、管理员查询接口与监控页面均留待后续单独设计。本次不提供 Trace API，不保存调试摘要，不修改 main，不启用生产调试开关。
