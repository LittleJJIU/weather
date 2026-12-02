# Weather：Multi-Agent 架构重构与确定性任务编排报告

交付日期：2026-11-26。分支：`feat/inspection-agent-intent`。改造已在本地实施，未 push、未合并远程分支。

## 1. 实际起点与提交

实际起点为 `68b8ed7f744575e7f9b5cbde828555f82cc3d844`，开始时工作区干净，与用户参考提交一致，保留此前统一结构化业务事实协议。

| 本地提交 | 内容 |
| --- | --- |
| `fcb59fc` | 不可变任务、计划与 TaskResult |
| `e2a781c` | 任务工具证据与业务事实身份解耦 |
| `17f17a6` | TechnicalAgent、Task 调度、规划、知识依赖与确定性处理主体接入 |
| `3df7e0b` | 完成兼容入口、来源/数值保护、超时边界、诊断和测试迁移 |
| `b9fe110` | 普通用户认证 API 夹具迁移并验证 Technical 无模型调用 |

阶段三至五共享的接口一起接入，没有将每个逻辑阶段机械拆成独立提交；阶段测试与最终完整回归见下文。

## 2. 修改与新增文件

核心入口为 `backend/weather-api/app/services/inspection_agent/`。正式实现及测试文件清单如下，`A` 为新增，`M` 为修改：

```text
M	backend/weather-api/app/api/v1/inspection_agent.py
M	backend/weather-api/app/services/inspection_agent/agent_profile.py
M	backend/weather-api/app/services/inspection_agent/agent_request_context.py
M	backend/weather-api/app/services/inspection_agent/agent_schemas.py
M	backend/weather-api/app/services/inspection_agent/answer_evidence.py
M	backend/weather-api/app/services/inspection_agent/business_agents.py
M	backend/weather-api/app/services/inspection_agent/chat_debug.py
M	backend/weather-api/app/services/inspection_agent/collaboration_resolver.py
M	backend/weather-api/app/services/inspection_agent/execution.py
A	backend/weather-api/app/services/inspection_agent/execution_plan.py
A	backend/weather-api/app/services/inspection_agent/execution_planner.py
M	backend/weather-api/app/services/inspection_agent/intent_recognizer.py
M	backend/weather-api/app/services/inspection_agent/intent_schemas.py
M	backend/weather-api/app/services/inspection_agent/knowledge_diagnostics.py
M	backend/weather-api/app/services/inspection_agent/orchestrator.py
M	backend/weather-api/app/services/inspection_agent/prompts.py
M	backend/weather-api/app/services/inspection_agent/request_timing.py
M	backend/weather-api/app/services/inspection_agent/response_composer.py
M	backend/weather-api/app/services/inspection_agent/routing.py
A	backend/weather-api/app/services/inspection_agent/task_audit.py
M	backend/weather-api/app/services/inspection_agent/task_context.py
A	backend/weather-api/app/services/inspection_agent/technical_executor.py
M	backend/weather-api/scripts/evaluation/evaluate_inspection_routes.py
A	backend/weather-api/scripts/evaluation/verify_task_orchestration.py
A	backend/weather-api/scripts/evaluation/verify_task_services.py
M	backend/weather-api/tests/data/inspection_phase5_routes.json
M	backend/weather-api/tests/inspection_phase5_fixtures.py
M	backend/weather-api/tests/test_inspection_agent.py
M	backend/weather-api/tests/test_inspection_agent_citations.py
M	backend/weather-api/tests/test_inspection_agent_followups.py
M	backend/weather-api/tests/test_inspection_agent_rag_tool.py
M	backend/weather-api/tests/test_inspection_agent_tools.py
M	backend/weather-api/tests/test_inspection_autonomous_answers.py
M	backend/weather-api/tests/test_inspection_business_agents.py
M	backend/weather-api/tests/test_inspection_chat_debug.py
M	backend/weather-api/tests/test_inspection_conversations.py
A	backend/weather-api/tests/test_inspection_execution_plan.py
M	backend/weather-api/tests/test_inspection_greeting_fastpath.py
M	backend/weather-api/tests/test_inspection_intent.py
M	backend/weather-api/tests/test_inspection_memory.py
M	backend/weather-api/tests/test_inspection_multi_agent.py
M	backend/weather-api/tests/test_inspection_optional_rag.py
M	backend/weather-api/tests/test_inspection_perception.py
M	backend/weather-api/tests/test_inspection_perception_report.py
M	backend/weather-api/tests/test_inspection_phase5.py
M	backend/weather-api/tests/test_inspection_phase6.py
M	backend/weather-api/tests/test_inspection_response_quality.py
M	backend/weather-api/tests/test_inspection_routing.py
M	backend/weather-api/tests/test_inspection_supplement.py
M	backend/weather-api/tests/test_inspection_task_continuation.py
A	backend/weather-api/tests/test_inspection_task_execution.py
A	backend/weather-api/tests/test_inspection_technical_audit.py
M	backend/weather-api/tests/test_inspection_timing.py
M	backend/weather-api/tests/test_inspection_tool_runtime.py
M	backend/weather-api/tests/test_inspection_users.py
M	backend/weather-api/tests/tool_runtime_fixtures.py
```

