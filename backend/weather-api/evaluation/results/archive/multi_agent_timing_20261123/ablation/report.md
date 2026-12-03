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
  "ablation_only": true,
  "rag_groups": {
    "R1": [
      true,
      true
    ],
    "R2": [
      false,
      true
    ],
    "R3": [
      true,
      false
    ],
    "R4": [
      false,
      false
    ]
  },
  "fixed_business_time": "2026-11-23T00:00:00+08:00",
  "index_sha256_after": "662f41263c6e292144e641e58a6124deef58fe606e80fc099f540cdd557dcb15",
  "index_unchanged": true
}

同一部署依次执行；A/B/C/D 按轮次交错。每场景至少五次。P95 使用 nearest-rank，n=5 时等于最大值，仅供诊断。
live：分类、领域 Agent、Composer、Rewrite/Rerank 均使用真实 Qwen，检索使用既有本机 BGE/Chroma；告警数据为固定合成值。mock：模型/向量结果均为替身。不是生产告警服务验收。
所有耗时都是客户端墙钟时间。并行/后台阶段可重叠，不能相加得到 total_ms。null 表示未执行；incomplete_stages 为截至请求关闭的未完成测量。
model_calls 是已启动的模型适配器尝试总数；budget_model_calls 保留原控制器计数。两者差异来自原有 RAG 线程池中的独立模型调用，不是本轮新增调用。
缓存每次请求隔离以保持可比；Embedding 模型/索引对象复用。首轮包含冷启动。后台已超时调用在样本之间等待排空，drain_ms 不计入请求耗时。

## R2-D

|阶段 ms|n|均值|P50|P95|最大|
|---|---:|---:|---:|---:|---:|
|total_ms|5|58833.617|60000.953|60001.744|60001.744|
|intent_ms|5|5514.794|4429.204|9737.016|9737.016|
|general_agent_ms|0|null|null|null|null|
|inspection_agent_ms|5|16123.671|16011.919|18583.396|18583.396|
|knowledge_agent_ms|5|31394.553|31865.132|40880.522|40880.522|
|rag_total_ms|5|933.879|807.502|1710.482|1710.482|
|rag_rewrite_ms|0|null|null|null|null|
|rag_retrieval_ms|5|114.667|21.133|487.211|487.211|
|rag_rerank_ms|5|772.04|744.561|1164.133|1164.133|
|knowledge_agent_model_ms|5|30428.589|30123.454|40323.012|40323.012|
|composer_remaining_ms|5|6905.449|3871.404|17859.893|17859.893|
|composer_ms|5|5737.984|3871.557|12021.695|12021.695|

超时次数：5；Composer：{"fallback": 5}；fallback：{"composer_model_timeout": 1, "orchestration_timeout": 4}

|轮次|总耗时 ms|模型总/预算|各阶段模型次数|Agent 状态|Composer|原因|召回 Chunk|主题相关比例|剩余预算 ms|
|---|---:|---|---|---|---|---|---:|---|---:|
|1|60001.731|7/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "rag_rerank": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|orchestration_timeout|3|0.3333333333333333|2146.607|
|2|60000.953|7/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "rag_rerank": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|orchestration_timeout|3|0.3333333333333333|326.111|
|3|54162.713|7/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "rag_rerank": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|composer_model_timeout|3|0.3333333333333333|17859.893|
|4|60001.744|7/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "rag_rerank": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|orchestration_timeout|3|0.3333333333333333|10323.228|
|5|60000.945|7/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "rag_rerank": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|orchestration_timeout|3|0.3333333333333333|3871.404|

## R3-D

|阶段 ms|n|均值|P50|P95|最大|
|---|---:|---:|---:|---:|---:|
|total_ms|5|56571.146|57308.955|59574.876|59574.876|
|intent_ms|5|4501.059|4472.504|4925.378|4925.378|
|general_agent_ms|0|null|null|null|null|
|inspection_agent_ms|5|15698.851|15682.697|16324.9|16324.9|
|knowledge_agent_ms|5|27031.433|25510.905|31699.643|31699.643|
|rag_total_ms|5|1063.894|1086.479|1173.422|1173.422|
|rag_rewrite_ms|5|954.687|984.142|1051.16|1051.16|
|rag_retrieval_ms|5|65.266|59.655|80.066|80.066|
|rag_rerank_ms|0|null|null|null|null|
|knowledge_agent_model_ms|5|25934.24|24396.488|30576.6|30576.6|
|composer_remaining_ms|5|12752.053|14090.097|17177.091|17177.091|
|composer_ms|5|9322.003|10132.384|11398.081|11398.081|

