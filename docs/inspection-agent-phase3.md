# Inspection Agent 阶段三：RAG 知识库与阶段二兼容性

本文记录 `feat/inspection-agent-rag` 当前阶段三实现、管理员操作入口，以及对阶段二记忆和告警功能的复核。代码基线为 `af4b703`（管理员知识库 API），前置提交为 `7bd8be4`（RAG 集成及 Memory 目录整理）。本次复核只增加本文档。

阶段二历史实现和迁移记录见 [inspection-agent-phase2.md](inspection-agent-phase2.md)，管理员 API 详细契约见 [inspection-rag-admin-api.md](inspection-rag-admin-api.md)。本文描述当前状态；阶段二文档中的逐步开发记录不能直接作为当前目录和 API 的索引。

## 1. 兼容结论与验证边界

代码检查及隔离回归表明，阶段三保留阶段二 Redis 工作记忆、MySQL 完整历史及事务、Chroma 情景记忆/摘要 checkpoint/用户画像、Token 预算和实时告警查询机制。RAG 新增文档资料的检索入口，知识检索的成功不能代替告警查询的成功。

| 子系统 | 当前职责 | 与 RAG 的边界及复核证据 |
| --- | --- | --- |
| Redis | 工作消息、可信查询上下文、TTL、会话锁/续租、幂等回执缓存 | 命名空间仍是 `weather:inspection:v1:`，默认 DB 1；知识文档不写入工作记忆 Key；`test_inspection_memory.py` 验证缓存及降级语义 |
| MySQL | 用户归属、完整聊天、整轮响应、请求占用与持久回执 | 沿用 `inspection_conversations`、`inspection_turns`、`inspection_messages`；sources 放入既有 response JSON，无新表或破坏性迁移 |
| Chroma Memory | 情景片段、累积摘要 checkpoint、用户画像 | 三个原 Collection 名称不变；文档 CRUD 通过 KnowledgeBase 操作知识 Collection；临时真实 Chroma 测试验证隔离 |
| Chroma RAG | 已允许导入的业务文档 Chunk 和向量 | 默认独立 `inspection_knowledge`；不自动导入聊天摘要、用户画像或整个 docs |
| 告警工具 | 查询 Spring 中的真实裂缝告警 | 独立参数校验与可信时间/类型解析；混合查询必须分别完成告警与知识工具 |
| 模型上下文 | 四层记忆及当轮工具结果 | 同一 TokenBudgetManager 计算新增 Schema、知识 Chunk 和告警结果；主 Agent 最多三次模型调用 |

这里的“保持机制”不等于无资源影响：RAG 与 Memory 共用 Chroma 持久化目录和服务器 CPU/磁盘，本地 Embedding 和可选 Qwen Rewrite/Rerank 也增加资源消耗。Chroma 故障、磁盘满或模型服务拥塞可能同时影响两者。隔离回归不代替真实用户账号、Spring、Qwen、MySQL 的完整链路验收。

## 2. 当前目录与运行流程

```text
backend/weather-api/app/services/inspection_agent/
├── memory/
│   ├── __init__.py
│   ├── manager.py
│   ├── chroma_memory.py
│   ├── conversations.py
│   ├── summary.py
│   ├── profile.py
│   ├── maintenance.py
│   └── config.py
├── rag/
│   ├── __init__.py
│   ├── document_loader.py
│   ├── chunker.py
│   ├── knowledge_base.py
│   └── retrieval.py
├── tools/
│   ├── alarms.py
│   └── knowledge.py
├── orchestrator.py
├── tool_registry.py
├── token_budget.py
├── query_context.py
├── time_ranges.py
└── alarm_contract.py
```

Memory 的第一轮目录整理仅迁移实现和引用；`InspectionMemoryManager`、`InspectionRedisStore`、`ConversationLease` 仍位于 `memory/manager.py`。`TokenBudgetSettings` 暂在 `memory/config.py`。`memory/__init__.py` 延迟导出公共对象，外部引用与内部实现指向同一运行时对象；不保留旧根目录的两套实现。

