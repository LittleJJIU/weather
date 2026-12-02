# Weather Multi-Agent 执行耗时与 Composer 超时诊断

基准分支：`feat/inspection-agent-intent`，实验前提交 `e271a5c`。实验日期：2026-11-23。
本轮仅增加请求内数值计时、管理员 Debug 投影与实验脚本；没有实施性能优化。

## 实验条件与口径

- 真实联调：现有 `inspection-qwen3-8b` 服务、既有本机 BGE/Chroma（126 Chunk / 4 文档）；告警使用固定合成记录 ID 24、26。不是生产告警 HTTP 服务验收。
- 固定业务时间 2026-11-23 00:00 Asia/Shanghai；ID24 时间11月22日10:12，宽度1.5–3.2px、平均2.3px；ID26 时间11月20日09:35，宽度1.2–2.75px、平均未知。时间、单位和数值由真实审计链呈现。
- A/B/C/D各5次真实联调，按轮次交错；Mock另20次。独立 R2/R3/R4 各5次，按轮次交错，复用 R1-D 五次基线。R1先于消融，不能排除时间段/共享负载的影响；保留真实Agent选工具/生成检索词行为，模型输出也可能波动。
- 请求限制保持60秒、原预算7次、并发2；Composer原有transport timeout `(3,12)`、800输出上限、JSON Schema保持原样。没有更改Prompt、路由、权限、检索策略或生产配置。
- `total_ms`复用Orchestrator的final_result.duration_ms；不含HTTP鉴权、后续SQL/Redis写入和后台标题生成。模型次数也限定为协调链，实验直接调用Orchestrator，不是HTTP整体耗时测试。并行阶段可重叠，不能相加推算总耗时。
- `*_model_ms`测量现有模型适配器墙钟时间，含客户端处理/网络/服务排队与生成；KnowledgeAgent两次模型调用尚未细分为选工具与最终生成。`composer_input_chars`是序列化业务payload字符数，不含系统Prompt与Schema。
- null表示阶段未执行，0.0可表示实际执行但舍入为零。incomplete_stages表示请求截止时仍未完成；这类耗时为截尾测量，不是完整推理延迟。计时关闭后冻结，不接收迟到结果。
- `model_calls`是启动的适配器调用尝试；原`budget_model_calls`不变。RAG原独立线程不继承RequestControl，本轮只显式传入数值采集器，不改变其预算/超时语义。失败前的预留尝试不必然等于服务端已完成的Qwen推理。
- 每请求隔离ToolRuntime缓存以避免消融缓存污染，Embedding对象/索引复用；首轮有冷启动。样本间等待后台任务排空；drain与清理不计入请求耗时。所有读取前后索引digest核对。
- n=5，P95采用nearest-rank，等于最大值；仅供定位，不能据此承诺SLA。

## 真实 Qwen：A/B/C/D

|场景|实际执行|总耗时均值/P50/P95/最大(s)|超时|模型次数|Composer|
|---|---|---|---:|---|---|
|A|general_agent|2.343 / 1.739 / 5.827 / 5.827|0|[1]|{'single': 5}|
|B|inspection_agent/knowledge_agent|21.711 / 21.549 / 23.704 / 23.704|0|[5]|{'fallback': 5}|
|C|knowledge_agent|19.321 / 20.307 / 24.416 / 24.416|0|[2]|{'single': 5}|
|D|inspection_agent/knowledge_agent|50.975 / 52.368 / 53.905 / 53.905|0|[8]|{'fallback': 5}|

|场景|Intent|Inspection|Knowledge|Knowledge模型|RAG总|Rewrite|向量检索|Rerank|Composer剩余|Composer|
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
|A|0.001|null|null|null|null|null|null|null|null|null|
|B|4.295|9.543|2.986|2.973|null|null|null|null|46.155|7.865|
|C|2.576|null|16.74|16.728|null|null|null|null|null|null|
|D|4.407|15.924|22.219|19.73|2.456|0.912|0.736|0.76|17.432|8.406|

以上为秒、均值。每次原始毫秒数据及状态见[live/runs.json](live/runs.json)，各阶段P50/P95/最大值见[live/report.md](live/report.md)。