超时次数：0；Composer：{"fallback": 5}；fallback：{"composer_inconsistent_unbound_business_quantity": 2, "composer_inconsistent_unbound_range_field": 1, "composer_inconsistent_unsupported_project_requirement": 2}

|轮次|总耗时 ms|模型总/预算|各阶段模型次数|Agent 状态|Composer|原因|召回 Chunk|主题相关比例|剩余预算 ms|
|---|---:|---|---|---|---|---|---:|---|---:|
|1|55520.933|7/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "rag_rewrite": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|composer_inconsistent_unbound_business_quantity|3|0.6666666666666666|14613.2|
|2|57365.643|7/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "rag_rewrite": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|composer_inconsistent_unsupported_project_requirement|3|0.6666666666666666|9601.126|
|3|53085.321|7/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "rag_rewrite": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|composer_inconsistent_unsupported_project_requirement|3|0.6666666666666666|17177.091|
|4|57308.955|7/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "rag_rewrite": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|composer_inconsistent_unbound_business_quantity|3|0.6666666666666666|14090.097|
|5|59574.876|7/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "rag_rewrite": 1, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|composer_inconsistent_unbound_range_field|3|0.6666666666666666|8278.753|

## R4-D

|阶段 ms|n|均值|P50|P95|最大|
|---|---:|---:|---:|---:|---:|
|total_ms|5|51977.646|50114.208|59773.672|59773.672|
|intent_ms|5|4511.638|4443.122|4866.463|4866.463|
|general_agent_ms|0|null|null|null|null|
|inspection_agent_ms|5|14917.158|14914.235|15693.677|15693.677|
|knowledge_agent_ms|5|22355.917|21509.628|29729.466|29729.466|
|rag_total_ms|5|68.332|66.601|79.709|79.709|
|rag_rewrite_ms|0|null|null|null|null|
|rag_retrieval_ms|5|25.019|21.218|34.209|34.209|
|rag_rerank_ms|0|null|null|null|null|
|knowledge_agent_model_ms|5|22256.414|21396.179|29641.132|29641.132|
|composer_remaining_ms|5|18201.326|19273.296|22383.383|22383.383|
|composer_ms|5|10177.676|10066.802|11146.785|11146.785|

超时次数：0；Composer：{"fallback": 5}；fallback：{"composer_inconsistent_unbound_business_quantity": 2, "composer_inconsistent_unbound_range_field": 1, "composer_inconsistent_unsupported_project_requirement": 2}

|轮次|总耗时 ms|模型总/预算|各阶段模型次数|Agent 状态|Composer|原因|召回 Chunk|主题相关比例|剩余预算 ms|
|---|---:|---|---|---|---|---|---:|---|---:|
|1|50114.208|6/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|composer_inconsistent_unbound_range_field|3|0.3333333333333333|19273.296|
|2|52864.517|6/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|composer_inconsistent_unsupported_project_requirement|3|0.3333333333333333|17576.437|
|3|48370.879|6/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|composer_inconsistent_unbound_business_quantity|3|0.3333333333333333|21696.572|
|4|59773.672|6/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|composer_inconsistent_unbound_business_quantity|3|0.3333333333333333|10076.94|
|5|48764.952|6/6|{"intent": 1, "inspection_agent": 2, "knowledge_agent": 2, "composer": 1}|{"inspection_agent": "success", "knowledge_agent": "success"}|fallback|composer_inconsistent_unsupported_project_requirement|3|0.3333333333333333|22383.383|

## 质量检查边界

主题相关性为预先声明的代理指标：SOP 第7.1/7.2节和裂缝说明第8节；按返回 Chunk 的文档类型与章节判断，不以速度推断相关性。不能替代独立人工盲审。
最终 sources 身份与索引逐条核对；没有审计来源不计为引用成功。source_identity_valid 对空列表为真，必须与 sources 数量/answers_with_sources 一起看。
本轮没有调整超时、预算、主辅路由、工具权限或检索策略；消融只替换本实验 retriever 实例的两个开关。未采集逐请求服务端排队时长/纯 GPU 推理分解，模型调用墙钟时间包含分词预算处理、HTTP、服务端排队和生成。
