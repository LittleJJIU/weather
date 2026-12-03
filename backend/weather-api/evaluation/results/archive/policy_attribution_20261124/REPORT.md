# EvidenceLedger 三级知识归因实验（2026-11-24–25）

分支：`feat/inspection-agent-intent`；修改前基线：`5914a8d`。所有统计来自对应 `runs.json`，未使用格式示例中的数字。

## 结论与实验边界

一般项目评估建议不再因出现“项目要求”“正式 SOP”而自动被拒绝；明确资料归因仍必须满足真实来源、审批状态和内容支持三项检查。16 条同组确定性对照从 13/16 正确变为 16/16 正确，修复 1 个误拒并阻断 2 个旧规则放行的不安全引用。

真实 Qwen3-8B 与真实只读 BGE/Chroma 联调，告警查询和 SegMAN 工具输出使用上一轮固定合成数据。D 使用实际可解码的 16×12 PNG，不能把它称为真实裂缝识别质量实验，也不能称为真实 SQL/SegMAN 全链路。
同一模型、GPU7 与部署参数（中途曾停止并重新启动临时实例）、业务时间、附件 SHA 与知识索引（126 Chunk，4 文档）保持一致。RAG Rewrite/Rerank 默认配置未改；真实模型输出及召回集合仍可能变化，5 次/场景仅供诊断，不能证明因果或统计显著性。

## 实测结论与人工复核

**本轮没有达到真实 Composer 成功率提升目标：修改前 4/10（40%），最终 0/10。** 平均 Composer 耗时由 4468.6 ms 变为 5247.4 ms；负载未严格控制，不能解释为可靠性能变化。全部最终失败位于 section_content，无超时、JSON/Schema 错误或未知引用错误。最终 6 次 unsupported_project_requirement：4 次 approved_source_required、2 次 content_not_supported；另有 4 次 unbound_business_quantity。

人工检查了最终 10 条 fallback；没有再发现前述草案冒充正式要求或直接修补措施的漏检，告警数据/px 单位和来源身份正确。但本轮无最终 LLM 通过样本，不能据此证明模型能成功且安全地综合回答。详见 manual_review.json。D fallback 偏长、建议重复，部分答案仍含 Agent/Spring 等内部实现信息；本轮没有改变其组织逻辑。

“应按照项目经批准的 SOP 执行复核”一类表述可能是未来遵循建议，也可能暗示当前已有可用规定；现有规则无法安全区分时仍保守拒绝。不要把这 4 次全部认定为真实危险输出。同样，两次“根据草案资料……”自由概括不能建立直接支持，不等于已证明内容全错。中间实验中“工具失败时不得默认为0条”受到未绑定数值规则拦截，属于后续需要单独评估的假设数值边界，本轮未修改 NumericFacts。

## 修改前后样例

确定性原例：`建议结合实际项目要求及专业评估确定后续处理措施。` 修改前报 unsupported_project_requirement；修改后归为 GENERAL_ADVICE 并正常返回。`根据项目SOP，必须立即封桥。` 仍拒绝。`参考巡检SOP草案第7.2节，可优先核查原始图像。` 只有真实章节、未批准状态和直接正文支持同时满足时才通过。

真实 B 修改前第 2 次（llm）建议摘录：

> 根据最近三天的危险裂缝告警记录，需按项目经批准的 SOP 执行人工复核，确认裂缝真实性及结构影响。

这段审批语义与本轮全部未批准来源存在冲突/歧义，不能仅因 llm 模式就认定安全。

真实 B 最终第 2 次（fallback）保留总数 2、ID 24/26、原始日期和全部宽度；建议摘录：

> 建议排除误检，安排人工复核。后续跟进：定期监测裂缝变化情况，确保安全措施到位。自动等级仅作为筛查线索，不能替代人工复核。
>
> 参考：巡检 SOP 第 7.3 节（草案，尚未正式批准）。

这里仅展示摘录，完整未改写原回答保存在 runs.json。原有预算口径不变：budget_model_calls 包含主链路，timing.model_calls 还统计 RAG Rewrite/Rerank；本轮最终 B 为 8、D 为 9 次实际调用，每次 Composer 仅 1 次，没有新增模型判定器。

## 原因和实现

