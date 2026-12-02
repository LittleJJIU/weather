# Composer 精简与 fallback 可观测性实验

基线 `c254022`，分支 `feat/inspection-agent-intent`。实验问题：

> 查询最近三天的危险裂缝告警，并结合项目 SOP 给出处置建议。

本轮生产改动仅 `response_composer.py` 和 `chat_debug.py`。EvidenceLedger、RAG、工具调用、路由、模型调用额度均未修改。

## 修改文件

- `backend/weather-api/app/services/inspection_agent/response_composer.py`：告警＋知识复合回答共用精简呈现；fallback 优先使用审计后的 KnowledgeAgent 建议；通常选择不超过三句完整建议，合并简单的人工复核、保留资料、联系负责人表达。条件、项目要求和具体业务对象不纳入简单动作改写。告警记录和安全限制不受建议句数、长度预算裁剪。
- 同文件：告警事实直接放在最前；参考仅展示文档、章节和草案提示；不把省略说明或普通安全限制当作未完成任务。草案已有来源提示时不重复附加缺少正式 SOP 的长声明。保留内部 degraded、证据缺口和真实失败状态。
- 同文件：Composer Prompt 明确通常 2～3 句，减少开场白和重复总结；Schema、fact_refs、source_refs 保留。所有模型 sections 在精简前完成校验，不能靠被截掉的末句绕过校验。
- 同文件：细分 JSON 解析错误、模型超时与不可用；保留请求额度/超时/取消及具体内容校验原因。对外使用闭合错误码白名单，未知错误不拼接异常详情。
- `backend/weather-api/app/services/inspection_agent/chat_debug.py`：增加 `composer_fallback_reason`，只在 fallback 时展示白名单安全码。管理员、开关、缓存及历史隔离机制保持不变。
- `backend/weather-api/tests/composer_compact_fixtures.py`：同一组已审计的两条告警与两个草案 Chunk。
- `backend/weather-api/tests/test_inspection_composer_compact.py`：精简、事实不变、失败隔离、安全信息、错误分类、白名单及无重试测试。
- `backend/weather-api/tests/test_inspection_chat_debug.py`：新增管理员 HTTP 错误码显示、普通用户不显示及敏感内容脱敏测试。
- `backend/weather-api/scripts/evaluation/verify_composer_compact.py`：同输入的修改前后 Mock / Qwen Composer 对照脚本。
- 本目录：修改前后 Mock、Qwen 原始实验结果及本报告。

## 实验数据与边界

告警为**合成数据**：总数 2，ID 24（2026-11-22 10:12:00，最小 1.5 px、最大 3.2 px、平均 2.3 px），ID 26（2026-11-20 09:35:00，最小 1.2 px、最大 2.75 px、平均未知）。范围 2026-11-20 00:00:00 至 2026-11-23 00:00:00，Asia/Shanghai。

两个来源均为合成巡检 SOP，章节 7.1 / 7.2，待审批、experimental。`sources` 保留两个 Chunk 各自的四字段记录；正文合并为一条文档参考。实验直接传入审计后的相同证据，**没有测试真实告警服务、Chroma 检索或完整领域 Agent 的真实 Qwen 编排**。Qwen 部分仅 Composer 使用真实模型，不能据此宣称检索效果改善。

## 回答对照

修改前 fallback：440 字，七段建议，人工复核、保存资料、联系负责人重复；安全提醒与缺少正式 SOP 声明一起放入“未完成部分及必要限制”。

修改后 fallback：348 字，三句建议，两个真实记录完整保留；安全说明单独展示，无虚假的未完成标题：

```text
查询范围：2026-11-20 00:00:00 至 2026-11-23 00:00:00（Asia/Shanghai）。
共查询到2条危险裂缝告警。
ID=24；危险裂缝；2026-11-22 10:12:00；最小宽度1.5px；最大宽度3.2px；平均宽度2.3px
ID=26；危险裂缝；2026-11-20 09:35:00；最小宽度1.2px；最大宽度2.75px；平均宽度未知

处理建议
一般建议进行人工复核，保留相关资料，联系项目负责人。优先核实原始图像与告警位置，排除误检和重复记录。对复测变化进行持续跟踪。

参考：巡检 SOP / 7.1、7.2（草案参考，未核实为正式有效规范）。

未经标定不能将像素宽度换算为物理宽度。
告警分级不能直接作为结构安全结论。
```