另交付本文及 `docs/experiments/task-orchestration/` 中的验证记录。前端没有封闭的旧 Agent 标签映射需要替换，主要业务界面保持现状。

## 3. 新架构

```mermaid
flowchart TD
    U[用户请求与服务端会话/授权附件] --> C[Coordinator / AgentOrchestrator]
    C --> I[IntentRecognizer：复用一次语义识别]
    I --> P[ExecutionPlanner：参数、白名单、依赖、有限条件]
    P --> D[不可变 ExecutionPlan / task_id DAG]
    D --> S[既有受限 Scheduler：最多并发 2]
    S --> T[TechnicalAgent：0 次模型调用]
    S --> K[KnowledgeAgent：可选既有 RAG 循环]
    S --> G[GeneralAgent]
    T --> R[既有 ToolRuntime]
    R --> A[告警查询]
    R --> V[单图 SegMAN]
    A --> Q[任务运行时回执审计]
    V --> Q
    Q --> F[alarm_result / segmentation_result]
    F -->|只向有依赖的任务传递| K
    F --> E[EvidenceLedger]
    K --> E
    G --> E
    E --> O[ResponseComposer.process：确定性校验与渲染]
    O -->|明确综合且至少两份有效自然文本| L[可选一次 synthesis]
    O --> Z[最终回答]
    L -->|失败返回已审计确定性结果| Z
```

## 4. 正式 Agent 注册表

正式注册表仅包含 `technical_agent`、`knowledge_agent`、`general_agent`。`alarm_query` 与 `perception_query` 共同映射到 TechnicalAgent，但生成两个不同任务。Coordinator 是统一协调入口的别名，不新增模型循环。

InspectionAgent / PerceptionAgent 及 `LEGACY_REGISTRY`、`run_legacy_agent()` 仅作为显式旧调用适配器保留。正常路由和 HTTP 的非 Multi-Agent 元组兼容入口都使用新任务引擎。诊断枚举与历史回执仍允许旧名称，便于升级前数据读取。

## 5. ExecutionPlan 与 TaskResult

- `ExecutionTask` 为 frozen dataclass：服务端 UUID `task_id`，Agent、任务类型、工具、参数、依赖 ID、所需事实类型、有限条件、任务来源。
- 参数以递归不可变 `FrozenMapping` / tuple 存储，拒绝非有限数值、不支持的值和非字符串键，防止调用方原字典或其他任务修改。
- `ExecutionPlan` 最多 8 个任务，验证重复 ID、重复任务、缺失依赖、自依赖、环、所需事实生产者及条件类型；每种业务任务每轮最多一个实例。
- `TaskResult` 在原 AgentResult 上增加任务 ID/类型，evidence 深冻结，sources 转 tuple。`as_agent()` 仅为旧契约提供脱离原对象的可变投影。
- Technical 成功结果允许空 content，可信数据在 evidence 中，无占位自然语言、无伪造模型 final。
- HTTP 和模型 JSON 不直接构造 ExecutionPlan。语义输出只提供经过严格校验的枚举和布尔字段，由 Python 创建计划。

