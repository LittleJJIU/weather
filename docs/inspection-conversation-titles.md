# 巡检会话自动标题

本次仅涉及会话标题，不引入阶段 4 意图识别，不修改 `/chat` 请求或响应结构。

## 调用链

1. 前端 `inspectionState.ts` 创建“新会话”，不再截取首次问题作为标题；兼容的无会话 ID `/chat` 路径也使用同一临时标题。
2. `inspection_agent.py` 在首轮两条消息、请求回执和消息计数成功提交后，注册独立的 FastAPI 后台标题任务。
3. `inspection_agent/titles.py` 使用独立 Session 验证所属用户、未删除状态、待命名状态，以及指定已完成轮次确实拥有 sequence=1 的用户消息，然后关闭 Session。
4. 标题专用 Prompt 通过原有 `inspection_llm._complete` 复用 `INSPECTION_LLM_BASE_URL`、`INSPECTION_LLM_MODEL`、API Key/私有配置文件；无工具调用，最多 64 输出 token，连接/读取超时为 3/15 秒。建议标题 6～18 字，短主题允许 2 字。
5. 再次打开独立 Session，以条件 UPDATE 写入标题和 `title_source=auto`；不修改消息、回执、消息计数或会话更新时间。
6. 前端通过已有会话详情接口，按 1、2、3、5、8、12 秒间隔最多刷新 6 次，只应用标题。获取到非临时标题即停止；切换会话、删除、手动重命名、下一次发送、退出登录或 store 销毁均取消请求/定时器。重新登录或选回尚待命名的首轮会话时可重新刷新。

## 竞争及失败处理

`title_source` 为 pending/manual/auto。新建默认会话为 pending，自定义创建标题和任何手动重命名为 manual。即使手动改成“新会话”，也不能被后台任务覆盖。

更新必须同时匹配用户、会话、未删除、pending、消息数为 2、无处理中请求，以及指定轮次为首轮的数据库记录。因此重复任务最多写入一次，手动改名或删除先提交时后台更新无效，后续轮次开始后也不再写入首轮标题。

模型异常、空值、超长、换行、控制字符、引号、序号、代码或解释前缀等异常格式使用首次问题压缩空白后截断至 18 字兜底。数据库或任务异常只记不含问题/凭据的日志，不改变已成功聊天。后台任务运行于当前服务进程；进程在任务完成前退出时不会自动重放任务，临时标题可由用户手动修改。

## 升级和验证

启动新版后端前，在 `backend/weather-api` 使用项目 Python 环境执行：

```bash
python scripts/admin/migrate_inspection_conversations.py --apply
```

迁移只为巡检会话新增 `title_source VARCHAR(12) NOT NULL DEFAULT 'manual'`，保留历史标题，支持重复运行；新数据库由原有建表流程创建该字段。此次开发未修改业务数据库。

```bash
# backend/weather-api
PYTHONPATH=.:tests python -m unittest discover -s tests -p 'test_inspection*.py'
# 需要允许创建独立测试库的 MySQL 连接；不回退到业务库
python tests/verify_inspection_mysql.py --run
# frontend
node --test tests/inspection-server.test.cjs tests/auth-session.test.cjs
npm run build
```

后端标题单元测试覆盖格式校验、短/长问题、独立 Session、失败重试、模型超时、数据库异常、任务重复执行、模型运行中手动改名/删除/新请求、跨用户隔离、首轮归属及历史表迁移。前端使用受控计时器验证有限刷新、失败重试、取消和重新登录。
