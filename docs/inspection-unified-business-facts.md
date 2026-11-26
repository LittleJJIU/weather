# Weather：统一结构化业务事实协议修改报告

日期：2026-11-26（Asia/Shanghai）

分支：`feat/inspection-agent-intent`

## 1. 修改文件与结果

本次将原有测量展示协议扩展为统一业务事实目录。LLM 只选择字段和组织分析，服务端按事实领域验证、取值、计算、渲染和去重。告警筛选类型与图像检测类别拥有不同的事实身份，不再用“当前”与类别名称的宽泛共现推断图像结果。

| 文件 | 修改 |
| --- | --- |
| `backend/weather-api/app/services/inspection_agent/answer_evidence.py` | 增加 `FactDescriptor` 和统一目录；复用 `values()` 取值；增加 `resolve_fact()`、通用渲染和权威事实身份集合；收紧具体声明的领域校验、放开一般类别讨论 |
| `backend/weather-api/app/services/inspection_agent/numeric_facts.py` | 保留测量计算职责；未知平均宽度不再抹去已测得的最小/最大宽度；派生计算只使用所需的有效操作数 |
| `backend/weather-api/app/services/inspection_agent/response_composer.py` | 从统一目录生成 Schema 和去重集合；更新 Prompt；补充区块改为“事实比较与补充信息” |
| `backend/weather-api/tests/test_inspection_unified_facts.py` | 新增 19 项定向测试及真实冒烟共用的合成审计输入工厂 |
| `backend/weather-api/scripts/evaluation/verify_structured_composer.py` | 扩展为 A–F 工作流；独立记录直接 Composer 测试、实际业务工具、缺失工具、结构化选择和模型调用数 |
| `docs/experiments/unified-business-facts/fact-descriptors.json` | 服务端完整事实描述目录 |
| `docs/experiments/unified-business-facts/composer-schemas.json` | 告警、检测、同时执行、无业务结果四种完整动态 Schema |
| `docs/experiments/unified-business-facts/qwen-smoke.json` | 最终真实 Qwen 输出、最终回答、模式、原因及工具/模型调用记录 |
| `docs/experiments/unified-business-facts/test-results.json` | 最终定向与全量回归统计 |
| 本报告 | 协议、实现、验证及剩余局限说明 |

没有修改 IntentRecognizer、CollaborationResolver、路由/调度、KnowledgeAgent 工具逻辑、RAG Rewrite/Rerank、ChromaDB、来源/审批约束、全局超时、模型调用预算、SQL/Redis、Skills、Monitor、Trace 或离线 Judge。没有增加生产模型调用、自动重试或进行旧版本对照。

## 2. 事实链路及统一注册表

现有链路保持不变：业务执行结果经过审计，由 `ComposerInput.from_audited()` 生成 `verified_facts`；`EvidenceLedger.build()` 建立 `alarm_result` 与 `segmentation_result`。告警保留 `data`，检测保留 `metrics` 与真实结果标识。`fact_refs` 和 `source_refs` 的证据引用语义不变。

新增的冻结 `FactDescriptor` 只存储 `key`、`domain`、`value_type`、`label`、`unit`、`authoritative` 元数据。实际数值、类别、时间和状态仍来自当前 Ledger；没有新增持久化事实副本或第二套业务数据源。

统一目录目前包含 **17 个固定字段**：

| 完整字段 | 类型 | 实际来源与含义 | 权威区块已覆盖 |
| --- | --- | --- | --- |
| `alarm_result.total` | 数值 | 查询命中的总数，整数，单位条 | 是 |
| `alarm_result.returned_count` | 数值 | 实际返回的当前页记录数，整数，单位条 | 是 |
| `alarm_result.type` | 类别 | 实际查询筛选编码；`NORMAL` / `DANGER` / `None` | 是 |
| `alarm_result.start_time` | 时间 | 查询范围起点 | 是 |
| `alarm_result.end_time` | 时间 | 查询范围终点 | 是 |
| `alarm_result.query_status` | 状态 | 成功取得已审计查询结果时的“查询成功” | 是 |
| `segmentation_result.min_width` | 数值 | 实际最小宽度，px，两位小数 | 是 |
| `segmentation_result.max_width` | 数值 | 实际最大宽度，px，两位小数 | 是 |
| `segmentation_result.avg_width` | 数值 | 实际平均宽度，px，两位小数 | 是 |
| `segmentation_result.width_range_px` | 派生 | 有效最小/最大宽度组成的范围 | 否 |
| `segmentation_result.width_difference_px` | 派生 | 最大减最小，px | 否 |
| `segmentation_result.max_avg_difference_px` | 派生 | 最大减平均，px | 否 |
| `segmentation_result.crack_pixel_ratio` | 派生 | 可信裂缝像素数 / 可信输入图像像素数 | 否 |
| `segmentation_result.category` | 类别 | 当前 SegMAN `metrics.type`，与检测状态一致 | 是 |
| `segmentation_result.pixels` | 数值 | 真实标记像素数量，非裂缝条数 | 是 |
| `segmentation_result.detected` | 状态 | 真实 `metrics.detected` 布尔值对应的检测状态 | 是 |
| `segmentation_result.result_id` | 标识 | 已审计结果中的真实小写十六进制结果编号 | 否 |

