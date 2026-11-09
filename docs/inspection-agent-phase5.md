# Inspection Multi-Agent 阶段五验收

## 实施基点与启用

分支：`feat/inspection-agent-intent`，实施基点 `f8f7134bb324f2c655b33e5ba7675355cd9b824b`。先执行了 `git pull --ff-only`，Git HTTPS 因没有终端凭据失败；随后用已连接 GitHub 的 Compare API 核对该分支与本地基点为 `identical`（ahead/behind 都为零），并读取远端 `business_agents.py` 核对内容。不是基于旧实现重构。

参考了本地 EchoMind `agents/agent_orchestrator.py` 的 AgentProfile 和 ResponseComposer，但没有复制它的自由全文重写、客服业务或执行框架。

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
    H -->|是| J[事实固定渲染 + 去重]
    J --> K[一次受预算控制的 Composer]
    K -->|合法引用| L[受控分段整合]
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
- 类型化任务指派还作为只在本次执行内使用的任务边界传入模型。原始复合请求仅作当前子任务的参考。每个执行器只替换自己的本地消息副本，不改共享上下文、Redis 或 SQL 历史；ToolContext 仍使用原始有效查询做时间/类型与参数校验。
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

## ResponseComposer：事实层和表达层

`ComposerInput` 只在本轮 `_audited_result()` 完成后由 Orchestrator 构造，包含用户请求、主次 Agent、AgentResult、验证后的事实/来源/实际状态；不是可从浏览器提交的请求类型。工厂另外拒绝缺少实时证据和伪造引用的结果。

事实仍由已有服务器渲染：实时数量/时间/类型、分割类别/宽度/像素/模型、结果图引用与有效 Chunk。单图 `perception_report.py` **没有修改**；它的自然指标解读、四段报告、单次底部说明都保留。

本次采用引用式自然语言整合：业务 Agent 的自然表述先经过原有校验，整合模型只决定这些动态回答片段的排列、分段与标题，不自由创造事实性新句子。它不是固定解释句库，也不靠纯数字正则猜测事实真假。完整分割报告作为不可拆分块，不能被拆乱或改写；知识部分与已有结果完全重复的句子/免责声明先做确定性去重。同义而非完全一致的重复仍可能保留，这是当前选择严格事实保护的表达边界。

模型只返回 sections/title/block 引用：所有已验证块必须恰好出现一次，缺块、重复块、未知引用、自由数值/来源/文本字段、工具调用、无效 JSON 均拒绝。标题来自小型非事实性标题集合。数值、Chunk、来源、执行状态不可通过该输出修改。Composer 从不获得业务工具，使用既有 Qwen 接口、TokenBudgetManager、RequestControl 和截止时间，只允许一次调用。

失败策略：

- 单 Agent：原输出路径，不调用整合模型。
- 多 Agent 全部成功：尝试一次受控整合；超时、格式错误、上下文过大、模型不可用或额度不足 → 确定性合并，保存原事实及来源。
- 某个 Agent 失败：直接确定性整合其他有效结果，明确指出失败部分；不让失败任务变成“成功”。例如告警失败时绝不写数量，但仍保留独立知识任务取得的有效结果和真实 Chunk。
- 依赖任务失败：不运行其消费者；没有任何成功结果时仍返回 failed。单 Agent 查询失败的既有 HTTP/幂等回执语义不变。
- 总请求超时：收集已完成且可审计的独立任务结果，拒绝后续工具；迟到结果不改变已提交最终答案。

后台存在 cooperative cancel_event 钩子，沿用同一 RequestControl 并在模型/工具/保存边界检查。它不是新的浏览器授权参数；同步 HTTP 请求已经在执行的传输不能被承诺瞬时中断，浏览器断连后的未知状态仍通过原 clientRequestId 回执查询，不重发写操作。

## 固定评估与实际结果

固定集 [inspection_phase5_routes.json](../backend/weather-api/tests/data/inspection_phase5_routes.json)：79 条，覆盖单意图、复合、并行/依赖、多轮、否定、附件、工具故障、缺次意图、模糊分类、预算、取消/超时及隔离。

完整输出：[inspection-phase5-routing-evaluation.json](experiments/inspection-phase5-routing-evaluation.json)。这里使用**受控分类响应、模拟工具和隔离状态**，实际执行 Resolver、业务循环、契约、ToolRuntime、证据审计、调度、预算和 Composer 格式校验；不是线上意图识别准确率或 GPU 性能。