聊天路径保持：认证及会话归属 → MySQL 回执/占用与 Redis 锁 → 四层记忆恢复及 Token 预算 → 主 Agent/只读工具 → MySQL 整轮提交 → Redis 缓存及后台摘要/画像维护。

文档路径为：受控原件 → DocumentLoader → StructuredChunker → 中文 Embedding → KnowledgeBase → `inspection_knowledge`。管理员 API 和本地 CLI 均复用该路径；管理员检索测试直接使用 Retriever，不执行聊天、告警工具或写入会话历史。

## 3. 文档、切块、索引及可信状态

原始资料按 `docs/knowledge/robot`、`crack`、`sop` 组织，分别对应 Go1 EDU 使用资料、裂缝识别说明、巡检流程。项目整理资料、合成测试 Fixture 和厂家正式文档应明确区分；不把待补充模板、聊天摘要或虚构性能数据称为官方资料。

DocumentLoader 支持 UTF-8 Markdown、TXT 和文本型 PDF；Markdown 保留标题章节，PDF 保存实际页码。空文档、乱码、扫描/加密 PDF、越界路径及解析失败明确报错，不做 OCR 或外部解析调用，不以部分解析结果静默替代完整文档。管理员上传另外使用私有目录、内部哈希存储名和符号链接检查。

StructuredChunker 优先按标题、段落及完整步骤切分；默认目标 400 字、普通文本重叠 60 字、最大块 700 字，配置见下文。SOP 连续步骤、安全说明尽量保持完整，超长段落仍有安全拆分。Chunk 保留稳定 `document_id`、`chunk_id`、章节、原始来源、页码、版本及状态。

正式导入门槛是 `knowledge_status=verified` 且 `allow_import=true`。默认未声明状态按 planned 处理。技术事实核实和 SOP 业务批准独立：当前 `inspection-sop.md` 虽标记 verified/allow_import，其 `approval_status` 明确为未审批，不能当作正式生效的现场安全规程。新 API 不会因上传成功自动批准资料；未批准 SOP 的上传响应包含警告。

状态通过加载文档 metadata → Chunk → Chroma metadata → Retriever → 知识工具 → 模型上下文传递。Prompt 要求 planned、experimental、未审批、待审核和草案内容明确说明尚未正式批准；历史 SOP 缺少审批字段时，Retriever 使用“未提供正式审批证明，按未批准内容处理”的保守提示。Prompt 约束不能取代业务审批流程。

KnowledgeBase 使用 ChromaDB 0.4.24 支持的标量 metadata，未知页码入库为 -1，读取时恢复为 null。同版本同内容重复导入幂等，内容更新替换该文档旧 Chunk，变短后删除过期块。文档锁与 `expected_version` 检查用于并发更新；索引写入或删除部分失败时使用旧快照恢复，恢复也失败则明确报错。

## 4. Chroma 路径、模型及开关隔离

| Collection | 负责对象 |
| --- | --- |
| `inspection_episodic` | 用户情景记忆片段 |
| `inspection_summary_checkpoints` | 累积摘要及恢复 checkpoint |
| `inspection_user_profiles` | 用户长期画像及版本状态 |
| `inspection_knowledge` | RAG 业务文档 Chunk |

共用 `INSPECTION_CHROMA_PATH`，默认相对路径以 `backend/weather-api` 解析。本开发工作区实际路径为：

```text
/DATACENTER2/zhengying.xian/workspace/weather/backend/weather-api/data/inspection-chroma
```

Memory 文件迁移后通过 `Path(__file__).resolve().parents[4]` 找到 weather-api，与迁移前 `parents[3]` 一致。`test_inspection_memory_layout.py` 直接断言迁移前后的路径相等及公共对象身份一致。本次以 SQLite `mode=ro` 查询现有 Chroma 数据库，确认四个 Collection 均存在；未删除、重建或迁移业务索引。Collection 存在只证明目录和名称可见，记录的功能恢复由临时 Chroma 回归验证。