旧 `answer_evidence.py` 的 `render_prose()` 在约 224–235 行把文档归因、一般建议及强制措施混在一个正则条件中，并按逗号拆句，再取最后一段要求已批准原文包含。结果是“结合实际项目要求及专业评估”被当成现行项目规定；另一方面，“参考草案”只要有引用就可能越过内容支持检查，且文档身份没有和具体支持 Chunk 绑定。

新增 `app/services/inspection_agent/policy_claims.py`：分类仅由服务端语法规则产生，模型声明无效。先检查具体时限/阈值、业务强制措施和封桥/加固/停用等高风险操作，再识别完整的未来咨询语法、真实草案归因和正式要求。逗号不再切断“根据 SOP，建议……”的归因范围；多句各自验证，较弱句不能覆盖较强句。

| 等级 | 检查 |
|---|---|
| GENERAL_ADVICE | 不要求批准来源；不得宣称文档具体规定。未来咨询需完整语法匹配，不以“建议”一词豁免。全部事实、单位、执行状态校验继续生效。 |
| DRAFT_REFERENCE | 引用必须存在于本轮已审计来源，来源未批准，文本保留草案语义；文档、章节和完整实质内容须由同一个 Chunk 支持。 |
| APPROVED_REQUIREMENT | 真实引用 + 原有服务端 `approved()` + 同一来源直接支持。批准必须同时满足可信 `knowledge_status=verified` 和批准状态，不接受模型自报 approved。 |

内容支持使用 NFKC、空白和终止标点规范化后连续原文匹配，仅剥离文档标签及弱建议前缀；不删除否定、条件、数字、单位或实质行动，不跨 Chunk 拼接。外部上下文的条件、例外、否定或范围限制不能被截掉。无法确定的自由改写保守拒绝。
审批状态说明可由已审计元数据支持，但“当前文档为草案”不能为附带的新措施提供内容支持。可单独表达未来遵循正式规范；不能通过拆句、删除引用或换成“建议”逃避实际归因校验。

原 `unsupported_project_requirement` 对外错误码保留，内部通过安全枚举细分 `missing_source_refs`、`unknown_source_ref`、`approved_source_required`、`draft_status_mismatch`、`content_not_supported` 等原因。没有增加 Debug、Trace、SQL/Redis 字段；这些内部原因仅在本次实验文件中统计。

Composer 保留严格 JSON Schema、事实槽位、fact_refs/source_refs、一次模型调用和现有超时。补充三级归因 Prompt，并修正 `reference_only` 输入提示中“所有分析必须处于草案语境”的冲突；一般建议可自然表述，真正引用资料的具体观点仍需原文支持。

## 真实 Qwen 对照

B：查询最近三天危险裂缝告警，并结合 SOP 给出处置建议。D：检测裂缝图片，并结合裂缝识别说明给出建议。

| 版本 | 场景 | 调用/LLM 成功 | 成功率 | 项目要求拒绝 | 未绑定数值拒绝 | Composer 平均 ms | 超时 |
|---|---|---:|---:|---:|---:|---:|---:|
| before | B | 5/1 | 20% | 3 | 1 | 4480.7 | 0 |
| before | D | 5/3 | 60% | 1 | 1 | 4456.5 | 0 |
| before | ALL | 10/4 | 40% | 4 | 2 | 4468.6 | 0 |
| intermediate_strict | B | 5/0 | 0% | 3 | 2 | 4175.5 | 0 |
| intermediate_strict | D | 5/0 | 0% | 2 | 3 | 4928.8 | 0 |
| intermediate_strict | ALL | 10/0 | 0% | 5 | 5 | 4552.1 | 0 |
| intermediate_prompt | B | 5/0 | 0% | 1 | 4 | 5142.8 | 0 |
| intermediate_prompt | D | 5/1 | 20% | 1 | 3 | 6189.0 | 0 |
| intermediate_prompt | ALL | 10/1 | 10% | 2 | 7 | 5665.9 | 0 |
| after | B | 5/0 | 0% | 3 | 2 | 4784.7 | 0 |
| after | D | 5/0 | 0% | 3 | 2 | 5710.2 | 0 |
| after | ALL | 10/0 | 0% | 6 | 4 | 5247.4 | 0 |

