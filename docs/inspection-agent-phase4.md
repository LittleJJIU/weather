# Inspection Agent 阶段 4.1：独立意图识别

新增 `backend/weather-api/app/services/inspection_agent/intent_recognizer.py` 和
`intent_schemas.py`，参考 EchoMind 的 `EchoMind/core/intent_recognizer.py` 中的
语义识别、置信度检查和失败降级设计。此阶段不引入 Embedding、额外模型部署、意图缓存或路由。

## 调用与信任边界

```python
from app.services.inspection_agent.intent_recognizer import IntentRecognizer

# 必须先通过现有身份认证、会话归属校验取得 memory。
context = memory.get_context(user_id, conversation_id, question)
result = IntentRecognizer().recognize(
    question, context=context, request_id=request_id,
)
payload = result.dict()  # primary_intent、secondary_intents、confidence、entities、reason、recognition_source
```

这是供后续集成使用的示例；当前 `/chat` 不调用识别器。同步接口与现有 Qwen 调用方式一致。

- 只接受本轮服务端 `InspectionContext` 的历史与 `query_resolution`；普通 list/dict 不作为历史。
  最后一条消息必须与当前问题一致，否则丢弃上下文。Python 类型是内部调用约定，不替代身份认证。
- 摘要、画像和 system 参考资料不用于识别历史；用户和助手历史作为 JSON 数据提交，不能改变系统规则。
  查询条件仍由服务端解析器负责，助手回复不能生成条件。
- “危险的呢”继承服务端确认的时间，替换类型为 `DANGER`，不隐含另一个业务需求。
  历史缺失、话题切换、条件冲突时返回 `unknown` 和澄清原因。
- 在新模块内按独立子问题解析复合请求，区分图片裂缝分析和实时告警查询；不修改现有查询解析器。

## 模型与校验

复用 `inspection_llm._complete()` 的端点、模型配置、凭据、分词预算及 HTTP 错误处理。
只新增可选的 `response_format` 透传参数；原调用未传时请求体不变。
识别调用使用 `temperature=0.1`、JSON Schema 约束、最多 768 输出 token、连接/读取超时 3/20 秒，
不提供工具。不支持约束输出或其他模型故障时直接规则降级，不重试无约束输出。

严格拒绝未知意图、额外字段、重复 JSON 键、非有限/越界/字符串/布尔置信度、错误实体类型、
重复主辅意图、含 unknown 的复合意图、非法时间、Markdown 包装、额外文本及工具调用。
低置信度返回 `unknown`；服务端已经明确解析的条件追问可使用 `context` 来源。

实体采用固定 schema：`time_range`、`alarm_type`、设备/报告/文档 ID、位置和继承标记。
告警条件由服务端覆盖；模型 ID/位置必须在当前用户原文中出现。
进一步去除把“机器狗”“昨天”“上传的文件”“这张图片”等泛称当作 ID/地点的提示。
这些值仅是识别提示，不能作为可直接执行的工具参数。

识别来源为 `llm`、`rule_fallback`、`context`、`input_guard`。
规则降级按请求结构、动作与对象识别，保守处理否定、引用、假设和模糊输入，支持复合意图。
规则置信度固定为 0.65，是降级标记，不是统计校准后的成功概率。

## 权限与范围

识别器没有工具执行、数据库写入、设备控制或授权接口。`patrol_command` 仅表达请求类别，
`unknown` 需要澄清，不能派发到敏感默认操作。任何后续执行仍需现有身份、权限、会话归属、
工具白名单及参数校验。输入守卫只覆盖明确的越权/不支持操作表达，不是权限控制的替代品。

现有 `/chat` 主执行链、TTL、熔断、自动命名均未修改。

## 验证

在 `backend/weather-api` 下，使用项目 weather Python 环境：

```bash
PYTHONPATH=. python -m unittest discover -s tests -p 'test_inspection_intent.py' -v
PYTHONPATH=. python -m unittest discover -s tests -p 'test_inspection*.py'
```

