# ResponseComposer：结构化事实选择与服务端数值渲染

日期：2026-11-26（Asia/Shanghai）

分支：`feat/inspection-agent-intent`

## 改造结果与边界

Composer 使用 `facts_to_show` 选择已有事实，用 `comparisons` 指定受限的比较请求。业务数值、单位、比较方向和差值均由服务端生成。权威检测指标保持原有渲染，新增展示请求不会再次输出已显示的宽度。

保留单次 Composer Qwen 调用、最多 7 次请求级模型调用和全局 60 秒超时。单 Agent 路径仍使用既有检测报告。未修改 IntentRecognizer、CollaborationResolver、调度、检索 Rewrite/Rerank、KnowledgeAgent 工具逻辑、来源/审批校验、SQL/Redis 架构或离线 Judge。

## 修改文件

| 文件 | 修改 |
| --- | --- |
| `backend/weather-api/app/services/inspection_agent/numeric_facts.py` | 复用 `Quantity` / `SegmentationFacts`，增加展示白名单、事实渲染、比较渲染及语义去重键 |
| `backend/weather-api/app/services/inspection_agent/answer_evidence.py` | 提供本轮可用展示目录，验证/渲染结构化请求；自由文本绑定可显式拒绝业务数值 |
| `backend/weather-api/app/services/inspection_agent/response_composer.py` | 扩展 Schema / Prompt，整合独立服务端数值区块，增加明确的安全降级码 |
| `backend/weather-api/tests/test_inspection_phase5.py` | 将输入断言改为仅包含分析建议、不再包含上游数值比较 |
| `backend/weather-api/tests/test_inspection_structured_facts.py` | 结构化正反向测试、去重、RAG、单 Agent 和调用预算验证 |
| `backend/weather-api/scripts/evaluation/verify_structured_composer.py` | 真实 Qwen A–D 工作流和直接 Composer 冒烟；使用合成业务工具，记录完整回答、模式、原因和调用数 |
| `docs/experiments/response-composer-structured/composer-schema.json` | 从实际本轮 Ledger 生成的完整 JSON Schema 样例 |
| `docs/experiments/response-composer-structured/qwen-smoke.json` | 真实模型调用记录及最终回答 |
| `docs/experiments/response-composer-structured/test-results.json` | 最终测试数量、失败详情及模型调用数汇总 |
| 本报告 | 文件清单、事实链路、协议、渲染、验证及剩余问题 |

## 原有事实链路

1. `orchestrator.py` 在业务结果审计后调用 `ComposerInput.from_audited()`。该入口保留 `OutputContract` 校验和实际工具执行证据。
2. `verified_facts` 中，告警事实使用 `data`（总数、时间范围、类型、当前页明细）；分割事实使用 `metrics`、结果标识和叠加图标识。它们由已成功执行的业务工具产生。
3. `EvidenceLedger.build()` 将它们注册为 `alarm_result`、`segmentation_result`，来源注册为真实 `source_N`。本次没有新增一套测量数据源。
4. `fact_values` 原有槽位包含：
   - 告警：`total`、`start_time`、`end_time`、`returned_count`、`type`。
   - 分割：`min_width`、`max_width`、`avg_width`、`category`、`pixels`。
   - 派生槽位：`width_range_px`、`width_difference_px`、`max_avg_difference_px`、`crack_pixel_ratio`。
5. `SegmentationFacts.derived` 已计算宽度范围、最大减最小、最大减平均及裂缝像素比例，并记录单位与精度。缺少可信宽度或图像尺寸时，不生成对应派生槽位。
6. 发给模型的 `fact_values` 只携带原有键和服务端渲染标记，`verified_derived_facts` 只携带可用字段、单位和精度；数值本体继续存放在原有 Ledger 中。上游回答中会绑定当前业务数值的整段内容不进入分析提示词，避免把已渲染的差值再次交给模型复述。此处筛选的是模型输入，不会清理或修复模型最终输出。
7. `fact_refs` 仍表示已有事实/槽位的证据引用，`source_refs` 仍表示本轮检索来源引用。它们不承担展示计算结果的职责。
8. 权威输出仍由 `authoritative_content()` 调用 `_alarm_content()` / `report_facts()` 生成。Composer 校验完成后，`_sections()` 拼接权威事实、自然语言建议、服务端计算结果、限制和真实来源。失败时返回原有 `base` 回答。