RAG 复用 Memory 的 `ChineseEmbeddingFunction` 类，默认本地模型为 `BAAI/bge-small-zh-v1.5`，默认设备 CPU、本地加载。RAG 模型/设备的覆盖配置不修改 Memory 默认配置。知识 Collection metadata 记录模型标识、cosine 配置及 schema；模型标识不匹配会报错，不能直接向同一索引混写新模型向量。模型更换需要受控重建索引；普通文档 reindex 不能绕过模型不匹配检查。

`INSPECTION_CHROMA_ENABLED` 控制长期记忆归档，`INSPECTION_RAG_ENABLED` 控制知识库启用，二者独立。部署时保持知识 Collection 为 `inspection_knowledge`，不要将其改成任一 Memory 名称。

## 5. 检索、工具、告警与 Token 预算

默认检索过程：非空且限长的 query → 与入库一致的中文 Embedding → cosine Top-10 → `chunk_id` 去重 → 可选 Rerank → Top-3。`vector_score = 1 - cosine_distance`，不是概率或可信度，未套用长期记忆的 0.65 距离阈值。向量检索通常会返回最近邻，低相关性并不自动等于空结果；仍需后续真实问题评测确认语义相关性策略。

Rewrite 使用现有 Qwen 接口生成补充查询；失败回退原 query。Rerank 只输出候选索引，严格检查范围、唯一性和类型；失败/超时回退向量排序，不改 Chunk 内容和来源。两者默认开启（配置类与环境变量缺省一致，`from_env()` 直接复用配置类默认值）；可分别显式设置 `INSPECTION_RAG_QUERY_REWRITE_ENABLED=false`、`INSPECTION_RAG_RERANK_ENABLED=false` 关闭。主 Agent 的三次调用限制适用于 orchestrator；启用 Rewrite/Rerank 后，其辅助模型请求是额外调用。

注册的知识工具：

```json
{
  "name": "search_inspection_knowledge",
  "arguments": {"query": "Go1 EDU 如何连接开发电脑？", "top_k": 3}
}
```

query 必填、去空白后最长 500 字；top_k 默认 3、最大 5。它不接受文件路径、URL、Collection、SQL、设备操作或命令。工具的正常空结果为 `knowledge_no_match`，关闭/异常为明确错误。

`get_recent_alarms` 继续使用独立校验分支：服务端从可信历史解析时间和 NORMAL/DANGER 类型，保留追问继承、默认最近 7 天、最多 90 天和明细上限 20。工具只向固定 Spring `/api/getAlarms` 发送授权 GET，超时、认证失败、非法响应均不能被知识回答掩盖。数量单位优先表述为“条告警”，不凭记录数推断独立裂缝位置。

混合问题示例：“最近三天危险裂缝告警有多少，SOP 建议怎样处理？”需要真实告警成功和知识检索完成两种结果。`test_inspection_agent_rag_tool.py` 验证混合调用、仅知识成功不能代替告警成功、告警失败不能被知识结果隐藏、追问继承时间、未注册/重复/非法工具拒绝和第三轮限制。Trace 是本地测试的可选参数，不是当前公开 API 响应字段。

Qwen 上下文默认 8192 Token；新增工具 Schema 和实际工具结果通过本地 tokenizer 的 Chat Template 计算。预算压缩保持原四层记忆机制，知识结果压缩按相关性从尾部删除完整低相关 Chunk，至少保留一个；告警 totals、可信查询范围、source ID 及 tool_call_id/tool_result 配对保留。受保护的最小上下文仍超限时明确失败，不静默破坏工具链。

## 6. 来源、历史和前端

POST `/api/v1/agent/inspection/chat` 及 GET 历史会话详情对外每条 sources 只含四个字段：

```json
{
  "document_id": "kb-example",
  "chunk_id": "chunk-example",
  "title": "文档标题",
  "section": "章节"
}
```

上例是字段示意，不是真实检索证据。来源只由执行层从当轮实际成功返回并验证的 Chunk 收集，不接受模型编造的 ID。普通聊天、纯告警或无命中返回 `sources: []`。来源表示当轮检索证据集合，不是逐句引用证明。

