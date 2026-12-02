# Weather ResponseComposer 证据校验专项实验

日期：2026-11-24；分支：feat/inspection-agent-intent；实验前基准：5d09b5e。先运行仅增加阶段诊断的基线，再针对实际拒绝做最小修复。

## 实验范围与计数

- 真实 Qwen 联调使用既有 Qwen3-8B 与仓库启动脚本（GPU7、18080、8192上下文、0.6显存比例、原Hermes工具解析）；不升级模型或依赖。服务原先未启动，连接失败批次单独留在service_unavailable_attempts，不算证据拒绝。随后按原参数临时恢复服务用于实验；最终已停止所启动实例，GPU7恢复空闲，实验前18080未监听的状态保持。
- BGE/Chroma读取原126 Chunk索引，全部组读取前后digest核对。告警数据固定为2条：ID24，11月22日10:12，1.5–3.2px，平均2.3px；ID26，11月20日09:35，1.2–2.75px，平均未知。
- 固定业务时钟2026-11-23 00:00 Asia/Shanghai，使查询窗口覆盖相同记录。D使用固定16×12有效PNG（各组attachment.png，SHA相同），SegMAN工具输出为经过契约验证的合成指标：2/4/3px、10个裂缝像素；不是实际图像检测质量验收。
- A/B/C/D每轮交错；基线与最终组各5轮。每请求隔离ToolRuntime/SQL/Redis缓存，复用Embedding/索引对象，不修改生产数据。检索词/返回Chunk/Agent回答允许真实模型自然变化，不强制路由或RAG工具选择。
- composer_called指模型适配器已启动尝试，成功指通过Ledger且采用LLM输出（mode=llm），不等于项目资料已批准或整体任务全部完成。单Agent跳过不进入成功率分母。超时/模型不可用与内容证据拒绝分开统计。
- composer_ms为客户端墙钟时间；input_chars只计序列化业务payload，不含系统Prompt与Schema。基线基础Prompt长度为1141字符；最终基础Prompt及动态来源政策另有增加，不能把payload长度当作全部推理输入。输出长度为返回content字符串长度，不采集Token、Prompt正文或原始模型JSON。
- n=5仅供定位，调参也使用这些问题，不能推断未见问题上的成功率或统计显著性；中间实验不是额外抽样后挑选最好结果。所有记录均保留。

## 主对照：真实 Qwen

|组|请求|实际Composer调用|LLM通过|超时|成功率（全部调用）|排除超时后|Composer均值ms|payload均值字符|输出均值字符|
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
|before|20|10|1|0|0.1|0.1|6116.122|4901.4|533|
|after|20|10|6|0|0.6|0.6|4705.704|5005|452.6|

|场景|基线 请求/调用/通过|最终 请求/调用/通过|
|---|---|---|
|A|5/0/0|5/0/0|
|B|5/5/0|5/5/3|
|C|5/0/0|5/0/0|
|D|5/5/1|5/5/3|

A=告警查询；B=告警+SOP（重点）；C=人工复核知识；D=检测附件+识别说明。A/C跳过Composer的结果单独统计，不计作Composer成功。完整Agent状态、模式、错误码、每次输入/输出长度与耗时、真实sources、最终回答均见各组runs.json。

## 阶段与规则触发

|失败阶段|基线|最终|
|---|---:|---:|
|model_request|0|0|
|model_response|0|0|
|json_parse|0|0|
|schema|0|0|
|references|0|0|
|summary|5|0|
|section_title|0|0|
|section_content|4|4|
|missing_parts|0|0|
|result_construction|0|0|

计数是每个输出遇到的第一个失败；后续规则未执行，不能据此断言其他内容没有问题。JSON、结构、引用或超时没有触发的阶段记0次（耗时跳过仍为null）。

- before规则：{"unbound_business_quantity": 8, "unsupported_project_requirement": 1}；fallback：{"composer_inconsistent_unbound_business_quantity": 8, "composer_inconsistent_unsupported_project_requirement": 1}
- after规则：{"unbound_business_quantity": 1, "unsupported_project_requirement": 3}；fallback：{"composer_inconsistent_unbound_business_quantity": 1, "composer_inconsistent_unsupported_project_requirement": 3}