## 新协议与数据流

```mermaid
flowchart TD
    A[已审计工具结果] --> B[ComposerInput.verified_facts]
    B --> C[EvidenceLedger / SegmentationFacts]
    C --> D[原有权威结果渲染]
    C --> E[本轮展示白名单与可用槽位]
    E --> F[单次 Qwen Composer]
    F --> G[facts_to_show / comparisons]
    F --> H[summary / title / content / missing_parts]
    G --> I[字段、类型、单位、执行状态与运算校验]
    I --> J[服务端计算、渲染、语义去重]
    H --> K[原有 EvidenceLedger 与协议校验]
    D --> L[最终回答]
    J --> L
    K --> L
    I -->|拒绝| M[保留 base 的安全降级]
    K -->|拒绝| M
```

请求示例（没有模型提供的业务数值）：

```json
{
  "summary": "",
  "sections": [
    {
      "title": "分析与建议",
      "content": "最大宽度反映标记区域最宽处，平均宽度概括整体水平。建议优先核对较宽区域的分割边界。",
      "fact_refs": ["segmentation_result"],
      "source_refs": [],
      "facts_to_show": ["segmentation_result.max_width", "segmentation_result.avg_width"],
      "comparisons": [
        {
          "type": "width_difference",
          "left": "segmentation_result.max_width",
          "right": "segmentation_result.avg_width"
        }
      ]
    }
  ],
  "missing_parts": []
}
```

完整 Schema 见 [composer-schema.json](experiments/response-composer-structured/composer-schema.json)，由 `composer_json_schema(ledger)` 根据实际可用事实生成：

- 顶层只允许 `summary`、`sections`、`missing_parts`；`sections` 为 1–8 项，`missing_parts` 最多 8 项。
- 新模型请求的 section 必须包含 `title`、`content`、`fact_refs`、`source_refs`、`facts_to_show`、`comparisons`，禁止额外属性。
- `title` 最多 80 字符，其余自由文本最多 6000 字符；新 Schema 不提供自由文本数值占位符。
- `facts_to_show` 最多 12 项，枚举来自本轮已有且可用的测量槽位。
- `comparisons` 最多 6 项；对象只能包含 `type`、`left`、`right`，唯一运算类型是 `width_difference`，操作数只允许本轮可信宽度键。
- 没有可用分割事实或足够的宽度操作数时，对应数组 `maxItems=0`。
- `fact_refs`、`source_refs` 仍使用原有证据集合的动态枚举。
- Python 兼容读取保留旧 section 的处理：两个新字段都省略时按无展示请求处理，并保留原有 Ledger 校验。新模型请求使用扩展后的必填字段；任何新字段出现后，整个回答的自由文本都禁止绑定当前业务数值。

## 服务端渲染与校验

`SegmentationFacts.render_fact_request(ref)` 只接收白名单中的槽位名称，从当前 `metrics` 构造的可信 `Quantity` / `slots()` 读取值，生成固定中文标签和原有展示精度。不会读取模型提供的数值或单位。

展示白名单复用这些已有键：

- `segmentation_result.min_width`、`max_width`、`avg_width`
- `segmentation_result.width_range_px`
- `segmentation_result.width_difference_px`
- `segmentation_result.max_avg_difference_px`
- `segmentation_result.crack_pixel_ratio`

`SegmentationFacts.render_comparison(request)` 验证对象形状、封闭的运算类型、两个不同的宽度字段及实际测量可用性，调用既有 `difference()`。正差输出“高”，负差输出“低”并展示绝对值，原始数值相等时输出“相等”。所有宽度仍为可信 `px`，不会接受模型的换算请求。

