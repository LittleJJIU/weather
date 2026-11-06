# Inspection RAG：受控测试账号真实认证联调

本次补充步骤七首次评测中因缺少受控身份而待验证的场景。用户随后提供服务器私有凭据文件，并明确授权该测试账号创建评测会话。通过现有 `/api/v1/auth/login` 获取 Access Token，`/auth/me` 校验为同一账号后运行。报告不保存用户名、密码、完整 Token、Cookie、实际会话 ID、告警数量/位置/明细或原始业务回答。

## 执行范围

- 使用真实 Weather HTTP API、真实 Qwen3-8B、真实 Spring 告警、现有 BGE/知识索引、MySQL、Redis 和 Memory Chroma。
- 仅创建该测试账号的 3 个专用评测会话；共 17 轮、34 条消息，所有 turn 为 completed，会话均无处理中占用。
- 告警仅调用只读 GET，没有新增、修改或删除告警记录。评测新会话保留以便账号持有人复核，未删除旧会话、清除缓存、修改 .env 或核心工具链。
- 密码和 Token 仅在进程内使用。原始回答与会话标识存于 Git 忽略的 `.runtime/inspection-rag-auth-eval/` 私有子目录，目录权限 0700、文件 0600；公开结果为 [脱敏 JSON](authenticated-live/results.json)。
- 该追加验证不改变四组检索消融的题集、分母、420 条记录和质量结论。

## 真实 HTTP、历史和幂等回放

| 检查 | 实际结果 |
|---|---|
| 现有登录 / 身份 API | 均为 200，身份与凭据指定测试账号一致 |
| 首批 16 个问答 | 16/16 为 200，全部 `X-Inspection-Memory=redis` |
| checkpoint 后追加问答 | 200，使用 Redis，正确回忆测试项目代号 |
| 同一 clientRequestId 重放 | 17/17 完整响应一致 |
| 首批问答的新连接历史恢复 | 16/16 sources 一致，每个请求仅有一对 user/assistant 消息 |
| 新会话 MySQL 只读核对 | 3 个会话均属测试账号，共 17 个 completed turn / 34 条消息，无处理中占用 |
| MySQL 整轮 JSON 核对 | 17/17 的 inspection_turns.response 与对应真实 HTTP 响应完全一致，包含 sources |
| RAG 来源 | 首批 16 项来源均为 document_id、chunk_id、title、section 四字段；均对应实际索引 Chunk |
| 普通记忆/纯告警问答 sources | 空数组；混合及知识问答保留实际检索来源 |
| 可见引用编号 | 首批 16 项回答均未出现 `[1]` 等编号 |
| 混合回答及 SOP 审批问题 | 实际回答包含草案/未批准提示；这是关键词及 Trace 核对，不代替独立人工质量审核 |
| 无答案题 | 实际回答明确缺少 E987 维修步骤依据；返回的 sources 仅表示检索近邻，不代表近邻含有所需答案 |

前三个会话分别承载告警/追问/混合与短期记忆、纯知识/审批/无答案、长会话/checkpoint。没有读取其他用户的历史。

## 真实工具 Trace 与告警依据

公开 HTTP `/chat` 不暴露内部 Trace。本次另外在独立评测进程中，以同一已验证账号与真实 Token 调用未修改的原 orchestrator，取得实际 Trace；这三个 Trace 不冒充前述 HTTP 请求的内部日志。

| 独立 Trace | 主模型调用 | 实际执行结果 | 同条件独立 Spring GET 核对 |
|---|---:|---|---|
| 最近三天全部裂缝告警 | 2 | `get_recent_alarms` 成功，days=3、type=null；sources=[] | 200，total 一致 |
| 追问“危险的呢” | 2 | `get_recent_alarms` 成功，继承 days=3、type=DANGER；sources=[] | 200，total 一致 |
| 告警数量 + SOP 草案处置 | 2 | `get_recent_alarms` 与 `search_inspection_knowledge` 均成功；3 个真实 Chunk 来源 | 200，告警 total 一致 |

三项均在主 Agent 三轮限制内结束。告警数量确实来自成功执行的真实工具结果，未从知识文档生成。工具结果与完全相同 startTime/endTime/type/cracksOnly 参数的独立 GET 对比；这里只公布一致性，不公布业务数量。三项回答均使用“条”表达记录数量，没有推断为独立裂缝“处数”。

## 长会话、Redis 与 Chroma checkpoint

长会话第 8 轮成功提交后，真实 MySQL 有 16 条消息、8 个完成 turn；Chroma 中出现 `end_sequence=8` 的 checkpoint。首次观察时 Redis 覆盖值仍是 0；这是一次早期时点快照，原始脱敏结果保留该值。

随后通过新的已认证 HTTP 连接追加第 9 轮：回答正确回忆测试项目代号，回执重放一致；历史消息数为 18。再次只读检查，Chroma checkpoint 与 Redis 的 covered_sequence 均为 8，状态已一致。顺序观察表明 checkpoint 持久化先于 Redis 后台发布；没有强行修改缓存来掩盖首次快照差异。

本次证明真实服务下的工作记忆、后台 checkpoint、持久历史、新连接继续对话及回放可以共同工作。没有删除/过期测试 Key，也没有重启服务，因此不把它宣称为生产冷缓存失效或进程重启恢复测试。此类故障场景继续保留在隔离工程回归中。

## 数据保护与剩余限制

知识索引内容 SHA256 前后一致，仍为原有 3 篇/125 Chunk。MySQL 的只读核对仅按本轮新建的三个会话 ID 和测试账号归属过滤；没有批量读取用户会话。测试产生的自然后台摘要/画像维护仅可能涉及该测试账号，未对其他用户进行维护操作。

独立人工 Gold 与回答质量审核、业务环境服务重启/冷缓存恢复和故障注入仍未完成。首次评测发现的自然问法漏检索、无检索却声称“未检索到”、模型输出字段混淆等问题仍保留，不因为本轮标准问法和工程检查通过而视为已修复。

评测脚本：`backend/weather-api/tests/evaluate_inspection_rag_authenticated.py`；checkpoint 后追加验证：`tests/verify_inspection_rag_authenticated_recovery.py`。主评测脚本要求显式 `--run` 和私有凭据路径，输出目录使用排他创建，避免覆盖历史实验；追加验证还要求提供该次运行的私有回执和公开结果路径，以核对账号及本轮会话归属。不得将凭据文件或 `.runtime` 原始回答加入 Git。
