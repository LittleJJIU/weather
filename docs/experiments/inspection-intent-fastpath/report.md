# 纯问候快速路由与意图 Debug 实验

基线：`ad8fb5d`；分支：`feat/inspection-agent-intent`。先完成真实 Qwen 诊断，再实施修复；INTENT_PROMPT 未改。

## 根因与证据

首轮真实 Qwen 分类/路由探针在已有危险告警和 SOP 的会话中发送“你好”，得到：`primary_intent=general_chat`、`secondary_intents=[alarm_query, knowledge_query]`、`recognition_source=llm`、confidence=0.95。此时 `query_resolution.is_query=false`，两个 supporting_origins 都为 `llm_secondary`。见 `qwen-diagnosis-before.json` 场景 B。这一探针只分类和解析计划，没有执行业务 Agent。

代码路径：

- `intent_recognizer.py:280` 接受模型主/次意图；原实现的问候规则只在模型失败后使用，成功返回的错误次意图会保留。
- `collaboration_resolver.py:20` 从主/次意图构造任务，`:21` 标记 llm_primary/llm_secondary；`:26` 才检查独立实时查询 guard。纯问候解析结果为 false，不触发 guard。GeneralAgent 也没有告警前置依赖。
- `collaboration_resolver.py:84` 在实时 guard 为真时把 InspectionAgent 放到主 Agent。因此用户所示“General 主 + Inspection 辅”的形态，与本轮模型误加 alarm_query 相符，而非实时查询 guard 强制补全。

独立控制：保持 QueryResolution(false) 不变，仅把分类返回从 general_chat + [] 改成 general_chat + [alarm_query]，Resolver 就从单 General 变为 General + Inspection 并行，origin=llm_secondary。Mock 前后对照进一步让误调的 Inspection 按问候回答、未取得告警工具证据，复现 General success、Inspection failed 和“实时告警查询未完成”提示。原生产截图没有完整 intent/工具证据，无法追溯其具体 Agent 失败错误码；这里不将工具服务故障或某个具体失败码臆断为原请求根因。

第二组真实 Qwen 分类＋合成领域 Agent 的六场景对照中，修改前 B 恰好正确。两组历史措辞略有差别，模型结果也有波动；两组记录全部保留，没有反复抽样挑选误判。定位结论是“可复现的历史上下文次意图污染”，不声称问候在修改前每次都会错。

## 最小修改

- `intent_recognizer.py`：在输入守卫之后、历史/附件/任务读取及模型调用之前，完整匹配“你好、您好、谢谢、再见”（允许首尾空白和末尾常见标点）；返回 general_chat、空 secondary、rule_fastpath、confidence=1.0。实体无继承。包含业务要求的句子仍进入正常识别。
- `intent_schemas.py`：仅为服务端 IntentResult 增加 rule_fastpath 枚举；ModelIntent Schema 不增加字段，模型不能自称快速路径。
- `collaboration_resolver.py`：仅记录真实 rule_fastpath 来源，任务选择与依赖补全规则不变。
- `orchestrator.py`：对已匹配纯问候且确实来自快速路径的本轮结果清除可能残留的旧告警条件；仍调用现有 Resolver。真实业务句不能凭伪造 source 值关闭实时 guard。
- `chat_debug.py`：从已有本轮 intent 事件投影 primary/secondary/source/confidence；直接复制 RoutingDecision.supporting_origins。保留原平铺字段和 fallback 原因；不返回 reason、entities、完整 Trace、模型原文。无 intent 事件时为 null，不反推或编造识别结果。
- 测试：新增 `test_inspection_greeting_fastpath.py`；扩展 `test_inspection_chat_debug.py`；更新 `test_inspection_intent.py` 和 `test_inspection_task_continuation.py` 中问候快速路径的期望。
- 实验脚本：`scripts/evaluation/verify_intent_fastpath.py`。

未修改 RAG、ResponseComposer、KnowledgeAgent、ToolRegistry、AgentProfile 权限、Skills、Monitor、完整 Trace 或 Memory。Debug 仍只在管理员开启开关后的 HTTP 响应中加入，业务提交/缓存之后生成；SQL、Redis 收据、历史和普通用户不包含 Debug。没有新增生产 LLM 调用或提高模型调用预算。

## 修改前后 Debug（实际 Mock 场景 B，节选）

修改前现有 Debug 未提供 intent/routing，值为：
```json
{
  "primary_agent": "general_agent",
  "supporting_agents": [
    "inspection_agent"
  ],
  "execution_mode": "parallel",
  "agent_statuses": {
    "general_agent": "success",
    "inspection_agent": "failed"
  }
}
```

同次运行的已有 intent/routing 事件证明 secondary=[alarm_query]、source=llm、is_query=false、origin=llm_secondary。修改后 HTTP 投影：
```json
{
  "intent": {
    "primary": "general_chat",
    "secondary": [],
    "recognition_source": "rule_fastpath",
    "confidence": 1.0
  },
  "routing": {
    "primary_agent": "general_agent",
    "supporting_agents": [],
    "supporting_origins": {}
  },
  "agent_statuses": {
    "general_agent": "success"
  }
}
```

## 六组路由结果

下表为修改后真实 Qwen 分类（纯问候已跳过）＋真实编排＋合成领域模型/工具。

|场景|输入|执行 Agent|模式|is_query|识别来源|supporting_origins|
|---|---|---|---|---|---|---|
|A|你好|general_agent|single|False|rule_fastpath|{}|
|B|你好|general_agent|single|False|rule_fastpath|{}|
|C|危险的呢|inspection_agent|single|True|llm|{}|
|D|你好，查询最近三天危险告警|inspection_agent|single|True|llm|{}|
|E|查询危险告警并根据 SOP 给建议|inspection_agent + knowledge_agent|sequential|True|rule_fallback|{"knowledge_agent": "rule_fallback"}|
|F|不用查告警，解释危险裂缝如何处理|knowledge_agent|single|False|llm|{}|

