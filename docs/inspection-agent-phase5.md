# Inspection Multi-Agent 阶段五验收

> 2026-11-10 新增的四 Agent、确定性回退和数值验证，以文末“阶段五补充实验”为准；前文保留上轮历史验收记录。

## 实施基点与启用

分支：`feat/inspection-agent-intent`，本轮补充优化的实施基点 `bc1d3d888e765b5165129a8fa0d67d329ad651dc`。通过已连接 GitHub Compare API 核对远端同分支为 identical，ahead/behind 为零。

参考本地 EchoMind 的角色上下文包及 ResponseComposer：保留完整用户问题，让领域 Agent 自主回答、整合模型自由改写；业务事实和权限仍由 Weather 服务端验证。

新注册表、Resolver、Composer 是唯一的新编排实现，默认启用；不新增 A/B 分流或对照路由。`.env.example` 中 `INSPECTION_MULTI_AGENT_ENABLED=true`，环境变量缺省也为 true。已有的显式 false 只保留为应急兼容入口，仍调用共享执行器；若部署环境历史上显式设为 false，需要移除或改为 true。没有重启服务、合并 main 或部署新模型。

## 架构与调用边界

```mermaid
flowchart TD
    A[JWT 与会话/附件鉴权、clientRequestId 预留] --> B[只加载一次可信上下文]
    B --> C[一次 IntentRecognizer]
    C --> D[AgentRegistry + CollaborationResolver]
    D --> E[输入契约与任务依赖 DAG]
    E --> F[共享 execute_agent / TokenBudgetManager / ToolRuntime]
    F --> G[输出契约 + 原有 audited_result]
    G --> H{实际执行多个 Agent?}
    H -->|否| I[原单 Agent 输出路径]
    H -->|是| J[审计事实、有效 Chunk、领域自主回答]
    J --> K[一次自由总结、融合与去重]
    K -->|事实与来源校验通过| L[自由解释 + 服务端权威数据区]
    K -->|失败/无预算/超时| M[确定性合并]
    I --> N[一次最终回复提交、两条 MySQL 消息]
    L --> N
    M --> N
```

保留三个业务 Agent 的每 Agent 最多三轮模型调用、请求总计最多七次模型尝试、最多两个并发工作线程和默认 60 秒截止时间。Composer 也占用这七次预算，没有暗增额度；预算不够时保存已经取得的结果并确定性合并。既有命名/摘要维护不在这条统计口径中，本次未修改，联调中与业务模型断开。

单 Agent 不调用 Composer。三 Agent 任务允许在相同约束下执行：例如独立告警与分割先进入两个工作线程，知识建议等待其所需前驱完成；七次额度耗尽时不再请求整合模型。

## 三个完整 AgentProfile

完整、可机器读取的定义（包括实际 System Prompt 全文、所有输入/输出契约与交接条件）在 [inspection-agent-profiles.json](experiments/inspection-agent-profiles.json)。它直接由实际注册的冻结 dataclass 导出，不是文档示意值。

| Agent | role / mission | workflow | input_contract | output_contract | tool_scope |
|---|---|---|---|---|---|
| KnowledgeAgent | 知识、SOP 与私有文档顾问；回答一般咨询，按需检索并区分项目证据与一般知识 | 校验任务/文档作用域 → 读取已审计依赖 → 可选 RAG/当前私有片段 → 审计来源和状态 | general_chat、knowledge_query、document_analysis；文档任务需当前授权文本附件，最多三份；依赖结果须实际提供 | AgentResult；FOUND/EMPTY/FAILED/NOT_SEARCHED；非 FOUND 不允许有来源 | search_inspection_knowledge |
| InspectionAgent | 实时告警与巡检业务查询；按权限和服务端筛选条件查询真实告警 | 校验任务/继承条件 → 时间类型与权限 → 实时查询 → 审计并报告 | alarm_query；真实用户身份；服务端 query_resolution 和原参数验证继续生效 | AgentResult；分配的告警任务必须有本轮 handler 实际执行成功的 get_recent_alarms，不接受缓存/旧会话替代 | get_recent_alarms |
| PerceptionAgent | 裂缝图像分割与指标解读；调用既有 SegMAN-S 解释像素指标 | 当前授权原图校验 → 共享运行时调用 → 验证/保存受保护结果 → 保留原报告渲染 | perception_query；一张当前授权、可用、非派生图片；真实附件 ID 仍在 AttachmentAccess 校验 | AgentResult；本轮 segment_crack_image 实际执行成功，不能从旧 Mask 声称成功 | segment_crack_image |