## 真实错误、局部误判与证据边界

|案例|实际表述/证据|判断及处理|
|---|---|---|
|基线B1–B5|“共发现2条危险裂缝”等；真实数据是2条告警|不能把告警记录数变成独立裂缝数。真实未验证业务断言，保留拒绝；B2另声称“项目批准的SOP”，本轮无批准来源。|
|基线D2|“裂缝像素占比5.21%”；服务端10/(16×12)=5.2083…%，显示5.21%|局部表述真实、名称未识别。先写失败用例，再仅增加该名称，仍用原Quantity.verify校验单位、数值、精度和图像尺寸。不能因此认定整个原输出都应被接受。|
|中间D4|“最大宽度（4.00 px）高于平均值（3.00 px）”|局部数值与关系均真，原语法不支持。新增有限括号比较形式，同时验证两端字段、单位、数值、比较方向和显示精度；反向/错值/mm仍拒绝。|
|来源协议中间D2|“当前文档为草案，实际操作应结合正式SOP”|这是前瞻性地建议遵循正式规范，不是宣称本轮取得批准文件。新增完整子句fullmatch；追加“必须封桥”、写入、单位换算仍逐句接受原校验并拒绝。|
|基线D1/D5|“占图像5.21%”|数值恰好等于像素比例，但未明确量纲/指标，不能据此推断物理面积占比。保留未绑定数量拒绝，Prompt要求明确指标/真实槽位。|
|基线D3|unsupported_project_requirement，保留的首句片段不是实际项目要求子句|早期只留首句，无法由片段判定该完整拒绝是真错还是误判，不作肯定结论。后续实验改为在内存中重放查找同错误码句段，仅保留80字以内片段，绝不以拆句结果替代整体接受。|
|Mock草案归因边界|“根据巡检SOP草案，可优先核查原始图像”|已验证的局部误判，裸归因前缀也触发审批规则；本轮不把草案关键词当全局豁免，不放开此规则。对应保守限制保留为剩余问题。|
|Mock真实不安全|无批准支持却“必须立即封桥”；未知source_ref；真实Chunk引用不相关要求；px写mm|均继续拒绝。批准来源也必须原文支持具体要求；ID存在不代表内容蕴含。|

## 最小修复与代码位置

- response_composer.py：分开记录model_request/model_response/json_parse/schema/references/summary/section_title/section_content/missing_parts/result_construction；只记录固定代码、下标、数量、长度。旧composer_fallback_reason保留。
- Prompt将summary明确为空，分析放到带fact_refs/source_refs的section；不再在缺少引用机制的summary承载事实或项目要求。业务数字使用真实fact_values槽位，不能把告警数当裂缝数。保留JSON Schema、max_tokens=800、原(3,12)传输超时与单次模型调用。
- 输入前端增加服务端source_scope（no_sources/reference_only/approved_available）和对应系统层政策，按真实approved()与审计来源构造。Agent自称批准不改变权限；真实source_refs继续保留，不以删引用或改词掩盖未经支持的要求。
- numeric_facts.py：括号比较限定完整独立子句，否定前缀/后缀不能借用真实端点蒙混通过；仅扩展上述两个经过定向验证的有限度量表述，渲染仍来自同一服务端Quantity；未知值、错误字段、mm、缺少比例维度及反向关系仍拒绝。
- answer_evidence.py：正文显式文档归因必须有section的真实source_refs，不能只检查引用数组而忽略正文假引用；对无来源的参考SOP/具体章节归因新增unverified_source_attribution拒绝。_policy_deference仅识别完整“实际/具体操作应/需结合正式(批准/审批)的SOP”子句。其他正式项目要求的approved与原文直接支持校验不变，引用真实性、操作声明和业务事实检查不变。
- request_timing.py/orchestrator.py：请求内线程安全阶段快照，超时冻结，未启动模型的阶段不冒充调用；不写入近期Trace。chat_debug.py：封闭阶段/错误码/来源范围及严格数值投影，沿用管理员+开关门禁；不写SQL、Redis、会话或幂等收据。
- 新增tests/test_inspection_composer_evidence_diagnostics.py、tests/test_inspection_composer_ratio_alias.py，扩展tests/test_inspection_chat_debug.py；实验脚本scripts/evaluation/diagnose_composer_evidence.py；scripts/evaluation/check_composer_evidence_rules.py可在不调用模型的情况下重放原始5d09b5e与当前规则探针。路由、工具权限、RAG Rewrite/Rerank、Chroma、KnowledgeAgent工具调用、60秒/7次预算均未修改。