B的实际执行偏离预期单Inspection基线：5次均追加Knowledge与Composer，且5次均未执行RAG；本轮保持路由不变，不伪装成单Agent性能数据。C为单Knowledge，5次均未检索，sources为空，属于一般知识建议，不代表项目SOP。D为顺序Inspection→Knowledge→Composer，5次均实际RAG。
A首条5.827秒、General模型调用约0.596秒，额外冷启动/预处理不能归因于Qwen生成。
真实35次中10次single，25次多Agent均fallback（20次证据拒绝、5次超时），没有真实LLM Composer通过完整审计的成功样本。Mock的5次llm成功只证明成功路径契约。未声称Composer成功率改善。

## 模型调用次数

|场景/配置|Intent|General|Inspection|Knowledge|Rewrite|Rerank|Composer|实际总/原预算|
|---|---:|---:|---:|---:|---:|---:|---:|---|
|R1-A|0|1|0|0|0|0|0|[(1, 1)]|
|R1-B|1|0|2|1|0|0|1|[(5, 5)]|
|R1-C|1|0|0|1|0|0|0|[(2, 2)]|
|R1-D|1|0|2|2|1|1|1|[(8, 6)]|
|R2-D|1|0|2|2|0|1|1|[(7, 6)]|
|R3-D|1|0|2|2|1|0|1|[(7, 6)]|
|R4-D|1|0|2|2|0|0|1|[(6, 6)]|

D基线的8次调用中，6次进入原预算，另外2次为原有Rewrite/Rerank。模型调用数量差异是诊断发现，不是新增请求或放宽预算。

## RAG独立消融

基线Knowledge显著慢于Inspection，但RAG约占Knowledge的11%，脚本自动消融阈值未触发。为验证速度与质量取舍，另以`--ablation-only`显式运行三个独立实例配置；不修改生产默认。

|配置|Rewrite/Rerank|RAG均值(s)|总耗时均值(s)|Composer剩余均值(s)|Chunk均值|主题相关代理均值|有sources样本|超时|
|---|---|---:|---:|---:|---:|---:|---:|---:|
|R1|开/开|2.456|50.975|17.432|3|0.667|5|0|
|R2|关/开|0.934|58.834|6.905|3|0.333|5|5|
|R3|开/关|1.064|56.571|12.752|3|0.667|5|0|
|R4|关/关|0.068|51.978|18.201|3|0.333|5|0|

R4把RAG均值从2.456秒降至0.068秒，但整请求均值仍为51.978秒（R1为50.975秒），主题相关代理从0.667降至0.333。速度与质量均不支持直接关闭生产增强；不同时间段与模型波动也使该差异不能视作严格因果估计。
20条真实有来源回答的四字段身份均匹配索引，均有草案提示；所有告警回答的数量、ID、时间、宽度及未知均值检查通过，索引digest不变，详见[quality-checks.json](quality-checks.json)。主题相关代理只按预先声明的SOP7.1/7.2与裂缝说明8章节统计，不等价于人工盲审相关性。所有sources均逐条核对真实索引身份；空列表不算引用成功。来源身份正确不能证明每句话都正确。完整记录保留最终用户回答以供质量复核，不保留Prompt/Chunk正文或模型原始JSON。

## Composer超时证据

|配置/轮次|Intent(s)|Inspection(s)|Knowledge(s)|其中RAG(s)|Composer剩余(s)|Composer截至截止(s)|原因|
|---|---:|---:|---:|---:|---:|---:|---|
|R2/1|9.737|16.012|31.865|1.71|2.147|2.147|orchestration_timeout|
|R2/2|4.429|14.344|40.881|0.528|0.326|0.326|orchestration_timeout|
|R2/3|4.581|15.467|22.083|0.817|17.86|12.022|composer_model_timeout|
|R2/4|4.419|16.212|29.026|0.806|10.323|10.324|orchestration_timeout|
|R2/5|4.408|18.583|33.118|0.808|3.871|3.872|orchestration_timeout|

基线D的Composer剩余14.218–20.207秒，实际耗时6.59–10.28秒（精确值见原始数据），5次均为EvidenceLedger内容校验fallback，而非超时。不得把证据拒绝归因于超时或RAG检索质量。
R2五次有4次全局截止、1次Composer transport超时，R1/R3/R4各5次均无超时。R2/1、2、5启动时仅剩0.33–3.87秒；R2/4还剩10.32秒，但本次仍未完成，体现前置消耗与Composer延迟波动共同作用。实际复现的orchestration_timeout需按上述剩余预算解释。未完成Composer时间在请求截止处截尾；不能从2秒的截尾时间推断Composer完整生成只需2秒。
R2第3次同时复现情况B：Composer启动剩余17.860秒，但12.022秒后触发composer_model_timeout，payload为4860字符。这是原有12秒transport cap下的独立超时，不能归因于全局60秒耗尽；输入量与基线处于同一量级。只有端到端客户端时间，尚不能区分服务端排队、Schema约束与生成延迟。
已有vLLM指标快照见[server-snapshot.json](server-snapshot.json)：采样瞬间running=1、waiting=0；只看到GPU显存比例配置0.6，未显式发现max-num-seqs设置。单点快照不能证明整批无排队，也不能推断默认并发上限。未新增监控端点或轮询系统。

