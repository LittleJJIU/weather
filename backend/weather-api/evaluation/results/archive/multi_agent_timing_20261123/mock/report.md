# Multi-Agent 阶段耗时与 Composer 超时诊断

{
  "mode": "mock",
  "scope": "Mock models and retrieval; real orchestration",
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
  "index_sha256_before": null,
  "quality_rubric": "SOP sections 7.1/7.2 or crack guide section 8; metadata proxy, not human blind relevance judgment",
  "cache_policy": "fresh isolated test ToolRuntime per request",
  "cold_first_round": true,
  "fixed_business_time": "2026-11-23T00:00:00+08:00"
}

同一部署依次执行；A/B/C/D 按轮次交错。每场景至少五次。P95 使用 nearest-rank，n=5 时等于最大值，仅供诊断。
live：分类、领域 Agent、Composer、Rewrite/Rerank 均使用真实 Qwen，检索使用既有本机 BGE/Chroma；告警数据为固定合成值。mock：模型/向量结果均为替身。不是生产告警服务验收。
所有耗时都是客户端墙钟时间。并行/后台阶段可重叠，不能相加得到 total_ms。null 表示未执行；incomplete_stages 为截至请求关闭的未完成测量。
model_calls 是已启动的模型适配器尝试总数；budget_model_calls 保留原控制器计数。两者差异来自原有 RAG 线程池中的独立模型调用，不是本轮新增调用。
缓存每次请求隔离以保持可比；Embedding 模型/索引对象复用。首轮包含冷启动。后台已超时调用在样本之间等待排空，drain_ms 不计入请求耗时。

## R1-A

|阶段 ms|n|均值|P50|P95|最大|
|---|---:|---:|---:|---:|---:|
|total_ms|5|9.931|5.908|27.132|27.132|
|intent_ms|5|1.018|0.423|3.709|3.709|
|general_agent_ms|5|5.03|3.307|11.914|11.914|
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
|1|27.132|1/1|{"general_agent": 1}|{"general_agent": "success"}|single||0|null|null|
|2|5.997|1/1|{"general_agent": 1}|{"general_agent": "success"}|single||0|null|null|
|3|5.908|1/1|{"general_agent": 1}|{"general_agent": "success"}|single||0|null|null|
|4|5.421|1/1|{"general_agent": 1}|{"general_agent": "success"}|single||0|null|null|
|5|5.197|1/1|{"general_agent": 1}|{"general_agent": "success"}|single||0|null|null|

## R1-B

|阶段 ms|n|均值|P50|P95|最大|
|---|---:|---:|---:|---:|---:|
|total_ms|5|15.013|13.695|21.626|21.626|
|intent_ms|5|3.17|1.795|9.76|9.76|
|general_agent_ms|0|null|null|null|null|
|inspection_agent_ms|5|8.847|8.894|10.504|10.504|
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
|1|21.626|3/3|{"intent": 1, "inspection_agent": 2}|{"inspection_agent": "success"}|single||0|null|null|
|2|12.101|3/3|{"intent": 1, "inspection_agent": 2}|{"inspection_agent": "success"}|single||0|null|null|
|3|13.695|3/3|{"intent": 1, "inspection_agent": 2}|{"inspection_agent": "success"}|single||0|null|null|
|4|15.144|3/3|{"intent": 1, "inspection_agent": 2}|{"inspection_agent": "success"}|single||0|null|null|
|5|12.498|3/3|{"intent": 1, "inspection_agent": 2}|{"inspection_agent": "success"}|single||0|null|null|

## R1-C

|阶段 ms|n|均值|P50|P95|最大|
|---|---:|---:|---:|---:|---:|
|total_ms|5|7.358|6.761|9.955|9.955|
|intent_ms|5|1.084|1.24|1.319|1.319|
|general_agent_ms|0|null|null|null|null|
|inspection_agent_ms|0|null|null|null|null|
|knowledge_agent_ms|5|3.365|3.604|4.067|4.067|
|rag_total_ms|0|null|null|null|null|
|rag_rewrite_ms|0|null|null|null|null|
|rag_retrieval_ms|0|null|null|null|null|
|rag_rerank_ms|0|null|null|null|null|
|knowledge_agent_model_ms|5|0.072|0.074|0.082|0.082|
|composer_remaining_ms|0|null|null|null|null|
|composer_ms|0|null|null|null|null|

