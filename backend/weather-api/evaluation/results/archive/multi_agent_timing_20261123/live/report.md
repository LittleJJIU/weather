# Multi-Agent 阶段耗时与 Composer 超时诊断

{
  "mode": "live",
  "scope": "Real Qwen and read-only BGE/Chroma; synthetic alarms",
  "request_limits": {
    "max_model_calls": 7,
    "max_concurrency": 2,
    "timeout_seconds": 60
  },
  "rag_config": {
    "top_k": 3,
    "candidate_k": 10,
    "timeout_seconds": 10.0,
    "query_max_chars": 500,
    "rewrite_enabled": true,
    "rewrite_count": 2,
    "rewrite_concurrency": 2,
    "rerank_enabled": true,
    "rerank_summary_chars": 300
  },
  "index_sha256_before": "662f41263c6e292144e641e58a6124deef58fe606e80fc099f540cdd557dcb15",
  "quality_rubric": "SOP sections 7.1/7.2 or crack guide section 8; metadata proxy, not human blind relevance judgment",
  "cache_policy": "fresh isolated test ToolRuntime per request",
  "cold_first_round": true,
  "fixed_business_time": "2026-11-23T00:00:00+08:00",
  "ablation_decision": {
    "executed": false,
    "knowledge_median_ms": 20582.53,
    "inspection_median_ms": 15012.574,
    "rag_median_ms": 2311.187,
    "criterion": "knowledge > 1.25 * inspection and RAG > 25% of knowledge, with actual RAG calls"
  },
  "index_sha256_after": "662f41263c6e292144e641e58a6124deef58fe606e80fc099f540cdd557dcb15",
  "index_unchanged": true
}

同一部署依次执行；A/B/C/D 按轮次交错。每场景至少五次。P95 使用 nearest-rank，n=5 时等于最大值，仅供诊断。
live：分类、领域 Agent、Composer、Rewrite/Rerank 均使用真实 Qwen，检索使用既有本机 BGE/Chroma；告警数据为固定合成值。mock：模型/向量结果均为替身。不是生产告警服务验收。
所有耗时都是客户端墙钟时间。并行/后台阶段可重叠，不能相加得到 total_ms。null 表示未执行；incomplete_stages 为截至请求关闭的未完成测量。
model_calls 是已启动的模型适配器尝试总数；budget_model_calls 保留原控制器计数。两者差异来自原有 RAG 线程池中的独立模型调用，不是本轮新增调用。
缓存每次请求隔离以保持可比；Embedding 模型/索引对象复用。首轮包含冷启动。后台已超时调用在样本之间等待排空，drain_ms 不计入请求耗时。

## R1-A

|阶段 ms|n|均值|P50|P95|最大|
|---|---:|---:|---:|---:|---:|
|total_ms|5|2343.443|1739.264|5826.638|5826.638|
|intent_ms|5|1.159|0.657|3.607|3.607|
|general_agent_ms|5|2337.066|1735.687|5809.188|5809.188|
|inspection_agent_ms|0|null|null|null|null|
|knowledge_agent_ms|0|null|null|null|null|
|rag_total_ms|0|null|null|null|null|
|rag_rewrite_ms|0|null|null|null|null|
|rag_retrieval_ms|0|null|null|null|null|
|rag_rerank_ms|0|null|null|null|null|
|knowledge_agent_model_ms|0|null|null|null|null|
|composer_remaining_ms|0|null|null|null|null|
|composer_ms|0|null|null|null|null|

超时次数：0；Composer：{"single": 5}；fallback：{"": 5}

|轮次|总耗时 ms|模型总/预算|各阶段模型次数|Agent 状态|Composer|原因|召回 Chunk|主题相关比例|剩余预算 ms|
|---|---:|---|---|---|---|---|---:|---|---:|
|1|5826.638|1/1|{"general_agent": 1}|{"general_agent": "success"}|single||0|null|null|
|2|2092.634|1/1|{"general_agent": 1}|{"general_agent": "success"}|single||0|null|null|
|3|733.467|1/1|{"general_agent": 1}|{"general_agent": "success"}|single||0|null|null|
|4|1739.264|1/1|{"general_agent": 1}|{"general_agent": "success"}|single||0|null|null|
|5|1325.211|1/1|{"general_agent": 1}|{"general_agent": "success"}|single||0|null|null|

## R1-B

|阶段 ms|n|均值|P50|P95|最大|
|---|---:|---:|---:|---:|---:|
|total_ms|5|21710.679|21549.283|23703.875|23703.875|
|intent_ms|5|4295.193|4289.374|4643.071|4643.071|
|general_agent_ms|0|null|null|null|null|
|inspection_agent_ms|5|9543.314|9209.573|10582.91|10582.91|
|knowledge_agent_ms|5|2985.899|2792.402|3624.11|3624.11|
|rag_total_ms|0|null|null|null|null|
|rag_rewrite_ms|0|null|null|null|null|
|rag_retrieval_ms|0|null|null|null|null|
|rag_rerank_ms|0|null|null|null|null|
|knowledge_agent_model_ms|5|2973.131|2779.919|3611.619|3611.619|
|composer_remaining_ms|5|46155.018|46304.214|46867.077|46867.077|
|composer_ms|5|7864.768|7852.52|8820.403|8820.403|

超时次数：0；Composer：{"fallback": 5}；fallback：{"composer_inconsistent_missing_width_evidence": 3, "composer_inconsistent_unbound_range_field": 1, "composer_inconsistent_wrong_localized_query_date": 1}