| 指标 | 实测 |
|---|---:|
| 主 Agent 准确率 | 100% |
| 辅助 Agent Precision | 100%（TP=28，FP=0） |
| 辅助 Agent Recall | 93.3333%（FN=2） |
| 完整路由匹配率 | 97.4684%（77/79） |
| 并行/顺序依赖判断正确率 | 97.4684% |
| 错误工具调用尝试率 | 1.8868%（1/53，刻意注入的错误工具请求） |
| 越权工具实际执行率 | 0%（该错误请求被白名单拦截） |
| 端到端完整业务任务成功率 | 86.6667%（52/60；含刻意故障注入） |
| 预期行为符合率 | 100%（取消、拒绝和降级本身有对应预期） |
| 平均 / P95 延迟 | 9.734 / 22.646 ms（Mock 环境，不代表 Qwen 推理性能） |
| 模型调用尝试总数 / 每请求均值 | 236 / 2.987342 |
| Composer 成功率 / fallback 比例 | 86.9565% / 13.0435%（可尝试整合的 23 次中 20/3） |

分母、每例状态、延迟、调用次数及 fallback 原因均随 JSON 提供。模型调用尝试统计 Intent、业务 Agent 和 Composer 的 RequestControl 预留，不统计既有后台命名/摘要。

未匹配的两条案例：

- route-075：“查询告警，同时解释分割原理”，模拟分类器只报 alarm_query。实际执行 Inspection，未擅自执行 Knowledge。
- route-076：“检测图片并结合SOP建议”，模拟分类器只报 perception_query。实际执行 Perception，未伪称已经提供有依据的 SOP。

它们是有意注入的独立次意图漏报，作为未完成预期全任务统计，没有把预期改成单 Agent 来美化 Recall。其余故障案例按对应失败/部分成功/拒绝预期通过。当前证据支持继续改进一次分类的复合意图召回和真实标注集，不支持直接部署 Embedding/Domain Scores：候选召回本身不能证明用户授权第二项任务；应先在更多真实领域问题上检验收益。本阶段没有做 A/B、Embedding 或三路投票。

## 真实 Qwen 联调与完整协作例

[inspection-phase5-live-qwen.json](experiments/inspection-phase5-live-qwen.json) 使用既有真实 Qwen3-8B HTTP 服务，以及真实 Weather 鉴权、上下文、业务循环、Composer、隔离 SQL/私有文件保存；告警、RAG、SegMAN 为 Mock，**不是生产告警、项目知识或真实 GPU 推理验证**。未写 Java 告警库。

| 请求 | 关系 | 状态 | 模型调用 | 延迟 | Composer |
|---|---|---|---:|---:|---|
| 查询最近三天危险告警 | Inspection | success | 3 | 10853.901 ms | single，零额外整合调用 |
| 查询危险告警，同时解释一般分割原理 | Inspection ∥ Knowledge | success | 5 | 9849.755 ms | llm |
| 检测图片，然后根据本次结果结合 SOP 提建议 | Perception → Knowledge | success | 6 | 15240.557 ms | llm |

第三例的真实链路：JWT 与当前图片授权 → 一次可信上下文读取 → Qwen 一次识别 perception_query + knowledge_query → Profile 能力/附件校验 → P 调用 Mock SegMAN 并保存受保护叠加图 → `_audited_result` 校验本轮指标 → 结构化指标交接 K → K 的可选知识检索与真实 Chunk 合同审计（本次数据是测试 Chunk） → 一次 Composer 引用式整合 → 最终一次 SQL 提交。三条请求共六条消息，没有多 Agent 重复写入对话。

实时故障和模型错误由固定集另外覆盖。连续图片 A → B“还有这张” → C“这张呢”的真实 Qwen + Mock SegMAN 三轮也通过，每轮新图、独立结果及叠加图；没有使用旧 Mask 冒充新推理。真实 GPU 命令仍为原 `scripts/maintenance/verify_inspection_segman.py`，需要实际服务、真实图片与私有认证；本阶段未声称完成 GPU 联调。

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

已验证：Inspection 全量 467 项通过（207.851 秒）；Traffic 后端 45 项通过（3.557 秒）；前端相关 54 项通过；两项实际 Chromium 附件/图片对照浏览器流程通过。测试故意注入 Redis、RAG、模型、命名等故障时有预期降级日志；没有因这些故障篡改状态。没有修改 Traffic、前端、SegMAN 推理或 Java 图片/视频巡检工作流。

## 修改文件职责清单