交接定义：Knowledge 的告警、视觉需求分别交给 Inspection、Perception；Inspection 的知识任务交给 Knowledge；Perception 的知识建议交给 Knowledge，依赖当前检测结果时必须后置，另有实时告警交给 Inspection。交接由 Resolver/Orchestrator 实施，不是让 Agent 自行调用其他 Agent。

实际强制执行点：

- `AgentPolicy.profile` 绑定冻结 Profile，`allowed_tools` 直接来自 `tool_scope`。共享执行器在模型调用前验证二者完全一致及工具是否注册。
- 输入契约检查 task_type、身份、附件类型/数量以及 required_evidence；不是单纯 Prompt 文本。HTTP 入口仍先执行 JWT、用户/会话/附件所有权校验，Profile 不能代替鉴权。
- 输出契约检查 AgentResult、状态、有效正文、实时工具证据与知识状态/来源。原 `_audited_result()` 继续从本轮实际工具循环重建证据、验证数据和 Chunk；不相信模型或业务 Agent 自称的成功。
- 领域上下文传递完整原始问题和本轮意图、实体、Profile、已审计依赖摘要；不再改写最后一条用户消息，也不插入“不得讨论其他领域”的隔离指令。每个执行器只读同一份可信会话，复制本地工作消息；ToolContext 仍使用原始有效查询验证时间、类型和参数。
- `AgentRegistry` 与内部映射被冻结。不存在浏览器、消息或 LLM 修改 Profile 的接口。详细版 Perception Prompt 继续由可信代码选择，工具权限与循环次数不变。

为兼容之前独立调用业务 Agent 的服务端代码，未带 task_type 的旧 Python 调用保留一般问答能力；生产 Orchestrator 分配的任务始终有类型与契约。HTTP 客户端不能选择此兼容方式。

## CollaborationResolver

IntentRecognizer 仍只执行一次，输出 primary_intent、secondary_intents、confidence、entities、reason；没有 context_relation、三路投票、Embedding 或新的必需分类字段。

Resolver 读取注册表的能力所有者、工具范围、附件要求和声明式前置意图。只给明确识别的任务分配 Agent，独立实时告警守卫仍保证不能绕过 InspectionAgent。当前私有文档作用域继续防止把 CSV 文件里的告警数当成实时业务查询。

辅助来源明确记为：`llm_secondary`、`contract_prerequisite`；主任务来源还可为 `llm_primary`、`server_realtime_guard`、`context_inheritance`、`rule_fallback`。RoutingDecision 的 task_origins / supporting_origins 和私有 Trace 可核对来源。

声明式必需前置任务来自 InputContract.prerequisites，可以补齐服务端已定义的工作流程；找不到前置能力或图中有环时，不执行消费者。测试中的知识工作流要求实时告警证据，成功补全 Inspection → Knowledge，来源是 contract_prerequisite。默认一般知识 Profile 不强制查询告警，也不强制 RAG。

任务关系判断只在已经证明需要多个 Agent 后进行，不作为第二套次意图分类器：

| 任务 | 执行关系 |
|---|---|
| 查询最近三天告警 | Inspection |
| 检测当前图片 | Perception |
| 告警查询 + 一般分割原理 | Inspection ∥ Knowledge |
| 告警查询 + 根据查询结果/SOP 处置 | Inspection → Knowledge |
| 图片检测 + 根据结果给 SOP 建议 | Perception → Knowledge |
| 图片检测 + 独立一般原理 | Perception ∥ Knowledge |
| 告警、分割 + 根据二者结果给建议 | Inspection ∥ Perception → Knowledge，仍最多两个并发 |

先后、基于结果以及一般原理等少量关系提示只决定已识别任务的执行顺序，不会因为出现 SOP/原理关键词就启动第二个 Agent。真实的独立次意图被 LLM 漏报时，本实现不伪称已理解完整请求，也不靠关键词补出 Agent。这是固定评估中两条已记录的缺口。