`intermediate_strict` 为三级验证已启用、尚未修正冲突提示的完整 10 次中间实验，全部保留，未混入最终 after。`intermediate_prompt` 为修正提示后的完整 10 次试验。人工检查发现它的 fallback 中仍存在“项目中要求……”及带版本标题的“SOP 中规定……”两个漏检，已补充精确回归并收紧同一语法归因规则；该中间版本不能作为安全性通过证据。后续 `interrupted_scope_check` 试跑还暴露了带“安全管理”修饰的项目归因及直接表面修补建议；已扩展同一归因/高风险措施规则并加入回归，最终 after 使用修复后的代码。部分试跑单独保存，不混入成功率对比。一次中断试跑不计入任何成功率分母。

阶段/错误码和逐次数据见 `comparison.json` 及各目录 `runs.json`。所有 Composer 被调用的样本均计入；未调用和超时单独统计。当前计数是首个拒绝原因，不表示回答只有一个问题。数值校验先于归因校验，可能使包含两类错误的同一回答首先计入 `unbound_business_quantity`，不能把项目拒绝数量下降直接解释为语义改善。

## 事实、来源和调用边界

固定告警：ID 24，2026-11-22 10:12:00，1.5–3.2 px；ID 26，2026-11-20 09:35:00，1.2–2.75 px。查询总数 2，平均宽度分别 2.3 px/未知。D 固定最小/最大/平均宽度 2/4/3 px，裂缝像素 10。`business_fact_checks` 检查最终回答，`source_identity_valid` 检查四字段来源和当前真实索引身份。
模型拒绝的文本不会进入最终回答；fallback 继续展示服务端核实的数据和必要限制。KnowledgeAgent 失败不能借用它未审计的 Chunk；对应已有回归保留。
`boundary_checks.json` 验证 NumericFacts、路由、权限调用执行、工具来源审计、Debug 和预算控制与基线逐字相同。未修改 RAG、工具调用机制、全局 60 秒或预算 7；没有新增单请求模型调用。各样本实际调用数保存在 timing 中，随现有 Agent 循环/RAG 行为变化。

## 测试与变更文件

全量最终回归：847 测试，2 失败，4 错误，1 跳过，耗时 250.896 秒。详情 `regression.json`。
既有的 `/datasets/events/C:/secret` 路径拒绝和 TCP JPEG 子进程退出用例已在未改的 `5914a8d` 独立重现；不属于本轮修改范围。MySQL SELECT FOR UPDATE 集成用例因环境跳过。
新增 18 个三级分类/支持性/业务防线测试；定向安全组 25 项通过，较大的定向兼容组 84 项通过。两项旧多 Agent 测试的来源正文此前与答案不相干，现将合成资料改为确实包含被引用的内容，保持并行、部分失败、来源身份和模型调用数断言。规范正例资料补充真实 SOP 类型和标题；自由草案改写的旧放行断言改为拒绝，并另设精确支持正例。

- `app/services/inspection_agent/policy_claims.py`：新增分级与内容支持辅助逻辑。
- `app/services/inspection_agent/answer_evidence.py`：接入分级检查，移出混合规则；其他业务校验保留。
- `app/services/inspection_agent/response_composer.py`：仅更新归因和来源范围提示。
- `tests/test_inspection_policy_claims.py`：新增回归。
- `tests/test_inspection_autonomous_answers.py`、`tests/test_inspection_composer_evidence_diagnostics.py`、`tests/test_inspection_multi_agent.py`：兼容新的严格支持协议。
- `scripts/evaluation/diagnose_policy_attribution.py` 和本目录：复现实验及数据报告。

## 剩余问题与 claim_id

原文支持检查有意保守：同义改写、多命题 Chunk 的条件作用域、跨句回指与自由概括不能可靠证明支持时继续拒绝，不能通过调整关键词、删引用、改称一般建议或引入未审核语义相似度强行放行。
有必要进一步评估结构化 `claim_id`：由可信资料审核流程产出原子命题、批准状态、适用范围、条件/例外、单位及允许的语义变体，并绑定真实 Chunk 与版本。模型只能引用已审核命题，不能自行创建“可信 claim”。本轮未新增自动放行通道或 LLM 判定器。
after 与回归测试存在部分 CPU 负载重叠，未控制整个服务器的负载；耗时仅作记录，不能据此推断性能改善。
不能把 Composer 的变化当成 RAG 准确率提升，也不能以 mode=llm 作为语义正确证明。统计仅供诊断；最终能否提升真实 Composer 成功率以本报告 after 实测为准，未达成的部分如实列出。