## 6. Task 调度与依赖

`completed`、worker trace、future、receipt、耗时均以 task_id 为键。同一个 TechnicalAgent 的告警和分割不会相互覆盖。旧 RoutingDecision 只投影唯一 Agent 名称，ExecutionPlan 才是执行依据。

独立任务按限额并行，最大并发为 1 时顺序执行；依赖任务等到指定前置 ID 的结果完成并通过审计，且确实具有 required_fact_types，才提交。失败前置产生 `dependency_failed`，不会使用同名 Agent 另一任务的成功证据替代。独立知识任务可在业务失败后保留回答。

`alarm_nonempty` 是服务端有限条件：本轮查询成功且 total > 0。空查询仍成功，仅跳过条件知识任务。多组独立告警条件不能用单实例协议表达时返回澄清。

继续使用既有 Scheduler、线程池、Semaphore、RequestControl、工具运行时；TechnicalAgent 不向编排线程池嵌套提交。可选 synthesis 在协调器层受限提交，保留全局截止时间。超时/取消后不提交新任务，保留已完成且审计通过的结果，晚到工作不能修改返回的结果和冻结计时。既有在途同步工具仍可能结束于截止时间之后，这不等于继续调度或接受其晚到结果。

## 7. TechnicalAgent 执行链路

```text
ExecutionTask → InputContract → 任务/工具白名单 → validate_arguments
→ 原 ToolRuntime.execute → validate_result → runtime receipt 审计
→ OutputContract(task) → TaskResult
```

映射封闭为 `alarm_query → get_recent_alarms`、`perception_query → segment_crack_image`。每个任务只有对应工具，不能调 RAG 或跨任务工具。

告警从 QueryResolution 绑定时间、类型、默认窗口、继承条件，用户明确 limit 经校验后采用。分割只绑定本轮已授权单张原图 ID，拒绝历史 ID 参数、自由路径/URL、多图或缺图，不自动分割视频或保存告警。实际认证、角色权限、附件访问、缓存、熔断及工具级超时继续由原实现执行。

## 8. 可信事实与身份解耦

新事实由已验证工具决定：`get_recent_alarms → alarm_result`，`segment_crack_image → segmentation_result`；Knowledge 来源继续来自真实检索执行或合法缓存。业务事实保留 producer、task_id、tool_name、fact_type 和完整既有业务契约。

TechnicalReceipt 必须来自本轮运行时，匹配任务 ID、工具和参数；成功业务必须实际执行且不可由缓存替代。审计重新验证返回值、当前查询范围/类型/分页及当前图片，复制运行时结果隔离后续修改。模型声明的 fact_type、伪造 final 或 TaskResult 不能替代回执。

Ledger 与权威渲染按工具/事实命名空间工作。状态按任务及对应事实类型处理，绝不以 `technical_agent=success` 放行其全部业务。旧 Agent 名称仅用于读取旧审计结果的兼容回退。

17 个固定 FactDescriptor、fact_values、facts_to_show、comparisons、fact_refs、source_refs、NumericFacts 和事实身份去重保留；没有 `technical_result`。没有修改 NumericFacts 核心计算、告警 SQL/业务适配器、SegMAN 算法、RAG 底层 Rewrite/Rerank/Chroma、Redis/MySQL 会话、认证或附件权限实现。

## 9. KnowledgeAgent 数据流

新增严格语义字段：analysis_required、knowledge_requirement、knowledge_dependencies（可同时依赖两种业务事实）、knowledge_condition、requested_calculations、synthesis_required。禁止自由表达式、动态工具名和任意条件。