每个消费者只读取其已成功前驱的结构化工具结果；不把前一个 Agent 的自由回答当成实时事实。前驱失败时消费者标为 dependency_failed，不执行模型或业务工具。三 Agent 也按实际依赖边运行，而不是将最后一个结果误当作全部前置输入。

既有“还有这张/这张呢”恢复使用可信近期任务状态及当前新图，近六轮/三十分钟、主题/取消/失败屏障与附件权限保持不变。明确视觉意图不再增加正向关键词门槛。上传其他会话或用户的附件在 HTTP/AttachmentManager 阶段即被拒绝。

## 统一输入与领域自主回答

`AgentRequestContext` 是服务端 Python 结构，包含 original_message、primary_intent、secondary_intents、entities、conversation_context、agent_profile、verified_dependency_results，以及轻量 scheduled_agents。共享会话只加载一次；角色包不重复序列化整段历史。实体来自已有 IntentRecognizer，并补入已授权附件 ID、服务端解析的时间/类型；不是新的子意图分类器。

`dependency_summary()` 只保留真实成功结果的告警筛选条件/总数/明细、分割指标/受控引用及实际知识 Chunk；不传原始 ToolRuntime 审计、Token、图片或整段 Trace。领域执行器仍共用 execute_agent、complete_turn、TokenBudgetManager 和单例 ToolRuntime。

| 原行为 | 本轮行为 |
|---|---|
| 以任务类型短句替换当前用户问题 | 最后一条 user 消息保留原文；附加服务端角色上下文 |
| 仅完成子任务、不得代答/复述其他领域数据 | 可解释相关背景、引用已验证跨领域事实，允许内容重叠 |
| 知识回答出现告警数量便整段拒绝 | 按实际告警结果校验数量和类型，正确复述允许保留 |
| 把“根据查询结果”一律视作 RAG 检索声明 | 在可信业务协作上下文中区分业务查询与知识检索；不因此赋予工具成功状态 |
| 工具范围同时限制讨论范围 | 讨论自由度与执行权限分开；Profile.tool_scope/allowed_tools/鉴权继续强制 |

RAG 保持可选：一般原理无需检索；正式项目 SOP 必须依据实际有效来源。NOT_SEARCHED、EMPTY、FAILED、FOUND 的状态及原有来源校验保留。仅有真实告警或分割指标，不代表取得 SOP。模型若选择不检索，只能给一般建议并说明项目依据尚未核实。

## ResponseComposer：自由表达与权威事实分离

`ComposerInput.from_audited()` 只接收本轮审计后的 AgentResult，核对实际执行及来源；从成功工具结果取出事实和完整有效 Chunk 元数据/正文。不能通过 HTTP 提交该结构。

执行流程：

1. 先建立确定性备用回答，保留已成功结果、真实来源及实际失败部分。单 Agent 到此结束，不增加模型调用。
2. 多 Agent 有有效结果时，以完整问题、领域回答（P 的内部占位符先通过原报告渲染器展开）、verified_facts、verified_sources、execution_status 构造输入；总字符数有界，模型输入继续经过 TokenBudgetManager。
3. 在原 RequestControl 内尝试一次既有 Qwen3-8B 调用，无 tools、无写入能力，低温度，最多 800 输出 Token，沿用 Composer 12 秒传输超时及请求总截止时间。
4. 模型自由生成 summary、sections(title/content/fact_refs/source_refs)、missing_parts。标题自由、最多八段；不使用 B0/B1，不要求保留原文或所有段落，可以总结、融合、改写和删除重复建议。
5. 严格解析 JSON，拒绝重复字段、额外字段、伪造引用和工具请求。现有模型网关偶尔在字符串外输出字面 `\n`，仅将这种字符串外空白规范化；不修补字段、数值、字符串值、尾部垃圾或截断 JSON。
6. `EvidenceLedger` 检查自由文本的关键业务主张：带字段的数值/单位、当前分类、总数与当前页数量、日期、记录身份、执行状态、未执行写入、未标定物理换算。合法字段占位符和真实字面值由代码重建；仅有 fact_refs 不足以通过。
7. 项目规范性要求须引用实际已批准来源，且具体要求必须在该 Chunk 正文中有直接支持。真实但无关的来源 ID、草案或实验资料不能授权虚构正式 SOP；来源正文作为原文单独引用。
8. 最终由代码统一附上权威数据区：告警总数/范围/记录，分割类别/两位小数宽度/整数像素/模型，以及真实来源和必要失败说明。结果图引用继续通过 AgentResult.evidence 与原附件链保存，不进入自由文本，也不公开私有路径。
9. 格式错误、事实矛盾、超时、预算不足或上下文过大，回退确定性回答；保留有效结果，不把失败 Agent 改为成功。部分失败也可尝试一次整合，但成功整合不能抹掉原失败状态。