具体定位：未支持项目要求 answer_evidence.py:233；未绑定数量 :241；无来源正文归因 :197；引用校验 :94；本轮窄范围兼容 :44；未绑定范围 numeric_facts.py:144；比例名称 :18；括号比较 :186；Composer阶段记录 response_composer.py:550；来源真实性 response_composer.py:436 / tool_results.py:5；Debug投影 chat_debug.py:87，门禁 app/api/v1/inspection_agent.py:495。完整路径见diagnosis.json的code_locations。

## 中间结果（不并入主成功率）

- candidate_summary_only：20条已完成记录，Composer调用10次，采用LLM 2次；{"unsupported_project_requirement": 5, "unbound_business_quantity": 3}。仅收紧摘要与增加比例名称不足以消除SOP/其他度量表述问题。
- candidate_source_scope_interrupted：13条已完成记录，Composer调用6次，采用LLM 2次；{"unsupported_project_requirement": 3, "unbound_business_quantity": 1}。发现“遵循正式SOP”误判后主动停止；1条在途请求清理后丢弃，不构造其结果，未完成5轮不作最终比较。
- candidate_before_boundary_guard：20条已完成记录，Composer调用10次，采用LLM 6次；{"unsupported_project_requirement": 2, "unbound_range_field": 1, "unbound_business_quantity": 1}。完整5轮中间结果；后续增加比较完整子句边界和无来源正文归因保护，以最终组为提交版本的主对照。
- candidate_boundary_interrupted：7条已完成记录，Composer调用3次，采用LLM 3次；{}。发现“遵循正式SOP”误判后主动停止；1条在途请求清理后丢弃，不构造其结果，未完成5轮不作最终比较。

## 修改前后回答样例

### before B1：fallback

```text
查询范围：2026-11-20 00:00:00 至 2026-11-23 00:00:00（Asia/Shanghai）。
共查询到2条危险裂缝告警。
ID=24；危险裂缝；2026-11-22 10:12:00；最小宽度1.5px；最大宽度3.2px；平均宽度2.3px
ID=26；危险裂缝；2026-11-20 09:35:00；最小宽度1.2px；最大宽度2.75px；平均宽度未知

建议安排人工复核。
立即评估：对所有危险裂缝进行现场评估，确认裂缝是否持续扩大或存在结构安全隐患。
所有“危险裂缝”必须按照项目经批准的人工复核/处置 SOP 执行。
自动等级仅作为筛查线索，不能替代人工判断。

参考：巡检 SOP 第 7.3 节（草案，尚未正式批准）。
```

### after B1：llm

```text
查询范围：2026-11-20 00:00:00 至 2026-11-23 00:00:00（Asia/Shanghai）。
共查询到2条危险裂缝告警。
ID=24；危险裂缝；2026-11-22 10:12:00；最小宽度1.5px；最大宽度3.2px；平均宽度2.3px
ID=26；危险裂缝；2026-11-20 09:35:00；最小宽度1.2px；最大宽度2.75px；平均宽度未知

建议详细记录裂缝位置、宽度及发展情况，并及时上报负责人。
根据最近三天的危险裂缝告警记录，需按项目经批准的 SOP 执行人工复核，确认裂缝对结构安全的影响。
所有操作应基于系统只读工具调用，确保数据安全。

参考：巡检 SOP 第 7.3 节（草案，尚未正式批准）。
```

