# EvidenceLedger 核心事实校验简化报告

分支：`feat/inspection-agent-intent`。本次只记录修改后结果，未运行旧方案基线或计算提升百分比。

## 修改内容

- `policy_claims.py`：删除完整三级归因分类、一般建议逐字证明、草案后续逐动作证明。普通人工复核、监测、复测、风险排查及上报可自然表达；来源已审计且身份正确即可引用草案，不检查其普通措辞是否与 Chunk 连续一致。
- 删除 `draft_advice.py`：在线无 AdviceAtom、动作/对象词典或等价证明。历史评估脚本只清理已删除文件的元数据依赖，本轮不运行旧对照脚本。
- `answer_evidence.py`：保留数值、单位、ID、日期、类型、未知值、分割引用和统计绑定；保留并补齐明确的未执行检测声明、告警记录与图像检测区分、FAILED/NOT_SEARCHED 不得描述为空检索。
- `response_composer.py`：保持 JSON Schema、fact_refs/source_refs 和事实槽位。输入改为已审计分析材料、事实键及绑定槽位，不再提供完整告警记录要求模型复述；检测输入不重复灌入权威指标报表。最终业务结果和来源始终由服务端渲染。
- 展示去重在整段事实校验之后执行：只去掉重复的可信字段陈述，不靠删除错误数字或强制要求来使回答通过；保留条件、比较、分析与必要限制。

## 保留的硬约束

来源必须属于本轮已审计结果；文档/章节引用核对真实元数据，失败 Agent 的未审计 Chunk 不能成为正式引用。HTTP sources 仍为 document_id、chunk_id、title、section 四字段。

审批状态只取可信元数据，不能把未批准资料说成已批准。“尚未正式审批”等否定不会被当成肯定批准；未来建议查阅通用规范不等于声称已经取得该文件。

具体时限、工程阈值、高风险工程指令和明确强制项目条款仍要求真实批准来源及足够内容支持；严格原文支持仅用于这些硬要求，不再用于一般 SOP 内容。普通流程用“要求”等词不自动升级为正式强制规定。

NumericFacts 未修改：错误总数、ID、发生时间/查询范围、宽度、缺失值、px/mm 换算、告警条数冒充独立裂缝等仍拒绝。未知平均宽度不能编造；查询失败不能当无告警；没有实际分割不能声称已经完成图像检测。

未新增 Judge、Embedding 或线上模型调用链，Composer 每次仍至多一次模型调用；60 秒请求预算、模型预算、路由、工具权限、RAG 和 SQL/Redis 架构不变。

## 测试结果

定向组（EvidenceLedger、Composer、Multi-Agent）：129 项通过。

后端全量：855 项，852 通过、2 失败、0 错误、1 跳过，耗时 265.018 秒。

两个失败与已知问题一致：`/datasets/events/C:/secret` 路径拒绝、TCP JPEG worker 未及时退出；本轮未改对应代码。MySQL SELECT FOR UPDATE 集成用例因环境跳过。预期的仿真错误日志没有计为 unittest 错误。

原来的“普通 SOP 必须连续匹配”“草案必须逐动作证明”等断言已调整；业务事实、审批、伪造来源、未执行操作、虚构封桥/加固/停用等必要安全反例保留。新增权威事实不被覆盖、校验后去重、模型数字错误仍 fallback、未知平均值和检测状态回归。

## 本次真实 Qwen 冒烟

四个输入分别为纯告警查询、告警与 SOP 建议、图片识别与知识库说明、无 SOP 来源的一般建议。所有执行计划均使用原路由真实运行结果，未为测试强制指定 Agent。

模型为真实 Qwen3-8B，B/D 使用实际只读 BGE/Chroma；告警数据和 SegMAN 使用固定 Mock，D 有真实可解码 PNG，E 使用审计的 Mock EMPTY 工具结果。这是实际多 Agent 应用流程中的模型联调，不是生产数据库/SegMAN 部署全链路验证。

业务时钟固定 2026-11-23：查询范围 11-20 至 11-23，总数 2，ID 24/26，最大宽度 3.2/2.75 px，平均宽度分别 2.3 px/未知；D 固定最小/最大/平均宽度 2/4/3 px、像素 10。

| 场景 | 实际 Agent | Composer | fallback 原因 | sources 数 | 实际模型调用数 |
|---|---|---|---|---:|---:|
| A | inspection_agent、knowledge_agent | llm | 无 | 0 | 5 |
| B | inspection_agent、knowledge_agent | llm | 无 | 3 | 8 |
| D | perception_agent、knowledge_agent | fallback | composer_inconsistent_unbound_business_quantity | 3 | 8 |
| E | inspection_agent、knowledge_agent | llm | 无 | 0 | 5 |

调用数统计包括原有 RAG Rewrite/Rerank，和 budget_model_calls 的预算口径不同；没有提高预算。单次样本只说明本次行为，不据此推断长期成功率。事实与来源核查见 verification.json，原始最终回答、实际路由/状态、耗时及安全错误码见 smoke/runs.json。

## 剩余边界

普通知识不再由程序验证语义忠实性，来源真实并不等于每句模型归纳都正确；知识理解与针对性由模型负责。本轮人工抽查单独记录，不使用离线或在线 LLM Judge。

模型若仍自行重复数字、未使用可信槽位、编造已执行操作或正式强制要求，仍会进入相应事实/执行/来源校验 fallback；JSON 错误、超时和调用预算限制也保留。不得为了消除这些 fallback 放宽数值真实性。

实际路由若仍为纯查询增加 KnowledgeAgent，本轮不修 IntentRecognizer/CollaborationResolver；回答冗余、泛化建议及内部实现词语仍需按实际冒烟记录判断，不能把本轮简化宣称为 RAG 准确率提升或完整语义验证。

### 人工核查与尚存问题

- A、B、E 本次为 llm，D 为 fallback；未出现普通建议原文或动作/对象证明失败。D 的实际错误码为 `composer_inconsistent_unbound_business_quantity`：模型写“最大裂缝宽度为4.00 px，比平均宽度高1.00 px”，未遵循现有可信数值绑定规则。本轮未放宽 NumericFacts。
- 四条最终响应的权威数字、四字段来源、草案提示核查通过；E 没有来源，不构造项目出处。原知识库索引未变更。
- 纯查询 A 的原路由仍执行 InspectionAgent＋KnowledgeAgent，本轮不修该问题。A 仍重复时间/数量，B 有复核建议重复，D fallback 冗长且含内部文档说明；本轮并未保证所有表达质量问题都已消除。
- D 对假设的 NONE 类别使用“无需额外处理”的泛化措辞，可能被误读为免除现场核验，应更审慎；它不是本次实际 NORMAL 检测结果的安全结论。程序不再验证一般知识归纳的语义忠实性，不能据数字正确宣称所有建议正确。

详情见 manual_review.json。未运行旧方案基线或计算提升百分比；少量冒烟不能代表长期表现。共享模型服务及生产配置未更改。

其他改动文件：相关 EvidenceLedger/Composer 测试；历史评估脚本对已删除模块的元数据兼容；仅运行本次版本的 smoke_core_evidence.py。没有新增监控接口或完整 Trace。