单图 `perception_report.py` 未修改，四段报告和单次说明保留；多 Agent 使用同一渲染器提取权威指标，解释部分由 Composer 合并。普通一般知识的单位换算、分类原理不受“当前图片测量”校验误拦。

`completion_diagnostics` 仅记录实际证据缺口、model_missing_parts_count 和 semantic_completeness。缺少用户要求的已批准项目来源时明确降级；模型报告遗漏可以降低完整度，模型返回空 missing_parts **不能证明完整**，状态仍记 unverified。现有执行成功状态也不等于语义完整性证明。Trace 只有状态/原因/计数，不记录用户原文、文档正文、图片、Token 或密钥。

这些是有限的类型化事实核对，不是通用自然语言逻辑证明器；任意复杂改写、规范适用性和建议充分性仍需要持续评估。严格校验宁可回退，也不会用合法引用 ID 掩盖无依据的关键主张。

## 本轮固定评估与实际结果

固定集 [inspection_phase5_routes.json](../backend/weather-api/tests/data/inspection_phase5_routes.json)：79 条，覆盖单意图、复合、并行/依赖、多轮、否定、附件、工具故障、缺次意图、模糊分类、预算、取消/超时及隔离。

完整输出：[inspection-autonomous-routing-evaluation.json](experiments/inspection-autonomous-routing-evaluation.json)。这是受控分类/工具响应、真实 Resolver/共享循环/ToolRuntime/审计/预算/Composer 解析的固定集，不是线上准确率或 GPU 性能。

| 指标 | 本轮结果 |
|---|---|
| 主 Agent 准确率 | 79/79，100% |
| 辅助 Agent precision / recall | 100% / 93.3333% |
| 完整路由及依赖模式一致 | 77/79，97.4684% |
| 越权工具实际执行 | 0；53 次尝试中 1 次错误调用被阻止 |
| 行为符合预期 | 79/79，100% |
| 完整业务成功 | 45/60，75%（其余含故障、限额、缺失 SOP 等预设降级） |
| Composer 正常整合 / fallback | 23/26、3/26，88.4615% / 11.5385% |
| 模型调用尝试 | 239/79，平均 3.025316 次 |

八个明确询问 SOP、却没有实际项目来源的测试向量，预期从 success 改为 degraded，增加了原因说明。这是修正“工具成功即完整回答”的旧判定，没有删减失败案例。路由 075/076 仍是一次 LLM 漏报独立次意图的已知缺口；本轮未改 IntentRecognizer 或新增关键词补路由。

新增测试验证自由新句、语义建议合并、跨 Agent 指标、真实字面值和占位符、错误单位/数值/类型/数量/记录、伪造来源、有效 ID 下虚构 SOP、草案提升为正式规范、未执行写入、部分失败、单 Agent 零附加调用、超时/额度耗尽，以及当前无裂缝时宽度不适用。

## 真实 Qwen 联调与协作结果

本轮记录：[inspection-autonomous-live-qwen.json](experiments/inspection-autonomous-live-qwen.json)。分类、业务模型和 Composer 使用既有真实 Qwen3-8B HTTP 服务；JWT、服务端上下文、真实执行循环、隔离 SQL/私有文件保存均实际运行。告警、RAG、SegMAN 使用 Mock，**不是生产告警、真实项目 SOP 或真实 GPU 推理成功**；没有 Java 写入。

每个验收场景使用新会话，避免把前一验收场景当作业务背景。所有早期调试的模型故障/超时/格式错误及不完整回答保存在 [inspection-autonomous-live-diagnostics.json](experiments/inspection-autonomous-live-diagnostics.json)，不是不同线上路径的 A/B 实验，也不把失败尝试隐藏为通过。

