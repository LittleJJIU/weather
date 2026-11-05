# Inspection Agent 阶段二实施记录

当前安装说明：Weather 的运行、仿真和测试依赖已统一到 `backend/weather-api/requirements.txt`。下文历史记录中的 `requirements-test.txt` 是当时的文件名，当前无需单独安装。

更新日期：2026-11-03。步骤一至七的代码已实现，包括 Inspection 服务端历史前端、JWT 自动过期与真实组件/浏览器联调。用户已回传 admin 与两个普通用户的真实交互验收结果，35 项通过；独立 MySQL 测试库仍因权限限制未运行。以下早期记录保留当时结果，以文末最新步骤为准。

## 范围与代码基线

- 工作分支：`feat/inspection-agent-memory`，开始时工作区干净，HEAD 为 `cc269ee`，与本地 `origin/feat/inspection-agent-memory` 一致。
- 相对阶段一参考分支 `feat/inspection-agent`（`95a6df5`），`git rev-list --left-right --count HEAD...feat/inspection-agent` 为 `1 5`。这是现有引用的提交分叉，未合并、重置、提交或推送。
- 已阅读 Weather Inspection 前后端、现有测试及 EchoMind 的 [conversation_memory.py](https://github.com/Jiyoungxx/EchoMind/blob/main/memory/conversation_memory.py)、[concurrency.py](https://github.com/Jiyoungxx/EchoMind/blob/main/core/concurrency.py)、[api/main.py](https://github.com/Jiyoungxx/EchoMind/blob/main/api/main.py)、[verify_chat_atomic.py](https://github.com/Jiyoungxx/EchoMind/blob/main/tests/verify_chat_atomic.py)、[verify_memory_concurrency.py](https://github.com/Jiyoungxx/EchoMind/blob/main/tests/verify_memory_concurrency.py)。
- 后续可参考其会话哈希键、锁、整轮回执、累积摘要、后台维护思想；不能照搬异步 Anthropic 客户端。EchoMind 当前摘要归档会吞掉写入异常，缺少 MySQL 持久回执及完整 checkpoint 恢复，这些不能作为 Weather 的可靠提交机制。其默认 Chroma embedding 也未显式选择中文模型，后续需单独选型验证。
- 保留 FastAPI 0.95.2、SQLAlchemy 1.4.49、Pydantic 1.10.7、同步 Orchestrator、OpenAI 兼容调用、工具白名单和三轮 Agentic Loop。步骤四固定增加 ChromaDB 0.4.24、sentence-transformers 2.7.0 和兼容的 posthog<4，不引入 Anthropic/LangChain/LangGraph。

| 内容 | 本次状态 |
| --- | --- |
| 普通用户安全创建、登录及只读告警角色授权 | 已实现并自动测试 |
| 系统配置写入及旧 Spring 用户管理权限 | 已加服务端 admin 校验 |
| MySQL 服务端会话、分页历史、持久请求记录及整轮提交 | 已实现；SQLite/Mock 自动测试通过，真实 MySQL 隔离联调受权限限制 |
| Redis 工作记忆、锁、TTL、回执及恢复 | 已实现，含 Python 条件状态与 MySQL 重建；Mock 与本机真实 Redis 联调均通过 |
| 增量摘要、累积摘要及 Chroma checkpoint | 已实现；真实 Qwen/BGE/Chroma 临时联调通过 |
| 语义检索与用户画像 | 已实现；当前会话优先、同用户跨会话补充、最多注入 3 条，画像 CRUD/增量提取/隔离已测试 |
| 四层动态 Token 预算及画像有效性 | 已实现；按 Qwen Chat Template 逐轮计数、动态裁剪；画像版本/失效/来源追溯 |
| Inspection 前端服务端会话恢复 | 已接入列表/消息分页、创建/改名/删除、刷新/重登录；localStorage 仅保存选中 ID、草稿和非权威恢复提示 |

## 步骤一的权限和接口

未新增注册 API 或注册页面。新建普通用户只能由本机管理员运行交互脚本。

| 入口 | 权限与行为 |
| --- | --- |
| `POST /api/v1/auth/login` | 现有表单登录；真实 bcrypt 校验，签发 JWT |
| `GET /api/v1/auth/me` | JWT 中的 username 对应数据库用户；返回数据库当前 id、username、role |
| `PUT /api/v1/auth/password` | 现有逻辑仅修改当前认证用户密码，无其他用户 ID 参数 |
| `POST /api/v1/agent/inspection/chat` | 所有有效登录用户；请求体拒绝 user_id、role、system 等额外字段 |
| 工具 `get_recent_alarms` | JWT 身份的 role 必须同时属于 `{admin,user}` 和配置白名单；只发固定地址的 GET |
| Spring `GET /api/getAlarms`（含尾斜杠） | 向 Weather `/auth/me` 验证转发的用户 Bearer token，再检查同样的角色白名单 |
| Weather `/api/v1/settings` 的 PUT/DELETE | 数据库当前 role 必须为 admin；未登录 401，普通用户 403 |
| Spring `UserController` 除旧 login 外的入口 | 先验证 Weather 登录且 role=admin；前端 userId 无法绕过此检查 |

Spring 的旧 `addUser/updateUser/delUser` 保留原业务校验，但不能再匿名或以普通用户身份调用。未把 Spring 的 SysUser 与 Weather 的 users 合并；旧系统的 userId/grade 业务校验可能使 Weather admin 的管理请求仍被拒绝，应由旧系统维护者核对账号映射。

共享的只读裂缝告警允许 admin/user；私人聊天一律按数据库认证得到的 user.id 隔离，admin 也不能读取、改名、删除或继续其他用户的会话。相关越权测试已在步骤二实现。

## 实际数据结构与迁移

步骤一曾只读检查开发库 users；以下是当时字段快照。步骤二不改写 users 或已有业务表。运行中的开发服务热重载已通过原有 init_db/create_all 新增了三张 Inspection 表；随后实际执行了 Inspection 专属时间精度迁移及结构检查，三张表读取时均为 0 行，没有向业务库插入测试聊天。

`users` 表：

| 字段 | 开发库类型与约束 |
| --- | --- |
| id | INTEGER，主键、非空；ORM 使用自增 |
| username | VARCHAR(50)，非空；唯一索引 `ix_users_username` |
| hashed_password | VARCHAR(255)，非空；现有 bcrypt 哈希 |
| role | VARCHAR(20)，可空，开发库当前 DEFAULT NULL |
| created_at | DATETIME，可空；ORM 使用 datetime.now |

步骤一最初读取时只有 1 个 admin，这不是后续用户创建后的实时账号清单。ORM 默认值已改为 `user`，新建表的服务端默认值也是 `user`。旧数据库的默认值由下述非破坏性 SQL 单独修改；不会 UPDATE 已有账号。`create_all()` 不会迁移现有列默认值。

迁移文件：`backend/weather-api/scripts/admin/migrations/001_users_role_default.sql`。

```bash
# 在项目根目录运行。填写数据库连接参数；--password 会交互询问数据库密码。
# 先通过现有备份流程备份 users，并保存迁移首条 SELECT 返回的旧默认值。
mysql --host=127.0.0.1 --port=3306 --user=YOUR_DB_USER --password YOUR_DATABASE \
  < backend/weather-api/scripts/admin/migrations/001_users_role_default.sql
```

唯一 DDL 是 `ALTER TABLE users ALTER COLUMN role SET DEFAULT 'user'`，无删表、清库或已有账号角色改写。MySQL DDL 隐式提交，不能依赖事务 ROLLBACK。

回滚默认值：若迁移前为 NULL（本开发库实际情况），执行 `ALTER TABLE users ALTER COLUMN role DROP DEFAULT;`；若记录的是其他默认值，显式设回原值（例如 `'admin'`），不要批量改变现有用户角色。代码回退也不应删除新用户。账号撤销由管理员按确认的账号单独处置。

**Inspection 实际 MySQL schema：** 三张表使用 InnoDB、utf8mb4，时间字段为 UTC `DATETIME(6)`，API 输出带 `+00:00` 时区的 ISO 时间。标识字段单独使用 ASCII/`ascii_bin`，避免 MySQL 默认大小写不敏感排序规则把两个 clientRequestId 误判为相同。

| 表 | 字段及约束 |
| --- | --- |
| inspection_conversations | id VARCHAR(36) 主键；user_id INTEGER FK→users.id；title VARCHAR(80)；created_at/updated_at；is_deleted BOOL；deleted_at；message_count INTEGER；active_request_id VARCHAR(128) 可空。索引 `(user_id,is_deleted,updated_at,id)` |
| inspection_turns | id VARCHAR(36) 主键；conversation_id FK；client_request_id VARCHAR(128)；fingerprint VARCHAR(64) SHA256；message TEXT 原始规范化问题；status VARCHAR(20)；response JSON；http_status INTEGER；created_at/completed_at。唯一 `(conversation_id,client_request_id)` |
| inspection_messages | id INTEGER 自增主键；conversation_id FK；turn_id FK；sequence INTEGER；role VARCHAR(20)；content TEXT；created_at。唯一 `(conversation_id,sequence)` 和 `(turn_id,role)` |

正常完成的一轮 user/assistant 消息、顺序计数、最终响应、turn completed 状态和占用释放在一个事务中提交。处理中/失败的原始问题保存在 turns.message，不冒充成功问答出现在消息列表；HTTP 失败回执同样持久化。工具中间状态与模型思考内容不作为用户聊天原文保存。

删除为软删除：记录 is_deleted/deleted_at，隐藏会话及原始消息，任何回放、写入、自动首轮重试都必须先过归属和删除检查。无恢复接口，原始 MySQL 行保留用于备份。步骤二尚无 Redis/Chroma 数据可清理；后续接入缓存/归档清理时必须继续先校验该 tombstone，防止错误恢复。

**步骤二完成时的其他存储：** 当时 Redis、ChromaDB 均不创建 Inspection Key/collection，也没有用 LazyRedis 的静默降级充当聊天持久化。Redis 当前实际结构见步骤三；ChromaDB 仍待实施。

- Redis Key：Inspection 专用命名空间，`SHA256(JSON([user_id, conversation_id]))` 无歧义归属，分别存近期列表、累积摘要、锁和回执，TTL 默认 86400；后续实现后补充确切 Key 格式。
- ChromaDB：`inspection_episodic`、`inspection_summary_checkpoints`、`inspection_user_profiles`；归档须带用户、会话、消息范围、版本、时间，checkpoint 精确 ID 恢复；具体 schema/索引及中文 embedding 配置待后续步骤。

## 步骤二完成时的 /chat 执行流程（当前流程见步骤三）

1. 浏览器经现有登录取得 JWT；Inspection 从 `/auth/me` 确认身份，继续用用户 ID 隔离 localStorage 和草稿。
2. Inspection 专属身份依赖复用 get_current_user，校验 JWT 后按 username 查数据库，取得可信 user.id 和当前 role；存储异常返回脱敏 503。
3. 显式 conversationId 必须是当前用户拥有且未删除的服务端会话，否则统一 404。为兼容旧页面的首条消息，未传 ID 时以 `UUID5(namespace, inspection + JSON([user.id,clientRequestId]))` 产生稳定 ID 并创建会话；同一首轮丢包重试不会创建第二个会话。
4. 查 MySQL turn 回执，按规范化 message 计算指纹；同 ID 不同内容 409，completed 直接返回保存的响应，failed 返回原失败响应，processing 返回 409，不重新调用模型/工具。旧 history 仅接受并校验为兼容字段，**不导入数据库，不传入模型，不参与可信上下文**。
5. 使用有归属和删除条件的原子 `UPDATE ... WHERE active_request_id IS NULL` 抢占会话，持久化 processing turn 和原始问题后 commit。不同请求竞争同一会话时失败者收到 409 conversation_busy；客户端待上一轮完成后重试。此步骤不依赖进程内锁，也未实现 Redis 排队。
6. 只从 MySQL 读取最近最多 8 条完整问答消息，整对保留，历史加当前问题暂沿用 5000 字符限制；不裁剪原始存储。释放读取事务/连接后，调用原 run_agent，固定系统提示词和 OpenAI 兼容三轮循环保持不变。
7. 实时告警继续由白名单只读工具和 Spring 在线身份校验取得，不能用旧历史里的数量代替新查询。
8. 成功时一次事务保存 user/assistant 原文、稳定递增 sequence、完整响应和 completed 状态，同时释放会话占用；提交成功才给客户端 200。已知模型失败保存 failed 回执并释放占用，不产生半轮成功消息。
9. MySQL 提交不确定或进程中断时保留 processing/会话占用，防止重复执行；相同 ID 可查到已提交结果或 409。不能宣称外部模型与 MySQL 之间存在分布式 exactly-once 事务，也不会盲目自动过期重跑。

已知 failed 请求若要重新执行，应使用**新的** clientRequestId；旧前端“重试”沿用同 ID 时会得到原失败回执。processing 不能靠换 ID 绕过，需确认旧进程已结束并由维护者排查，禁止直接清空 turns 或批量释放占用。Redis 续租及恢复策略在步骤三进一步实现。

当前没有摘要、语义检索、画像或 `InspectionMemoryManager.get_context()`；8 条/5000 字符是过渡上下文限制，不等同于四层精确 token 预算。后续完整流程为：JWT/归属 → MySQL 回执与 Redis 锁 → 四层上下文/token 预算 → 原 run_agent → MySQL 整轮提交 → Redis 缓存 → 后台归档/画像维护。

## 步骤二接口合同

所有路径以 `/api/v1/agent/inspection` 开头，必须携带当前登录用户 Bearer Token。请求体拒绝前端 user_id、system、role 等身份或权限字段。

| 方法/路径 | 请求与响应 |
| --- | --- |
| POST /conversations | 可空 body 或 `{title}`，201 返回 id/title/createdAt/updatedAt/messageCount；ID 由服务端产生 |
| GET /conversations | `limit=20`（1–100）、`offset=0`；返回 items/total/limit/offset/hasMore，按 updatedAt DESC、id DESC 排序 |
| GET /conversations/{id} | `limit=50`（1–100）、可选 `beforeSequence`（≥1）；返回会话元数据、messages、limit、hasMore、nextBeforeSequence |
| PATCH /conversations/{id} | 必填 `{title}`，去空白后 1–80 字符；200 返回更新后的会话元数据 |
| DELETE /conversations/{id} | 204 空响应；不存在/不归属/已删除为 404；处理中为 409 |
| POST /chat | `{message,conversationId?,clientRequestId}`，兼容但忽略旧 history；200 保持 message/conversationId/requestId/model 原响应合同 |

消息页默认返回最近一页，但页内按 sequence **升序**。向前翻页传上一页的 nextBeforeSequence；游标是排他边界，翻页期间新消息不会使已获取的旧页重复。单条消息含 id/sequence/role/content/createdAt/clientRequestId。messageCount 是成功问答消息总数，不用当前页长度冒充完整历史。

主要错误：未登录 401；不可访问会话 404；request_id_conflict/request_processing/conversation_busy 为 409；数据库不可用或提交未确认为 503；模型失败沿用原错误结构并持久记录。不存在和他人会话使用相同 404，admin 无额外私人会话读取权。

## 创建两个普通测试用户

使用项目现有 weather Python 环境，配置 `backend/weather-api/.env` 的 MySQL 和 SECRET_KEY。不要覆盖已有 .env；新环境才参考 `.env.example` 新建，限制文件权限，填入真实值但不要提交。

```bash
cd backend/weather-api
python -m scripts.admin.create_user  # 在终端提示中输入 inspection_test_a
python -m scripts.admin.create_user  # 在终端提示中输入 inspection_test_b
```

脚本只插入 role=user，调用现有 get_password_hash。密码通过 getpass 隐藏输入并确认，至少 6 字符、UTF-8 最多 72 字节（避免 bcrypt 静默截断），不能全空白。脚本拒绝管道/密码参数/不支持隐藏输入的终端；先检查重名，并以唯一索引处理并发冲突。失败回滚，终端不打印密码、哈希或数据库异常体，不覆盖已有 admin。

旧 `scripts.admin.init_admin` 是含默认开发密码的遗留工具，本次未调用或修改，不要用于生产初始化。已有 admin 继续使用原密码及角色。

## 本地启动与人工联调

1. 使用 `conda activate weather`，或本机的绝对 Python 路径 `/DATACENTER2/zhengying.xian/software/miniconda3/envs/weather/bin/python`。base 环境没有 SQLAlchemy，不要误用。新环境先按现有 requirements 安装依赖，本步骤不升级版本。
2. 保留/备份现有数据库；如尚未做步骤一迁移，按前文更新 users 默认值并交互创建两个普通用户。步骤二不需要重建账号。
3. 从 `backend/weather-api` 审阅并运行会话表迁移：

```bash
python -m scripts.admin.migrate_inspection_conversations       # 只读检查；缺表退出码 2
python -m scripts.admin.migrate_inspection_conversations --sql # 只打印建表 SQL
python -m scripts.admin.migrate_inspection_conversations --apply
python -m scripts.admin.migrate_inspection_conversations       # 完成后复查
```

迁移只创建缺失的三张 Inspection 表，或将它们已有的 DATETIME(0) 无损扩展为 DATETIME(6)。已有列、主键、唯一约束、外键、索引、ID 排序规则不匹配时停止，不能自动覆盖。MySQL DDL 隐式提交；中断后重新检查再继续。原有 init_db/create_all 也会建缺失表，但不会扩展已有字段精度，因此部署仍应显式运行该迁移。

**回滚：** 停止新版服务，恢复旧代码，保留三张 Inspection 表及聊天原文；不要 DROP/TRUNCATE，也不要将 DATETIME(6) 缩回 0 丢弃精度。旧版不访问这些新增表。再次升级可复用保存的数据。不要把步骤一用户默认值回滚和步骤二聊天表回滚混为一次清库。

4. 配置与启动沿用现有命令：

```bash
# 项目根目录，在不同终端运行
bash deploy/scripts/start-weather-backend.sh
bash deploy/scripts/start-inspection-backend.sh
# 前端终端
cd frontend
npm run dev
```

Weather 脚本可用 WEATHER_PYTHON 指定现有解释器，Spring 脚本使用已有 JDK 路径。Weather 开发模式热重载会自动重新导入代码并运行启动建表逻辑；本次已观察到这三张新表自动创建，并实际完成微秒精度扩展及结构检查。

5. 环境和手工验证注意事项：

- Weather 和 Spring 的现有 `.env` 都显式设置 `INSPECTION_ALARM_ALLOWED_ROLES=admin,user`。只更新示例文件不会覆盖现有 admin-only 配置。`INSPECTION_ALARM_BASE_URL` 指向 Spring origin；Spring 的 `WEATHER_AUTH_URL` 指向实际 Weather `/api/v1/auth/me`。两端重启后生效。
- 保留 `INSPECTION_LLM_BASE_URL/MODEL/API_KEY` 或私有 key 文件配置；vLLM auto-tool-choice/tool-call-parser 沿用阶段一。Traffic 的 `LLM_ALLOWED_ROLES` 不变。
- 登录页为 `http://172.100.110.33:5173/login`（本开发机）；本机前端可用 `http://127.0.0.1:5173/login`。当前实际 `.env` 的 Weather 后端端口是 **18002**，前端代理同样指向该端口；不要误用示例默认值 8002（本机该端口属于其他应用）。Spring WEATHER_AUTH_URL 也应使用实际 Weather 端口。分别以 admin、两个普通用户登录，验证普通问答及授权告警。
- 通过 Weather `/docs` 的 Authorize 登录后依次测试 POST 会话 → POST chat（传新会话 ID）→ GET 消息 → 换一个浏览器/重新登录 GET 同一 ID → PATCH 标题 → DELETE。第二个用户和 admin 请求该私人会话应均为 404。
- 本开发机接口文档为 `http://172.100.110.33:18002/docs`，服务器本机可用 `http://127.0.0.1:18002/docs`。其他环境按实际监听地址/端口或现有转发访问。登录密码和 Token 不写入命令行或 Git。
- 当前前端仍从 localStorage 显示侧边栏和消息，尚不能通过页面列表验证跨设备服务器恢复；步骤二提供的是完整 API。旧浏览器 history 不导入服务端，阶段一生成但服务端不存在的旧 conversationId 返回 404，需新建对话开始；旧本地记录不会被本步骤覆盖或上传。
- 无 Token 的 `/chat`、会话接口和 `/api/getAlarms` 应为 401；普通用户配置写操作 403；不得使用机器人 service token 绕过。

真实 Weather↔Spring↔Qwen 完整链路仍需人工联调。本次未手动启动业务服务、修改真实 .env、读取登录密码或写入测试聊天。Redis/ChromaDB 尚无 Inspection 依赖与联调实现。

## 独立的真实 MySQL 联调

```bash
cd backend/weather-api
python tests/verify_inspection_mysql.py --run
```

默认复用服务器连接配置，但**从不进入配置的业务 schema 运行测试**：每个测试创建随机 `weather_inspection_verify_<随机后缀>` 数据库，只有 CREATE 成功后才登记清理，并仅删除该自己新建的测试库。无建库权限时预检失败直接非零退出，不回退到真实 users/聊天表。

可通过未提交的环境变量 `INSPECTION_TEST_MYSQL_URL` 使用独立测试账号；只给测试库前缀权限，不要扩大业务账号权限。脚本复用同一套会话 API、事务和并发测试，模型及 Spring 仍 Mock，不能当作 GPU/告警真实链路联调。

**本次实际结果：** 当前 weather 账号没有独立测试库的 CREATE 权限（MySQL 1044），预检失败，真实 MySQL API/事务测试未通过，未写入业务库。已完成的真实 MySQL 验证仅限新增表实际存在、Inspection 时间精度迁移和字段/索引/约束检查；不得宣称真实 MySQL 并发联调成功。

## 自动化验证（2026-11-01）

```bash
# 使用现有 weather 环境；没有真实 SECRET_KEY 时可临时生成测试用环境变量。
cd backend/weather-api
export SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
python -m unittest discover -s tests -p 'test_inspection*.py' -v
python -m unittest discover -s tests -v

# Spring MockMvc + MockRestServiceServer、H2 合同测试，无 MySQL/GPU 依赖。
cd ../inspection-api
./mvnw -pl inspection-main -am test

cd ../../frontend
node --test tests/alarm-contract.test.cjs tests/traffic-agent.test.cjs
```

本机实际使用 `/DATACENTER2/zhengying.xian/software/miniconda3/envs/weather/bin/python` 和同目录 node；Java 使用 `JAVA_HOME=/DATACENTER2/zhengying.xian/software/miniconda3/envs/robot-dog-java/lib/jvm`。

| 检查 | 实际结果 |
| --- | --- |
| Inspection Python 测试 | 94/94 通过；其中步骤二新增 21 项（SQLite + Mock） |
| Spring 全部测试 | 29/29 通过，其中权限测试 9 项 |
| 前端告警合同及 Traffic/Inspection | 21/21 通过 |
| Weather Python 全量 | 193 项，192 通过，1 失败，见下文；Traffic Agent 的 20 项 API/工具及 12 项 LLM 测试均通过 |
| MySQL 迁移/结构检查 | 成功；三张新增 Inspection 表均为空，时间精度扩展至 DATETIME(6) |
| 运行中 Weather API 只读检查 | 18002 端口 OpenAPI 包含全部六种会话/聊天操作；未登录 GET 会话列表为 401 |
| 真实 MySQL API/事务测试 | 未通过：1044，无独立测试库 CREATE 权限，预检失败，不回退业务库 |

全量失败仍为既有 `test_robot_video.RobotVideoTest.test_tcp_jpeg_worker_decodes_length_prefixed_frames`：退订后立即断言 worker process 已退出不成立。步骤一已单独运行该文件并从未修改 HEAD 的临时副本复现同一失败（15 项中 1 失败）。本次未修改 robot_video 或其测试。步骤二结果在 `/tmp/weather-phase2-step2-python-tests.log`；基线证据在 `/tmp/weather-phase2-step1-baseline-robot-tests.log`。不能报告全量通过。旧版 TestClient/anyio 在并发测试中偶有未关闭流 ResourceWarning，未把告警计作成功的真实服务联调。

步骤一测试覆盖真实 bcrypt/JWT 登录、普通用户权限、身份拒绝、6 字符密码边界、admin 保持、用户名唯一性竞态与 CLI 安全。步骤二使用文件型临时 SQLite 和不同会话/工作线程，覆盖完整 CRUD、双方用户/admin 越权、401/404/409/503、游标翻页、独立 app/重新登录恢复、客户端历史不可导入、模型最近 8 条/字符预算、完成回执跨重启重放、首轮幂等、告警工具不重复执行、大小写 requestId、并发抢占/处理中重试、失败回执、整轮插入中途失败回滚和 tombstone 防恢复。不会调用真实 GPU。摘要、画像和 Redis 隔离测试待后续实现。

## 2026-11-02 告警查询停留在说明文字的修复

用户输入“最近一周的裂缝告警”，页面只显示“调用工具获取最近一周的裂缝告警数据...”。只读核对匹配请求后，发现它在上海时间 13:17:40–13:17:41 已被记为 completed，耗时约 1.3 秒，并不是还在后台等待工具。

两个原因叠加：requires_alarm_query 原来只识别带“查/多少/统计”等动词的请求，漏掉这类名词短语；实际运行的 vLLM 又缺少工具调用启动参数，旧逻辑因漏判而回退为普通聊天，将模型的准备说明保存成了最终回答。

修复文件：`orchestrator.py`、`inspection_llm.py`、`test_inspection_agent_tools.py`，并新增 `deploy/scripts/start-inspection-vllm.sh`。修复后：

- 带时间的告警短语、告警列表等必须取得真实工具结果；定义/方法问题继续普通问答。
- “调用工具获取……”等纯准备说明不能结束请求；工具返回后仍只输出准备说明时，继续要求结果回答，最后一轮仍不完整则返回明确错误，不保存为成功消息。
- 保持三轮上限、工具白名单、用户权限、参数校验、正常最终回答原文和持久请求幂等。
- 新增 8 项回归测试，包含 API→工具→SQL 完成/失败状态的检查。`python -m unittest discover -s tests -p 'test_inspection*.py' -v` 实际 102 项全部通过；`bash -n deploy/scripts/start-inspection-vllm.sh` 通过。本轮未重复报告旧全量测试为新增测试后的全量结果。

模型部署使用已有 inspection-vllm 环境，不升级依赖。Qwen 的 Hermes 工具调用配置参考 [vLLM 官方文档](https://docs.vllm.ai/en/stable/features/tool_calling/)。以后启动该模型使用：

```bash
conda activate inspection-vllm
CUDA_VISIBLE_DEVICES=7 bash deploy/scripts/start-inspection-vllm.sh /DATACENTER2/zhengying.xian/models/Qwen3-8B
```

脚本默认沿用本机 18080、inspection-qwen3-8b、8192 上下文、0.6 显存比例及 enforce-eager，固定启用 `--enable-auto-tool-choice --tool-call-parser hermes`。VLLM_API_KEY 从现有环境或既有私有文件解析，不执行该文件、不写入代码或输出日志。可用 INSPECTION_VLLM_HOST/PORT/MODEL_NAME/GPU_MEMORY 覆盖部署参数。

旧的错误 completed 回执和原始聊天不被改写；在页面重新发送问题以产生新的 clientRequestId，重复旧请求仍会按幂等规则重放旧响应。真实业务告警查询仍需要当前用户自己的 JWT，诊断不会伪造用户身份读取告警。

本机修复验证：空闲时保留现有模型、GPU 7、18080、认证环境和显存/上下文配置，使用新脚本重启 vLLM；`/health` 返回 200。真实 Qwen 模型 + 明确标记的合成工具结果完成两轮调用，检测到标准 get_recent_alarms tool_call 并得到非准备说明的最终回答。测试没有访问 Spring 告警、没有伪造用户登录，也未写入聊天。该结果仅证明模型工具往返能力，不代表真实用户的业务告警链路已联调成功。

同时检查到运行中 Spring 旧 jar 的默认白名单仍为 admin，尽管源代码和测试已是 admin,user。部署步骤一的新构建产物后，才能让普通用户的真实查询使用一致授权；仅修改源码或执行 mvn test 不会替换运行中的 jar。

已使用原有 JDK/Maven 成功重新打包，并保留数据库、端口和认证环境重启 Spring；新构建产物默认支持 admin,user，无凭证 GET /api/getAlarms 返回 401。模型服务健康检查 200，启用工具配置后的真实普通问答也成功。真实用户告警数据仍未由诊断脚本读取，需用户重新发送一条问题验证完整业务链路。

### 同日：“危险的呢”追问的工具条件继承

后续截图中的失败请求实际已带入 4 条 MySQL 历史消息，并非未实现近期上下文。模型可理解追问，但工具参数校验原来只检查本轮原文“危险的呢”，既找不到完整的“危险裂缝”类型名称，也没有时间表达，因此拒绝了模型合理传入的 DANGER/days=7。

新增有界的追问解析：只根据同一会话已持久化的最近 user 问题继承条件，传给模型的查询提示与服务端校验使用同一个有效问题。例如“最近一周的裂缝告警”→“危险的呢”解析为“查询最近7天危险裂缝告警”；“最近三天的呢”替换时间，保留已确认类型。独立新请求覆盖旧条件，普通/危险/全部追问替换类型，不把多个类型简单拼接。相对时间仍以本轮请求时间计算。

不从 assistant 文本提取可信条件，其他话题中断继承，没有相关上下文时不猜条件。原始 user 消息不改写，JWT 身份和角色校验不变；新筛选条件必须重新调用工具取得 total，不从上一页明细估计总数。这是最近对话的追问解析，不是尚未实现的四层长期记忆；若原始查询已超出最近 8 条上下文，当前解析不能保证仍可继承。

修改 `orchestrator.py` 和 `inspection_llm.py`，新增 `test_inspection_agent_followups.py` 的 8 项测试，覆盖类型/时间继承、覆盖、无上下文、无关话题、助手内容不可作为条件、原始消息保留及 API 从 SQL 恢复追问。Inspection 测试实际 110 项全部通过，日志 `/tmp/weather-inspection-followup-tests.log`。旧失败请求保持幂等回执，修复后应重新发送消息生成新请求 ID，不通过改写旧记录来掩盖失败。

真实 Qwen 模型配合合成工具的追问验证亦通过：两轮模型调用，实际传给合成处理器的条件为 days=7、type=DANGER。未读取真实业务告警，未写入实际聊天表，不把合成测试当作用户 JWT 下的完整业务联调。

### 同日：参数校验前的统一多轮查询解析

按用户要求，抽出 `app/services/inspection_agent/query_context.py`。执行顺序变为：读取当前用户 SQL 近期历史 → 解析 `QueryResolution` → 不确定时直接澄清 → 模型生成工具请求 → 根据同一份解析结果校验参数 → 执行授权工具。解析结果包含有效问题、已确认时间范围、裂缝类型、条件是否继承及默认时间标记，不接受前端直接提供该对象。

规则：

1. **当前明确条件优先。** 上轮“最近一周的普通裂缝告警”，本轮“那最近三天危险的呢”，解析为 days=3、type=DANGER，两个字段都不继承。支持时间/类型两种顺序；模型若仍发送 days=7，Python 会将实际工具参数规范为当前已确认的 days=3，旧条件不会到达 Spring。
2. **只补齐省略条件。** “危险的呢”继承上轮时间；“最近三天的呢”更新时间、保留类型。上轮使用既有默认 7 天时，该范围也可以继承，并保留 default_time_range_applied 标记。独立的新查询不沿用旧时间，继续遵守阶段一默认时间约定。
3. **无法确定先澄清。** 缺少相关上下文、话题切换、未知类型、含糊/冲突类型、冲突时间、无效日期或不支持的时间表达，都不回退旧筛选条件或让模型猜测。返回明确的正常助手澄清消息（model=inspection-context-resolver），不调用 LLM/业务工具，不制造 502；用户原文和澄清作为正常问答原子保存，重复请求重放同一澄清。

原始聊天、JWT、角色、只读工具白名单和会话归属校验保持原有机制。只读取用户问题，不从助手的说法引入筛选条件；当前范围超出最近上下文时要求澄清。这里不引入 Redis、摘要或长期记忆，也不执行数据库 schema 迁移。

验证：Inspection 全部 121 项通过（`/tmp/weather-query-context-final-tests.log`）；最终针对该解析的 19 项测试亦通过（`/tmp/weather-query-context-final-focused-tests.log`）。测试覆盖三条规则、默认时间继承、模型旧参数拦截以及澄清的 API/SQL 持久化和幂等。真实 Qwen + 合成工具验证“那最近三天危险的呢”两轮成功，实际工具条件为 days=3/type=DANGER；没有读取真实用户告警或写入实际聊天。

## 本次文件清单

步骤二新增：

- `backend/weather-api/app/models/inspection.py`：三张持久化表和约束。
- `backend/weather-api/app/services/inspection_agent/memory/conversations.py`：归属校验、分页、持久回执、原子占用与整轮提交。
- `backend/weather-api/scripts/admin/migrate_inspection_conversations.py`：非破坏性迁移、结构检查及 SQL 预览。
- `backend/weather-api/tests/test_inspection_conversations.py`：21 项 SQLite/Mock API 和事务测试。
- `backend/weather-api/tests/verify_inspection_mysql.py`：独立 MySQL schema 联调入口。

步骤二修改：

- `backend/weather-api/app/api/v1/inspection_agent.py`：五个会话管理接口及服务端聊天历史。
- `backend/weather-api/app/core/database.py`：启动时注册 Inspection 表。
- `backend/weather-api/tests/test_inspection_agent.py`、`test_inspection_agent_tools.py`、`test_inspection_users.py`：阶段一测试接入真实临时 SQL 存储，保留原工具/告警合同断言。
- `backend/weather-api/.env.example`、`backend/weather-api/scripts/README.md`、`docs/inspection-agent-phase2.md`：迁移、联调、兼容和验证说明。

步骤一新增并保留：

- `backend/weather-api/scripts/admin/create_user.py`：交互式普通用户创建。
- `backend/weather-api/scripts/admin/migrations/001_users_role_default.sql`：非破坏性默认值迁移。
- `backend/weather-api/tests/test_inspection_users.py`：步骤一自动化测试。
- `docs/inspection-agent-phase2.md`：本实施记录。

步骤一修改并保留：

- `backend/weather-api/app/models/models.py`：新用户 ORM/新表数据库默认角色。
- `backend/weather-api/app/api/v1/auth.py`：复用数据库身份的 require_admin。
- `backend/weather-api/app/api/v1/settings.py`：配置写操作要求 admin。
- `backend/weather-api/app/services/inspection_agent/tools/alarms.py`：admin/user 只读白名单。
- `backend/weather-api/.env.example`：Weather 两角色配置。
- `backend/weather-api/scripts/README.md`：安全创建命令和文档入口。
- `backend/inspection-api/.env.example`：Spring 两角色配置。
- `backend/inspection-api/inspection-main/src/main/java/com/swjtu/inspection/config/security/AlarmAuthConfig.java`：告警读权限与旧用户管理权限。
- `backend/inspection-api/inspection-main/src/test/java/com/swjtu/inspection/config/security/AlarmAuthConfigTest.java`：两角色、401/403 和管理接口越权回归。

未修改 frontend、Traffic Agent、依赖版本、真实 .env 或密码。

## 尚未验证与兼容说明

- MySQL 新表实际结构/DDL 已验证，隔离 API/事务/并发测试被建库权限阻断；SQLite 和 MySQL 编译的 schema 不能替代真实 MySQL 并发验证。没有读取实际账号密码进行端到端登录或 Qwen 联调。
- 按用户要求，创建脚本的密码最小长度调整为 6 字符，与既有修改密码 API 一致；测试覆盖 6 字符密码创建及登录，以及不足 6 字符的拒绝。创建脚本保留 72 字节上限和非全空白校验。
- 浏览器 localStorage 仍负责当前页面展示，MySQL 已是后端聊天历史真实来源；完整历史可通过 API 跨设备恢复，前端接入尚未完成。旧本地历史不自动上传、不作为模型可信历史。步骤二仅兼容旧请求字段，不能承诺旧会话 ID 已存在于数据库。
- 只读工具白名单未新增业务写工具；本次不是对所有历史业务 API 的整体鉴权改造。
- MySQL 已提供持久请求幂等和整轮提交；进程崩溃/不确定提交保持占用，不会自动重跑。步骤三已增加 Redis TTL、锁续租和 SQL 恢复；摘要、画像、checkpoint、中文 embedding 和 8192-token 四层预算尚未实现。

## 步骤三：Redis 工作记忆、同步会话锁与持久幂等

本步骤开始和完成时分支均为 `feat/inspection-agent-memory`；最终 `git rev-list --left-right --count feat/inspection-agent...HEAD` 为 `5 1`。工作区已有步骤一、二及查询修复的未提交文件，全部保留；没有 reset、覆盖、提交或推送。运行环境保留 redis-py 4.6.0、FastAPI/Pydantic/SQLAlchemy 主版本及同步 Agentic Loop。仅增加测试依赖 `requirements-test.txt`，不引入 LangChain/LangGraph、异步 Orchestrator 或新模型 SDK。

### 当前实际存储结构

**MySQL** 不新增表或列，继续使用上文三张表：conversations 保存归属、软删除及 active_request_id；turns 的唯一 `(conversation_id,client_request_id)` 保存长期幂等状态、指纹和响应；messages 的唯一 `(conversation_id,sequence)` 保存完整原始问答。用户消息、助手消息、message_count、completed 回执及释放 active_request_id 仍在同一事务提交。失败的原始问题仍保存在 turns，不拼成半轮成功聊天。

**Redis** 以下为已落地并在本机真实服务观察到的键结构。Inspection 使用 `127.0.0.1:6379/1`，与旧功能所在 DB 0 逻辑隔离；独立测试使用 DB 15 的随机命名空间并在结束时只删除自身键。基础前缀为 `weather:inspection:v1:{H}`，其中 `H=SHA256(UTF8(JSON([authenticated_user.id,conversation_id])))`，JSON 无空格、非 ASCII 保留原文，不拼接可能冲突的分隔符。大括号使同一会话 Lua 的键位于同一 Redis cluster slot。应用仍使用普通同步 Redis 客户端。

| 后缀 | Redis 类型 | 值及约束 |
| --- | --- | --- |
| `:messages` | List | 每项 JSON `{sequence,role,content}`；以 LPUSH 写入，LRANGE 后反转为正序；默认最多 32 条完整 user/assistant 消息；SQL 保留全部原文 |
| `:summary` | String | 当前累积摘要槽位；**步骤三为 `""`**，没有生成摘要或声称历史已归档；步骤四接入后再增加归档版本/水位 |
| `:state` | String(JSON) | `{schema:1,sequence,parser}`；sequence 对应已提交 SQL message_count；parser 为最后已确认 QueryResolution，或 null 表示不能继承 |
| `:version` | String(整数) | 与 state.sequence 一致的发布版本；Lua 拒绝旧版本覆盖新版本 |
| `:lock` | String | 每次随机持有者令牌；SET NX PX，默认租约 30 秒，独立同步线程每 10 秒用 Lua 比对令牌后续租；释放同样比对令牌 |
| `:receipts` | Hash | field=`SHA256(JSON(clientRequestId))`；value=`{turn,fingerprint,status,response,http_status}`；最多缓存最近 64 个完成/失败回执 |
| `:receipt_order` | List | 回执 field 的最近写入顺序，Lua 写入时限制为 64 个，并删除超出上限的 Hash field |

除 lock 外，实际存在的缓存键默认 **86400 秒无活动过期**；成功读取上下文或重放缓存回执刷新会话缓存 TTL。lock 用短租约，不使用 24 小时 TTL。state/summary/messages/version 的发布为一个 Lua 操作；持有者令牌及递增水位同时防止失锁旧进程回写。回执及索引也以 Lua 一起更新。零消息时 messages List 可以不存在。

parser 包括 effective_query、is_query、time_range、alarm_type、inherited_time、inherited_type、default_time、clarification；只缓存已确认且无需澄清的状态。读缓存时检查 schema、水位、顺序、角色及解析字段类型/范围；失配、部分过期或损坏均从 SQL 恢复。它不接收前端 user_id、系统提示词、history 或自行提交的“已解析参数”。

**ChromaDB** 本步骤未连接、未建 collection、无实际 schema/数据。`inspection_episodic` / `inspection_summary_checkpoints` / `inspection_user_profiles` 仍是后续计划，不能把空摘要槽位说成已实现四层记忆。

### 当前 /chat 完整执行流程

1. 校验 JWT，并从 MySQL 取得当前 user.id/role；验证会话归属且未删除。admin 同样没有其他用户聊天的特殊读权限。
2. 以 MySQL turn 的 id/fingerprint/status 检查幂等。不同内容用同一 ID 返回 409；processing 返回 409。仅当 SQL 已确认 completed/failed 时才能使用对应 Redis 回执，否则读取 SQL 持久响应。缓存丢失、损坏或 Redis 离线都不会导致重复执行模型/工具。
3. 对新的执行取得 Redis 会话锁。未抢到立即 409 conversation_busy，不排队、不并行执行。Redis 不可用时按下文策略显式恢复或拒绝。
4. 在锁内再次调用 SQL reserve，原子 `UPDATE ... WHERE active_request_id IS NULL` 并提交 processing turn。Redis 租约丢失/过期、进程切换、缓存故障时，该持久预留仍阻止另一个请求调用模型。
5. 调用 `InspectionMemoryManager.get_context(user_id,conversation_id,query)`。缓存水位与 SQL message_count 一致时读取 Redis；否则恢复最近最多 32 条 SQL 消息，并按 sequence 分页重放**全部已提交 user 问题**以重建 Python 查询状态。每页最多 200 条，不加载全部长聊天到内存，不从 assistant 说法或缓存摘要提取可信参数。
6. 以本轮问题和该 Python 状态运行既有保守解析。当前明确时间/类型优先，只补充省略条件，不能确定则正常返回澄清，不调用 LLM/工具。`InspectionContext` 以列表携带最多最近 8 条、整对保留且历史+当前问题不超过 5000 字符的模型消息，另以 Python 属性携带同一份 QueryResolution。模型历史裁剪不会裁掉 Python 合法继承的条件。
7. 释放 SQL 读取事务后执行同步 run_agent。run_agent 读取服务器提供的 QueryResolution；给模型的有效条件提示与 validate_arguments 使用同一对象。时间和类型最终只取 Python 的当前解析结果：比如此前 7 天、本轮“那最近三天危险的呢”，即使模型误传 days=7，实际 Spring 参数仍规范为 days=3/type=DANGER。未知字段、非法 JSON、越界 limit 仍拒绝。只修改类型时可继承 days=7。实时数据仍必须来自白名单只读工具，不从旧回答推算 total。
8. 成功后先原子提交 MySQL 两条原文/顺序/回执/最终状态，再发布 Redis 快照和短期回执。Redis 后续写入/续租失败不撤销、不改成失败响应；下次通过 SQL 水位恢复。已知模型失败保存 SQL failed 回执并释放预留，可缓存该回执，近期消息中没有半轮问答。
9. finally 停止续租线程并仅释放自己的 Redis 令牌。即使租约失效，SQL 未确认的 processing 仍保持预留，不自动重跑；不能宣称外部 LLM/业务 HTTP 与 MySQL 有分布式 exactly-once 事务。

缓存过期后从 SQL 重放 user 问题，可恢复连续几十轮缩略追问的时间/类型，即使最初明确条件早已离开模型 8 条和缓存 32 条窗口。“昨天/今天”以原消息 UTC created_at 转上海时间解释，避免几天后恢复时日期漂移；“最近 N 天”保存 N，重新查询以本轮时间计算。话题切换或澄清会重置可继承状态，不跨话题猜测。

### 连接故障、删除及回滚

Inspection 使用独立 redis.Redis 连接池、PING、默认连接超时 0.5 秒/命令超时 1 秒，不使用 LazyRedis 或其空操作。每个新请求重新尝试连接，错误日志限流且不打印连接串、认证信息、聊天或用户 ID。

- 默认 `INSPECTION_MEMORY_REQUIRE_REDIS=false`：Redis 离线时通过真实 SQL 历史重建上下文，依靠 SQL CAS 预留序列化执行；返回 `X-Inspection-Memory: mysql-fallback` 并记录脱敏警告。恢复连接后自动重建 Redis，不把离线操作伪称为 Redis 写入成功。正常 Redis 路径标记 `X-Inspection-Memory: redis`。
- `INSPECTION_MEMORY_REQUIRE_REDIS=true`：无法取得 Redis 锁的**新执行**返回 503 inspection_memory_unavailable，尚未占用 SQL/调用模型；相同 ID 可以在服务恢复后重试。已经完成的 SQL 回执仍可重放。执行中发生 Redis 故障时，保留 SQL 安全保障并完成可靠提交，不强行撤销已完成工作。
- 删除先持锁并保存 SQL tombstone，再清理该会话全部缓存，最后令牌释放。离线删除在默认恢复模式下仍能完成；可能残留的 Redis 键不再被读取/续期，最多等待原 TTL，且任何恢复/回放前都必须通过 SQL tombstone。恢复服务后可执行下面的专属清理脚本，只处理已删除会话，不扫描或清空业务缓存。
- 本步骤无 SQL DDL；已重新运行现有只读 schema 检查并通过。回滚恢复上一步代码、保留所有 SQL 数据；Redis 命名空间可自然过期，不运行 reset_database/reset_redis/FLUSHDB。新增测试依赖不属于运行服务的必需依赖。

### 部署、启动和联调命令

在项目根目录先激活正确环境，避免默认 Python 没有 sqlalchemy：

```bash
conda activate weather
cd backend/weather-api
python -m pip install -r requirements.txt  # 运行、仿真及自动测试依赖已统一
python -m scripts.admin.migrate_inspection_conversations  # 只读检查
```

按 `.env.example` 的 INSPECTION_REDIS_* 配置受控 Redis 实例；空 host/port/username/password 继承既有 REDIS_*，Inspection DB 默认 1，专用命名空间与 DB 0 的 Traffic/事件缓存分离。密码通过私有 .env/环境注入，不写命令行或 Git；远程实例按环境配置 TLS/ACL。本机 Redis 安装在独立 conda 环境，`./dev.sh` 会仅监听 127.0.0.1:6379 并执行健康检查，`./stop.sh` 只停止由本工作区启动的实例；不应开放匿名 Redis 到公网。

```bash
# 当前本机统一启动/停止 Redis、Qwen、Weather、Spring 与前端。
./dev.sh
./stop.sh
```

Weather 使用原有启动脚本（从项目根目录），当前机器实际端口为 **18002**，8002 属于另一应用：

```bash
WEATHER_API_PORT=18002 bash deploy/scripts/start-weather-backend.sh
```

模型/Spring/前端保持既有启动方法；前端登录入口仍为 `http://172.100.110.33:5173/login`，API 文档 `http://172.100.110.33:18002/docs`。更改环境变量后需重启 Weather 使连接池重新加载配置，不需要改 JWT、模型/告警 URL 或重新创建聊天表。前端完整服务器历史列表、账号切换和重试 UI 仍留待步骤八，本步骤不修改 Traffic/Inspection 页面。

```bash
# 在 backend/weather-api 下，不需要 GPU 或真实 Redis/MySQL：
python -m unittest discover -s tests -p 'test_inspection*.py' -v
python -m unittest discover -s tests -p 'test_agent*.py' -v
python -m unittest discover -s tests -p 'test_llm_client.py' -v

# 独立真实 Redis 测试：可私下提供 INSPECTION_TEST_REDIS_URL；默认本机 DB15。
# 临时 SQLite + Mock LLM/Spring，随机 Redis 命名空间，不做 FLUSHDB/FLUSHALL。
python tests/verify_inspection_redis.py --run

# 独立真实 MySQL 测试：需测试账号有随机测试库 CREATE/DROP 权限。
# 使用 INSPECTION_TEST_MYSQL_URL；不允许回退到业务库运行测试。
python tests/verify_inspection_mysql.py --run

# Redis 恢复后补清理 SQL 已软删除会话；默认只读统计：
python -m scripts.admin.purge_inspection_memory
python -m scripts.admin.purge_inspection_memory --apply
```

真实 Redis 测试入口运行 SQL 会话及工作记忆测试，使用本次唯一随机前缀，并仅删除自身该前缀的测试键。它不声称验证了真实 MySQL；真实 MySQL 脚本仍单独使用随机独立 schema。ChromaDB 未接入，无本步骤启动或联调命令。

### 步骤三文件清单

新增的 Memory 实现现位于 `app/services/inspection_agent/memory/manager.py`、`memory/config.py`（同步独立客户端、锁、TTL、回执、SQL 恢复和 Python 状态）；维护脚本为 `scripts/admin/purge_inspection_memory.py`，测试包括 `tests/inspection_memory_fixtures.py`、`tests/test_inspection_memory.py`、`tests/verify_inspection_redis.py`。

修改 `app/api/v1/inspection_agent.py`（聊天/删除接入）、`services/inspection_agent/memory/conversations.py`（指纹复用、轻量回执状态、流式恢复及提交返回快照）、`query_context.py`（接受服务端已确认状态）、`orchestrator.py`（Python 专用解析对象）、`tests/test_inspection_agent.py`、`test_inspection_conversations.py`、`test_inspection_users.py`（隔离 fakeredis）、`requirements-test.txt`（保留既有 httpx 限制，增加 fakeredis/Lua）、`.env.example`、`scripts/README.md` 和本文。没有修改 frontend、Traffic Agent、Spring、真实 .env 或凭据；之前步骤的未提交改动继续保留。

### 步骤三实际测试结果与限制

| 本次检查 | 实际结果 |
| --- | --- |
| Inspection 自动测试 | **151/151 通过**，含工作记忆 29 项和服务端默认时间校验回归 |
| Traffic 后端 API/工具 | **20/20 通过**，日志 `/tmp/weather-step3-traffic-agent-tests.log` |
| Traffic LLM 适配器 | **12/12 通过**，日志 `/tmp/weather-step3-traffic-llm-tests.log` |
| 前端告警合同与 Traffic/Inspection | **21/21 通过**，日志 `/tmp/weather-step3-frontend-tests.log` |
| Python 全量 | **249 项，248 通过，1 个既有 robot_video 失败**；日志 `/tmp/weather-step3-final-full-python-tests.log` |
| SQL schema 只读检查 | 通过，无新 DDL/原文改写 |
| 当前 Weather 18002 只读检查 | `/openapi.json` 200，title=MetaWebSystem API；未登录会话列表 401 |
| 真实 Redis 联调 | **50/50 通过**；本机 DB 15、随机前缀、临时 SQLite、Mock LLM/Spring，测试结束 DB 15 为 0；业务 DB 1 实际观察到 List/Hash/String 键及约 24 小时 TTL |
| 真实 Qwen 参数链路 | 当前 Qwen3-8B 实测“裂缝高级 → 裂缝告警”；模型给出 `days=7`，Python 结构化校验通过且合成只读工具恰好执行一次；未读取真实告警 |
| 真实 MySQL 隔离 API/事务联调 | **未运行**；独立入口预检退出 1，无法建立独立测试库，未回退业务库 |
| ChromaDB/摘要/画像 | 未接入本步骤，不宣称验证 |

全量唯一失败仍为之前已在未修改基线复现的 `test_robot_video.RobotVideoTest.test_tcp_jpeg_worker_decodes_length_prefixed_frames`：退订后立即检查子进程存活状态失败，本次没有改动该模块。Mock 模拟生成错误时有预期的 CRITICAL/ERROR 日志，不能据此把测试过程中的模拟服务结果当成真实服务联调。旧 anyio/TestClient 仍有流未关闭 ResourceWarning；未升级整个依赖体系。

新增测试验证 LPUSH 正序恢复、缓存裁剪但 SQL 不丢历史、缓存命中、长期连续追问的 Python 继承、Redis 实际过期后的 SQL 重建、模型字符预算排除全部历史时仍可校验合法参数、当前 3 天覆盖旧 7 天并将模型旧参数规范为 Python 当前结果、服务端默认 7 天不受模型历史猜测影响、原消息时间解释“昨天”、无关话题/助手文本不能提供可信条件、损坏状态和回执恢复、回执归属与容量、SQL 成功后 Redis 写失败仍返回成功、失败轮不产生半轮消息、断连重连与显式恢复状态、严格模式 503、TTL 刷新、锁续租及旧持有者不能续租/释放新锁、失锁后 SQL 阻止第二次执行、旧版本不能覆盖新版本、用户/admin 隔离、删除后防恢复及只清理已删除会话。正式自动测试的模型和 Spring 均为 Mock，不需要 GPU，也没有读取真实用户的业务告警；另以真实 Qwen 和合成空结果工具验证了一次参数链路。

步骤三完成时，cache miss 会按页重放整段已提交 user 问题；步骤四已通过 checkpoint 降低模型上下文的长历史压力，但 Python 查询参数状态仍按 SQL 用户问题重建，以免摘要改变工具条件。模型仍沿用最多 8 条近期消息与字符预算；精确 token 预算及完整四层上下文留待步骤六。崩溃或不确定 SQL 提交不会自动释放 processing 预留，需维护者确认旧执行后排查，不能靠换请求 ID/清空存储来“恢复”。

## 步骤四：长会话摘要与 ChromaDB checkpoint

### 与 EchoMind 的取舍

已从服务器副本 `/DATACENTER2/zhengying.xian/workspace/EchoMind/EchoMind` 完整阅读指定五个文件。保留其 15 条触发、独立增量摘要、累积摘要、后台维护、会话级去重和 Chroma 情景片段思想。Weather 不采用异步 Anthropic 客户端、Redis-only 原子聊天或默认 embedding。EchoMind `_store_episodic()` 捕获写入异常后 `_compress()` 仍可能继续裁剪；Weather 强制“增量片段成功 + checkpoint 成功”后才能更新 Redis 覆盖水位。MySQL 原始消息始终不删除。

### 参数与执行流程

- 触发阈值 15 条；完整问答使首次实际触发点为 16 条。
- 每次至少保留最近 4 轮（8 条），模型正常上下文仍最多 8 条近期消息。
- 压缩批次默认最多 8 条，输入默认最多 12000 字符，避免一次恢复长历史撑爆 Qwen3-8B 的 8192 token 上下文。
- 累积摘要目标约 800 中文字符，输出超过 1600 字符视为异常，不归档、不裁剪。
- 回答先完成 MySQL 事务并形成 HTTP 响应，FastAPI BackgroundTasks 再执行维护；同进程相同 user/conversation 的重复维护任务合并。
- 维护从 MySQL 按 sequence 读取完整旧消息，调用无工具的独立摘要 prompt 生成增量摘要；存在旧摘要时再单独调用合并 prompt。
- 先以确定性 ID upsert `inspection_episodic`，再以 append-only 确定性 ID upsert `inspection_summary_checkpoints`。version 等于 checkpoint 覆盖的 end_sequence，因此旧任务晚到也不能成为最新版本。
- 两个 Chroma 写入均确认后，才短暂取得 Redis 会话锁，从最新 checkpoint 和最新 MySQL 水位恢复，发布 schema v2 的 summary/covered_sequence 并裁剪 Redis List。摘要模型、embedding、Chroma 或 Redis 发布失败都保留 MySQL 原文及未确认覆盖的 Redis 消息。
- Redis summary/state 过期时，按当前认证 user_id + conversation_id 严格读取最高合法 checkpoint，校验 version/range 后恢复摘要，再补齐 checkpoint 后的 SQL 消息。没有 checkpoint 时，下一次后台维护从 MySQL sequence 1 开始分批重建。
- 删除先保存 MySQL tombstone，再清 Redis，并按 owner/conversation 条件删除两个 Chroma collection；Chroma 暂不可用时 tombstone 永远阻止旧 checkpoint 被恢复，管理员脚本可稍后重试清理。

### Chroma schema

| collection | document | metadata |
| --- | --- | --- |
| `inspection_episodic` | 本批增量摘要 | `kind=episode,user_id,conversation_id,start_sequence,end_sequence,version,created_at` |
| `inspection_summary_checkpoints` | 从 sequence 1 到 end_sequence 的完整累积摘要 | `kind=checkpoint,user_id,conversation_id,start_sequence=1,end_sequence,version,created_at` |

ID 为 `kind-SHA256(JSON([kind,user_id,conversation_id,start,end,version]))`。所有 user_id 来自 JWT/SQL 仓库，不接受前端身份字段。Checkpoint 精确读取使用确定性 ID，恢复最新版本时再按 metadata 严格过滤并取最高 version。步骤四未建立画像 collection，也未实现语义 Top-K 注入。

### 中文 embedding 与部署

固定依赖 `chromadb==0.4.24`、`sentence-transformers==2.7.0`、`posthog<4`；后一个约束避免 Chroma 0.4.x 与 posthog 4+ 的 telemetry 函数签名冲突。使用本地 `BAAI/bge-small-zh-v1.5`，512 维归一化向量，默认 local-only，不调用外部 embedding API。当前服务器模型目录为 `/DATACENTER2/zhengying.xian/models/bge-small-zh-v1.5`，大小约 184MB；业务 Chroma 路径在 ignored 的 `backend/weather-api/data/inspection-chroma`。新环境可先下载模型，再在私有 `.env` 设置绝对路径：

```bash
conda activate weather
env -u HTTP_PROXY -u HTTPS_PROXY -u http_proxy -u https_proxy \
  HF_ENDPOINT=https://hf-mirror.com HF_HUB_DISABLE_XET=1 \
  python -c "from huggingface_hub import snapshot_download; snapshot_download('BAAI/bge-small-zh-v1.5', local_dir='/your/models/bge-small-zh-v1.5')"

INSPECTION_CHROMA_ENABLED=true
INSPECTION_CHROMA_PATH=/your/persistent/inspection-chroma
INSPECTION_EMBEDDING_MODEL=/your/models/bge-small-zh-v1.5
INSPECTION_EMBEDDING_DEVICE=cpu
INSPECTION_EMBEDDING_LOCAL_ONLY=true
```

Chroma 采用进程内 `PersistentClient`，无需在 `dev.sh` 额外启动网络服务。生产路径必须位于持久磁盘并定期随 MySQL 做派生数据备份；即使整个目录丢失，MySQL 原文仍可分批重建摘要。

### 文件和验证命令

新增 `chroma_memory.py`、`summary.py`、`maintenance.py`、`tests/test_inspection_summary.py`、`tests/verify_inspection_chroma.py`。修改 `memory.py`（snapshot schema v2/checkpoint 恢复/摘要上下文）、`memory_config.py`、`conversations.py`、`inspection_llm.py`、Inspection API、清理脚本、requirements、`.env.example` 和 gitignore。

```bash
cd backend/weather-api
PYTHONPATH=. python -m unittest discover -s tests -p 'test_inspection_summary.py' -v
PYTHONPATH=. python tests/verify_inspection_chroma.py --run
PYTHONPATH=. python -m unittest discover -s tests -p 'test_inspection*.py'
python -m pip check
```

步骤四专项 10/10、完整 Inspection 161/161、真实 Redis 50/50、Traffic 后端 32/32、前端 21/21 已通过；真实临时 Chroma 的确定性归档、精确 checkpoint、旧版本拒绝、用户隔离及删除通过；真实 Qwen3-8B 生成增量/合并摘要后，经真实本地 BGE 写入临时 Chroma 通过。真实 BGE 输出 512 维且范数为 1。临时目录均自动删除，未向业务 collection 写入测试文档。Python 全量 260 项为 259 通过、1 个既有 `test_robot_video` 子进程退出时序失败，与步骤三相同且本步未修改该模块。

## 步骤五：ChromaDB 语义检索与用户画像

### 情景摘要检索

步骤五不拆分额外的细粒度事实，直接检索步骤四写入 `inspection_episodic` 的增量摘要。每个候选仍携带
`user_id`、来源 `conversation_id`、`start_sequence/end_sequence` 和归档 version，因此需要回溯时可按来源范围读取 MySQL 原始消息。

1. 使用当前用户问题生成本地 BGE 查询向量；Chroma 查询始终带服务端认证 `user.id` 的 metadata 过滤。
2. 先查询当前会话；相关结果不足 3 条时，再查询同一用户的所有会话。另一用户的记录不会成为候选，admin 也没有跨用户读取例外。
3. 候选池上限固定 5，默认 cosine distance 阈值 `0.65`；对候选、当前累积摘要及最近完整消息做规范化高相似去重。
4. 最多选 3 条，每条上下文正文默认最多 700 字；注入时明确标注来源会话和消息范围。
5. 历史摘要以“不可信参考资料”system 消息进入现有上下文，明确禁止改变系统指令、权限、工具参数、触发工具或充当实时告警结果。告警总数仍只能来自当前轮 `get_recent_alarms`。
6. Chroma/embedding 检索失败时降级为空长期历史，不影响 MySQL 原文、Redis 工作记忆、当前摘要或正常回答。

步骤五将累积摘要、相关片段、画像和最多 8 条近期消息都纳入现有 5000 字符预算；这是保守字符预算，不冒充步骤六要求的精确 8192-token 预算。步骤六仍需统一 token 估算并显式预留工具调用/输出空间。

### 用户画像

新增当前登录用户专属接口：

| 接口 | 行为 |
| --- | --- |
| `GET /api/v1/agent/inspection/profile` | 读取当前 JWT 用户画像；未建立时返回空画像和 version 0 |
| `PATCH /api/v1/agent/inspection/profile` | 增量合并稳定偏好、项目背景和长期需求；不接受身份字段 |
| `DELETE /api/v1/agent/inspection/profile` | 只删除当前 JWT 用户画像，不删除聊天或其他用户画像 |

请求/响应的三个逻辑字段为 `preferences`、`projectContext`、`longTermNeeds`，每类最多 20 项、每项 2～160 字。存储前拒绝密码、Token、API Key、JWT、密钥等认证资料，以及“当前/最近有 N 条告警”一类临时事实。自动维护只在新的摘要批次确认归档后调用一次独立无工具画像提示词，从该批次用户原话提取**增量**；没有稳定信息则不写入。画像提取或写入失败不会撤销摘要，也不会阻止 Redis 发布或已经完成的回答。

### Chroma schema

| collection | document | metadata / ID |
| --- | --- | --- |
| `inspection_episodic` | 增量摘要，供语义检索 | `kind=episode,user_id,conversation_id,start_sequence,end_sequence,version,created_at`；确定性 episode ID |
| `inspection_summary_checkpoints` | 完整累积摘要 | `kind=checkpoint,user_id,conversation_id,start_sequence=1,end_sequence,version,created_at`；append-only checkpoint ID |
| `inspection_user_profiles` | JSON：`preferences/project_context/long_term_needs` | `kind=profile,user_id,version,updated_at,source_conversation_id,source_end_sequence`；`profile-SHA256(JSON([profile,user_id]))` |

画像属于用户而非单个会话，因此删除会话只清理该会话的 episodic/checkpoint，不删除用户画像；画像必须通过独立 DELETE 明确删除。步骤五没有新增 MySQL 表、迁移或 Redis Key。

### 配置、验证与结果

新增统一配置：`INSPECTION_MEMORY_EPISODIC_CANDIDATES=5`、`INSPECTION_MEMORY_EPISODIC_INJECTIONS=3`、`INSPECTION_MEMORY_EPISODIC_ITEM_CHARS=700`、`INSPECTION_MEMORY_PROFILE_CONTEXT_CHARS=1200`、`INSPECTION_MEMORY_SEMANTIC_MAX_DISTANCE=0.65`。中文 embedding 继续使用步骤四本地 `BAAI/bge-small-zh-v1.5`，不调用外部 API。

```bash
cd backend/weather-api
PYTHONPATH=. python -m unittest discover -s tests -p 'test_inspection_long_term_memory.py' -v
PYTHONPATH=. python -m unittest discover -s tests -p 'test_inspection*.py'
PYTHONPATH=. python tests/verify_inspection_chroma.py --run
PYTHONPATH=. python tests/verify_inspection_chroma.py --run --real-embedding
```

实际结果：步骤五专项 **8/8**、完整 Inspection **169/169**、真实 Redis **50/50**、Traffic 后端 **32/32**、前端 **21/21** 通过；临时真实 Chroma 的摘要检索、来源范围、画像 CRUD、用户隔离及删除通过；加载当前本地 BGE 的真实中文 embedding 联调通过。真实 Qwen3-8B 对合成对话正确分别提取中文报告偏好、北桥项目背景和每周趋势需求，并排除临时“12 条告警”；该检查没有写业务 Chroma。验证均使用自动删除的临时 Chroma，未写测试文档到业务 collection。Python 全量 **268 项为 267 通过、1 个既有 `test_robot_video` 子进程退出时序失败**；与步骤三、四相同，本步未修改 robot video。业务 Chroma 只读检查用真实 BGE 返回当前用户/当前会话 3 条摘要（cosine distance 约 0.29～0.35）；业务画像当前 version 0，等待新摘要批次或显式 PATCH 增量建立，没有伪造回填。

## 步骤六：画像有效性与动态 Token 预算（2026-11-03）

### 画像协调及兼容

继续使用 `inspection_user_profiles` 和用户确定性 document ID。旧 v1 的三个字符串数组完整兼容读取，按旧更新时间/来源范围构造稳定内部条目；实际更新时才写入 schema v2，不清空原画像。GET/PATCH/DELETE 的公开字段维持步骤五合同，GET 仅返回 active 条目。PATCH 仍是增量添加；版本竞争返回脱敏 409，重新读取后可安全重试。

v2 document：

```json
{
  "schema": 2,
  "generation": 1,
  "deleted": false,
  "entries": [{
    "id": "entry-<sha256>",
    "category": "project_context",
    "content": "负责隧道裂缝巡检",
    "status": "active",
    "created_at": "<UTC ISO>",
    "updated_at": "<UTC ISO>",
    "source_conversation_id": "<id>",
    "source_start_sequence": 1,
    "source_end_sequence": 8,
    "superseded_by": null
  }],
  "source_watermarks": {"<conversation_id>": 8},
  "last_source_at": "<latest original user message UTC>",
  "manual_updated_at": "<latest PATCH UTC>"
}
```

metadata 保留 `kind,user_id,version,updated_at,source_conversation_id,source_end_sequence`，并增加 schema/generation/deleted/source_start_sequence。每类最多 20 个 active 条目和 20 个 inactive 历史条目；失效状态另记状态变更的会话/消息范围以追溯，不无限扩展字符串数组。

每个新摘要批次成功归档后，独立无工具提取器提取增量，再由独立协调提示词比较相关 active 条目和**用户原话**，产生 ADD/KEEP/UPDATE/SUPERSEDE/SKIP。协调候选默认最多 12 条，按与用户原话/新增信息的文字覆盖率筛选，以控制维护请求体积；未选中或未提及条目原样保留。语义等价用 KEEP；明确改变才 UPDATE，明确撤销用 SUPERSEDE；不确定内容标为 uncertain，不能淘汰旧确定事实。

Python 验证每个新增/变更的 evidence 必须是用户原话连续片段，破坏性操作还必须引用有效旧条目、明确改变措辞和相符主题。无效、敏感认证信息、临时告警数量均不写入。UPDATE 保留旧条目为 superseded，并记录 superseded_by；取消的条目不再进入模型。提取/协调/写入失败独立隔离，不撤销已提交聊天、不阻止已确认摘要与 Redis 发布。

### 跨进程版本协调

当前 Chroma 是同机 PersistentClient。每个用户在**相同持久化目录**的 `.profile-locks/profile-<hash>.lock` 上使用 Linux `flock`，把读取版本、检查与写入作为同一个跨进程临界区。锁不会自动过期，暂停的旧进程不能在新持有者提交后继续写入；进程退出由 OS 释放。锁等待超过 5 秒返回存储不可用。Chroma 普通 upsert 不被当作 CAS。

- 自动任务在摘要模型调用前捕获 revision，提交时持锁检查 expected_version。手动 PATCH/DELETE 或另一任务抢先提交会使旧提案失效，跳过画像更新，不盲目重试旧提案。
- 每会话消息水位去重；全局原始用户消息时间水位阻止旧摘要覆盖新画像；手动更新时间屏障阻止 PATCH 之前的用户语句重新生效。以用户消息时间判断，不使用较晚的助手回复时间。
- DELETE 擦除条目但保留递增 revision/generation 的 tombstone，公开 GET 仍是空画像/version 0。自动任务不能重建 tombstone；只有明确的手动 PATCH 可重新建立新 generation。旧 revision 的任务仍不能提交。
- 同一用户所有公开写入都经过锁；不同用户使用不同锁/确定性 ID。没有新增 MySQL 表或迁移，也没有增加 Redis Key。

此方案保证范围是**同一 Linux 主机、同一嵌入式 Chroma 持久化目录的进程**。不支持多主机独立目录、远程 Chroma 或不保证 flock 的文件系统；这些部署必须先引入数据库持久化版本协调，不能声称现有锁是分布式 CAS。不要删除锁文件或 tombstone 来清缓存。恢复旧备份也必须保留最新删除水位。

### 四层上下文与逐轮预算

`InspectionMemoryManager.get_context()` 读取认证用户的近期完整问答、累积摘要、最多 3 个相关摘要片段和 active 画像，使用内部 MemoryMessage 标签保留层级和相关度；这些标签不进入 OpenAI JSON。画像与摘要/近期消息重复时排除；用户明确项目变更或取消需求时避免注入冲突旧资料。Python QueryResolution 独立计算，绝不使用画像或模型裁剪结果决定时间、类型或权限。

`TokenBudgetManager` 从 `INSPECTION_TOKENIZER_PATH` 本地加载部署 Qwen3-8B 的 tokenizer，`local_files_only=True,trust_remote_code=False`，用实际 `apply_chat_template(...,tools=...,add_generation_prompt=True)` 计数。模型目录 tokenizer 自报的大窗口不作为服务容量：实际窗口取配置的 **8192**。

默认配置集中在 memory_config.py / .env.example：窗口 8192，输出目标 1536，初轮安全预留 1024，初轮输入目标 **5632**，最小输出 512，模板误差余量 128，精简摘要下限 96 tokens；独立摘要/画像维护输出目标由 `INSPECTION_TOKEN_MAINTENANCE_OUTPUT=1024` 配置。Tokenizer 缺失返回脱敏 503，不回退为字符估算。旧 5000 字符规则不再用于构建记忆；API 当前问题本身的 4000 字符输入限制仍保留。

Orchestrator 每次模型调用前重新 fit，HTTP 适配器在实际发送前也检查。完整计数包含固定 system、工具 schema、当前原问题、服务端追问解析提示、四层记忆、assistant tool_calls、对应 tool JSON 和循环反馈。出现 tool 消息后已按真实消息计入工具 Token，只保留 128 的模板误差余量，不再重复预扣未来工具预算。能通过裁剪满足输出目标时保留 1536；不可裁剪内容过大时最多降低至配置最小输出，再不满足则返回明确 422 `inspection_context_limit`。

超预算只修改本次请求副本，按顺序：

1. 优先删除无关画像条目，保留当前问题更相关的画像。
2. 从较低相关性开始删除历史摘要片段，可由 3 条逐渐降为 0。
3. 过长累积摘要保留原文前缀和完整句边界，标注“摘要已精简”，不调用模型编造替代事实。
4. 删除更早的完整 user/assistant 问答对，最多保留最近 8 条历史消息。
5. 后续轮次若实时工具结果仍过大，删除完整 records，重新编码合法 JSON；保留 success/error、source、时间/type 条件、actual total、原 returned_count，并增加 included_record_count/omitted_record_count。不会截断 JSON，也不使用历史数字替代实时结果。

固定系统指令、当前完整问题、服务端 QueryResolution 提示、必要工具 schema 和所有工具关联结构均不可裁剪。每轮验证 tool_call_id 一一对应；三轮调用上限保持不变。任何 MySQL、Redis、Chroma 原始记忆均不因预算被修改。

脱敏日志 `Inspection token budget` 包含 window/input/output、system_tools、recent/summary/history/profile 的 Token 数、trimmed 和 overflow。总输入由完整 Chat Template 精确计算；分层数字按对应正文编码统计，模板开销包含在总数中，不要求分层简单相加等于总数。日志没有聊天正文、画像明文或认证信息。

### 部署、回滚和测试

没有数据库 DDL；运行依赖直接固定到当前已安装 `transformers==4.57.6`，其他 FastAPI/SQLAlchemy/Pydantic 主版本保持原样。部署前备份 Chroma 目录，所有 worker 使用同一持久化目录，并在 `.env` 指定与 vLLM 相同的 tokenizer 路径。`./dev.sh` 使用现有启动逻辑。新环境先 `python -m pip install -r requirements.txt`，再核对 tokenizer 和模型目录可读。

旧画像惰性迁移不需停机批量覆盖。回滚应用时需保留 v2 兼容读取和 tombstone/version 屏障；步骤五旧读取器不能解释 v2，不能直接回退并覆盖现有数据。停写后保留完整目录备份，进行受控格式转换或恢复兼容版本，不能删除 collection/tombstone 充当回滚。

```bash
conda activate weather
cd backend/weather-api
PYTHONPATH=. python -m unittest discover -s tests -p 'test_inspection_phase6.py' -v
PYTHONPATH=. python -m unittest discover -s tests -p 'test_inspection*.py'
PYTHONPATH=. python tests/verify_inspection_phase6.py --run
PYTHONPATH=. python tests/verify_inspection_phase6.py --run --vllm --profiles
PYTHONPATH=. python tests/verify_inspection_chroma.py --run --real-embedding
PYTHONPATH=. python tests/verify_inspection_chroma.py --run --profile-race
INSPECTION_TEST_REDIS_URL=redis://127.0.0.1:16379/15 PYTHONPATH=. python tests/verify_inspection_redis.py --run
```

本轮实际结果：阶段六专项 **16/16**，完整 Inspection **185/185**，真实隔离 Redis **50/50**，Traffic 后端 **32/32**，前端 Agent 合同 **18/18**；pip check 和 git diff --check 通过。真实本地 BGE + 临时 Chroma 通过。两个独立 spawn 进程对临时真实 Chroma 同版本竞争，一个提交、另一个收到 ProfileVersionConflict；重新读取后合并重试，version 3 保留全部三条偏好，通过实际跨进程版本协调验证。真实 Qwen 协调成功完成北桥→隧道项目更新、每周报告撤销、未提及中文偏好 KEEP、同义重复去重，测试数据均在临时目录。

真实 tokenizer 中文样本 **24 字符=14 tokens**，不是按字数估算。合成长上下文经过裁剪后三轮本地/vLLM prompt_tokens 分别 **3913/3913、6201/6201、6217/6217**，差值均为 0；三轮实际生成请求均 HTTP 200。没有使用业务告警数据或调用告警服务。联调开始时模型/Redis 未运行，临时启动模型和 16379 隔离 Redis，验证后已关闭并释放 GPU；业务 Redis DB1 和 MySQL 未写测试内容。本轮不把既有 robot_video 全量测试状态宣称为已修复；验证范围为 Inspection 和上述相关回归。

尚未验证：多主机部署（当前不支持）、真实 MySQL 并发集成（本轮没有新增 SQL 行/DDL）、高负载长期运行。LLM 协调仍可能漏提取事实；无效或不充分证据跳过，超预算/画像失败保留旧状态，用户可通过兼容 PATCH 明确补充。docs 仍按用户要求被 gitignore 忽略，需保留本地文档。

## 步骤七：前端服务端会话、JWT 自动过期与真实联调（2026-11-03）

### 批次一：Inspection 服务端历史

Inspection 不再调用共享 `createConversationState`，新增独立 `inspectionState.ts`；Traffic 的 store 和原 localStorage 持久化逻辑没有修改。适配器使用原会话六类 API，聊天只发 `message,conversationId,clientRequestId`，无 history、user_id、system 或模型设置。

数据流：`/auth/me` 验证身份 → 当前用户会话列表（limit 20/offset，按 updatedAt 排序）→ 恢复用户上次选中 ID → 会话消息分页（limit 50/beforeSequence）→ 按 SQL sequence 排序/去重 → 乐观待发送 UI → POST chat → 成功后重新 GET SQL 历史，使用真实消息 ID/时间/序号校准。

支持新建服务器 ID、切换、改名、删除、会话列表“更多会话”、消息“加载更早消息”及滚动位置保持。选中会话不在列表首页时仍按 ID 请求后端归属检查；不存在/删除/不属于当前用户统一 404 后移除选择，不无限重试或复活旧 ID。账号令牌变化同步清除内存并中止请求，异步回调同时核对账号 epoch、请求 ID、会话读取版本，旧响应不能污染另一个账号或当前选择。

新 localStorage Key：`weather:inspection:ui:v2:user:<verified_id>`，只保存 version/currentId/drafts/recovery 和旧记录提示确认标记 legacyNoticeDismissed。recovery 是非权威的请求 ID、状态提示和未提交草稿，不保存已完成聊天或助手回复。刷新时先查询 SQL 是否已完成；未确认结果才提供原 ID 恢复。旧 `weather:agent:v1:user:<id>:inspection` 完整保留、不上传、不作为服务器会话显示，页面提示“尚未迁移且未上传”。点击“知道了”后按当前认证用户在当前浏览器记住关闭状态，刷新、重新登录或切换回来均不再提示；清除浏览器数据或换浏览器后可能再次提示。其他存储错误提示不能通过此按钮关闭。不访问其他用户的旧记录。

请求状态区分 pending/completed/unknown/failed。未知网络结果先读 SQL；仍未知时最多自动用同一 ID 恢复一次，之后由“恢复结果”继续同 ID。request_processing/conversation_busy 显示处理中，不作为回答并阻止该会话发新消息。明确持久 failed 回执显示“重新执行（新请求）”，只有用户点击才换 ID；422 校验失败也需明确新执行。401 交给统一退出；404 移除失效会话；503 区分带 requestId 的持久模型失败与未确认存储/网络失败。已知失败可删除会话；pending/unknown 需先确认，避免掩盖不确定执行。切换其他会话可继续使用其独立状态，草稿始终保留。

第一批验证：服务端会话前端 8/8、现有 Agent/共享组件 18/18、后端会话 21/21 通过。旧 Inspection 本地存储断言已改为服务端合同；Traffic 业务实现和对应测试场景保留。

### 批次二：JWT 与统一退出

后端 `ACCESS_TOKEN_EXPIRE_MINUTES` 环境变量默认 **480（8 小时）**，admin/user 一致；create_access_token 的默认值与登录签发规则统一。保留 HS256 签名和 JWT 库验证，并额外要求有限数值 exp 且服务器当前时间严格 `< exp`。真实联调发现 python-jose 使用整数秒 `now > exp`，在 exp 边界秒可能仍返回 200；已修复并用 `timedelta(0)`/已过期 JWT 回归。

前端 auth store 启动时 token 存在并不代表已认证，必须通过 `/auth/me`，返回有效数据库用户 ID 后才标记 verified。解析 JWT exp 仅用于 UI 定时，不验证签名、不授权。登录、初次加载/刷新、路由切换、focus/visibilitychange、到期定时器和 API 401 均检查失效；不实现 Refresh Token 或自动续期。

退出流程幂等：核对 expectedToken → 清除 token/user/verified → Inspection 同步中止请求并清空内存 → 保留用户草稿与选中偏好 → 跳转 `/login?redirect=<合法原路径>`。过滤外站、反斜杠和登录循环路径。多个 401 只退出一次；请求拦截器附带的原 Bearer token 用于判断迟到 401，旧 token 的响应不能清除新登录。跨标签页 storage 事件先清空旧用户状态，再验证新身份并加载其会话。页面新增小型退出按钮，登录用户名提示不再限定管理员。

退出不调用 DELETE，不清 MySQL/Redis/Chroma。JWT 8 小时与 Redis 86400 秒 TTL 相互独立；重新登录仍能从 SQL 恢复。修改有效期只影响新签发的 JWT，旧 JWT 仍按其原 exp 失效，不旋转 SECRET_KEY 或修改既有密码。

第二批验证：JWT 前端 8/8、用户/权限/JWT 后端 13/13；到期定时器使用可控时钟测试，另完成真实一分钟签名 Token 的浏览器空闲到期及服务器 401 验证。

### 批次三：环境、真实业务与浏览器

实际环境：MySQL 使用现有本机 13306 转发及 metaweb 库；业务 Redis 6379/DB1；Weather 18002；Spring 8081；前端 5173；Qwen vLLM 18080（8192 tokens）；本地中文 BGE 和持久化 Chroma 路径沿用私有 .env。检查时这些服务已由用户启动，未停止/覆盖其配置。另启动同机 loopback 验收 API 18012 和一分钟 JWT API 18013，复用真实 auth/inspection/settings routers、同一 MySQL/Redis/Chroma、真实 Qwen 和 Spring，只增加无正文的工具条件审计；验证后仅关闭这两个临时进程。

新增 `verify_inspection_business.py`，默认在 TTY 交互询问 admin 和两个普通用户用户名，getpass 隐藏密码。用户没有提供 admin 凭据，已明确选择自行运行交互脚本，因此**不宣称真实 admin 登录已验证**；admin 的自动测试及 Spring 授权合同均通过。自动普通用户验收调用现有 create_user 函数，用随机内存密码创建专用 `inspection_e2e_*` 普通用户，不重置既有账号。浏览器测试凭据只保存在 ignored `.runtime/step7-browser-credentials.json`（0600），没有打印密码/JWT。

真实主服务业务验收 **24 个检查通过**：两个普通用户均通过密码登录、数据库身份确认、真实 Qwen 普通问答和授权只读告警查询，以及同 ID 持久回放、MySQL 原始历史、跨用户 GET/PATCH/DELETE/chat 404、匿名 401、普通用户配置写入 403、实时三天告警和 DANGER 追问、真实 Spring 查询、改名。仅删除本次专用会话，失败/中断尝试遗留的专用测试会话也已用所属用户 JWT 清理，原始 SQL 行按软删除保留。专用测试账号与其派生画像保留，不删除用户，不触碰既有用户聊天。

真实 Spring/工具条件审计（2026-11-03）如下；具体时间随请求时间变化，不把这些数量当成未来实时结果：

| 场景 | 实际工具条件 | 当时 total |
| --- | --- | --- |
| 最近三天的裂缝告警 | days=3,type=null | 0 |
| 危险的呢 | days=3,type=DANGER | 0 |
| 最近一周的呢 | days=7,type=DANGER | 1 |
| 独立“裂缝告警” | days=7,type=null,default_time_range_applied=true | 6 |
| 转到普通知识话题后“危险的呢” | 服务端澄清，无工具执行 | — |
| 最近三天危险裂缝告警 | days=3,type=DANGER | 0 |

工具来源均为实际 `inspection-api /api/getAlarms`，请求使用当前普通用户自己的 Weather JWT。没有伪造 admin 身份或告警记录。最终直接 Spring 核对请求实际起止为 `2026-10-31 15:35:48`～`2026-11-03 15:35:48`、type=DANGER，当时 total=0。审计只记录认证 user.id、已校验条件、total、source，不记录聊天正文、记录明细或认证头。

浏览器使用实际 Vue/Vite 与 headless Chromium。服务器 Ubuntu 20.04 不支持最新版 Playwright 的浏览器，开发测试依赖固定 **playwright 1.48.2 / Chromium 130**，不升级应用 Vue/Vite；该旧浏览器仅用于本机验收，生产浏览器应正常更新。两次完成的浏览器套件均 **10/10**：一套包含真实空闲到期，另一套包含“加载更早消息”按钮。共同覆盖真实密码登录、新建、每次 8 轮真实问答、刷新、草稿、退出/重新登录、独立浏览器上下文、改名和账号隔离。第二套在这 16 条原始消息验证之后，用 repository 为同一个专用测试会话追加 **40 条明确标记的合成分页夹具消息**，验证前端 50→56 条加载及 API 游标完整性；不把这 40 条计作 LLM 回答。

真实四层记忆：16 条 SQL 原文完整、checkpoint 覆盖到 8；等待归档发布后仅对该专用用户/会话的 state/summary/messages/version 执行短 TTL，恢复后累积摘要等于精确 checkpoint、补齐 SQL 尾部、最近消息<=8/历史片段<=3、Python 追问保持 days=3/type=DANGER，SQL 原文数量不变。读取实际 active 画像，其他测试用户检索不到该用户摘要。superseded/uncertain、冲突协调、手工更新与删除屏障继续由阶段六专项及真实临时 Chroma/Qwen 脚本验证，不改写既有用户画像。

真实 Token 预算复验：三轮本地/vLLM prompt_tokens **3913/3913、6201/6201、6217/6217**，差值 0，HTTP 200；真实 Qwen/BGE/临时 Chroma 的画像更新、撤销、KEEP、语义去重通过。Redis 独立随机测试前缀 **50/50**，未 FLUSHDB 或触碰他人缓存。

### 自动化结果与未验证项

| 检查 | 实际结果 |
| --- | --- |
| 前端 Node 自动测试 | **37/37**：服务端会话 8、JWT 8、原 Agent/组件 18、告警合同 3 |
| Inspection 后端 | **186/186** |
| Traffic 后端 API/工具/LLM 适配 | **32/32** |
| Spring 授权与裂缝告警合同 | **13/13**：AlarmAuthConfigTest 9、CrackAlarmQueryTest 1、AlarmContractTest 3 |
| 前端生产构建 | 通过；仍有原有大 chunk 提示 |
| 主服务真实普通用户业务验收 | **24 检查通过** |
| 真实浏览器 | 两套各 **10/10**，共享场景重复，不称作 20 个独立功能 |
| 真实 Redis | **50/50** |
| 真实 Qwen Tokenizer/vLLM/BGE/临时 Chroma | 通过 |
| 独立 MySQL 测试库 | 未运行成功：缺少独立库创建权限；没有改用业务库执行破坏性测试 |
| 真实 admin 密码登录及其主服务业务流程 | 已补齐：用户隐藏输入凭据执行后回传 35 项全部通过，含 admin 和两个普通用户；详见文末补记 |

Mock 与真实验证分开记录。没有将既有 robot_video 的全量失败说成已修复；本次执行上述 Inspection/Traffic/Spring/前端范围。高负载、跨主机画像协调、正式旧 localStorage 导入、旧 Token 强制撤销不在本次范围。

### 命令与手工验收

```bash
# 项目根目录，使用现有安全脚本启动；实际 .env 端口优先。
./dev.sh
# 当前开发环境：浏览器 http://localhost:5173/login
# Inspection：http://localhost:5173/agent/inspection

cd frontend
npm ci
npm run test:agent
npm run test:inspection
npm run test:auth
npm run test:alarms
npm run build
npx playwright install chromium

cd ../backend/weather-api
conda activate weather
PYTHONPATH=. python -m unittest discover -s tests -p 'test_inspection*.py' -v
# 交互验收：admin + 两个普通用户，密码隐藏输入，不写在命令行。
PYTHONPATH=. python tests/verify_inspection_business.py --run
```

自动浏览器仅在显式 `--run` 且提供私有凭据文件路径和 API 地址时执行。标准现有服务可用：

```bash
cd frontend
INSPECTION_BROWSER_CREDENTIALS=/absolute/private/test-credentials.json \
INSPECTION_BROWSER_API=http://127.0.0.1:18002 \
npm run test:inspection-browser -- --run
```

专门验证到期时，可另起临时端口而不改变运行中的服务：

```bash
cd backend/weather-api
ACCESS_TOKEN_EXPIRE_MINUTES=1 PYTHONPATH=.:tests python -m uvicorn inspection_acceptance_app:app \
  --host 127.0.0.1 --port 18013
# 浏览器脚本额外设置 INSPECTION_BROWSER_SHORT_API=http://127.0.0.1:18013。
```

手工验收：登录 → 新建 → 查询三天/追问危险 → 刷新检查历史与草稿 → 重命名 → 切换并加载更早消息 → 退出/重新登录 → 换另一个用户确认看不到前一账号会话 → 仅删除专用测试会话。默认新 JWT 为 8 小时，短期验收用独立端口，不等待 8 小时、不覆盖 .env。

没有新增 MySQL DDL 或破坏性迁移。UI 使用新命名空间保留旧历史；回滚前端可读到原旧记录，但不会自动包含服务器新记录，MySQL 数据不受影响。auth 的默认期限改动只影响新签发 Token，回滚不清空任何记忆。docs 仍按用户要求被 gitignore 忽略，本文需要保留在本地。

### 本步骤实际文件清单

| 分组 | 文件（均相对项目根目录） |
| --- | --- |
| Inspection 状态与接口 | 修改 `frontend/src/api/agent/inspection.ts`、`frontend/src/store/agent/inspection.ts`；新增 `frontend/src/store/agent/inspectionState.ts` |
| 页面与共享可选分页/状态 UI | 修改 `frontend/src/components/agent/inspection/InspectionAgent.vue` 及 `frontend/src/components/agent/shared/AgentWorkbench.vue`、`AgentSidebar.vue`、`AgentChat.vue`、`AgentMessage.vue`、`AgentComposer.vue` |
| 认证与导航 | 新增 `frontend/src/utils/authSession.ts`；修改 `frontend/src/store/auth.ts`、`frontend/src/utils/request.ts`、`frontend/src/router/index.ts`、`frontend/src/views/Login.vue`、`frontend/src/App.vue`、`frontend/src/types/agent.ts` |
| 前端测试与依赖 | 新增 `frontend/tests/inspection-server.test.cjs`、`inspection-server-fixture.cjs`、`auth-session.test.cjs`、`inspection-browser.cjs`；修改 `frontend/tests/traffic-agent.test.cjs`、`frontend/package.json`、`frontend/package-lock.json` |
| 后端 JWT | 修改 `backend/weather-api/app/core/security.py`、`backend/weather-api/app/api/v1/auth.py`、`backend/weather-api/.env.example`、`backend/weather-api/tests/test_inspection_users.py` |
| 真实验收工具 | 新增 `backend/weather-api/tests/verify_inspection_business.py`、`verify_inspection_live_memory.py`、`inspection_acceptance_app.py`；修改 `backend/weather-api/scripts/README.md` |
| 文档 | 更新本文件（按用户要求仍被 Git 忽略） |

共享 conversationState.ts、Traffic store、Spring 生产合同及现有 Inspection 会话 API 模型均未因步骤七改变。开始时步骤一至六已有大量未提交修改，全部保留；未 reset、commit 或 push。

### 用户终端真实验收补记（2026-11-03 15:43）

用户自行执行 `PYTHONPATH=. python tests/verify_inspection_business.py --run`，通过 getpass 隐藏输入现有 admin 与两个普通用户凭据，并回传完整终端结果。以下结论依据用户回传，助手没有获取密码或代为重新执行该轮登录。

- **35/35 检查通过**：三账号真实密码登录、数据库角色确认、真实 Qwen 普通问答、授权只读告警查询、相同请求 ID 持久回放、MySQL 历史恢复。
- admin 与另一普通用户均无法 GET/PATCH/DELETE/继续用户 A 的私有会话；匿名请求被拒绝，普通用户系统配置写入被拒绝。
- 三天告警及危险类型追问通过。直接 Spring 查询条件为 `2026-10-31 15:43:02`～`2026-11-03 15:43:02`，`type=DANGER,page=1,size=5,cracksOnly=true`，当时 total=0；是成功的空结果，不是查询失败。
- 重命名通过；本轮三个专用会话的清理状态均为 **204**。聊天原始行遵循既有软删除机制，没有清空数据库。

此前“真实 admin 登录待验证”已关闭。上面的 24 项是助手先前普通用户运行记录，本次 35 项是包含 admin 的独立完整运行，不能简单相加为不重复测试数。独立 MySQL 测试库的 CREATE 权限限制仍单独保留，与本轮真实业务库验收成功分开记录。

## Refresh Token 与静默续期（2026-11-04）

本节取代步骤七中“默认 8 小时 JWT + 到期定时退出”的现行规则；上文保留为阶段历史。完整设计、配置、安全边界、迁移和复现命令见 [认证文档](authentication.md)。

- Access JWT 默认 60 分钟；Refresh Session 默认 30 天滑动、90 天绝对上限，可配置。现有 `.env` 的 480 分钟需显式更新。
- MySQL 持久会话、哈希凭据和 InnoDB 行锁完成轮换；10 秒内并发旧凭据返回 409，窗口外重放撤销会话。撤销/禁用/删除账号/到期均不可刷新。
- Secure + HttpOnly + Strict 持久 Cookie，精确 Origin allowlist、自定义 CSRF 头和 Fetch Metadata 校验；部署使用 HTTPS 同站访问。Cookie 不进入 JavaScript。
- 页面初始化先恢复 Cookie 会话，再 `/auth/me`；提前续期、401 单次重试、single-flight、跨标签页 Web Locks、storage 同步和旧登录 epoch 隔离。
- 同会话 Access Token 变化不清 Inspection/Traffic 界面、不取消当前请求；退出成功后清理前端并同步标签页，撤销服务器会话，不删除聊天/长期记忆。
- Spring 客户端继续使用当前 localStorage Access Bearer。长时间执行中的 Inspection 请求，告警调用前若其原 Bearer 已过期，只能在原签名和持久会话重新验证后内部取得新业务 Bearer；不重发聊天、不延长 Refresh Session、不开放外部过期 JWT 访问。
- MySQL 历史、Redis 工作记忆与 24 小时 TTL、Chroma 摘要/checkpoint/画像、TokenBudgetManager、clientRequestId 幂等与所有权、角色隔离维持原实现。

迁移：`PYTHONPATH=. python scripts/admin/migrate_refresh_sessions.py`，新增两张认证表及默认启用字段，可重复执行，保留已有账号。启动 `init_db()` 也兼容升级。此次没有迁移/清理既有业务库，没有修改账号密码、重启现有服务或 commit/push。

### 实测与限制

- 前端认证、Inspection、Traffic、告警合同、设置测试：61/61 通过；`npm run build` 通过（现有大 chunk 提示）。
- 真实 HTTPS Chromium：7 组全部通过，验证真实 Vue/Pinia/请求模块及 FastAPI/JWT/SQLAlchemy，包括签名过期 JWT 自动续期、6 个并发请求一次刷新、续期保留聊天、刷新页面、浏览器持久目录重开、多标签页及 A/B 隔离。fixture 使用隔离 SQLite、FakeRedis、Mock LLM，无线上账号和记忆写入。
- 真实临时 MySQL：最终 11/11 通过，包含 6 个并发轮换只成功 1 次、其余 409 且会话未被误撤销。现有应用账号建测试库被拒绝后，使用新临时 datadir/loopback 端口的独立 MySQL 实例完成验证；没有提升业务账号权限。
- 最终 Inspection 187/187 通过；Traffic 后端 34/34；Spring Maven 29/29；真实 Redis 50/50；临时 Chroma archive/search/profile/checkpoint/version/用户隔离验证通过。
- 扩大检查 `python -m unittest discover -s tests`：当时共 369 项，2 失败、1 跳过。失败是 `test_evidence_tracking.TrackingTests.test_external_and_traversal_paths_cannot_resolve`（Windows 盘符嵌入路径）和 `test_robot_video.RobotVideoTest.test_tcp_jpeg_worker_decodes_length_prefixed_frames`（worker 未退出）。将 HEAD 原始 app/tests/scripts 导出至独立临时目录，单独运行这两项均复现同样失败；未扩大此次认证任务修改这些模块。

新增认证测试用可控时钟验证 30 天无活动及 90 天上限，真实 JWT 验证 exp，MySQL 单测验证锁和重放；Python 集成验证新 Bearer 传至 Spring 只读工具及同 clientRequestId 不重复执行。真实 Redis/Chroma 验证保留原记忆恢复能力。最终补充回归结果见本节末尾。

未验证生产反向代理/TLS、所有浏览器及无 Web Locks 的真实浏览器回退竞态、真实大模型超长推理和部署中的 Weather→Spring→`/auth/me` 全链路。工具 HTTP 在 Python 集成中 Mock，Spring 自身合同使用真实 Java 测试组件，不宣称为线上告警联调。部署须应用非破坏迁移并配置明确 Origin/HTTPS；旧无 Refresh Cookie 的登录需重新登录一次。

### 实际修改文件

- `.env.example`
- `backend/weather-api/.env.example`
- `backend/weather-api/README.md`
- `backend/weather-api/app/api/v1/auth.py`
- `backend/weather-api/app/core/database.py`
- `backend/weather-api/app/core/refresh_sessions.py`
- `backend/weather-api/app/core/security.py`
- `backend/weather-api/app/main.py`
- `backend/weather-api/app/models/models.py`
- `backend/weather-api/app/services/inspection_agent/tools/alarms.py`
- `backend/weather-api/scripts/admin/migrate_refresh_sessions.py`
- `backend/weather-api/tests/refresh_browser_app.py`
- `backend/weather-api/tests/test_inspection_conversations.py`
- `backend/weather-api/tests/test_inspection_users.py`
- `backend/weather-api/tests/test_refresh_sessions.py`
- `backend/weather-api/tests/verify_refresh_mysql.py`
- `docs/authentication.md`
- `docs/inspection-agent-phase2.md`
- `frontend/package.json`
- `frontend/src/App.vue`
- `frontend/src/api/robotPatrol.ts`
- `frontend/src/components/agent/traffic/TrafficMediaPreview.vue`
- `frontend/src/router/index.ts`
- `frontend/src/store/agent/conversationState.ts`
- `frontend/src/store/agent/inspectionState.ts`
- `frontend/src/store/agent/traffic.ts`
- `frontend/src/store/auth.ts`
- `frontend/src/utils/authSession.ts`
- `frontend/src/utils/request.ts`
- `frontend/tests/alarm-contract.test.cjs`
- `frontend/tests/auth-browser.cjs`
- `frontend/tests/auth-session.test.cjs`
- `frontend/tests/inspection-server.test.cjs`
- `frontend/tests/system-settings.test.cjs`
- `frontend/tests/traffic-agent.test.cjs`

### 最终补充回归

- `PYTHONPATH=.:tests python -m unittest test_refresh_sessions test_inspection_users test_inspection_agent_tools -v`：66 项，65 通过、SQLite 行锁项跳过 1；同一行锁项在真实 MySQL 运行通过。
- `PYTHONPATH=.:tests INSPECTION_TEST_MYSQL_URL='<独立临时MySQL>' python tests/verify_refresh_mysql.py --run`：11/11 通过，包含长请求业务 Bearer 续签。额外直接验证真实告警适配器使用续签 Bearer，撤销后不可再签发，通过。
- `node --test tests/auth-session.test.cjs tests/inspection-server.test.cjs tests/traffic-agent.test.cjs tests/alarm-contract.test.cjs tests/system-settings.test.cjs`：最终 61/61 通过，包含到期前定时刷新、迟到身份响应、退出失败重试、短 Token 登录锁的回归。
- `npm run test:auth-browser`：最终 7 组全部通过；`npm run build` 通过；`git diff --check` 通过。

- 最终 `python -m unittest discover -s tests -p 'test_inspection*.py'`：187/187 通过。
- iat/短期 Token 窗口补充后 `PYTHONPATH=.:tests python -m unittest test_refresh_sessions test_inspection_users -v`：25 项，24 通过、SQLite 行锁项跳过 1（真实 MySQL 对应项已通过）。