依赖关系由服务端创建。知识任务只接收对应已审计前置结果的最小白名单摘要及可展示事实目录，不接收完整运行时 trace、内部异常或认证凭证。告警正文、附件片段和 Chunk 仍是不可信资料。独立知识任务没有平行业务事实的引用权限。

知识任务保留原工具循环、可选检索及 FOUND / EMPTY / FAILED / NOT_SEARCHED 状态。在同一次最终生成中可以返回原自然语言，或受限 JSON（summary、sections、missing_parts，以及事实/比较/来源引用），不增加专门提取调用。Prompt 要求直接组织解释和建议，由服务端展示业务指标及计算；正式 SOP 仍需真实且内容支持的已批准来源。

## 10. Composer 模式

所有正常业务回答通过 `ResponseComposer.process()` 的确定性处理：权威告警与检测字段、补充计算、语义事实去重、来源去重、来源审批和数值/类别/未执行操作保护、限制与失败展示。

纯告警、纯检测、双业务、单知识、单通用、Technical + 单份 Knowledge 默认均为 deterministic，无 Composer LLM。确定性宽度差由规划器选择既有指标，服务端计算。知识 JSON 的自由正文不能夹带业务数值，事实请求只允许已存在固定键；自然语言兼容路径继续使用原事实验证并移除已核实的重复字段。任何错误建议整份拒绝，不删除错误片段后假称通过。

只有 plan 明确 synthesis 且至少两份有效自然语言输出时，才调用既有 Composer 一次；Technical 结果不计文本数量。单回答无 refine。超时、非法 JSON、错误来源或事实、预算耗尽时保留确定性结果，未经验证模型文本不返回。

## 11. 旧逻辑与兼容

正常路径移除了以 Agent 名称作为任务键、两个业务 Agent 的模型工具循环、按多 Agent 数量自动 synthesis、单 Agent 跳过事实保护的处理。保留 RoutingDecision、AgentResult 投影、旧回执 v1 及 tuple API，非 Multi-Agent API 也会保存新任务状态和服务端 QueryResolution。

旧工具模型协议断言保留在明确调用 `run_legacy_agent` 的测试适配器中，未删除安全断言。事务/回放测试显式隔离 rollout 环境，实际任务 API 测试单独开启新入口。前端接口与管理员诊断授权不变。

## 12. 阶段与定向测试

| 检查 | 实际结果 |
| --- | --- |
| 不可变计划与 TaskResult 初期 | 6 项通过，0.002 s |
| 工具事实解耦阶段 | 48 项通过，0.823 s |
| 确定性 Technical / Task 执行初期 | 15 项通过，5.690 s |
| 规划/事实/组合协议阶段 | 49 项通过，6.427 s |
| API 兼容迁移（认证、错误、回放、旧工具协议） | 91 项通过，18.158 s |
| 最终任务/回执/计划与幂等定向检查 | 34 项通过，8.216 s |
| 最终规划、计时、Task、运行时回执、结构化事实协议 | 95 项通过，12.952 s |
| 普通用户认证/只读告警 API | 14 项通过，24.829 s |

新增真实屏障并行测试、串行限额、双前置依赖次序、条件跳过、同 Agent 部分成功/超时、伪造回执、缓存替代拒绝、当前图片绑定、无模型接口调用及非 Multi-Agent 任务入口检查。原协议、来源审批、权限和数值真实性测试继续运行。迁移过程曾有旧架构预期失败，已修正测试定位或实际实现问题；没有对无关路径/机器人测试新增跳过条件。

## 13. 完整后端回归

最终完整后端执行 **922 项：919 项通过、2 项失败、1 项跳过，耗时 258.780 秒**。新增 33 项任务与审计测试；对照参考基线，没有新增未通过的业务测试。结果摘要见 [validation.json](experiments/task-orchestration/validation.json)。

