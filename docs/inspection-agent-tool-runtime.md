# 巡检 Agent 阶段 4：统一工具执行层

本实现参考 EchoMind `tooling/tool_manager.py` 的 TTL、三态熔断、代际隔离和统计接口思路。保留 Weather 单 Agent 的现有工具循环，不引入 EchoMind 多 Agent、Anthropic 客户端或新的检索改写/重排流程。

## 文件及调用链

- `app/services/inspection_agent/tool_registry.py`：冻结工具定义增加 `cache_ttl`、`timeout_seconds`、`failure_threshold`、`recovery_seconds`；不将运行策略暴露给模型参数。
- `tool_runtime.py`：统一执行、结果校验、超时、隔离容量及统计；取代 orchestrator 的直接 handler 调用。
- `tool_cache.py`：独立 Redis TTL 缓存、配置摘要、参数规范化、JSON 副本和缓存故障旁路。
- `circuit_breaker.py`：Redis Lua 原子三态状态机、代际票据、探测期限和进程内线程安全降级。
- `knowledge_revision.py`：MySQL 权威修订状态、全知识库写入门禁、发布及回滚协议。
- `tool_results.py`：迁移原有 RAG 来源校验函数，供运行时及 orchestrator 共同复用；来源字段限制和总量上限不变。
- `orchestrator.py`：调用统一运行时，记录缓存/耗时/熔断后端审计，保留 `MAX_MODEL_CALLS=3`、参数校验、追问继承和来源收集。
- `rag/knowledge_base.py`：所有文档导入、更新、强制重建及删除在公共写入入口执行修订协议；元数据变化也识别为文档更新。
- `app/core/database.py`、`scripts/admin/migrate_inspection_tool_runtime.py`：注册新表并提供仅创建修订表的独立迁移入口。

实际执行：

```text
/chat 原有 MySQL 幂等回执检查
  → 原有三轮模型循环（Qwen）
  → validate_arguments（原规则）
  → ToolRuntime.execute
      → RAG 权威修订读取、Redis 缓存及二次版本检查
      → 缓存未命中：工具独立熔断检查
      → 工具独立、有容量上限的同步执行池及调用期限
      → 原 handler（原权限、HTTP/向量查询和错误安全边界）
      → 原来源契约校验、熔断结果归类
      → 再次确认知识库修订后写入旧请求捕获的版本 Key
      → 记录运行统计
  → 原有来源收集、knowledge execution ledger
  → Qwen 生成本次回答
  → 原有聊天持久化及 /chat 响应
```

缓存只保存工具结果，命中后仍重新生成本次回答。命中审计为 `cached=True`、`handler_executed=False`；FOUND 表示取得有效 Chunk，控制消息明确不能把缓存命中说成新执行的向量检索。

## 策略和 Redis Key

| 工具 | TTL | 运行时超时 | 连续基础设施失败阈值 | 恢复冷却 |
| --- | --- | --- | --- | --- |
| search_inspection_knowledge | 300 秒 | 35 秒 | 5 | 60 秒 |
| get_recent_alarms | 0，强制禁用结果缓存 | 12 秒 | 5 | 60 秒 |

保留告警原生 HTTP 连接/读取超时 2/8 秒和现有检索内部期限。每种工具默认最多 8 个尚未结束的同步调用；一种工具阻塞不消耗另一种工具容量。容量不足返回 `tool_runtime_busy`，不计入基础设施熔断。

复用 `get_memory_store().client` 的 Inspection Redis 连接、认证、TLS 和超时配置，不修改会话记忆 Redis 行为。

```text
inspection:tools:cache:v1:<scope>:<revision>:search_inspection_knowledge:<digest>
inspection:tools:breaker:v1:<tool_name>
inspection:tools:stats:v1:<tool_name>
```

- scope 是 Chroma 规范持久化路径与知识 collection 名的 SHA-256；所有 worker/导入进程须指向同一知识库路径、collection 和 MySQL 主库。
- digest 包含工具名、折叠空白的查询、top_k、检索配置摘要。配置摘要包含 RetrievalConfig 默认值、RAG/Embedding 配置、模型标识、路径及固定缓存契约版本，排除凭据。
- 只有通过原来源契约校验的 `success=True`、非空检索结果进入缓存。空结果、异常、拒绝、禁用和无效响应均不缓存；告警即使误配非零 TTL 仍不缓存。
- 缓存读写失败、无效 JSON、非法缓存结构均旁路；每次反序列化产生独立对象，写入发生在 orchestrator 裁剪来源前，防止原地修改污染缓存。
- 修订状态无法读取时不使用或写入缓存，直接执行工具；明确处于更新中的知识库返回 `knowledge_updating`，不读取缓存或混合写入中的索引。执行结束时已知修订变化/无法复核则丢弃本次 Chunk，返回 `knowledge_revision_changed`。

## 持久化失效协议

`inspection_knowledge_revisions` 每个 scope 一行，包含 `revision`、`updating`、`owner`。修订是随机 UUID，不使用文档 `document_version` 或进程内计数器；同版本字符串下内容/元数据改变、强制重建、删除均失效。

