# ResponseComposer 输出质量实验（2026-11-23）

基线：`7d8d19c`，分支 `feat/inspection-agent-intent`。开始时工作区干净。本地分支与已缓存的 origin 引用一致；`git fetch origin feat/inspection-agent-intent` 因 GitHub HTTPS 缺少凭据失败，无法确认远端是否另有更新。

## 修改内容

- `backend/weather-api/app/services/inspection_agent/response_composer.py`：来源展示仅保留标题、章节；同文档章节集中展示。Chunk 全文保留在 ComposerInput/EvidenceLedger 内，不自动追加到 message。
- 同文件：llm、fallback 及单知识/告警回答共用事实→分析建议→参考依据→未完成部分的呈现次序。普通单 Agent 闲聊保持直接回答；单图检测保留已有详细报告的连续段落和版式。告警与分割事实仍由既有服务端格式化函数生成，不交给 Composer 改写。
- 同文件：确定性去重仅做空白、标点、建议前缀及“进行/开展人工复核”的有限等价处理，保留不同对象、条件、数量、否定和限定词；不使用模糊相似度。保留必要安全限制，不计入建议篇幅预算。
- 同文件：先过滤整行长原文，再分句，避免短句组合绕过防复制。80 字连续完全匹配视为长原文；LLM 输出命中则 fallback。原文表格、引用块不拼入建议。
- 同文件：失败 Agent 的正文不进入 Composer，工具记录即使有成功的 RAG 结果，也不能从该失败生产者建立 verified_sources 或 HTTP sources。独立成功 Agent 的来源不受影响。
- `backend/weather-api/app/services/inspection_agent/prompts.py`：KnowledgeAgent 先回答问题、总结处理原则与行动建议、集中说明必要文档状态。原工具选择规则及 FOUND/EMPTY/FAILED/NOT_SEARCHED 区分保留。
- 测试：新增 `test_inspection_response_quality.py`；更新 `test_inspection_autonomous_answers.py`、`test_inspection_phase5.py`、`test_inspection_supplement.py` 中旧的原文展示断言。
- 实验工具：`backend/weather-api/scripts/evaluation/verify_response_composer.py`；本目录保存完整修改前后 Mock/Qwen 回答与度量。

未修改 `answer_evidence.py`、`tool_results.py` 或路由、检索、SegMAN、Memory、Trace、Monitor、Debug Summary。JSON Schema、fact_refs、source_refs、正式要求的批准状态和具体内容支持检查保留。普通建议可归纳，正式项目要求仍须直接证据支持；没有全局放宽校验，也没有增加生产 LLM 调用。

## 三种模式与 Mock 对照

`mock-before.json` / `mock-after.json` 使用真实编排、依赖传递、审计、ToolRuntime 和 Composer；模型和业务工具为 Mock。每个问题正常一次、无效 Composer JSON 一次；单 Agent 不调用 Composer，因此两次都是 single。

长度为 Python `len(message)`，包含 Markdown。重复计数为按中文句号切分后的完全重复段数，**不是同义建议识别指标**。下降主要来自移除重复原文；不能用此计数宣称所有同义建议均已消除。

|问题|模式|修改前长度|修改后长度|来源数前→后|原文/表格前→后|完全重复段前→后|
|---|---|---:|---:|---|---|---|
|1 告警数量|single|139|141|0→0|无→无|0→0|
|2 告警与 SOP|llm|587|225|1→1|有→无|6→0|
|2 告警与 SOP|fallback|597|208|1→1|有→无|6→0|
|3 人工复核|single|22|65|1→1|无→无|0→0|
|4 检测后建议|llm|186|217|0→0|无→无|0→0|
|4 检测后建议|fallback|383|381|0→0|无→无|0→0|

问题 3 变长是新增了单知识回答的简短来源标签；问题 4 的 Mock 知识 Agent 提供通用建议，没有发起 RAG，所以 sources 为空。

模式差异：single 不调用 Composer；llm 保留模型综合分析与引用校验，数据由服务端呈现；fallback 使用审计后的 Agent 分析做保守整理，不调用第二个模型。llm 与 fallback 共用版式、来源标签和失败说明，但 fallback 不具备模型语义综合能力。

### 实际回答样例（Mock，节选）

修改前，问题 2 的 llm 正文在综合建议与告警之后追加：

```text
来源 [source_1]：合成测试资料（非官方文档） / 测试章节
（已批准；版本 fixture-1；知识状态 verified；审批状态 已批准）。
> 原文：巡检人员应对照原图核对边界，记录现场复测结果，确认变化后交专业人员评估。……重复八次……
> |复核项目|方法|
> |---|---|
> |宽度|同尺度复测|
```

修改后，问题 2 的 llm 正文为：

```text
已验证业务事实
查询范围：2026-10-27 12:30:00 至 2026-10-30 12:30:00（Asia/Shanghai）。
共查询到4条危险裂缝告警。
ID=1；危险裂缝；2026-10-30 12:30:00
本页返回1条明细，总数以上述查询结果为准。

分析与建议
以下综合已取得的业务结果。
一般可先复核并记录，相关知识可结合检测结果理解。

参考依据
合成测试资料（非官方文档） / 测试章节
```

修改后 fallback 的分析为“本轮告警查询已完成。”已被识别为冗余事实而省略；保留 KnowledgeAgent 的“根据本轮真实资料，可安排复核并记录检查结果。”。完整文本见 JSON。

## 真实 Qwen 联调

真实调用本机配置的 Qwen，IntentRecognizer、领域 Agent、Composer 均真实运行；告警、RAG、分割工具使用显式合成数据。**没有验证生产告警数据库、真实 Chroma 检索或 GPU 推理，不是生产全链路验收，也不能据此证明检索准确率提升。** 问题 4 附加合成图片记录后由工具返回既定分割指标。