| 未通过/跳过项目 | 实际结果 | 本轮处理 |
| --- | --- | --- |
| `test_evidence_tracking.TrackingTests.test_external_and_traversal_paths_cannot_resolve` | `/datasets/events/C:/secret` 未抛出预期 ValueError | 与参考基线相同，未修改无关路径模块及断言 |
| `test_robot_video.RobotVideoTest.test_tcp_jpeg_worker_decodes_length_prefixed_frames` | stop 后 worker.process.is_alive() 仍为真 | 与参考基线相同，未修改无关视频模块及断言 |
| 真实 MySQL SELECT FOR UPDATE 并发锁测试 | 原有 opt-in 环境条件不满足，保持既有跳过 | 未新增跳过条件；本轮 SELECT 1 探测不替代真实锁语义验证 |

中间完整回归曾有 20 个失败；兼容实现与测试迁移后复跑剩 3 个，其中普通用户 API 夹具仍指向旧模型入口。更新该夹具并独立通过 14 项后，重新运行了上述完整 922 项，最终仅剩两个已有失败。

使用与参考报告一致的隔离命令，需在 `backend/weather-api` 使用 weather Conda 环境：

```bash
SECRET_KEY=inspection-rag-isolated-test-only-secret \
INSPECTION_MULTI_AGENT_ENABLED=false \
INSPECTION_CHAT_DEBUG_SUMMARY_ENABLED=false \
PYTHONPATH=.:tests python -m unittest discover -s tests -p 'test_*.py' -v
```

需要新路由/管理员调试的测试在自身用例中明确开启。首次未隔离 rollout 的迁移盘点曾被中止，不能作为完整回归通过依据。参考基线为 889 项、886 通过、2 失败、1 跳过；当前结果与该基线对照见最终验证记录。

## 14. 真实 Qwen3-8B 验证

真实使用当前配置的 Qwen，业务/RAG handler 及授权上下文为合成夹具；没有强制模型意图或对失败工作流假补工具。主记录 [qwen-smoke-final.json](experiments/task-orchestration/qwen-smoke-final.json) 包含 12 个场景的实际计划、task_id、依赖、开始/结束时序、工具调用、状态、最终回答、阶段计时和调用数。

| 场景 | 状态 | 实际模型调用 | 预算内 | RAG 内部 | Technical 模型 | Composer 模型 | 总耗时 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| alarm | success | 1 | 1 | 0 | 0 | 0 | 8165.9 |
| followup | success | 1 | 1 | 0 | 0 | 0 | 2056.3 |
| image | success | 1 | 1 | 0 | 0 | 0 | 1701.4 |
| both | success | 1 | 1 | 0 | 0 | 0 | 2886.0 |
| alarm_sop | degraded | 3 | 3 | 0 | 0 | 0 | 10378.1 |
| image_explanation | degraded | 2 | 2 | 0 | 0 | 0 | 19551.9 |
| knowledge | success | 2 | 2 | 0 | 0 | 0 | 7874.1 |
| parallel_theory | success | 2 | 2 | 0 | 0 | 0 | 11593.8 |
| failure_independent | degraded | 2 | 2 | 0 | 0 | 0 | 10874.4 |
| failure_dependent | failed | 1 | 1 | 0 | 0 | 0 | 2300.0 |
| width_difference | success | 2 | 2 | 0 | 0 | 0 | 2957.8 |
| veto | success | 2 | 2 | 0 | 0 | 0 | 14458.7 |

该轮共 20 次真实模型调用，全部为意图或 Knowledge，Technical 与 Composer 均为 0。合成 RAG handler 没有 Rewrite/Rerank 调用，内部数为 0，不能将这些结果声称为真实 RAG 性能。

显式双自然文本综合的夹具验证为 success，Composer 调用 1 次，预算总调用 4 次；单自然文本和业务互补流程仍不调用 Composer。