C 保留 days=3、DANGER，inherited_time=true；E 执行真实工具循环的合成 get_recent_alarms + search_inspection_knowledge 并按依赖顺序完成。F 不查询告警。A/B 仅 General，一次领域回答，无 Composer、无工具事件、无告警失败提示。E 两侧均出现现有 rule_fallback，表示分类输出未通过现有识别契约后由原规则完成；未改变此降级机制。

## 调用次数与准确率

六场景 Mock 故障注入对照：

|指标|修改前|修改后|
|---|---:|---:|
|最终主次意图完全匹配率|0.8333333333333334|1.0|
|主意图 micro recall|1.0|1.0|
|次意图 micro recall|1.0|1.0|
|次意图 micro precision|0.5|1.0|
|完整 Agent 集合匹配率|0.8333333333333334|1.0|
|多余 Agent 调度数|1|0|
|分类调用数|6|4|
|请求总模型调用数|20|16|

Mock B 精确复现多余 Inspection 和失败提示：总模型调用 4 → 1；IntentRecognizer 调用 1 → 0。A 为 2 → 1；C/D/E/F 分别保持 3/3/6/2。

后续真实 Qwen 分类对照六场景两侧路由均为 6/6；分类调用总数 6 → 4，总模型调用 18 → 16。首轮仅分类探针为 5/6，其中 B 误加两个业务意图。所有准确率均为小样本实验的最终 IntentResult/执行计划，含现有规则降级，不是 Qwen 原始输出或生产分布的准确率估计。

79 条既有合成路由语料的独立前后对照：主 Agent 准确率均为 100%，辅 Agent precision 均为 100%、recall 均为 93.3333%；完整路由匹配均为 77/79，行为符合率均为 100%，未新增不匹配。route-075、route-076 为原有未解决项，保持不变。总模型调用 239 → 238，仅纯问候 route-001 少一次分类调用；详见 corpus-before.json / corpus-after.json。

## 实测耗时

**以下整体耗时是实验编排耗时：只有分类器使用真实 Qwen，领域回答、业务服务和 Composer 均为合成替身。不是生产完整 Qwen 问答的端到端延迟。** 两组运行有初始化、排队及模型负载波动，尤其 C；不能把单次差值当性能承诺。

|场景|分类调用前→后|分类耗时 ms 前→后|实验整体 ms 前→后|总模型调用前→后|
|---|---|---|---|---|
|A|1 → 0|7890.402 → 3.634|7924.787 → 42.991|2 → 1|
|B|1 → 0|3208.864 → 0.423|3213.363 → 6.494|2 → 1|
|C|1 → 1|5069.102 → 10666.942|5094.328 → 10687.351|3 → 3|
|D|1 → 1|4009.309 → 3835.134|4021.058 → 3855.344|3 → 3|
|E|1 → 1|5026.206 → 5141.07|5058.665 → 5166.541|6 → 6|
|F|1 → 1|2977.223 → 2702.361|2983.091 → 2708.493|2 → 2|

Mock 每场景的分类/整体耗时也保存在 mock-before.json / mock-after.json。计时由实验包装器及原 final_result 事件获得；没有新增 Trace 字段或 Monitor。

## 回归与复现

最终完整巡检回归 579 项通过、0 失败/错误（235.058 秒）；最终定向回归 108 项通过、0 失败/错误（53.240 秒），两组有重叠，不相加。纯问候规则、查询继承、附件续问和权限隔离均通过。覆盖纯问候/历史告警/历史图片任务/新附件/残留告警条件、带问候业务句、告警追问、复合依赖、否定、输入权限守卫、支持来源投影、管理员开关、普通用户隔离、SQL/Redis 收据与重放不带 Debug。

```bash
cd backend/weather-api
INSPECTION_CHAT_DEBUG_SUMMARY_ENABLED=false PYTHONPATH=.:tests python -m unittest test_inspection_greeting_fastpath test_inspection_intent test_inspection_routing test_inspection_chat_debug test_inspection_multi_agent test_inspection_task_continuation -q
INSPECTION_MULTI_AGENT_ENABLED=false INSPECTION_CHAT_DEBUG_SUMMARY_ENABLED=false PYTHONPATH=.:tests python -m unittest discover -s tests -p "test_inspection*.py" -q
PYTHONPATH=.:tests python scripts/evaluation/verify_intent_fastpath.py --output mock.json
PYTHONPATH=.:tests python scripts/evaluation/verify_intent_fastpath.py --live-classifier --output qwen-classifier.json
PYTHONPATH=.:tests python scripts/evaluation/verify_intent_fastpath.py --corpus --output corpus.json
```

基线复现：把 ad8fb5d 的 intent_schemas.py、intent_recognizer.py、collaboration_resolver.py、orchestrator.py、chat_debug.py 保存到临时目录，传 --baseline-dir DIR。旧 HTTP 用例需要显式关闭默认多 Agent 开关以匹配其 mock 入口；新增编排测试直接跑编排器或自己开启开关。

限制：首批仅覆盖四个完整短语及标点，“你好呀”“hello”等仍走原分类器；未推广为多标签投票。未拿到原生产请求的完整审计事件，因此原 InspectionAgent.failed 的具体内部错误无法追溯；根因定位针对错误加入 Agent 这一环节。真实业务服务、GPU、生产权限账户没有被调用；权限与附件无回归由隔离的既有/API 测试验证。