## 后续优化优先级（本轮未实施）

1. 先核实并减少非必要Agent/串行模型调用：B实际额外执行Knowledge和Composer；D前置Inspection与Knowledge模型适配器耗时占主要部分。D基线Knowledge模型约19.73秒、Inspection模型约15.9秒、Composer约8.41秒，RAG仅2.46秒，给出了优先级与可处理时间量级。应独立评估是否能保留业务事实与证据审计并减少调用，不能直接删安全步骤。
2. 优先分析Knowledge两轮模型调用及其输出长度/输入预算，再看Inspection；真实超时样本的Knowledge模型时间远大于RAG，增加全局超时或关闭RAG无法解决其根因。
3. Composer本身平均约8.4秒，是显著成本；后续可分别测量服务端排队、生成与Schema成本。本轮没有无Schema对照或服务端逐请求指标，不能声称Schema/排队为已证实原因。证据校验fallback应另立任务处理，不能放宽校验来提速。
4. RAG开关只节省少量绝对时间且相关代理可能下降；不应仅凭速度关闭Rewrite/Rerank，更不能把Composer改进称为检索准确率提升。

## 修改与安全边界

- `request_timing.py`新增线程安全的请求内数值采集器；`request_control.py`仅连接生命周期和调用计数。
- `orchestrator.py`复用既有总时长与Agent时间戳，补Intent、Composer剩余预算/耗时，所有退出路径冻结。
- `execution.py`测量领域模型与知识工具；`rag/retrieval.py`包裹原Rewrite/检索/Rerank阶段。
- `response_composer.py`只记录既有序列化payload长度；回答生成、Prompt、Schema、EvidenceLedger均未修改。
- `chat_debug.py`新增严格数值/布尔/封闭枚举字段，复用原管理员+开关门禁；不进入SQL、Redis、会话历史、幂等回执或既有近期Trace。
- 新增`tests/test_inspection_timing.py`，扩展`tests/test_inspection_chat_debug.py`；实验脚本为`scripts/evaluation/diagnose_multi_agent_timing.py`，结果位于本目录。
- 全失败HTTP错误仍沿用原行为，可能不返回ChatResponse.debug；内部OrchestrationResult保留截至失败的计时。部分成功与Composer超时可正常展示Debug。

## 回归与产物

巡检模块589/589通过（239.586秒）；完整后端810项：807通过、2失败、1跳过（263.405秒）。两项失败在基准e271a5c隔离副本中以同样断言复现：`test_evidence_tracking.TrackingTests.test_external_and_traversal_paths_cannot_resolve`未拒绝C盘样式路径；`test_robot_video.RobotVideoTest.test_tcp_jpeg_worker_decodes_length_prefixed_frames`停止后进程仍存活。对应代码/测试本轮未修改；不越界修复。跳过项为真实MySQL的SELECT FOR UPDATE用例。测试计数和命令见[regression.json](regression.json)。计时与Debug专项31项单独通过（包含在完整回归内，不重复计数）。专门验证跳过null、并行重叠、RAG线程上下文不变、晚到冻结、Composer transport/global超时区分、管理员门禁及SQL/Redis无timing。
Mock 20次结果独立见[mock/report.md](mock/report.md)：用于契约与路径验证，不可用于估计真实Qwen性能。真实基线及消融原始数据见[live/runs.json](live/runs.json)、[ablation/runs.json](ablation/runs.json)。综合数值见[diagnosis.json](diagnosis.json)。
复现：在backend/weather-api目录以`PYTHONPATH=.:tests python scripts/evaluation/diagnose_multi_agent_timing.py --mode live --runs 5 --output <dir>`运行基线；另用`--ablation-only`运行R2/R3/R4。模型认证使用现有本地配置，结果不保存认证值。