后续对 SOP、图片解释及宽度差进行了明确标注的定向复验：[qwen-targeted.json](experiments/task-orchestration/qwen-targeted.json)，另有 7 次真实调用，不从总量中抹去。三批真实 Qwen 冒烟/复验累计 45 次；独立真实 RAG 探测另有 2 次内部模型调用。当前宽度差仅 1 次意图调用、无 Knowledge，得到服务端 `1.00 px`。取消检测同时解释原理的主记录中，只完成知识任务，未运行分割。更早首轮 [qwen-smoke.json](experiments/task-orchestration/qwen-smoke.json) 保留 18 次调用及其未通过情况，未覆盖或假称最终通过。

SOP 与图片解释在主轮及定向复验仍出现 `answer_evidence_invalid`：模型将测试资料提升为项目 SOP，或输出自由数值、错误像素比例以及将 facts_to_show 写成对象。整份不可信知识回答被拒绝，可信业务事实继续展示。这个结果证明保护生效，但不表示这两个真实模型知识场景已成功完成。未通过情况属于当前交付限制，不能以低模型调用数替代功能验收。

调用统计记录 `_complete` 的实际尝试与请求预算分别计数；真实 RAG 内部调用另外记录。没有调整 60 秒、7 次预算、并发 2 或工具超时来获得结果。

复现：

```bash
PYTHONPATH=.:tests python scripts/evaluation/verify_task_orchestration.py --output OUTPUT.json
# 有目标的复验，独立输出，不覆盖主记录
PYTHONPATH=.:tests python scripts/evaluation/verify_task_orchestration.py \
  --only alarm_sop image_explanation width_difference --output TARGETED.json
```

## 15. 真实业务服务验证

[real-services.json](experiments/task-orchestration/real-services.json) 与合成模型冒烟独立记录，未 mock 服务：

| 服务 | 实际结果 | 验证范围 |
| --- | --- | --- |
| MySQL | SELECT 1 成功，4.023 ms | 连接可用；不是已认证告警 SQL 全链路 |
| SegMAN | 真实 POST /upload_image 成功，10759.709 ms | 合成 512×512 白图；返回无裂缝、像素指标与 2254 字节 PNG overlay 通过契约校验 |
| RAG | 真实检索找到 3 个来源，10192.921 ms | 真实配置的 embedding/Chroma 检索、Rewrite 与 Rerank；未改底层实现 |

真实 RAG 内部模型共 2 次（Rewrite 1、Rerank 1），请求预算内为 0，分别约 6180.421 / 1071.171 ms；真实 RAG 总阶段约 10191.844 ms。该调用不在合成模型冒烟请求内，不把它混入预算内模型次数。

本轮没有专用真实登录凭证/会话，因此未完成带生产业务认证的告警 HTTP/SQL 全链路，也没有把 SQLite 附件权限测试或 SELECT 1 冒充真实认证验收。SegMAN 探测不证明真实裂缝精度，也不证明生产附件持久化全链路；实际附件权限、保护 overlay、回放与禁止自动写告警由隔离 API 回归覆盖。

```bash
PYTHONPATH=.:tests python scripts/evaluation/verify_task_services.py --output SERVICES.json
```

## 16. 剩余限制与未完成项

- 真实 Qwen 的 SOP/指标解释仍有受限协议与真实性不符合，当前安全降级，尚未达到这两个场景的完整知识回答验收。
- 带真实业务认证的告警查询全链路未验证；不能声称生产链路全部通过。
- 每轮每种业务事实仍为单实例；多组告警查询需拆轮。仅单图，不自动视频分割或告警保存。
- 旧 Agent/模型循环以显式适配器保留，后续可在历史调用迁移完成后移除；正式注册表与正常入口已切换。
- 不可中断的在途旧同步工具仍可能迟到结束，返回结果和计时在截止处冻结，不接纳晚到证据。
- 路径校验、机器人视频与真实 MySQL 锁测试的客观最终结果见第 13 节，不修改无关实现或掩盖失败。