Markdown 标记计入实际长度，完整回答见 JSON；以上去掉了 Markdown 加粗标记以便阅读。

|实验|修改前长度|修改后长度|Composer 模式|新增模型调用（每次尝试）|
|---|---:|---:|---|---:|
|Mock 合法 JSON|455|348|llm|1|
|Mock 无效 JSON|440|348|fallback|1|
|Mock 额度已耗尽|440|348|fallback|0|
|Mock 超时|440|348|fallback|1|
|Mock 数量篡改|440|348|fallback|1|
|真实 Qwen Composer|440|348|fallback|1|

三句只是普通建议的预算，不限制真实告警明细、额外的关键安全限制或确实未完成的任务。普通单 Agent、单图检测和非告警复合报告不采用本轮这套三句裁剪，以保持既有报告用途。

## fallback 的实际原因

|触发路径|修改前|修改后 / Debug|
|---|---|---|
|请求模型额度耗尽|`orchestration_model_limit`|相同，调用前返回，不重试|
|模型超时|`composer_output_invalid_or_unavailable`|`composer_model_timeout`|
|请求总期限耗尽|`orchestration_timeout`|相同，与模型传输超时区分|
|JSON 无法解析|`composer_output_invalid_or_unavailable`|`composer_json_invalid`|
|告警数量不符|`composer_inconsistent_wrong_alarm_total`|相同，不放宽校验|
|未知异常/未知错误码|混合兜底|`composer_output_invalid_or_unavailable`，不输出原异常|

真实 Qwen 对照中，修改前实际为 `composer_inconsistent_unbound_business_quantity`，修改后实际为 `composer_inconsistent_unsupported_project_requirement`。本轮两个 Chunk 都是待审批草案，修改后的模型生成触发了项目要求的证据支持检查，仍须 fallback。这里没有观察到额度不足或超时；这些路径由独立故障注入测试验证。没有为避免 fallback 而增加模型调用额度、重试或放宽审批/内容校验。

修改后的管理员 Debug（节选）：

```json
{
  "composer_mode": "fallback",
  "composer_fallback_reason": "composer_inconsistent_unsupported_project_requirement"
}
```

未知的标识符形状敏感字符串同样不能通过白名单。Debug 不含模型原文、异常详情、URL 或工具正文；管理员权限/开关及不写入收据、历史、缓存的原有测试继续覆盖。非 fallback 模式该字段为空字符串，防止残留原因误导。

## 测试与复现

最终定向测试 78 项通过，0 失败（16.720 秒）；完整巡检回归 564 项通过，0 失败（230.308 秒）。两组有重叠，不相加。覆盖 LLM / JSON fallback / 额度耗尽 / TimeoutError / requests.Timeout / 模型适配器 HTTP 超时 / 请求超时 / EvidenceLedger 失败 / 未知错误脱敏 / HTTP 管理员和普通用户隔离。调用计数断言：普通尝试恰好一次、额度耗尽零次，fallback 不发起第二次调用。

```bash
cd backend/weather-api
INSPECTION_CHAT_DEBUG_SUMMARY_ENABLED=false PYTHONPATH=.:tests python -m unittest test_inspection_composer_compact test_inspection_response_quality test_inspection_phase5 test_inspection_supplement test_inspection_chat_debug -q
INSPECTION_MULTI_AGENT_ENABLED=false INSPECTION_CHAT_DEBUG_SUMMARY_ENABLED=false PYTHONPATH=.:tests python -m unittest discover -s tests -p 'test_inspection*.py' -q
PYTHONPATH=.:tests python scripts/evaluation/verify_composer_compact.py --output mock.json
PYTHONPATH=.:tests python scripts/evaluation/verify_composer_compact.py --live --output qwen.json
```

基线使用 `git show c254022:backend/weather-api/app/services/inspection_agent/response_composer.py` 保存到临时文件，再传 `--baseline-file PATH`。旧 HTTP 测试需要显式关闭全局多 Agent 开关；新编排测试直接调用编排器或自行开启开关。Debug 测试同样自行设置开关，生产默认行为未改。

仍有的限制：确定性整合只合并明确的简单动作，复杂条件句不做模糊相似度删除；通常选择最多三句相关建议，安全信息可能使回答更长。真实 Qwen Composer 仍可能产生不受证据支持的项目要求并降级。本轮未修复 KnowledgeAgent failed 的根因，也未完成生产业务服务的真实端到端验收。