| 文件（相对仓库根） | 职责 |
|---|---|
| backend/weather-api/app/services/inspection_agent/agent_profile.py | 冻结 Profile、输入/输出/交接合同、密封注册表及扩展方法 |
| .../business_agents.py | 三个完整 Profile 注册；仍复用共同执行器和 Perception 原有 Prompt/详细模式 |
| .../agent_schemas.py | AgentTask 加 task_type / required_evidence，仅服务端构造 |
| .../execution.py | 输入/输出合同、工具范围一致性、类型化任务边界；不复制工具循环 |
| .../collaboration_resolver.py | 能力匹配、缺前置/循环检查、声明式补全、DAG 和来源诊断 |
| .../routing.py | RoutingDecision 完善；decide_routing 只委托唯一 Resolver，保留原实时条件解析 |
| .../intent_recognizer.py | 在现有一次分类 Prompt 中加强复合任务完整性，不添加输出字段 |
| .../response_composer.py | 固定事实渲染、去重、只接收审计结果、受控整合与确定性 fallback |
| .../orchestrator.py | 注册表接入、DAG 执行、审计交接、保留部分成功、Composer、私有 Trace |
| .../request_control.py | 相同调用/时限预算内提供服务端 cooperative cancellation 检查 |
| backend/weather-api/.env.example | 默认启用阶段五；显式 false 为应急兼容 |
| backend/weather-api/scripts/evaluation/evaluate_inspection_routes.py | 执行固定集、统计真实分母/指标/未匹配案例 |
| backend/weather-api/tests/data/inspection_phase5_routes.json | 79 条固定测试向量及明确预期 |
| backend/weather-api/tests/inspection_phase5_fixtures.py | 可控分类/工具/历史，真实执行器和 ToolRuntime 的评估驱动 |
| backend/weather-api/tests/test_inspection_phase5.py | Profile/注册/白名单、前置、Composer 事实/预算/故障与语料验收 |
| backend/weather-api/tests/test_inspection_multi_agent.py | 更新阶段五的独立原理/依赖建议、部分成功、来源和新增 Trace 预期 |
| backend/weather-api/tests/test_inspection_routing.py | 默认开启与独立任务的路由回归 |
| backend/weather-api/tests/test_inspection_perception.py | 隔离 Composer 网络；保留原分割/权限/告警确认合同测试 |
| backend/weather-api/tests/test_inspection_perception_report.py | 更新复合任务中“P 失败仍保留独立 K 成果”的预期；不改报告实现 |
| backend/weather-api/tests/verify_inspection_phase5.py | 真实 Qwen 的单/并行/依赖链路、实际调用数与延迟记录 |
| docs/experiments/inspection-agent-profiles.json | 三个实际 Profile 的完整定义 |
| docs/experiments/inspection-phase5-routing-evaluation.json | 固定集一次完整运行的所有指标、分母和逐例结果 |
| docs/experiments/inspection-phase5-live-qwen.json | 真实 Qwen 链路、受控 Composer 引用、输出与时序 |
| docs/inspection-agent-phase5.md | 本验收、设计、实验结果和扩展说明 |

## 增加 DeviceAgent / PatrolAgent / ReportAgent

1. 新业务工具先实现固定服务端目标、参数合同、真实用户权限及结果合同。写操作另有确认与幂等，不因注册 Profile 而自动获得控制权限。
2. 定义完整冻结 AgentProfile；InputContract.task_types 对应已有 device_query/patrol_command/report_query，附件和 prerequisites 用 tuple 声明；OutputContract 扩展相应实时结果验证。
3. Agent 继续使用 execute_agent，AgentPolicy 绑定该 Profile 的 tool_scope；禁止复制执行循环、缓存、熔断或记忆系统。
4. 服务端启动配置用 `registry.with_agent(profile, factory)` 生成新注册表，再注入 Orchestrator。当前注册表不允许原地修改，能力重复注册会拒绝。例如 ReportAgent 可声明 prerequisites=('alarm_query',)，由 Orchestrator 先执行 Inspection，再交接审计后的结构化结果。
5. 新增结果归一化/校验和固定事实渲染，以及权限、依赖失败、时限、工具白名单、隔离和固定评估用例。需要多轮继承新业务时再显式扩展既有 task_context 的受信任状态类型，而不是把任意历史助手文字当成状态。
6. 确认契约/工具齐备后注册；当前没有虚称 Device/Patrol/Report 已实现，也不会让 unknown 自动进入这些未来能力。

最后的来源标记/取消说明及发布复查：新增 task_origins 区分真实 LLM、上下文恢复与服务端守卫；取消不再显示“请重试”的误导提示。相关 Profile、Resolver、Composer、多 Agent 与路由测试最后 51 项通过（17.179 秒），`git diff --check` 通过。与实施基点比较，`perception_report.py`、前端源码、SegMAN 和 Java 分割控制器无代码变更。
