# weather-api scripts

Run commands from `backend/weather-api` with Python's module form so the
application package and local `.env` resolve consistently.

## Administration

```powershell
python -m scripts.admin.create_db
python -m scripts.admin.init_admin
```

事件重建支持手动视频的已有库迁移（仅扩展任务来源，不删除旧记录）：

```powershell
python -m scripts.admin.migrate_event_simulation_sources         # 查看待执行 SQL
python -m scripts.admin.migrate_event_simulation_sources --apply # 执行一次；可重复运行
```

创建普通用户（需已配置 MySQL 和 SECRET_KEY；用户名交互输入，密码隐藏输入并确认）：

```bash
python -m scripts.admin.create_user  # 在提示中输入 inspection_test_a
python -m scripts.admin.create_user  # 在提示中输入 inspection_test_b
```

不要把密码写入命令行、脚本或管道。用户名必须唯一；脚本只创建 `user`，不会
覆盖已有账号。已有库的默认角色迁移和部署步骤见
[阶段二说明](../../../docs/inspection-agent-phase2.md)。旧 `init_admin` 含默认开发密码，
不要在生产中用它初始化；本步骤不修改已有 admin 及其密码。

步骤二的会话表迁移（使用 `conda activate weather` 后的 Python）：

```bash
python -m scripts.admin.migrate_inspection_conversations       # 只读检查
python -m scripts.admin.migrate_inspection_conversations --sql # 查看建表 SQL
python -m scripts.admin.migrate_inspection_conversations --apply
```

仅创建缺失的三张 Inspection 表，或无损扩展它们的时间精度至微秒，不改写现有业务表或用户。回滚保留这些表和原始
聊天，恢复旧版代码；不要 DROP/TRUNCATE 聊天表。详见阶段二说明。

步骤三使用独立 Inspection Redis 客户端；连接、TTL、锁续租和故障策略配置见
`.env.example` 及阶段二说明，不使用 `reset_redis` 部署或回滚。离线删除后，
可在 Redis 恢复时重试清理，脚本只处理 SQL 中已删除的 Inspection 会话：

```bash
python -m scripts.admin.purge_inspection_memory          # 只读统计
python -m scripts.admin.purge_inspection_memory --apply  # 不改写原始 SQL 聊天
python -m pip install -r requirements.txt                # 已包含 Mock Redis/Lua 测试依赖
PYTHONPATH=. python -m tests.integration.live.verify_inspection_redis --run
```

真实 Redis 测试使用私有环境 `INSPECTION_TEST_REDIS_URL`（默认本机 DB15），
写入和清理只限本次随机测试前缀，不执行 FLUSHDB/FLUSHALL，不读取业务聊天。

步骤四、五 Chroma 使用本地持久化目录和本地中文 BGE embedding；它是可重建的派生记忆，
MySQL 原始消息仍是真实来源。安装运行依赖并执行隔离联调：

```bash
python -m pip install -r requirements.txt
PYTHONPATH=. python -m tests.integration.live.verify_inspection_chroma --run
PYTHONPATH=. python -m tests.integration.live.verify_inspection_chroma --run --real-embedding
```

验证脚本使用临时目录和确定性测试 embedding，不打开业务 Chroma 路径。删除会话后若
Chroma 暂不可用，SQL tombstone 仍阻止恢复；服务恢复后重新运行
`python -m scripts.admin.purge_inspection_memory --apply` 会同时重试 Redis 和 Chroma 清理。
`--real-embedding` 仍使用临时 Chroma，但会加载 `.env` 指定的本地中文模型，验证语义查询、
当前用户隔离及画像 CRUD；不会访问外部 embedding API。画像接口为当前登录用户专属的
`GET/PATCH/DELETE /api/v1/agent/inspection/profile`，请求体不接受 user_id。

步骤六画像使用条目状态和持久化删除标记；旧数组格式兼容读取，更新时惰性迁移。
所有进程必须使用同一主机的同一 Chroma 持久化目录（含 `.profile-locks`），不要删除锁文件或
删除 tombstone 来“清缓存”。画像写入由 OS 文件锁串行化；迟到自动维护还要通过 version 和
原始用户消息时间检查。当前方案不支持多主机独立目录或远程 Chroma 写入。

Qwen tokenizer 路径必须与 vLLM 模型对应，见 `.env.example` 中的 `INSPECTION_TOKEN_*`。
本地分词器只读加载，缺失时返回脱敏 503；预算超限返回明确 422。每轮预算日志可以查看
`Inspection token budget`，只含各层 Token 数、裁剪数量和超限状态。

```bash
PYTHONPATH=. python -m unittest tests.unit.test_inspection_phase6 -v
PYTHONPATH=. python -m evaluation.runners.phase6_live --run
# 真实 vLLM + 本地 BGE + 临时 Chroma；不会写业务画像或执行告警工具。
PYTHONPATH=. python -m evaluation.runners.phase6_live --run --vllm --profiles
PYTHONPATH=. python -m tests.integration.live.verify_inspection_chroma --run --profile-race
```

## Demo data

步骤七真实业务验收（先启动现有 Weather/Spring/Redis/Qwen 服务）：

```bash
PYTHONPATH=. python -m evaluation.runners.e2e_business_live --run
```

脚本在交互终端询问 admin 和两个普通用户，密码通过 getpass 隐藏输入。仅创建/删除本次专用
测试会话，不重置用户密码，不输出 JWT，不操作既有聊天。没有 admin 凭据时不要伪造登录；
使用文档列出的 Mock 权限测试，并将真实 admin 标为未验证。
`ACCESS_TOKEN_EXPIRE_MINUTES` 默认 480；需要快速验证空闲过期时使用独立 loopback
`tests/fixtures/inspection_acceptance_app.py` 实例及短有效期，不能覆盖业务 `.env` 或停止既有服务。
浏览器/作用域 TTL 测试及当前真实结果详见 docs/inspection-agent-phase2.md 步骤七。

```powershell
python -m scripts.data.generate_demo_data
python -m scripts.data.generate_demo_data --clean
```

## Maintenance

Read-only synthetic LLM connectivity and tool-protocol check (uses the local
backend `.env`, prints no credentials or business data):

```powershell
python -B -m scripts.diagnostics.check_llm --tools --timeout 30
```

These commands delete runtime data and must be invoked explicitly.

```powershell
python -m scripts.maintenance.clear_events
python -m scripts.maintenance.clear_images --dir uploads
python -m scripts.maintenance.reset_database
python -m scripts.maintenance.reset_redis
```

## Simulation diagnostics

The API invokes `scripts.simulation.generate_sim_video` automatically. The
other modules are manual diagnostics:

```powershell
python -m scripts.simulation.check_metadrive
python -m scripts.simulation.metadrive_standalone
```