完整描述见 [fact-descriptors.json](experiments/unified-business-facts/fact-descriptors.json)。

目录可用性要求该领域具有本轮已审计结果，且对应实际执行状态为 `success` / `degraded`。失败、未执行或缺失结果的领域不提供结果字段。空结果是成功查询且真实总数为零，与失败或未执行严格区分；失败说明继续由原有失败区块负责。

计数要求真实整数、非负、当前页数量不大于总数，且与实际 `records` 长度一致。`None` 筛选显示“全部类型”，不会据此声称每条记录同属某个类别。未知类型不映射为“全部类型”。

查询时间解析并按 `Asia/Shanghai` 格式化，检查起止顺序，不把查询范围当作单条告警发生时间。告警 ID、发生时间和单条记录宽度继续使用原有权威明细渲染；没有新增模型可拼接的记录级字段。唯一新增可选结果标识是本轮真实检测结果编号。

## 3. 动态 JSON Schema

继续使用 `composer_json_schema(ledger)`。顶层 `summary`、`sections`、`missing_parts` 保持不变；section 包含 `title`、`content`、`fact_refs`、`source_refs`、`facts_to_show`、`comparisons`。

- `facts_to_show` 的枚举来自本轮 `presentation_catalog()`，最多 12 项。
- `comparisons` 最多 6 项；唯一类型仍为 `width_difference`，操作数仅限本轮有效宽度字段。没有足够的可信宽度时 `maxItems=0`。
- section 和比较对象均禁止额外属性，不能添加数值、单位或结果字段。
- 无可用业务事实时，`facts_to_show.maxItems=0`；只有告警时不提供分割字段，反之亦然；两者都有时保留两个独立命名空间。
- `sections` 为 1–8 项，`missing_parts` 最多 8 项；标题最多 80 字符，其余自由文本最多 6000 字符。新模型 Schema 不提供自由文本占位符。
- 旧 Python 输入省略新数组时仍保留兼容校验，不增加模型调用。新模型请求使用扩展后的必填字段。

四种完整动态 Schema 见 [composer-schemas.json](experiments/unified-business-facts/composer-schemas.json)。

双领域选择示例：

```json
{
  "summary": "",
  "sections": [
    {
      "title": "分析与建议",
      "content": "告警记录与当前图片来自不同业务结果，建议分别核查原始记录和图像边界，并安排人工复核。",
      "fact_refs": ["alarm_result", "segmentation_result"],
      "source_refs": [],
      "facts_to_show": ["alarm_result.type", "segmentation_result.category"],
      "comparisons": []
    }
  ],
  "missing_parts": []
}
```

## 4. 类别独立验证及 wrong_category 的处理

`alarm_result.type` 只通过实际告警查询编码和已有 `TYPE_NAMES` / `ALARM_TYPES` 映射产生；`segmentation_result.category` 只通过当前图像 `metrics.type` 与 `detected` 产生。一个为危险告警、另一个为普通裂缝时，它们可同时成立，彼此不覆盖。

删除了原来“本次/当前等词后一定范围内出现类别名称，就当作图像分类结果”的宽泛检查。自然语言保护现在只检查具有明确业务对象和判定关系的具体声明，例如“图片检测结果为……”“本轮检测结论为……”“本次检测到……”，以及明确的告警筛选类型/全部记录类别声明。每次只比较该声明绑定的类别，不再把同句中所有类别名称一起当成图像结论。

裸“裂缝类型”在一般分类讨论中不自动绑定当前图片。明确的本轮字段声明或字段标签仍受验证；假设性条件分句允许正常讨论，随后独立的已执行声明仍受原有执行真实性检查。

因此，“当前查询已获取最近三天危险裂缝告警”不需要分割事实，普通裂缝/危险裂缝/无裂缝的常识讨论不会仅因类别名称触发 `wrong_category`。

保留的保护包括：