新增测试涵盖九类意图、复合请求、实体检查、可信追问、伪造/过期历史、摘要与助手污染、
模糊输入、模型故障、非法输出、恶意输入、无业务 I/O，以及现有模型适配器的请求兼容性。
最终结果：新增测试 18 项全部通过（0.072 秒）；Inspection 全量回归 328 项全部通过（141.392 秒）。

真实端点分类记录见 [inspection-intent-live-probes.json](experiments/inspection-intent-live-probes.json)。
其中每条保留实际 `recognition_source`，规则降级和输入守卫结果不算作模型分类成功。
该小样本验证连接与行为，不代表完整准确率评测；测试中的图片/文件输入只有文本请求，未执行视觉或文件分析。

本次 12 条实测的主意图均符合预期：9 条来自 LLM、2 条规则降级、1 条输入守卫。
复合请求返回 `alarm_query + knowledge_query`；“危险的呢”返回 `alarm_query`，
实体为 `days=3`、`alarm_type=DANGER`、`inherited_time=true`，无附加意图。
两条降级的模型原始输出问题分别是：把“昨天”写入日期字段、把用户未提供的“未知”当作地点。
这些输出未通过校验，没有被当作可执行参数或授权。

## 阶段 4.2：业务 Agent 拆分

`execution.py` 是唯一的工具循环实现，两个业务 Agent 和原 `/chat` 兼容入口均调用它。
原 `orchestrator.run_agent()` 保留 `(content, model)`、HTTP 异常和来源收集器约定，
使用原提示词和完整工具集；当前不接入意图路由或多 Agent 协调器。

| 入口 | 职责 | 工具白名单 | 提示词 |
| --- | --- | --- | --- |
| `KnowledgeAgent` | 通用咨询、一般知识、可选 RAG、项目知识 | `search_inspection_knowledge` | `KNOWLEDGE_SYSTEM_PROMPT` |
| `InspectionAgent` | 实时告警、巡检业务查询 | `get_recent_alarms` | `INSPECTION_SYSTEM_PROMPT` |
| `orchestrator.run_agent` | 保持原 `/chat` 行为 | 原完整工具集 | 原 `SYSTEM_PROMPT` |

两个类位于 `app/services/inspection_agent/business_agents.py`：

```python
from app.services.inspection_agent.business_agents import KnowledgeAgent, InspectionAgent

# 上游先完成身份认证和会话归属检查；context 由现有 memory.get_context() 提供。
# 两个 Agent 复用同一服务端上下文，不自行加载、分叉或提交记忆。
result = KnowledgeAgent().run(context, request_id, user, token)
# 独立验证巡检业务时，显式选择 InspectionAgent，不通过协调器。
result = InspectionAgent().run(context, request_id, user, token)
```

统一的 `AgentResult` 在 `agent_schemas.py`，包含：

- `agent_name`：`knowledge_agent` / `inspection_agent`。
- `status`：`success`、`degraded`（出现工具失败但有合规回答）、`clarification`、
  `unsupported`（请求超出工具职责）、`failed`。
- `content`、`sources`、`error_code`、`model`。
- `evidence`：本次调用的 `knowledge_execution`、`alarm_query_succeeded` 和
  `tool_executions`，仅来自共享执行器实际审计；不从历史回复、模型自述或原 trace 推断。
  工具证据包含规范化参数、结果、实际执行及缓存标记，不包含用户令牌或原始工具参数文本。

业务 Agent 返回结构化失败；兼容入口继续抛出原 HTTP 异常，不把错误变成正常回复。
`sources` 仍只包含实际检索且通过原来源校验的公共文档元数据。

共享执行器复用 `complete_turn`、`TokenBudgetManager`、参数验证、来源收集和
`get_tool_runtime()` 进程共享实例；业务 Agent 不创建 TTL 缓存或熔断器，不清空其状态。
`complete_turn` 新增可选 `system_prompt`，未传时保持原行为；两层 token 预算均使用同一业务提示词。

安全约束：