| 请求 | 最终状态 | 模型调用 | 耗时 | Composer |
|---|---|---:|---:|---|
| A：I + K 独立并行 | degraded | 5 | 31.565秒 | fallback |
| B：P → K，SOP依赖 | degraded | 5 | 19.993秒 | fallback |
| C：I/P → K，三 Agent | degraded | 7 | 29.900秒 | fallback |

**真实模型质量验收未通过，不能把安全回退当作正常整合成功。** 最后一轮三例均 fallback。A 的 Composer 超时，最终仍有真实告警及一般原理；B 未取得 SOP，正确的宽度范围等非标准数值措辞也触发了保守的事实回退；C 编造 SOP 处置要求，被拒绝。

人工核对原始问题：A 的最终内容覆盖告警与原理，B/C 未完成项目 SOP 部分，所以问题覆盖完整率为 1/3。成功状态比例为 0/3，Composer 正常整合率 0/3，fallback 3/3；路由及依赖 3/3 符合预期。这些口径不同，不能用成功状态或模型自称完整代替语义验收。

权威数据区保留真实合成工具的 4 条告警、普通裂缝及 2.00/4.00/3.00 px、10 个裂缝像素，没有把当前页 1 条变成总数。真实 SOP 检索为 0/2，不具备正式 SOP 来源一致性验收条件；不能称为“正式 SOP 回答成功”。

前一轮确实出现过正常自由整合（不是文本块排序），已完整保存在 diagnostics 的“before passing rendered Perception analysis”记录中：

> 最近三天4条危险裂缝告警，裂缝分割原理涵盖预处理、边缘检测与分割算法。
> 裂缝分割通常包括图像预处理、边缘检测、分割算法及后处理步骤……

该次两份较长的领域原理回答合成了一段，但不能用这次成功替代最后一轮的失败比例。总数在摘要、正文和权威区仍可能重复；失败回退也可能保留重复列表和孤立标题。

B/C 的安全保留结果示例：

> 最小宽度：2.00 px；最大宽度：4.00 px；平均宽度：3.00 px；裂缝像素数量：10。
> 本轮未取得已批准的项目 SOP 来源，项目处置要求尚未核实；相关建议仅为一般参考。

捕获的失败回退中还观察到“根据项目规定”“按照项目要求”的无依据措辞；最终源码扩展同一来源校验以拒绝这类正式依据主张，新增回归后相关 28 项通过。JSON 保留捕获当时的真实原文，不把源码修正伪装为重新联调后的输出。

剩余限制：SOP 检索选择与检索状态说明仍不稳定；事实校验对部分正确自然数值表述偏保守；Composer 在既有 12 秒传输时限下可能超时；规范适用性、去重质量和任意自由文本的事实蕴含不能由当前有限校验全面证明。本轮不通过强制 RAG、扩大预算或新模型掩盖这些问题。

验收脚本默认在出现 degraded 时以非零退出；`--allow-degraded` 仅用于诊断采样，不表示完整验收通过。
真实 Qwen 图片 A“检测这张图片的裂缝”→B“还有这张”→C“这张呢”：三轮均识别 perception_query，置信度均 0.95；累计真实工具调用分别为 1/2/3。

三轮图片续问记录：[inspection-autonomous-continuity-qwen.json](experiments/inspection-autonomous-continuity-qwen.json)。每轮有独立的新图片、分割结果和受控叠加图；不是复用上一张 Mask。GPU 联调仍使用原 `scripts/maintenance/verify_inspection_segman.py`，本轮不声称执行了真实 GPU 模型。

## 回归与复现

在 weather 环境中：

```bash
cd backend/weather-api
# 旧兼容 API 的专用回归显式关闭环境开关；套件内另外验证默认开启、新路径及真实路由。
INSPECTION_MULTI_AGENT_ENABLED=false PYTHONPATH=.:tests python -m unittest discover -s tests -p 'test_inspection*.py'
INSPECTION_MULTI_AGENT_ENABLED=false PYTHONPATH=.:tests python scripts/evaluation/evaluate_inspection_routes.py --output /tmp/phase5-routes.json
PYTHONPATH=.:tests python tests/verify_inspection_phase5.py --output /tmp/phase5-qwen.json
PYTHONPATH=.:tests python tests/verify_inspection_flow.py --output /tmp/phase5-continuity.json
```

