# RAG 可选调用、失败降级与执行真实性修复

## 策略变化

旧 `run_agent()` 将 `requires_knowledge_search()` 的关键词判断、`requested_knowledge_tool` 和 `has_completed_knowledge_search` 串成强制完成门槛。即使模型能提供一般技术解释，只要知识检索未完成也可能被拦截，最后返回 `knowledge_query_incomplete`。模型文字还可能在实际未检索时声称“未检索到”。

现在实时告警与 RAG 分开处理：

- `get_recent_alarms` 仍是严格业务查询：用户需要实时告警或模型主动要求该工具时，必须取得真实成功结果。时间/类型继承、默认最近 7 天、权限、参数和返回结果校验保持原实现。
- `search_inspection_knowledge` 仍注册在现有 Tool Registry 中，继续使用 `tool_choice=auto`。由 Qwen 按需调用；一般知识可直接回答，项目事实/设备规格/部署/指标/SOP 和明确文档请求优先考虑查资料。
- 移除了 Orchestrator 的 `wants_knowledge`、`requested_knowledge_tool`、强制完成分支及 `knowledge_query_incomplete` 出口。知识未调用、空结果、参数错误或异常不会自动让整轮失败。
- `requires_knowledge_search()` 仅保留兼容函数和原规则；应用中不再用它门控执行，本次没有继续添加领域关键词。

System Prompt 明确区分一般知识与已核实项目事实。未核实的设备续航、现场漏检率等不能猜测；不能将一般验证集 Recall、训练指标或论文结果当成当前项目现场实测。SOP 草案状态仍须说明。

## 后端真实状态及来源

Orchestrator 在每轮请求中保存 `KnowledgeExecutions`：

| 状态 | 后端含义 | 允许的回答行为 |
|---|---|---|
| NOT_SEARCHED | 没有知识工具请求执行记录 | 可以一般知识回答、说明无法确认项目事实；不能声称查过、未检索到或项目文档显示 |
| FOUND | 至少一次实际成功返回合法 Chunk | 优先使用相关证据；不代表正文足以支持答案，证据不足可说明后补充一般方法 |
| EMPTY | 没有已获得的 Chunk，最近一次检索成功且返回空数组 | 可说明本次未找到相关资料，继续提供一般帮助 |
| FAILED | 没有已获得的 Chunk，最近一次知识请求失败或被拒绝 | 明确未能核实项目资料，再给一般帮助；不能把失败说成未命中 |

每次记录 tool_call_id、query、state、handler_executed、实际 Chunk 身份及错误码。参数校验失败或第三轮请求被拦截会记录 FAILED，但 handler_executed=false，不冒充真正执行。模型文字、旧 Assistant 回复及系统提示均不能更新执行状态。

FOUND 保留先前取得的证据；后续 EMPTY/FAILED 不抹去来源，每次失败仍在执行历史和 Trace 中。没有任何 FOUND 时保留最近一次 EMPTY/FAILED 的区别。成功结果先验证完整 Chunk 元数据，再收集来源；无效成功对象会转换为 `knowledge_invalid_response` 的失败工具结果，来源为空。对外 sources 仍只有 document_id、chunk_id、title、section 四字段。

Python 状态通过一条请求内 System 消息传给生成阶段，每轮替换旧快照，不累积过时状态。提示放在消息前缀，保留原 User 和 assistant/tool 配对顺序；新增内容走原 TokenBudgetManager 真实 Token 计算，不改 8192 窗口或裁剪算法。

## 降级与真实性校验

工具错误继续以真实失败结果反馈给模型并保存在 Trace，没有伪造成功 Chunk。纯知识失败后可直接产生正常回答，例如说明“当前无法访问项目知识库，未能核实项目配置；以下是一般性网络排查建议”。这种成功降级回答按原 API 流程保存为 completed，并正常幂等回放。

告警成功、知识失败时允许返回实际告警及未核实的一般建议；告警失败、知识成功时仍返回原告警查询未完成错误，不能用知识结果填补实时数量。