- 工具清单只向模型展示分配的工具，Python 派发再次校验同一白名单；模型不能跨 Agent 调用。
- RAG 保持可选；NOT_SEARCHED、FOUND、EMPTY、FAILED 及逐次执行记录继续生效，FOUND 不等于资料支持结论。
  失败可以明确说明未核实项目事实，再提供一般知识；不能把失败当作无命中，不能虚构已检索。
- KnowledgeAgent 遇到实时告警请求返回 `unsupported`，不生成猜测数据，也不偷偷委托另一个 Agent。
- InspectionAgent 复用原查询继承、时间/类型验证、用户角色和当前用户凭据。
  每次调用重新验证实时查询成功；旧会话消息、旧工具结果和复用的 trace 均不算本次证据。
- 每次最多 3 次模型调用，第三次仍不得执行工具；校验、白名单或轮数拒绝不触发工具运行。
- 当前没有设备控制或巡检命令执行工具，不能通过业务 Agent 发起敏感操作。

验证命令：

```bash
PYTHONPATH=. python -m unittest discover -s tests -p 'test_inspection_business_agents.py' -v
PYTHONPATH=. python -m unittest discover -s tests -p 'test_inspection*.py'
```

新增测试对比兼容入口与拆分入口的回答、参数及证据，覆盖白名单、RAG 四状态、伪造来源、
实时查询失败、旧结果隔离、追问继承、角色/凭据、预算、最大轮数、跨入口缓存复用和熔断状态保留。
最终结果：新增业务 Agent 测试 25 项全部通过（0.990 秒），与预算回归合跑 41 项全部通过；
Inspection 全量回归 353 项全部通过（137.721 秒），包含阶段 4.1 意图测试及原 `/chat` 行为验证。

独立运行记录见 [inspection-business-agents-probes.json](experiments/inspection-business-agents-probes.json)：
实际调用现有 Qwen3-8B，工具处理器使用明确标记的合成结果，ToolRuntime 使用隔离的真实实现，
没有查询生产告警。KnowledgeAgent 的问候与一般知识回复均为 NOT_SEARCHED、无来源，符合可选 RAG 约定；
InspectionAgent 先实际执行合成告警处理器，再依据本次 `total=0` 回答，证据标记
`handler_executed=true`、`cached=false`、`alarm_query_succeeded=true`。合成数据不代表生产查询结果。

## 阶段 4.3：受限多 Agent 协调

`orchestrator.AgentOrchestrator.run()` 参考 EchoMind 的意图 → 路由 → 业务执行 → 结果整合流程，
继续调用阶段 4.2 的业务 Agent 和唯一共享执行器。`routing.py` 定义不可变 `RoutingDecision`：
主/辅 Agent、single/parallel/sequential/clarify/unsupported 模式、实时告警要求、依赖边、
尚未支持的意图、原因与置信度。

### 开关和 API 事务

`INSPECTION_MULTI_AGENT_ENABLED=false` 默认关闭；只有显式 `true` 才启用。
本次实现保持默认关闭，没有修改运行中的私有 `.env`。`/chat` 的旧 `run_agent()` 兼容入口继续可用。

新路径在原身份、会话归属、请求预留及重放检查之后进入协调器。
协调器在调用线程执行一次 `context_loader()`，复用 `memory.get_context()` 并释放 SQL 连接，
拒绝普通列表、浏览器 history 字典和与当前用户消息不匹配的上下文。
识别器及业务 Agent 共用一个服务端上下文快照，Agent 只读取、不加载或提交历史。
已审计的输入依赖通过额外的服务端任务数据传递，不使用另一个 Agent 的自然语言作为工具参数。

最终仍由 `/chat` 的原 `memory.commit_turn()` 保存一次用户消息与一次最终回复，
来源与最终回复一起保存；失败请求沿用 failed turn 契约，不保存编造的回复。
客户端幂等回放不重新加载上下文、不重新识别、不重新执行 Agent。
协调器对复合告警条件的服务端规范化结果交回现有解析状态保存，以支持下一轮类型/时间追问；
不保存模型生成的实体作为查询条件。

### 路由和业务安全