超时次数：0；Composer：{"single": 5}；fallback：{"": 5}

|轮次|总耗时 ms|模型总/预算|各阶段模型次数|Agent 状态|Composer|原因|召回 Chunk|主题相关比例|剩余预算 ms|
|---|---:|---|---|---|---|---|---:|---|---:|
|1|9.955|2/2|{"intent": 1, "knowledge_agent": 1}|{"knowledge_agent": "success"}|single||0|null|null|
|2|6.753|2/2|{"intent": 1, "knowledge_agent": 1}|{"knowledge_agent": "success"}|single||0|null|null|
|3|6.553|2/2|{"intent": 1, "knowledge_agent": 1}|{"knowledge_agent": "success"}|single||0|null|null|
|4|6.766|2/2|{"intent": 1, "knowledge_agent": 1}|{"knowledge_agent": "success"}|single||0|null|null|
|5|6.761|2/2|{"intent": 1, "knowledge_agent": 1}|{"knowledge_agent": "success"}|single||0|null|null|

## R1-D

|阶段 ms|n|均值|P50|P95|最大|
|---|---:|---:|---:|---:|---:|
|total_ms|5|62.761|58.767|71.621|71.621|
|intent_ms|5|1.653|1.812|1.84|1.84|
|general_agent_ms|0|null|null|null|null|
|inspection_agent_ms|5|9.263|10.177|11.059|11.059|
|knowledge_agent_ms|5|44.452|39.604|58.944|58.944|
|rag_total_ms|5|41.809|37.267|56.032|56.032|
|rag_rewrite_ms|5|0.569|0.538|0.922|0.922|
|rag_retrieval_ms|5|5.988|1.483|24.15|24.15|
|rag_rerank_ms|5|0.339|0.349|0.413|0.413|
|knowledge_agent_model_ms|5|0.086|0.084|0.098|0.098|
|composer_remaining_ms|5|59939.114|59943.209|59945.109|59945.109|
|composer_ms|5|1.11|1.134|1.228|1.228|

超时次数：0；Composer：{"llm": 5}；fallback：{"": 5}

|轮次|总耗时 ms|模型总/预算|各阶段模型次数|Agent 状态|Composer|原因|召回 Chunk|主题相关比例|剩余预算 ms|
|---|---:|---|---|---|---|---|---:|---|---:|
|1|67.981|8/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "rag_rewrite": 1, "rag_rerank": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|llm||3|0.0|59933.719|
|2|56.944|8/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "rag_rewrite": 1, "rag_rerank": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|llm||3|0.0|59945.109|
|3|58.767|8/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "rag_rewrite": 1, "rag_rerank": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|llm||3|0.0|59943.209|
|4|71.621|8/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "rag_rewrite": 1, "rag_rerank": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|llm||3|0.0|59930.037|
|5|58.491|8/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "rag_rewrite": 1, "rag_rerank": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|llm||3|0.0|59943.495|

## 质量检查边界

主题相关性为预先声明的代理指标：SOP 第7.1/7.2节和裂缝说明第8节；按返回 Chunk 的文档类型与章节判断，不以速度推断相关性。不能替代独立人工盲审。
最终 sources 身份与索引逐条核对；没有审计来源不计为引用成功。source_identity_valid 对空列表为真，必须与 sources 数量/answers_with_sources 一起看。
本轮没有调整超时、预算、主辅路由、工具权限或检索策略；消融只替换本实验 retriever 实例的两个开关。未采集逐请求服务端排队时长/纯 GPU 推理分解，模型调用墙钟时间包含分词预算处理、HTTP、服务端排队和生成。