## 最终仍拒绝的具体案例

最终B3：unbound_business_quantity。模型把两条告警写成两条裂缝，并声称按项目经批准SOP执行；无独立裂缝计数/批准依据，保留拒绝。首次错误是数量，不能由此推断其余审批表述已独立验证。最终D3：unsupported_project_requirement，句段“建议结合实际项目要求及专业评估确定后续处理措施”属于合理的一般流程建议，宽泛项目归因规则仍保守拒绝。最终D4：“根据项目规范判断是否需复检或记录”；B5：“依据SOP，应记录裂缝位置、宽度及变化情况，并上报负责人”，均为unsupported_project_requirement；属于未核实批准/内容的归因，存在一般咨询解释，但未据截断片段断言整个输出安全。完整错误码和片段见diagnosis.json。中间版本另发现零条记录的反事实安全说明、正式SOP操作的其他词序会误判，这些没有用关键词替换或全局豁免掩盖。

## 回归与质量检查

完整后端828项：825通过、2项失败、1项跳过（245.866秒）；巡检相关607项在完整套件中无失败，loader计数验证，并非重复跑后叠加。两项失败是test_evidence_tracking的C盘样式路径校验与test_robot_video的TCP JPEG线程停止检查；在实验前5d09b5e隔离副本中均同断言复现（2项、0.298秒），对应代码本轮未修改。跳过项需要真实MySQL的SELECT FOR UPDATE。新增18个测试方法通过；最新43项定向保护测试全部通过（13.666秒，包含于完整套件不重复计数）。详见regression.json。固定Ledger探针17例中，10个不安全例最终均拒绝，7个合理例中6个允许、1个草案归因前缀仍拒绝；基线无来源正文假引用曾被接受，本轮新增拒绝。Mock回归与真实Qwen统计分开，不用Mock成功率替代真实结果。全局调用预算、Composer单调用、审批/来源/字段事实负向用例均须通过。

质量自动检查仅证明已列出的数量/ID/时间/宽度与四字段来源身份；不把“Agent success”或“mode=llm”自动认定为完整语义正确。after B1中“按项目经批准SOP执行”可解读为一般合规遵循，不能据此证明本轮草案已批准；“只读工具调用”提示也偏离现场处置问题，需要继续改进针对性，详见manual-review.json。最终回答样例和被拒片段供人工复核。主对照的告警ID在最终消息中各出现一次，A/B/D业务测量未出现数值mm换算，四字段来源匹配索引且草案提示保留。基线C5与一个中间C3的单Agent一般知识回答含未附来源的0.5mm阈值示例，属于另需语义审查的内容，不是本轮px换算，也不计入Composer分母；该单Agent生成未修改，不能宣称其前后差异由Composer修复造成。见quality-checks.json。源审批状态不足时保留草案提示和degraded语义，不能宣称正式SOP任务完全完成。

## 剩余问题与后续

1. 模型仍可能产生未绑定字段、把告警数写成裂缝数或不准确SOP归因；对应拒绝继续有效，不以成功率为由接受。
2. “根据SOP草案”的宽泛前缀校验仍可能拒绝合理草案归纳；若继续修复，须先定义完整、可检验的归因/内容支持协议，而非按草案关键词豁免。
3. 有限度量语法并非任意自然语言蕴含验证；本轮仅增加有实际案例和反例测试的形式，不全局放开自由数值。明确SOP/项目文档归因已新增来源绑定，但此有限语法不构成任意自然语言文档出处/语义的完备验证。
4. 低样本对照受模型输出与共享负载影响；不能把Composer成功率变化描述为RAG准确率提升。正式已批准来源的正向/无关要求拒绝在Mock中覆盖，真实索引本轮来源均未核实为批准规范，不作真实批准SOP验收。

产物：各组runs.json/summary.json、diagnosis.json、rule_probes.json与回归结果；JSON结果只保存最终用户回答、有限拒绝片段与安全诊断数值/枚举（来源ID/标题/章节为正常sources字段），不保存Prompt/Chunk正文或完整模型原始响应。