最终全量 Inspection 回归 481 项通过（219.108 秒）；随后 Perception 输入渲染及事实保护相关 66 项通过（22.841 秒），最后项目依据措辞回归相关 28 项通过（3.580 秒）。Traffic 后端 45 项通过（2.986 秒）。测试有预期的 Redis/RAG/维护故障日志和测试客户端资源警告，未有失败断言。

本轮未改前端、Traffic、SegMAN 或 Java。原阶段五曾通过的前端 54 项和两项 Chromium 流程属于历史验证，不能当作本轮重新执行。Inspection 附件/历史恢复/权限/告警确认/幂等/缓存/熔断均在本轮后端全量回归中覆盖。

## 本轮修改文件清单

| 文件（相对 backend/weather-api） | 变化 |
|---|---|
| app/services/inspection_agent/agent_request_context.py | 新增统一上下文和有界业务依赖摘要 |
| app/services/inspection_agent/agent_schemas.py | AgentTask 附加 request_context，保留兼容结构 |
| app/services/inspection_agent/execution.py | 保留原始问题、领域上下文包、解除内容隔离、区分业务查询和 RAG 声明 |
| app/services/inspection_agent/business_agents.py、prompts.py | 跨领域解释与协作提示，保留领域工具权限、P 原报告合同和可选 RAG |
| app/services/inspection_agent/answer_evidence.py | 类型化事实/来源账本、自由文本关键事实一致性校验 |
| app/services/inspection_agent/response_composer.py | 自由 JSON 整合、权威事实区、来源实质支持校验、诊断及安全回退 |
| app/services/inspection_agent/orchestrator.py | 传递一次加载的可信上下文、意图/实体/依赖/协作信息；私有完成度诊断 |
| tests/test_inspection_autonomous_answers.py | 自主回答、跨领域引用、原始问题、检索状态、SOP 实质支持与批准状态测试 |
| tests/test_inspection_phase5.py | 自由整合、融合去重、事实保护、部分失败、额度/超时、无裂缝与严格 JSON 测试 |
| tests/test_inspection_multi_agent.py、test_inspection_perception_report.py | 更新内容隔离和无来源 SOP 的旧预期、补齐真实执行标记 |
| tests/inspection_phase5_fixtures.py、data/inspection_phase5_routes.json、test_inspection_agent_rag_tool.py | 更新 Composer 协议、规范批准状态及八项缺来源的合理降级预期 |
| tests/verify_inspection_phase5.py | 新增三 Agent、隔离场景、实际回复/调用/来源/完成度及汇总指标记录 |
| docs/inspection-agent-phase5.md、docs/experiments/inspection-agent-profiles.json | 本轮设计、当前实际 Profile、完整交付与复现记录 |
| docs/experiments/inspection-autonomous-*.json | 固定集、实际 Qwen、调试失败记录和连续图片联调结果 |

## 增加 DeviceAgent / PatrolAgent / ReportAgent

1. 新业务工具先实现固定服务端目标、参数合同、真实用户权限及结果合同。写操作另有确认与幂等，不因注册 Profile 而自动获得控制权限。
2. 定义完整冻结 AgentProfile；InputContract.task_types 对应已有 device_query/patrol_command/report_query，附件和 prerequisites 用 tuple 声明；OutputContract 扩展相应实时结果验证。
3. Agent 继续使用 execute_agent，AgentPolicy 绑定该 Profile 的 tool_scope；禁止复制执行循环、缓存、熔断或记忆系统。
4. 服务端启动配置用 `registry.with_agent(profile, factory)` 生成新注册表，再注入 Orchestrator。当前注册表不允许原地修改，能力重复注册会拒绝。例如 ReportAgent 可声明 prerequisites=('alarm_query',)，由 Orchestrator 先执行 Inspection，再交接审计后的结构化结果。
5. 新增结果归一化/校验和固定事实渲染，以及权限、依赖失败、时限、工具白名单、隔离和固定评估用例。需要多轮继承新业务时再显式扩展既有 task_context 的受信任状态类型，而不是把任意历史助手文字当成状态。
6. 确认契约/工具齐备后注册；当前没有虚称 Device/Patrol/Report 已实现，也不会让 unknown 自动进入这些未来能力。