1. 所有实际文档写入经过 `KnowledgeBase.import_prepared()` 或 `delete_document()`。管理员上传/更新/重新索引接口和导入脚本均调用这些公共入口，无需在各路由另设容易遗漏的失效逻辑。
2. 写入者用 SQL 条件更新抢占未更新中的 scope，提交 `updating=True`、新 revision 和唯一 owner 后才能修改索引。不同文档写入也在 scope 级串行；其他写入者有界等待，默认最多 10 秒。
3. 写入期间缓存不命中。向量索引全部写入成功后，再由独立 SQL 事务按 owner 条件发布新 revision、清除 updating；不持有跨越向量/Embedding 调用的 SQL 事务。
4. 向量写入失败时先恢复旧索引快照；确认恢复成功，才发布新的稳定 revision。回滚失败、未确认完成或发布失败时保留持久化更新门禁，不恢复可能过期的旧缓存版本。
5. 缓存读取前后各读取一次独立 SQL 快照；真实检索结束后再次读取。重叠更新使旧查询丢弃结果，不能回填到新版本。最终写入只使用请求开始时捕获的 Key；即便检查后刚好开始更新，迟到写入也只能进入已失效的旧 Key。
6. 不扫描删除旧缓存，旧 Key 自行 TTL 到期。没有自动超时释放索引写入门禁，以免崩溃写入者仍在修改索引时错误开放缓存。

异常中断可能使 scope 停留 updating。恢复时先停止该知识库所有写入进程，核实/离线修复实际 Chroma 索引及上传原件，再由运维按当前 owner 条件发布**新的** revision 并清除 updating；不能仅等待 TTL 或删除 Redis Key、盲目清除 MySQL 门禁。SQL 提交结果不确定时以主库当前记录为准，不恢复旧 revision。该故障仅使可选项目知识不可验证，不提供伪造资料；告警工具和一般知识回答仍沿原逻辑运行。

## 熔断及统计

Redis 每工具一份 Hash，由 Lua 使用 Redis TIME 原子推进 CLOSED / OPEN / HALF_OPEN。OPEN 返回 `success=False, code=tool_circuit_open`，拒绝真实下游调用；有效缓存仍可直接返回。60 秒后只允许一个探测，其他 worker 拒绝；探测成功关闭、基础设施失败重新打开。代际 UUID 阻止旧调用覆盖新状态。探测被取消/失联时，超过工具期限加 5 秒后重新 OPEN，再经过冷却才允许下一次探测；权限等非健康探测不将其关闭。

仅超时、网络/服务异常和无效下游响应累计失败。参数校验仍在执行层前完成；权限拒绝、工具禁用、更新门禁、普通空结果及熔断拒绝不累计基础设施失败。业务空结果是成功，可重置失败计数。RAG 失败沿原 FAILED 语义允许披露未核实后给一般建议；告警失败沿原 `alarm_query_incomplete` 处理，不能返回历史统计或虚构实时数据。

Redis 不可用时切换为带互斥锁的进程内熔断，无法在不同 worker 之间隔离故障；恢复 Redis 后以共享 Redis 状态为准，分区期间的进程计数不自动合并。同步线程超时不能强杀底层调用，因此保留容量占用直到真实结束，丢弃迟到结果；禁止在完成回调中写缓存或改统计。

`get_tool_runtime().stats(tool_name)` 返回 total、success、failed、cache_hits、handler_calls、rejected、total_latency_ms、avg_latency_ms 及 scope。共享指标通过 Redis 事务递增；失败时保留带锁的进程统计，`shared=False` 可显式读取。统计覆盖进入运行时的调用；前置参数拒绝继续记录在原 trace，不算下游调用。Redis 中的连续失败数和当前状态可从对应 breaker Hash 读取。缓存、熔断和统计键均不接触会话 Redis Key。

## 迁移与验证

现有环境先执行（不会修改会话表）：

```bash
cd backend/weather-api
python scripts/admin/migrate_inspection_tool_runtime.py --sql
python scripts/admin/migrate_inspection_tool_runtime.py --apply
```

新数据库沿原 `init_db()` 注册建表。开发测试没有迁移或写入业务数据库。

```bash
# 全部巡检回归，含告警工具、来源、可选 RAG、上下文及会话幂等
PYTHONPATH=.:tests python -m unittest discover -s tests -p 'test_inspection*.py'
# 隔离真实 Chroma + SQL + Redis 模拟的运行时与知识库失效测试
PYTHONPATH=.:tests python -m unittest test_inspection_tool_runtime test_inspection_knowledge_invalidation
# 临时真实 Redis，私有 Unix socket；包含独立进程共享缓存/修订/单探测验证
python tests/verify_inspection_tool_runtime_redis.py --run --spawn-local
# 可选真实 Redis 连接，随机私有命名空间，不执行 FLUSHDB/FLUSHALL
INSPECTION_TEST_REDIS_URL=... python tests/verify_inspection_tool_runtime_redis.py --run
# 真实 MySQL，随机独立测试库，不回退业务库；含知识修订发布协议
python tests/verify_inspection_mysql.py --run
```

新增 `test_inspection_tool_runtime.py`、`test_inspection_knowledge_invalidation.py`、`tool_runtime_fixtures.py` 与真实 Redis 验证入口。已有工具/来源/可选 RAG/会话测试注入独立运行时，避免访问开发 Redis/MySQL；原来源测试显式关闭缓存以分别验证每次 handler 的结果，缓存来源语义由新集成测试覆盖。会话告警幂等测试同时验证同请求 ID 不重查、新请求 ID 再访问真实 HTTP 适配器（模拟下游服务）。

本次实际验收：全部巡检回归 **310 项通过**（138.804 秒）；临时真实 Redis 验证 **20 项通过**（6.013 秒，包含独立进程测试）；迁移 MySQL 方言建表 SQL 生成及 `git diff --check` 通过。真实 MySQL 联调预检因无法连接或创建独立测试库而未运行，未写入业务库。知识索引使用真实隔离 Chroma，权威状态测试使用隔离 SQLite；Qwen 和告警业务 HTTP 为受控测试替身，不代表执行了真实 GPU/业务接口联调。