完整响应随成功整轮写入既有 `inspection_turns.response` JSON；历史通过 `inspection_messages.turn_id` 关联恢复。SQL 的 user/assistant 消息、顺序计数、completed 回执和释放占用仍一次事务提交，再刷新 Redis；同一 clientRequestId 重放不重新执行模型/工具。旧记录没有 sources 时按空数组处理，旧 camelCase/更丰富来源形状兼容规范化读取；用户归属检查仍先于历史读取，管理员不能读取其他用户私人会话。

前端 Inspection 继续从服务器恢复历史和请求回执，不展示“参考来源”列表或引用编号，API 保留来源供验证。回答支持安全 Markdown 加粗和有序列表，不执行原始 HTML。Traffic Agent 不依赖本次知识模块。

## 7. 管理员 API 与导入

所有管理接口前缀为 `/api/v1/agent/inspection/knowledge`，复用 `auth.require_admin`。未认证/无效或过期 Token 为 401，普通用户为 403。

| 方法 | 相对路径 | 输入 |
| --- | --- | --- |
| POST | `/documents/upload` | multipart file、doc_type；可选 expected_version、document_id、document_version、knowledge_status、allow_import、approval_status、title |
| GET | `/documents` | 文档列表 |
| GET | `/documents/{document_id}` | 文档详情 |
| GET | `/documents/{document_id}/chunks` | offset=0、limit=50（最大 200） |
| DELETE | `/documents/{document_id}` | 文档级删除索引及 API 所属原件清理 |
| POST | `/documents/{document_id}/reindex` | JSON `{}` 或 `{ "expected_version": "当前版本" }` |
| POST | `/search` | JSON `{ "query": "问题", "top_k": 3 }`（最大 5） |
| GET | `/stats` | Collection、数量、模型和状态，不返回绝对持久化路径 |

API 上传原件在 `INSPECTION_RAG_DOCUMENT_ROOT/_admin_uploads` 私有子目录，默认限制 10 MiB，接收读取过程中限制大小。临时文件与原件原子替换，索引异常时恢复旧原件/清单；删除先成功删除索引再清理 API 独占原件，Git 管理原件不由 API 删除。该目录不公开静态访问，运行时原件与向量库均不提交 Git。操作系统进程中断/磁盘故障不等同于 Python 异常回滚，出现遗留 staging/backup 时需人工核对原件、清单和索引版本，不应直接清库。

显式本地导入沿用：

```bash
cd backend/weather-api
# dry-run 只解析切块，不打开/写入 Chroma。
PYTHONPATH=. python scripts/admin/import_inspection_knowledge.py \
  --directory ../../docs/knowledge --dry-run
# 正式导入单篇已允许的文档；按实际目标替换路径。
PYTHONPATH=. python scripts/admin/import_inspection_knowledge.py \
  --file ../../docs/knowledge/robot/go1-edu-guide.md --stats
```

管理员用 Apifox/Swagger 时先登录 `/api/v1/auth/login`（x-www-form-urlencoded username/password），以 Bearer access_token 调用管理接口。当前本开发环境 Weather 端口是 18002：`/openapi.json` 可导入 Apifox，`/docs` 是 Swagger 页面；默认示例端口 8002 不代表当前部署。测试上传使用显式标注的 Fixture，结束后只删除其文档 ID。客户端不应指定任意服务器路径或试图切换 Collection/模型。

## 8. 配置与回退

以 `backend/weather-api/.env.example` 为配置依据，原有 .env 需人工检查，不会自动被示例覆盖。