## 2026-11-10 阶段五补充实验

实施基点为 `8a9ae05`，分支 `feat/inspection-agent-intent`。本次接收的需求文件在“系统兼容性要求”标题后结束；按已提供的三项要求实施，沿用既有鉴权、服务端记忆、幂等、实时证据、ToolRuntime、TTL/熔断、7 次总模型调用、2 并发和 60 秒请求限额。

### GeneralAgent 与路由

参考 EchoMind 的轻量角色定义，在 `_BusinessAgent` 上新增 GeneralAgent，共用 `execute_agent()`。完整冻结 Profile、角色 Prompt 和注册表见 [当前 Profiles](experiments/inspection-agent-profiles.json)。

| Agent | 注册意图 | 工具 |
|---|---|---|
| GeneralAgent | general_chat | 空元组 `()` |
| KnowledgeAgent | knowledge_query、document_analysis | search_inspection_knowledge |
| InspectionAgent | alarm_query | get_recent_alarms |
| PerceptionAgent | perception_query | segment_crack_image |

未新增意图类别或第二次分类。Resolver 按现有注册表解析能力；闲聊不自动加入 Knowledge 或 Composer，UNKNOWN 仍澄清，真实告警守卫仍能纠正误分类。General 不是失败接管者或备用整合模型。

General 的能力介绍不会只因提到 SOP 就被当作一次项目 SOP 查询；普通聊天中的日期也不作为实时告警日期检查。General 的空工具范围在原执行循环内强制生效；伪造业务执行或来源不能通过其输出契约。其成功轮次也记录为现有可信任务状态中的 general_chat / 空工具列表，不会成为图片任务的继承依据。没有新增记忆系统。

### 无额外模型调用的确定性回退

多 Agent 的 `deterministic_compose()` 按三部分输出：

1. 已验证业务事实：代码渲染告警范围/总数/记录、分割结论/指标/模型和真实 Chunk 来源/版本/批准状态。
2. 分析与建议：Perception 使用原报告已验证的解读，其余文字仍经过 EvidenceLedger；统一空格和段落，去除输入 Markdown 标题与列表编号，完全相同的句段只保留一次。
3. 未完成部分及必要限制：业务失败、未接入能力、缺失 SOP、事实被剔除、补充内容超长及单次像素限制说明。

只有完整匹配的、已验证的字段陈述会作为重复指标删去；比较、分析、建议不因“相似”而删除。语义相近但不同的建议可以保留。图像结果 ID 与附件关联仍来自原 AgentResult.evidence，不经过文本去重；sources 与 agent_results 保留。权威事实、来源和失败说明不受分析文字限长影响。

普通分析总计最多 2400 字符，每 Agent 最多 1400 字符；仅保留完整句段，超出时明确提示省略。单 Agent 保持原返回结构。Composer 失败只标记 `composer_mode=fallback` 与原因：若业务结果有效成功，仍可返回 success；部分业务失败为 degraded，全部失败为 failed。原实时告警/分割错误码保持可辨识。General 不参与任何 fallback 重试。

[Mock 超时回退及数值示例](experiments/inspection-phase5-supplement-examples.json) 实际执行 EvidenceLedger 和回退函数：一次 Composer 尝试模拟超时，fallback 增加模型调用为 0，业务状态仍为 success。

### 类型化数值解析与派生事实

新增 `numeric_facts.py`，用同一套 NUMBER/UNIT/字段/二元运算语法处理数值，不按每条示例增加独立规则。字段语义、端点、操作符及单位同时匹配，裸区间只在完整独立表达时接受；混入长度、告警数量或平均值范围不能借用最小/最大值通行。

| 表达 | 以 min=2、max=4、avg=3、pixels=10、图像16×12为例 |
|---|---|
| 2.00～4.00 px / 2.00-4.00 px / 2.00 至4.00像素 / 2.00到4.00 px / 宽度范围为2.00–4.00 px | 通过，代码重建真实范围 |
| 裂缝宽度介于2.00和4.00像素之间，平均为3.00 px | 通过 |
| 平均宽度约为3.00 px | 通过；“约”不扩大容差 |
| 最大宽度比平均宽度高1.00 px | 通过，Python 计算4−3 |
| 裂缝像素占图像总像素的约5.21% | 通过，Python 计算10/(16×12)×100 |
| 1.00～4.00 px / 2.00～5.00 px / 4.00～2.00 px / 2.00～4.00 mm | 拒绝 |
| 最大宽度比平均宽度高2.00 px | 拒绝 |
| 真实3.00 px，因此必须立即维修 | 没有有效工程/SOP依据时拒绝 |