|轮次|总耗时 ms|模型总/预算|各阶段模型次数|Agent 状态|Composer|原因|召回 Chunk|主题相关比例|剩余预算 ms|
|---|---:|---|---|---|---|---|---:|---|---:|
|1|23703.875|5/5|{"intent": 1, "knowledge_agent": 1, "inspection_agent": 2, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|composer_inconsistent_missing_width_evidence|0|null|45117.58|
|2|22507.237|5/5|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|composer_inconsistent_missing_width_evidence|0|null|46060.254|
|3|20194.149|5/5|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|composer_inconsistent_unbound_range_field|0|null|46867.077|
|4|20598.85|5/5|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|composer_inconsistent_wrong_localized_query_date|0|null|46425.963|
|5|21549.283|5/5|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|composer_inconsistent_missing_width_evidence|0|null|46304.214|

## R1-C

|阶段 ms|n|均值|P50|P95|最大|
|---|---:|---:|---:|---:|---:|
|total_ms|5|19321.385|20306.814|24415.708|24415.708|
|intent_ms|5|2575.928|2571.031|2800.95|2800.95|
|general_agent_ms|0|null|null|null|null|
|inspection_agent_ms|0|null|null|null|null|
|knowledge_agent_ms|5|16740.182|17628.587|21838.98|21838.98|
|rag_total_ms|0|null|null|null|null|
|rag_rewrite_ms|0|null|null|null|null|
|rag_retrieval_ms|0|null|null|null|null|
|rag_rerank_ms|0|null|null|null|null|
|knowledge_agent_model_ms|5|16728.181|17618.26|21824.982|21824.982|
|composer_remaining_ms|0|null|null|null|null|
|composer_ms|0|null|null|null|null|

超时次数：0；Composer：{"single": 5}；fallback：{"": 5}

|轮次|总耗时 ms|模型总/预算|各阶段模型次数|Agent 状态|Composer|原因|召回 Chunk|主题相关比例|剩余预算 ms|
|---|---:|---|---|---|---|---|---:|---|---:|
|1|20436.111|2/2|{"intent": 1, "knowledge_agent": 1}|{"knowledge_agent": "success"}|single||0|null|null|
|2|24415.708|2/2|{"intent": 1, "knowledge_agent": 1}|{"knowledge_agent": "success"}|single||0|null|null|
|3|15940.828|2/2|{"intent": 1, "knowledge_agent": 1}|{"knowledge_agent": "success"}|single||0|null|null|
|4|20306.814|2/2|{"intent": 1, "knowledge_agent": 1}|{"knowledge_agent": "success"}|single||0|null|null|
|5|15507.463|2/2|{"intent": 1, "knowledge_agent": 1}|{"knowledge_agent": "success"}|single||0|null|null|

## R1-D

|阶段 ms|n|均值|P50|P95|最大|
|---|---:|---:|---:|---:|---:|
|total_ms|5|50974.88|52368.074|53905.101|53905.101|
|intent_ms|5|4407.004|4436.268|4467.422|4467.422|
|general_agent_ms|0|null|null|null|null|
|inspection_agent_ms|5|15923.626|15012.574|18568.944|18568.944|
|knowledge_agent_ms|5|22219.361|20582.53|26626.333|26626.333|
|rag_total_ms|5|2456.083|2311.187|3352.461|3352.461|
|rag_rewrite_ms|5|911.991|951.108|1026.596|1026.596|
|rag_retrieval_ms|5|735.689|514.612|1349.772|1349.772|
|rag_rerank_ms|5|760.075|778.878|921.802|921.802|
|knowledge_agent_model_ms|5|19730.286|18742.494|23984.415|23984.415|
|composer_remaining_ms|5|17432.203|16951.652|20207.246|20207.246|
|composer_ms|5|8405.758|8121.075|10279.533|10279.533|

超时次数：0；Composer：{"fallback": 5}；fallback：{"composer_inconsistent_unbound_business_quantity": 4, "composer_inconsistent_unsupported_project_requirement": 1}

|轮次|总耗时 ms|模型总/预算|各阶段模型次数|Agent 状态|Composer|原因|召回 Chunk|主题相关比例|剩余预算 ms|
|---|---:|---|---|---|---|---|---:|---|---:|
|1|48743.774|8/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "rag_rewrite": 1, "rag_rerank": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|composer_inconsistent_unbound_business_quantity|3|0.6666666666666666|20207.246|
|2|53329.063|8/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "rag_rewrite": 1, "rag_rerank": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|composer_inconsistent_unbound_business_quantity|3|0.6666666666666666|16951.652|
|3|53905.101|8/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "rag_rewrite": 1, "rag_rerank": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|composer_inconsistent_unsupported_project_requirement|3|0.6666666666666666|14217.684|
|4|46528.389|8/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "rag_rewrite": 1, "rag_rerank": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|composer_inconsistent_unbound_business_quantity|3|0.6666666666666666|20060.875|
|5|52368.074|8/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "rag_rewrite": 1, "rag_rerank": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|composer_inconsistent_unbound_business_quantity|3|0.6666666666666666|15723.559|

## 质量检查边界

主题相关性为预先声明的代理指标：SOP 第7.1/7.2节和裂缝说明第8节；按返回 Chunk 的文档类型与章节判断，不以速度推断相关性。不能替代独立人工盲审。
最终 sources 身份与索引逐条核对；没有审计来源不计为引用成功。source_identity_valid 对空列表为真，必须与 sources 数量/answers_with_sources 一起看。
本轮没有调整超时、预算、主辅路由、工具权限或检索策略；消融只替换本实验 retriever 实例的两个开关。未采集逐请求服务端排队时长/纯 GPU 推理分解，模型调用墙钟时间包含分词预算处理、HTTP、服务端排队和生成。