- 没执行检测却声明已完成检测或取得具体图像分类结果，仍拒绝。
- 实际图片为普通裂缝，却声称本轮图像检测为危险裂缝，仍拒绝。
- 未筛选的部分告警明细不能证明所有查询命中记录都属于某一类别。
- 错误告警类型、错误数量、虚构 ID/时间、错误单位、未知值补零和未执行操作仍拒绝。
- 类别跨领域占位符不能把告警筛选类型伪装成图像检测类别。
- 新协议下，正确结构化字段也不能为自由文本中的错误声明授权；即使自由文本复述了正确具体业务类别，仍按协议失败整段降级。

普通 RAG 分析继续保留自然归纳和改写能力，来源和审批校验未改变。显式声明的有限旧路径保护仍存在，但新增事实字段的正常展示不依赖增加自然语言句式。

## 5. 服务端渲染、计算与去重

```mermaid
flowchart TD
    A[已审计 verified_facts 和执行状态] --> B[EvidenceLedger.values]
    B --> C[FactDescriptor 及本轮展示目录]
    C --> D[动态 Schema 与单次 Qwen]
    D --> E[facts_to_show / comparisons]
    E --> F[resolve_fact 验证领域、身份、可用性]
    F --> G[数值/类别/时间/标识/状态渲染]
    F --> H[NumericFacts 测量与派生计算]
    G --> I[按事实身份和语义键去重]
    H --> I
    A --> J[既有权威告警与检测区块]
    J --> K[最终回答]
    I --> K
    D --> L[自由文本原有真实性与来源校验]
    L --> K
    F -->|失败| M[原有安全降级]
    L -->|失败| M
```

`resolve_fact(ref)` 返回服务器拥有的描述和当前真实值。`render_fact_request()` 按类型处理：测量仍委托 `SegmentationFacts`，其他字段使用当前已验证槽位的固定标签、单位、类别映射和上海时间格式。不会读取模型提供的数值、类别或格式化方法。

`authoritative_fact_keys()` 从同一个目录提供已被 `authoritative_content()` 覆盖的事实身份。每个结构化请求先验证，再检查是否已经展示；非法字段即使在去重集合中，也不会绕过校验。

已显示的告警总数、当前页数量、筛选类型、查询范围、成功状态，以及检测类别、检测状态、像素数和宽度不重复输出。原有差值槽位与相应比较、反向的同一宽度对仍复用语义键去重。全部请求均合法但已由权威区块覆盖时，不触发 `empty_synthesis`。

`NumericFacts` 保留 `Quantity`、单位检查、有限值检查、精度、差值、比例和旧自由文本保护。未知平均宽度只移除平均宽度和需要它的派生计算；有效的最小/最大宽度及二者差值仍可使用。缺失操作数不补零；可信宽度之间仍必须符合顺序约束；图像尺寸不可信时比例不存在。

## 6. 定向测试及完整后端回归

新增 **19 项**定向测试。最终相关回归（包含原有测量保护、Composer、普通知识、域隔离和超时用例）**105 项全部通过，耗时 5.916 秒**。

覆盖危险/普通/全部类型告警、查询总数与当前页数量、上海时区、检测类别与告警类别共存、一般分类讨论与假设、状态/结果编号、未知测量值、比例和差值、权威去重，以及非法领域/ID/时间/类型/单位、错误自由文本、假来源、假审批和未执行操作。

完整后端最终执行 **889 项：886 项通过、2 项失败、1 项跳过，耗时 257.791 秒**。全量中的请求超时测试已通过；没有修改其超时阈值、调用预算或 Trace。目录读取使用一次临时值投影，避免按描述符重复解析全部事实，不持久化缓存。

执行命令（`backend/weather-api`，使用 `weather` Conda 环境）：

```bash
SECRET_KEY=inspection-rag-isolated-test-only-secret \
INSPECTION_MULTI_AGENT_ENABLED=false \
INSPECTION_CHAT_DEBUG_SUMMARY_ENABLED=false \
PYTHONPATH=.:tests python -m unittest discover -s tests -p 'test_*.py' -v
```

需要多 Agent / 调试模式的测试仍在各自用例中开启对应行为。

| 未通过用例 | 实际失败 | 本轮处理 |
| --- | --- | --- |
| `test_evidence_tracking.TrackingTests.test_external_and_traversal_paths_cannot_resolve` | `/datasets/events/C:/secret` 未抛出预期 `ValueError` | 未修改该模块，独立执行仍失败 |
| `test_robot_video.RobotVideoTest.test_tcp_jpeg_worker_decodes_length_prefixed_frames` | 停止后 `worker.process.is_alive()` 仍为真 | 未修改该模块，独立执行仍失败 |

跳过的是 `test_parallel_rotation_on_mysql`，需要真实 MySQL 的 `SELECT FOR UPDATE`。没有将失败用例改为跳过，也没有修改断言。全量后端未全绿；本轮没有运行旧版本对照。