- 普通咨询/知识问题只执行 KnowledgeAgent；告警问题只执行 InspectionAgent。
- 明确的“告警数量 + 通用 SOP”独立只读子任务允许并行；“根据查询结果逐条建议”等依赖任务
  必须先查询并验证告警，再把实际工具数据交给 KnowledgeAgent。前置告警失败则跳过依赖任务。
- 服务端独立检查当前正向请求子句及可信 query_resolution；即便意图被误判为闲聊、知识或 UNKNOWN，
  明确的实时告警请求也必须执行 InspectionAgent 并取得本次真实成功结果。否定、视觉和方法咨询不能误当数据查询。
- 未接入的设备、文件、报告、视觉或巡检命令不会获得新增执行能力；UNKNOWN 需要澄清，明确越权输入拒绝执行。
- 协调器从本次执行 trace 重建证据，检查成功 handler、禁止使用告警缓存、验证规范化时间/类型和结果结构；
  Agent 自报成功、旧回复、旧工具消息或伪造 sources 不能充当证据。
- 告警数字、时间、类型及明细由已校验的实际工具结果确定性生成，保留 px/米与未知值契约。
  模型回复中的编造数量或夹带 SOP 不会改变这些事实。整合过程不额外调用模型。
- RAG 仍然可选。只有实际有效 Chunk 才能产生来源；知识失败可明确降级，失败状态仍保留。
  告警失败不能被知识成功掩盖；知识超时发生在告警已验证成功之后时，可保留真实告警并明确说明知识部分失败。

### 资源限制和私有 trace

默认单次请求最多 7 次模型尝试（识别 1 次 + 两个业务 Agent 各最多 3 次）、最多两个并行任务、
总截止时间 60 秒。服务端可通过 `OrchestrationLimits` 缩小预算；上限为 7 次、2 并发、180 秒。
每个 Agent 继续保留自身 3 轮限制，第三轮不能执行新工具。

`request_control.py` 把同一预算和截止时间显式传入各线程作用域；模型和工具启动前检查截止时间，
模型 HTTP 超时也限制到剩余时间。`scheduling.py` 使用进程共享的两个工作线程和有界许可，
不创建无界任务队列，不按请求创建线程池。协调器超时立即停止等待，关闭本次预算；
已经进入同步 HTTP/只读处理器的调用不能强制中断，仍占用有界工作槽直到返回，
其后不能启动新工具、生成可用迟到结果或写入用户记忆。
ToolRuntime、TTL 缓存、熔断器和现有记忆系统均复用，不清空状态。

私有结构化 trace 包含 `intent`、`routing`、`agent_execution`、`tool_execution`、`final_result`。
只记录枚举意图、路由、执行状态、缓存/真实执行标记及预算计数；
不记录用户消息、模型正文、原始工具参数/结果、令牌、密钥或异常正文。
进程内最多保留 64 个 trace，仅提供服务端诊断函数，没有普通用户 trace API，也不写入 ChatResponse。

### 验证与调用链记录

```bash
PYTHONPATH=.:tests python -m unittest test_inspection_routing test_inspection_multi_agent -v
PYTHONPATH=. python -m unittest discover -s tests -p 'test_inspection*.py'
```

新增测试覆盖单 Agent、并行、输入依赖、预算耗尽、有界并发和超时、迟到调用隔离、意图误判、
伪造成功/来源、RAG 降级、告警失败、引用来源、历史隔离、一次上下文加载、MySQL 单轮保存、
相同 clientRequestId 并发与回放、权限先行和默认关闭的新旧路径兼容性。
最终结果：新增路由/协作测试 37 项全部通过（6.116 秒）；Inspection 全量回归 390 项全部通过（148.424 秒）。

调用链与完整私有 trace 见 [inspection-orchestration-probes.json](experiments/inspection-orchestration-probes.json)。
记录分别标明实际 Qwen 调用、合成业务工具与故障注入；RAG 失败回放使用脚本模型输出和真实共享执行器/隔离 ToolRuntime。
这些结果验证编排行为，不表示查询了生产告警或完成生产部署验收。