| 配置 | 默认值/作用 |
| --- | --- |
| INSPECTION_RAG_ENABLED | false；独立于长期记忆 |
| INSPECTION_RAG_COLLECTION | inspection_knowledge |
| INSPECTION_RAG_DOCUMENT_ROOT | ../../docs/knowledge，相对 weather-api |
| INSPECTION_RAG_UPLOAD_MAX_BYTES | 10485760 |
| INSPECTION_RAG_CHUNK_SIZE / CHUNK_OVERLAP / CHUNK_MAX | 400 / 60 / 700 |
| INSPECTION_RAG_EMBEDDING_MODEL / EMBEDDING_DEVICE / EMBEDDING_LOCAL_ONLY | BAAI/bge-small-zh-v1.5 / cpu / true |
| INSPECTION_RAG_TOP_K / CANDIDATE_K | 3 / 10 |
| INSPECTION_RAG_SEARCH_TIMEOUT_SECONDS / QUERY_MAX_CHARS | 10 / 500 |
| INSPECTION_RAG_QUERY_REWRITE_ENABLED / RERANK_ENABLED | true / true |
| INSPECTION_RAG_TOOL_CHUNK_CHARS | 1000；工具返回正文长度上限，截断带标记 |

RAG 专用 Embedding 配置未设置时继承共享 `INSPECTION_EMBEDDING_*`；长期记忆仍读原共享配置。示例中的开关默认值不等于某台机器的当前运行值。

需要暂停 RAG 时设 `INSPECTION_RAG_ENABLED=false` 后重启服务使缓存对象和配置生效，保留原文、向量及所有 Memory 数据。知识问题将得到未启用/缺少依据的提示，普通对话和告警继续使用原功能。不要通过删除整个 Chroma 目录、重建 Memory Collection、FLUSHDB 或清空会话表实现回退。

## 9. 回归验证与后续真实联调

本轮使用现有 weather Conda Python 环境和其中的 Node；base Python/默认 PATH 不包含全部依赖。测试命令：

```bash
cd backend/weather-api
PYTHONPATH=. python -m unittest discover -s tests -p 'test_inspection*.py'
PYTHONPATH=. python tests/verify_inspection_chroma.py --run
PYTHONPATH=. python tests/verify_inspection_redis.py --run
PYTHONPATH=. python tests/verify_inspection_mysql.py --run
cd ../../frontend
node --test tests/inspection-server.test.cjs tests/alarm-contract.test.cjs
```

真实 Redis 脚本只写本轮随机命名空间并清理自己的 Key，不 FLUSHDB。Chroma 脚本只用临时目录及确定性测试向量，不打开业务 Collection。MySQL 脚本只在成功创建随机独立测试库后运行，预检失败不回退到业务 schema。可分别通过私有的 `INSPECTION_TEST_REDIS_URL`、`INSPECTION_TEST_MYSQL_URL` 指向测试环境。

以下为 2026-11-05 本轮完整运行的结果；中途停止的运行不计入成功结果。

| 检查 | 本轮结果 |
| --- | --- |
| Inspection 后端回归 | 245/245 通过，116.896 秒；包含 RAG、Memory、告警和管理员 API |
| 前端 Inspection 与告警合同 | 16/16 通过 |
| 临时真实 Chroma Memory | PASS；archive/search/profile/checkpoint/version/user isolation/delete |
| 真实 Redis 隔离命名空间 | 50/50 通过，60.674 秒；测试后仅清理本轮随机前缀 |
| 真实 MySQL 独立库 | 预检失败，退出码 1；无法连接或创建独立测试库，未写入业务库 |
| 业务 Chroma 只读检查 | 四个 Collection 均存在，路径与原默认目录一致 |

本轮日志位于 `/tmp/weather-phase3-inspection-regression.log`、`/tmp/weather-phase3-redis-verification.log`、`/tmp/weather-phase3-mysql-verification.log`，为本机临时运行证据，不提交 Git。已有 AnyIO 未关闭测试流 ResourceWarning 未导致测试失败；故障注入用例中的 Redis/画像/摘要不可用提示用于验证降级，不应误报为本轮真实组件故障。

回归覆盖 Memory 缓存/TTL/续租/降级、MySQL Repository 事务及用户隔离（隔离 SQL 测试）、checkpoint 恢复、画像冲突及后台维护、TokenBudget、告警查询/追问、知识检索及混合工具、来源历史恢复/重放、管理员权限及临时真实 Chroma CRUD。测试中的 LLM/Spring 多使用 Mock，不能把这些计数解释为真实告警服务或 Qwen 实时回答质量。