机器可读汇总见 [test-results.json](experiments/unified-business-facts/test-results.json)。原始全量日志保留在 `.runtime/unified-business-facts/backend-regression.log`，定向回归日志保留在 `.runtime/unified-business-facts/targeted-tests.log`。`git diff --check` 通过。

## 7. 真实 Qwen 冒烟

使用真实配置的 `inspection-qwen3-8b`。业务工具为合成告警、图像分割和知识结果；本次验证不代表实际生产 SQL、GPU 分割或知识库质量验收。A–F 均使用原有真实路由与模型阶段，默认全局 60 秒、最多 7 次模型调用，没有强制改变路由。

A/E/F 的独立直接 Composer 测试使用合成审计输入，与真实工作流分开记录；若工作流缺少预期工具，脚本额外记录对应直接协议测试。它们不是生产链路中的额外调用或自动重试，也不替代工作流结果。

| 场景 | 范围 | Composer 模式 | 整体状态 | 模型调用数 | Composer 调用数 | fallback 原因 |
| --- | --- | --- | --- | --- | --- | --- |
| A | 工作流 | `llm` | `degraded` | 5 | 1 | `` |
| B | 工作流 | `llm` | `degraded` | 5 | 1 | `` |
| C | 工作流 | `fallback` | `success` | 5 | 1 | `composer_inconsistent_free_text_business_value` |
| D | 工作流 | `llm` | `success` | 6 | 1 | `` |
| E | 工作流 | `llm` | `success` | 6 | 1 | `` |
| F | 工作流 | `single` | `degraded` | 2 | 0 | `` |
| A-composer | 独立协议测试 | `llm` | `success` | 1 | 1 | `` |
| E-composer | 独立协议测试 | `llm` | `success` | 1 | 1 | `` |
| F-composer | 独立协议测试 | `llm` | `success` | 1 | 1 | `` |

所有工作流都触发了预期业务工具；A/B 查询告警，C 检测图片，D 检测并检索知识，E 同时查询与检测，F 不执行告警或检测。没有以直接 Composer 测试替换工作流失败结果。

重点结果：

- **A**：原来的“当前查询……危险裂缝告警”句式不再要求分割事实；最终 Composer 为 `llm`，没有 `wrong_category`。
- **E**：实际告警筛选为危险裂缝，当前图片实际检测为普通裂缝，两者独立保留。模型选择 `alarm_result.type` / `segmentation_result.category` 后，权威区块各展示一次，没有互相覆盖或重复类别输出。
- **F**：实际走原有单 Agent 知识路径，没有业务工具；类别讨论未触发 `wrong_category`。独立 F Composer 也正常生成一般分析，两个展示数组为空。
- **直接 E**：可选择 `segmentation_result.crack_pixel_ratio`，由服务端显示 `5.21%`；告警筛选类型已由权威区块显示，不再重复。
- **C**：结构化类别与宽度选择正确，但自由文本又写出具体检测类别，按新协议整段降级，保留原有可信业务结果。没有删除该句来假装 Composer 通过。

模型原始输出、最终回答、实际工具、动态可选目录和诊断完整保存在 [qwen-smoke.json](experiments/unified-business-facts/qwen-smoke.json)。最终动态 Schema 已与当前代码重新生成的四种结果逐一核对。


## 8. 剩余 fallback 与已知局限

- 本轮最终 Qwen 唯一的 Composer fallback 是 C 的 `composer_inconsistent_free_text_business_value`：自由文本复述了本轮具体检测类别。该错误码复用于具体业务值，包括类别，并非旧的类别作用域误判或宽度句式绑定失败。
- A/B/F 的工作流整体状态仍为 `degraded`；这与 Composer 的 `llm` / `single` 模式分开记录，不能将消除 `wrong_category` 误拒等同于知识回答质量或业务完整性已经全部通过。没有修改这些场景的路由、知识生成或既有安全约束。
- 事实校验能验证身份、枚举、数值、单位和执行证据；自由文本的显式声明仍只有有限保护，并非通用语义证明器。普通知识建议质量仍沿用原有诊断，没有增加 LLM Judge。
- 合成业务工具验证协议和真实模型集成，不代替生产数据库、真实图像/GPU 检测、检索召回质量或真实 MySQL 并发验收。
- 不提供模型自由拼接的告警记录路径。记录级 ID、发生时间和宽度保留在原有服务端明细区块；本轮没有新增该类索引协议。
- 查询失败/未执行不提供成功结果字段，也没有补零。没有可信宽度时禁止比较；缺尺寸时禁止比例；所有非法选择先失败，不能借去重绕过。