`verified_derived_facts` 及对应可插入字段由服务端产生：width_range_px、width_difference_px（最大−最小）、max_avg_difference_px（最大−平均）、crack_pixel_ratio。最后一项明确使用 **百分数单位 %**，不是0～1小数。缺少有效尺寸、像素计数或分割事实时不登记对应派生量。

精度沿用现有报告的 Python 有限浮点 `:.2f` 格式。合法字面值必须等于真实原值或其两位小数展示值；例如 avg=3.333 时允许3.333/3.33，拒绝用“约3.3”扩大范围。输出重新使用服务端展示值。占位符与字面值采用相同的字段、区间端点、比较方向及单位义务，不能互换最小/最大/平均引用，或把像素数量引用成px宽度。未被类型化语法解释的业务数量仍走原全局拦截；引用 ID 或合法数字不等于工程结论、维修阈值、批准状态、执行状态已获证实。

### 测试与实验结果

- Inspection 全量回归 **498 项通过**（218.606秒）。
- 最后回退、数值引用/工程结论、路由相关 **94 项通过**（19.919秒）。
- Traffic 后端 **45 项通过**（3.068秒）。
- 新增17项测试方法，使用子用例覆盖合法/错误范围、单值、近似、差值、百分比、缺失原始数据、错误字段引用、维修阈值及权限隔离；单 Agent 和多轮任务回归保留。

测试中的 Redis/RAG 故障降级日志与客户端资源警告为既有测试现象，无失败断言。

真实现有 Qwen3-8B 的五条普通交流均通过：[完整回复与耗时](experiments/inspection-phase5-supplement-live-qwen.json)。每条只运行 GeneralAgent，模型尝试为2（一次意图识别、一次通用回复），工具0，Composer为single；使用隔离 SQL/文件，没有生产业务操作。

> 用户：今天有点累
>
> 通用对话回复：听起来你今天过得挺辛苦的，希望你能好好休息一下，调整好状态。如果需要聊聊或者有什么我可以帮忙的，随时告诉我哦！

79条固定集 [本轮结果](experiments/inspection-phase5-supplement-routing.json)：行为符合预期79/79，完整路由77/79；原有075/076漏报辅助意图的缺口保留。闲聊测试向量只更新能力所有者，不增加关键词补路由。

本轮未重新验证真实 SegMAN/GPU，也未重跑专业 SOP 的真实 Qwen 复合验收；上轮这些质量缺口不能因此被声称已解决。新数值语法是有限的，未覆盖的关键事实继续安全回退；去重只保证完全相同的已规范化句段，语义近似的建议仍可能重复。

### 复现与修改范围

```bash
cd backend/weather-api
INSPECTION_MULTI_AGENT_ENABLED=false PYTHONPATH=.:tests python -m unittest discover -s tests -p 'test_inspection*.py'
PYTHONPATH=.:tests python -m unittest discover -s tests -p 'test_agent*.py'
PYTHONPATH=.:tests python scripts/evaluation/verify_inspection_supplement.py --output /tmp/inspection-supplement-qwen.json
```

主要源码：business_agents.py、prompts.py、agent_profile.py、routing.py（General注册与空工具契约）；task_context.py（可信 General 任务状态）；numeric_facts.py、answer_evidence.py（数值/派生与事实校验）；response_composer.py（确定性整理和派生事实输入）。现有领域执行循环、领域自主回答机制、IntentRecognizer、Resolver 算法、ToolRuntime 以及前端保持原实现。

新增测试 test_inspection_supplement.py；更新阶段五、路由、业务协作、分割和固定集测试中对闲聊归属和回退排版的旧假设。第一轮全量的两处失败分别是“闲聊仍预期Knowledge”和“格式整理后仍要求原句连续无换行”；修正断言后重新回归，保留实际指标和详细分析的验证。