已有检索评测为 20 条合成 Fixture 问题、17 条有标注，`tests/fixtures/inspection_rag_retrieval/baseline.json` 保存真实本地 BGE 加确定性 Qwen 接口替身的历史结果；它验证四种配置的编排，不代表真实 Qwen Rewrite/Rerank 的质量和延迟。本文未重新运行该质量基准。

后续真实联调应使用受控测试账号和 Fixture，验证：普通对话/纯知识/纯告警/混合查询；真实告警工具返回的 records/total 与回答“条数”一致；知识工具失败与告警失败分别报告；跨设备历史和相同 clientRequestId 来源一致；普通用户无法访问管理接口或其他用户会话；长会话触发摘要后重启/缓存失效仍恢复 checkpoint 和画像。补齐独立 MySQL 测试权限后再执行真实事务验证，保留测试日志，不删除真实知识、聊天或 Memory 数据。

## 10. 步骤七真实效果评测

真实 BGE + 既有 3 篇/125 Chunk 索引 + Qwen3-8B 的四组消融，已按 35 题、每组 3 轮完成。见 [完整评测报告](experiments/inspection-rag/evaluation-report.md)、[Agent 问答](experiments/inspection-rag/agent-evaluation.md) 和 [具体错误分析](experiments/inspection-rag/error-analysis.md)。已有合成 Fixture 成绩未计入本次真实结果。

30 道题经过代理逐题内容复核，5 道无答案题单列；人工 Gold 仍待审核，质量指标只作探索性结果。15 个真实 Agent 问答暴露出部分自然问法未强制检索、缺少依据仍补写业务字段、无实际工具调用却声称“未检索到”、SOP 审批状态交代不完整等问题。这些属于真实效果与路由覆盖缺口，不因工程回归通过而视为已经解决。

步骤七首次运行只用临时 SQLite 验证来源恢复及重放。随后用户提供受控测试账号并授权该账号生成评测会话，已追加 [真实认证联调报告](experiments/inspection-rag/authenticated-evaluation.md)：3 个新会话、17 个真实 HTTP 问答及同请求回放，真实告警/混合/追问 Trace，以及实际 MySQL、Redis 和 Chroma checkpoint 验证。所有告警操作为只读，原有用户历史未被修改；初次隔离实验原始记录仍保留。

真实服务故障注入、冷缓存删除、跨用户访问和服务重启仍未在业务环境执行。生产 Rewrite/Rerank 开关保持原状，未据探索性指标自动切换。

## 11. 后续策略修复：RAG 为可选增强

当前工作区后续调整见 [RAG 可选调用与真实性修复](experiments/inspection-rag/optional-rag-fix.md)。取消了知识主题词和“知识工具曾被请求”对正常回答的强制完成门槛：Qwen 可直接回答一般知识，RAG 空/失败可如实说明未核实后继续提供帮助；实时告警仍必须取得真实工具结果。

新增后端 NOT_SEARCHED/FOUND/EMPTY/FAILED 逐次状态及声明矛盾检查，来源仍只来自真实成功的 Chunk。FOUND 不等于证据充分，后续失败不抹掉已取得的证据。该策略不改检索算法、Memory、告警契约、三轮上限或 API 来源格式。此前步骤七报告为旧策略的历史实测；当前服务不可连接，新策略真实 Qwen 验证仍待完成，不能复用旧结果宣称已验证。

### 2026-11-15：Rewrite / Rerank 默认值统一

配置类、环境变量缺省与 `.env.example` 统一为开启，两项均支持显式 `false` 独立关闭。新增缺省一致性、独立覆盖、默认开启时实际进入改写/重排和显式纯向量模式测试；模型调用使用测试替身。原纯向量、缓存失效及索引API集成测试显式关闭增强，保留原有断言。

当前工作区验证：相关测试 **52项通过（11.922秒）**，Inspection 全量 **526项通过（230.397秒）**。无需排除此前的RAG默认配置改动；未重启服务，运行进程加载新代码后生效。