生成主要由实际执行状态与 Prompt 约束。在最终返回前，对明显矛盾的检索声明增加辅助校验：未检索却声称查过、失败却说成无资料、空结果却声称据命中文档作答等。否定句、引用定义和假设表达不作已执行声明；“我无法确认该数字”正常通过。纯告警成功时，一般性的“根据查询结果”可指真实告警，不误判为知识检索。

校验只要求在剩余轮次中重新生成真实回答，不强迫补做 RAG，不替换回答字符串，也不增加模型调用上限。持续三轮仍虚构检索经历会得到 `knowledge_provenance_invalid`；最后一轮只发 tool_call 而无最终回答仍是 `agent_round_limit`，不会执行第三轮工具或保存空回复。只说“正在查询”而不生成可用回答也保留明确错误，但错误文字不会谎称查询已经完成。

这些辅助检查不是通用语义验证器。是否有足够证据支持具体结论由现有 Qwen 生成阶段判断；本次没有新增意图分类器、Evidence Verifier 或额外模型调用，也不承诺能用正则证明所有项目事实。

## 验证结果

| 验证 | 结果 |
|---|---|
| 新增可选 RAG 回归 | 18 项通过；含直接回答、空/失败降级、参数拒绝、来源、状态历史、真假声明、混合问题、三轮限制及持久化回放 |
| 完整 Inspection 回归 | 267/267 通过，117.394 秒；涵盖原告警、Memory、TokenBudget、会话/来源和管理接口 |
| 本地实际 Qwen tokenizer | 最小请求 input=1878、output reserve=1536，原窗口 8192；工具配对校验通过 |
| 静态编译及 Git diff 检查 | 通过 |
| 本轮真实 Qwen 联调 | 阻塞：配置的 Weather 地址与 Qwen `/models` 均连接失败，未启动模拟替代 |

完整回归中的既有 AnyIO ResourceWarning 未导致失败。UTF-8 字节计数替身的三轮预算测试改用短测试 Prompt，使其聚焦重算/裁剪/配对；实际生产 Prompt 另外用真实本地 tokenizer 核算，未放宽生产预算。

原 Q33 实测回答为“未检索到……具体数据”，但 Trace 无知识调用。本轮回归确认：同样的虚假声明可在剩余轮次中纠正为“我无法确认该项目事实”，而不强迫执行 RAG，来源保持空数组。**修复后的真实 Q33 输出尚未获得**，不能把工程替身的回答冒充真实模型结果，也没有覆盖此前阶段三评测数据。

真实验证脚本为 `backend/weather-api/tests/verify_inspection_optional_rag_live.py`。它复用私有测试账号与真实 Qwen，覆盖一般知识、主动检索、Q33、未知设备规格、实时告警和混合问题；空结果使用临时真实 Chroma，失败仅在隔离进程的知识工具边界注入，不停止生产服务。实际业务回答和 Trace 仅放 Git 忽略的私有 .runtime，公开结果不记录密码、Token 或告警明细。

```bash
cd backend/weather-api
PYTHONPATH=.:tests python -m unittest discover -s tests -p 'test_inspection*.py'
# 配置服务恢复后，选新的结果目录以保留本轮 blocked 记录。
OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 PYTHONPATH=.:tests \
  python tests/verify_inspection_optional_rag_live.py \
  --credentials /home/zhengying.xian/.config/weather-rag-eval/test-account.env \
  --output ../../docs/experiments/inspection-rag/optional-policy-live-retry
```

## 修改范围与后续工作

业务改动限定在 orchestrator.py、inspection_llm.py，以及 query_context.py 的兼容函数说明；检索/Embedding/Rewrite/Rerank、Tool Registry、告警适配器、Memory、MySQL 表、API sources 和前端未改。调整相关测试并增加独立真实验证脚本。

未清理知识索引、Redis 或 MySQL，未改 .env 和模型部署，未自动提交或推送。后续仍需恢复真实服务后验证不同自然问法、降级表述稳定性和 Q33；统一意图分类、复杂语义真实性及证据充分性评估留待后续阶段。