例如，最大宽度为 4、平均宽度为 3 时，服务端输出 `最大宽度比平均宽度高 1.00 px。`；交换对象则输出 `平均宽度比最大宽度低 1.00 px。`。

比例直接复用 `SegmentationFacts.ratio`：图像宽高必须是有效正整数、像素数必须在图像总像素范围内且与检测状态一致。有效的 16×12 图像中标记 10 个像素时，显示 `裂缝像素占比：5.21%`。没有尺寸、数据为未知、类型错误或单位错误时，不补零、不生成默认比例。

`EvidenceLedger.render_fact_requests()` 还要求分割执行状态为 `success` / `degraded`。所有请求先验证，再决定是否需要展示。原有权威宽度预置为已显示；跨 section 的同一槽位、同一宽度对、相反方向请求，以及等价的差值槽位与比较请求使用同一去重键。

合法的展示请求即使全部已由权威区块覆盖，也不会被误判为 `empty_synthesis`。无效请求会使整个 Composer 结果降级，不会悄悄忽略非法字段。

## NumericFacts 与自由文本保护

保留 `Quantity`、`SegmentationFacts`、单位检查、有限数值与未知值检查、宽度顺序检查、派生指标、差值、比例和两位小数精度；原有自然语言解析及其正则没有扩展或删除。

结构化数值在服务端直接渲染，不再把生成的比较句交给 `ground()` 重新猜测字段。因此自然语言分析采用不同句式，不会改变结构化数值的计算与校验。

自由文本仍走原有 Ledger。新协议通过 `allow_business_values=False` 禁止其把当前测量、告警数量、ID 或查询日期绑定进自由文本；即使数值正确，也拒绝整段 Composer 结果，避免重复展示。错误数值、来源、审批声明及虚构执行仍由原有校验拒绝。普通建议中的编号和知识表达保留原有规则，不使用“一律删除数字”的后处理。

内部 Agent 名称或工具权限进入多 Agent 的最终建议时，同样整段降级；确定性业务回退也做该检查。单 Agent 通用能力介绍保留既有行为。没有删除错误数字、改写模型声明、忽略未知请求或重新调用模型来使校验通过。

## 验证结果

### 单元与回归

- 新增 15 项结构化测试，覆盖最大/平均/最小宽度选择、正负差值、相等、有效像素比例、跨 section 去重、不同自然语言分析、普通编号、RAG 来源、单 Agent、伪造数字和内部名称等情况。
- 最终相关回归：114 项通过（39.540 秒）。完整后端结果见下方最终记录。
- 未增加数值句式正则测试来迁就模型；保护措施是明确拒绝违反新协议的整段输出。

### 真实 Qwen3-8B 冒烟

使用现有已配置模型 `inspection-qwen3-8b`；所有分类、业务 Agent 和 Composer 模型阶段均真实请求模型服务。业务工具使用合成告警、分割和知识数据，不表示验证了生产 SQL、真实图像分割 GPU 服务或生产知识库检索质量。没有新旧方案对照。

实际使用默认 60 秒超时、最多 7 次模型调用；没有增加生产链路调用或自动重试。额外的 C/D 直接 Composer 用例是独立测试，用于排除路由差异。

| 场景 | 实际 Composer 模式 | 状态 | 全流程模型调用数 | fallback 原因 |
| --- | --- | --- | --- | --- |

| A | `fallback` | `degraded` | 5 | `composer_inconsistent_wrong_category` |
| B | `llm` | `degraded` | 5 | `` |
| C | `llm` | `success` | 6 | `` |
| D | `llm` | `success` | 6 | `` |
| C-composer | `llm` | `success` | 1 | `` |
| D-composer | `llm` | `success` | 1 | `` |

各工作流实际只有一次 Composer 调用；直接 C/D 测试各一次调用。完整模型输出、最终回答、真实来源、各阶段模型记录和诊断见 [qwen-smoke.json](experiments/response-composer-structured/qwen-smoke.json)。