本目录保留修改前一轮、修改后两轮中间记录及最终一轮（qwen-after-final.json）。模型有随机波动，修改后两轮的工具选择和来源数量不同；没有强制 KnowledgeAgent 检索。表格使用最终代码的一轮；两轮中间记录保留用于展示波动，不能挑选其中的最好结果当作唯一结论。

|问题|修改前模式/长度|修改后复测模式/长度|来源数前→后|结果|
|---|---|---|---|---|
|1|single / 177|single / 183|0→0|告警总数4、ID=1、时间与分页明细保留|
|2|fallback / 1007|fallback / 753|1→1|不再输出 Chunk/原文表格；两 Agent 成功，但 Composer 内容校验降级|
|3|single / 547|single / 325|0→0|NOT_SEARCHED，通用复核建议；复测部分无证据业务表述被移除，最终 degraded|
|4|fallback / 889|fallback / 636|1→1|两 Agent 成功；保留实际本轮知识状态与来源，不伪造引用|

修改前问题 2 降级原因：`composer_inconsistent_unsupported_project_requirement`；问题 4：`composer_inconsistent_unbound_business_quantity`。两轮中间记录的复合问题都因 `composer_inconsistent_unbound_business_quantity` fallback；最终轮问题 2 因 `composer_inconsistent_unsupported_project_requirement` fallback，问题 4 因 `composer_inconsistent_unbound_business_quantity` fallback。没有声称真实 Qwen Composer 已稳定成功；llm 模式由 Mock 确认可达并接受完整审计。

第一轮修改后问题 2/4 长度为 529/722，来源数为 0/1，说明真实模型的 RAG 工具选择并不稳定。所有已展示来源均来自本轮成功且通过审计的 Agent。三轮修改后真实联调没有出现 KnowledgeAgent failed；失败隔离通过定向 Mock 编排实验验证，不能把该失败归因于此次输出格式调整。

业务事实：所有试验返回的告警总数均为合成值 4、当前页 1 条、ID=1；分割数据为最小 2.12 px、最大 4.88 px、平均 3.33 px、123 个裂缝像素。回归另外覆盖 null 宽度保持未知、数值/单位/ID 篡改触发降级。

## 来源与失败隔离

HTTP sources 始终只包含 `document_id`、`chunk_id`、`title`、`section`。合并同文档的正文标签不会合并或丢失 sources 中的 Chunk 身份。历史对话或 Agent 自称检索不能增加来源。

- FOUND：短来源标签保留；正文不自动展开原文；未批准来源注明草案参考，正式要求仍被证据校验阻止。
- EMPTY：无项目来源，可保留一般建议；不推断项目不存在相关规范。
- RAG 成功、KnowledgeAgent 最终 failed：通过完整编排故障注入确认调用过 RAG，最终来源清空、知识正文隔离、告警4条保留、状态 degraded、明确说明知识部分失败。
- Inspection 成功、Knowledge 失败：数据不受知识失败影响，不宣称全部成功，不输出失败生产者的项目要求。
- 若其他成功生产者有独立的本轮有效来源，仍可保留；不会因一个 Agent 失败而全局清空其他证据。

## 验证与限制

最终定向验证 76 项通过、0 失败（覆盖新增 12 个测试方法及相关既有测试）；全量巡检回归 557 项通过、0 失败，耗时 228.510 秒；两组有重叠，不相加。全量开始后补充的“带时间前缀的纯告警计数不重复”用例包含在最后 76 项定向验证中。定向运行命令：

```bash
cd backend/weather-api
PYTHONPATH=.:tests python -m unittest test_inspection_response_quality test_inspection_autonomous_answers test_inspection_supplement test_inspection_phase5 test_inspection_perception_report -q
INSPECTION_MULTI_AGENT_ENABLED=false INSPECTION_CHAT_DEBUG_SUMMARY_ENABLED=false PYTHONPATH=.:tests python -m unittest discover -s tests -p 'test_inspection*.py' -v
PYTHONPATH=.:tests python scripts/evaluation/verify_response_composer.py --output mock.json
PYTHONPATH=.:tests python scripts/evaluation/verify_response_composer.py --live --output qwen.json
```

旧 API 测试 mock 的是 legacy `run_agent`，需显式关闭全局多 Agent 开关以避免访问真实模型；新的编排测试直接运行 Coordinator 或明确开启路由。默认开关与生产代码未改。Debug Summary 在本机 .env 中启用，导致旧 API 的首次响应与缓存重放比较不相等；回归显式设置 INSPECTION_CHAT_DEBUG_SUMMARY_ENABLED=false，专门 Debug 测试仍自行开关验证。最初未设开关的全量尝试已中断，不计为通过结果。首轮完成的 557 项有 6 项失败：单闲聊/单图报告布局引起 4 项（已恢复原有格式），Debug 环境引起 2 项（以显式环境隔离，不改 Debug 代码）。

基线复现可用 `git show 7d8d19c:backend/weather-api/app/services/inspection_agent/response_composer.py` 及同目录 `prompts.py` 保存到临时目录，再传 `--baseline-dir DIR`。测试需要现有 Weather Python 环境及本机 Qwen 配置；输出不包含密钥。

仍有的限制：保守去重无法消除任意中文同义建议，真实 Qwen 复测仍有重叠的“专业评估/复核”建议、冗余指标和通用 SOP 式措辞；未作激进删减以避免丢失不同条件的建议。严格证据校验仍会使真实 Qwen Composer 降级。此轮未修复 KnowledgeAgent failed 根因、未改检索准确率、未增加真实业务数据连接。完整业务生产验收需要有效的业务授权环境。