C/D 工作流与直接测试均正常使用结构化比较，无 fallback。最大宽度与平均宽度在服务端权威区块各显示一次，差值由服务端输出一次。D 的直接 Composer 测试携带真实 `source_1`，正常保留知识建议与来源，重复选择的两个宽度不再展示。

本轮冒烟的 C/D 最终业务区块为：

```text
最小宽度：2.00 px
最大宽度：4.00 px
平均宽度：3.00 px
裂缝像素数量：10

最大宽度比平均宽度高 1.00 px。
```

### 剩余 fallback 与限制

- 本轮最终 A 用例出现 `composer_inconsistent_wrong_category`。模型在“当前查询已获取最近三天危险裂缝告警……”中谈论告警分类，被既有 Ledger 的当前检测类别检查拒绝；没有分割事实的告警查询不能被该检查当作图像分类结论。这是保留的自由文本类别校验问题，不是结构化测量计算失败。本轮未扩展该自然语言规则；安全降级保留真实查询范围、总数和当前页明细。
- 新协议故意将自由文本中的当前业务数值（即使正确）、业务数值占位符，以及结构化正确但自由文本错误的混合输出作为失败，拒绝整段 Composer。原因可能为 `composer_inconsistent_free_text_business_value` 或原有更具体的数值/单位错误码。
- 未知事实、非法比较、缺少宽度或图像尺寸、超出数组限制及未实际检测，均保留明确校验失败路径；没有静默忽略或补零。
- 模型仍可能违反协议；本轮为减少复述，不再把测量字面值或已渲染数值句作为分析输入。没有用自动重试、增加模型调用或扩大超时来提高通过率。
- 模型建议的语义完整性仍沿用现有 `unverified` / `model_reported_missing` 诊断，不把事实校验通过等同于建议质量已被证明。实际路由选择和 RAG 是否执行仍由原有模块决定。

### 完整后端最终记录

全量命令（从 `backend/weather-api` 执行，使用 `weather` Conda 环境）：

```bash
SECRET_KEY=inspection-rag-isolated-test-only-secret \
INSPECTION_MULTI_AGENT_ENABLED=false \
INSPECTION_CHAT_DEBUG_SUMMARY_ENABLED=false \
PYTHONPATH=.:tests python -m unittest discover -s tests -p 'test_*.py' -v
```

测试环境明确关闭全局多 Agent 默认开关及调试响应开关；测试需要多 Agent 或调试功能的用例仍自行开启。初次未关闭本地调试开关时，两个幂等重放断言因首次响应含 `debug`、重放不含 `debug` 而失败；在默认的非调试测试条件下已通过，不修改 SQL/Redis 或重放逻辑。

最终完整执行 **870 项，867 项通过，2 项失败，1 项跳过，耗时 263.220 秒**。本次相关回归 114 项全部通过；`git diff --check` 通过。

| 未通过测试 | 实际断言失败 | 处理范围 |
| --- | --- | --- |
| `test_evidence_tracking.TrackingTests.test_external_and_traversal_paths_cannot_resolve` | `/datasets/events/C:/secret` 未抛出预期的 `ValueError` | 未修改路径校验模块；单独执行仍失败，本轮记录并保留 |
| `test_robot_video.RobotVideoTest.test_tcp_jpeg_worker_decodes_length_prefixed_frames` | 调用停止后，`worker.process.is_alive()` 仍为真 | 未修改机器人视频模块；单独执行仍失败，本轮记录并保留 |

跳过项为 `test_parallel_rotation_on_mysql`，原因是 `SELECT FOR UPDATE` 需要真实 MySQL。没有把未通过用例改成跳过，也没有修改其断言。

全量回归未全绿。两项剩余失败位于本轮未改动模块；未做旧代码对照，因此不宣称已通过基线实验证明它们是历史问题。

机器可读结果见 [test-results.json](experiments/response-composer-structured/test-results.json)。完整本地日志保留在 `.runtime/structured-composer/backend-regression.log`；真实 Qwen 最终回答保留在前述 `qwen-smoke.json`。
