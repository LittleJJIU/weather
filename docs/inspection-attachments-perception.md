# Inspection 4.4 / 4.5：私有附件与 SegMAN-S

阶段 4.4 的附件管理与解析不依赖视觉模型。阶段 4.5 只封装现有 SegMAN-S Flask 服务，
没有复制模型加载、预处理、分割算法，也没有修改机器狗巡检页面、原图片/视频上传或视频进度逻辑。

## 部署准备

先检查并创建新增的 Inspection 表。迁移复用原迁移工具，不删除已有会话或业务数据：

```bash
cd backend/weather-api
python scripts/admin/migrate_inspection_conversations.py --sql
python scripts/admin/migrate_inspection_conversations.py --apply
python scripts/admin/migrate_inspection_conversations.py
```

新增表：`inspection_attachments`、`inspection_turn_attachments`、
`inspection_perception_results`、`inspection_alarm_writes`。文件与 turn 永久关联，
消息通过原 turn 关联恢复原始附件与生成结果图，不能依赖浏览器记录。
新表使用 InnoDB、外键及唯一约束；请求 ID 与服务器文件 ID 使用原二进制标识约定。
本次未对生产数据库执行迁移。

服务端配置：

```dotenv
INSPECTION_MULTI_AGENT_ENABLED=false
INSPECTION_SEGMAN_BASE_URL=http://127.0.0.1:5001
INSPECTION_ALARM_WRITE_ALLOWED_ROLES=admin
# 可选：独立的私有持久磁盘路径；不得配置为公开 static/uploads 目录。
# INSPECTION_ATTACHMENT_ROOT=/private/persistent/inspection-attachments
```

新路由继续默认关闭。文本附件可走兼容聊天入口；图片/视频附件请求在旧路径明确返回
`perception_routing_disabled`，不会假装做过视觉分析。
验证部署依赖后显式设置 `INSPECTION_MULTI_AGENT_ENABLED=true` 并重新加载 Weather API，才启用 PerceptionAgent。
SegMAN 服务使用其现有部署和 GPU 环境，不新增模型服务。

## 附件接口与生命周期

所有接口都要求 Weather Bearer 身份。文件保存在私有目录的随机服务器文件名下，
不使用浏览器传入的路径，文件名只保留安全叶名称用于显示，文件名/文本永远是非可信数据。

| 接口 | 行为 |
| --- | --- |
| `POST /api/v1/agent/inspection/attachments?conversationId=...` | 原始字节流；`X-File-Name` 为 URL 编码文件名；鉴权先于读流 |
| `GET .../attachments?conversationId=...` | 恢复当前会话尚未发送的上传草稿 |
| `GET .../attachments/{id}/content` | 校验归属、有效期、路径和 SHA-256 后下载/预览 |
| `GET .../attachments/{id}/preview?query=...` | 有界局部文本/表格片段，不执行文件内容 |
| `DELETE .../attachments/{id}` | SQL 先写删除标记，再清理内容；保留历史关联 |
| `POST .../chat` | 新增 `attachmentIds`，最多3个；只能使用当前用户、当前会话的有效附件 |

附件上传采用 Traffic 既有的鉴权后流式上传思路，直接复用 Traffic 的有界图片验证与
FFmpeg 视频校验函数；不复制 Traffic MediaStore 或业务 Agent。
每文件图片/文档最多20MB，视频100MB；每用户最多100个有效文件、合计200MB；
最多两个同时进行的上传解析。用户配额在发布前以 SQL 用户锁重新检查，不跨流式等待持有 SQL 锁。
上传和校验失败清理临时文件；不接受空文件、假格式、路径穿越或符号链接。

上传未发送文件24小时过期，成功关联 turn 后不依赖 TTL 自动删除。
过期未提交文件在后续该用户上传时清理；删除会话时保留附件 SQL tombstone 并清理文件内容。
文件缺失、哈希变化、已删除、已过期或会话被删除均不可再读取或分析。

`clientRequestId` 指纹加入排序去重后的附件 ID 集合；换顺序/重复 ID 表示同一请求，
相同请求 ID 更换附件报409。文本无附件请求保持原指纹，兼容既有幂等回放。
浏览器恢复失败请求时保留原附件 ID；未知结果继续使用同一请求 ID，明确失败后才允许重新执行。

## 文件类型与局部检索

| 类型 | 实际验证与提取 |
| --- | --- |
| JPG/JPEG、PNG、WEBP | Pillow真实格式、单帧、24M像素上限；EXIF方向规范化并去除元数据，保留规范化尺寸 |
| PDF | 已有 pypdf；拒绝加密，最多200页；不执行脚本，不提供OCR |
| TXT、MD、JSON、CSV | UTF-8；拒绝NUL、非法JSON、非有限JSON数字；JSON深度32；CSV最多5000行/100列 |
| DOCX、XLSX | 标准库 ZIP/XML；校验 OOXML 类型，拒绝宏、嵌入对象、外部关系、DTD/实体与压缩炸弹；不求值公式，只读缓存值 |
| MP4、MOV、M4V、WEBM | 签名与复用 FFmpeg 的真实视频检查，最多180秒；聊天阶段只存储/关联/预览 |

文档解析运行在可丢弃子进程，CPU10秒、地址空间768MB、父进程15秒超时；
ZIP最多1000条目、总展开40MB、单条目8MB、压缩比上限200。
文本最多240000字符，按1200字符块/1000步长切分、最多240块；
只向聊天上下文注入最多3个局部片段、合计最多3600字符，再经过原 TokenBudgetManager；优先为每个所选文档保留一个片段。
预览最多6个片段，也是有界数据而非无限全文。大文件或资源超限明确拒绝/标记截断，不静默声称读过全文。

片段只来自显式选择的本轮文件，重用历史文件可在预览中选择“用于下一条消息”，仍由服务端重新鉴权。
文件不会自动进入全局 Chroma RAG。为避免文件内容通过回答摘要扩散，含附件会话也不进入
跨会话 Chroma 归档/自动画像；本会话 SQL 和工作记忆仍然保留，其他纯文本会话的 TTL、归档和命名保持原行为。

## PerceptionAgent 和分割工具

`SegmentationClient` 只访问服务器配置的固定 origin，调用已有 `POST /upload_image`，
禁止 URL 路径/凭据/查询串、HTTP重定向与系统代理。LLM 只能提供当前消息授权的附件 ID，不能选择 URL 或文件路径。

`segment_crack_image`：

1. 从服务器传入的 `AttachmentAccess` 验证用户、会话、processing turn 和本轮附件范围。
2. 从私有文件读取已校验图片，发送到已有 SegMAN 服务。
3. 检查类型、有限且有序的像素宽度、像素数量与检测状态一致性、PNG叠加图格式/尺寸。
4. 保存叠加图与 SQL 结果记录，再返回有界的 metrics、结果 ID 和受鉴权引用。

完整 Base64 只在 SegMAN 协议客户端内解码，绝不放进工具结果或 LLM 文本上下文。
结果图通过附件接口访问，结果元数据通过 `GET .../perception-results/{resultId}` 获取。

PerceptionAgent 只有该只读分析工具，复用原执行器、三轮模型限制、ToolRuntime超时/熔断/审计。
默认 TTL=0，现有缓存边界只允许知识工具缓存。请求截止时间通过上下文传入工具工作线程，
超时/已结束的请求不能再发布分割结果。不会重置现有熔断状态。

Qwen接收本轮真实结构化结果再回答；协调器固定显示实际度量，模型不能改写像素数或单位。
结果说明包括类型、最大/最小/平均宽度、裂缝像素数、单图自动估计的适用限制，
不把像素数当裂缝条数、不推断结构安全、无标定不换算毫米。
SegMAN不可用或结果无效时明确失败，不允许从文件名、旧会话或模型文字猜测检测结论。

RoutingDecision 接收服务器附件元数据，客户端不能直接指定 Agent。支持单个 PerceptionAgent、
PerceptionAgent + KnowledgeAgent（处置建议依赖真实分割时顺序执行）、
PerceptionAgent + InspectionAgent（分别获取图像与实时告警证据）。
一次最多两个业务子任务；三领域请求保留必要的告警/视觉任务，明确标记未执行的知识部分。
没有图片的视觉请求要求补充，第一版多图要求拆分；视频不接入新的聊天推理，原 `/upload_video` 与进度轮询完整保留。

## 独立的告警确认写入

普通图片分析绝不写 Java 告警库。保存流程不注册为模型工具，只能由用户在结果图预览中明确操作：

1. `POST .../perception-results/{id}/alarm/prepare`，带 `clientRequestId`；检查当前用户写权限与结果归属。
2. 用户确认创建真实告警，再调用 `/alarm/confirm`，带同一请求 ID、短期确认令牌和严格的 `confirmed=true`。
3. SQL 原子转换 prepared → processing 并提交后，才以当前用户 Bearer 调用 Java `POST /api/save_segmented_image`。

确认有效期5分钟，原图/结果图均需仍可用；无裂缝不能创建告警。默认只允许admin，前后两步都重新鉴权。
同一结果只能有一个写入日志，同一请求 ID 换结果报冲突。成功请求重复确认只回放结果；刷新后再次保存同一结果也不会重复写入。

Java现有接口没有远端幂等键，不能承诺网络故障下的跨系统 exactly-once。
本地持久日志提供至多一次自动发送：超时、断连或结果不明确保存为 uncertain，崩溃后processing也保持未决，
禁止自动重发或到期重置，必须人工核对Java实际记录。没有把旧前端的自动同步流程照搬为LLM写工具。

## 验证与真实 GPU 联调

```bash
cd backend/weather-api
PYTHONPATH=.:tests python -m unittest test_inspection_attachments test_inspection_perception -v
PYTHONPATH=. python -m unittest discover -s tests -p 'test_inspection*.py'
PYTHONPATH=. python -m unittest discover -s tests -p 'test_agent*.py'
cd ../../frontend
node --test tests/inspection-attachments.test.cjs tests/inspection-server.test.cjs tests/traffic-agent.test.cjs tests/alarm-contract.test.cjs
node tests/inspection-attachments-browser.cjs
npm run build
```

分割测试使用 Mock SegMAN 的真实接口合同与隔离SQL/ToolRuntime，**Mock通过不代表真实GPU推理成功**。
浏览器测试运行真实Chromium/Vue，但网络数据明确使用隔离HTTP fixture，未写生产数据。

真实联调先按 `algorithms/crack-segmentation/segman/README.md` 启动/检查现有GPU服务，
准备已迁移、启用新路由并配置固定SegMAN origin的 Weather API，再执行：

```bash
cd backend/weather-api
# 通过私密环境配置 INSPECTION_TEST_BEARER_TOKEN（有效 Weather Bearer），不放进命令参数。
PYTHONPATH=. python scripts/maintenance/verify_inspection_segman.py \
  --api http://127.0.0.1:8002 --segman http://127.0.0.1:5001 --image /path/to/real-crack.jpg
```

脚本先验证同一 SegMAN 服务的 CUDA health，再实际上传 → 聊天 → 读取持久结果/受保护PNG；只有取得真实结果才输出 `REAL_SEGMAN_SUCCESS`，
失败不会伪装成功。不调用告警保存接口；会留下当前用户的联调会话供核对，可自行删除。
本次未启动/重部署GPU服务，未运行该真实推理命令。

### 本次验证结果

- Inspection 全量：415项通过，188.568秒，包含25项新增附件/视觉测试。
- 最新局部检索调整后：附件11项再次通过，15.747秒；中文双字词元与英文查询均验证。
- 原 Traffic 后端：45项通过，3.697秒。
- 前端 Inspection/Traffic/告警合同/附件状态：54项通过，包含5项新增附件状态测试。
- 真实 Chromium：上传失败重试、删除、预览转义、草稿刷新、发送及服务端历史fixture恢复通过。
- Vite生产构建通过；保留项目已有的大分包提示，没有为此重构无关业务。
- MySQL建表SQL成功生成（只读编译），生产迁移未执行。
- 现有真实Qwen + 隔离SQL/文件 + 禁用RAG：上传CSV后正确回答“设备A的温度是42”，sources为空。
  记录见 [inspection-private-file-qwen-probe.json](experiments/inspection-private-file-qwen-probe.json)。
- SegMAN相关测试为Mock合同与集成验证，**真实GPU推理尚未验证**。

### 裂缝报告与聊天内图片对照

分割回复的检测结论、裂缝类型、两位小数的 px 宽度及整数像素数量，由服务端根据本轮已独立审计的 metrics 生成。未检出使用独立模板，不输出不适用的宽度分析。Qwen3-8B 是文本模型，不声称观察过图片。

PerceptionAgent 的最终解释使用严格 JSON：`analysis`、`recommendations`、`limitations` 为非空字符串数组。模型从各自的受控语句库选择、排序和组合解释，默认约 200～400 字，可按详细报告要求增加语句。服务端逐句校验，拒绝额外字段、重复键、自由改写、编造测量值或视觉结论；异常输出整体回退到安全报告。此处刻意限制解释自由度，避免用数字正则漏过汉字数字或无数值的虚假安全结论。不新增模型调用或工具执行。

派生图片通过助手消息显示缩略图；原图引用从同一用户的持久化分割结果关联恢复，兼容旧结果，无需迁移。图片仍通过 Bearer 鉴权的附件接口获取为 Blob，文件路径不公开；组件处理加载失败重试、删除状态、会话切换、鉴权会话变化和卸载时的取消与 Blob URL 释放。点击图片复用现有预览弹窗。

回归命令（在各自 backend/weather-api 与 frontend 目录运行）：

```bash
INSPECTION_MULTI_AGENT_ENABLED=false PYTHONPATH=.:tests python -m unittest test_inspection_perception_report test_inspection_perception test_inspection_attachments test_inspection_multi_agent test_inspection_business_agents
node --test tests/inspection-attachments.test.cjs tests/inspection-server.test.cjs tests/traffic-agent.test.cjs
node tests/inspection-result-images-browser.cjs
```

以上 SegMAN 返回使用 Mock，浏览器使用隔离 HTTP 数据，不能视为真实 GPU 模型推理成功。

本次验证：后端相关回归 82 项通过（33.205 秒），前端单元回归 51 项通过；新增图片对照 Chromium 测试与原附件 Chromium 测试均通过。最终 Vite 构建通过（16.25 秒，仅保留已有的大分包警告）。解释解析器补充超长和深层 JSON 防护后，报告单元测试 4 项再次通过。

### 多轮任务延续

IntentRecognizer 接收最近服务端对话与上一轮审计任务摘要（Agent、任务类型、成功工具名称、完成状态），由 Qwen 判断 `context_relation` 为 standalone / continuation / uncertain。该字段只用于模型分类合同，不改变公开 IntentResult 的六个字段。分类输入仅传当前授权附件的类型、MIME 与大小，不传文件名、附件 ID、历史图片或完整工具结果；具体附件 ID 只在业务执行阶段提供。

RoutingDecision 接受模型识别的 perception_query，不再要求本轮文字包含检测、分割或裂缝等正向关键词。服务端仍验证当前单张可用原图与操作冲突，ToolRuntime/AttachmentAccess 只允许处理本轮授权集合。当前明确的新意图不会被历史任务覆盖。unknown 仅在模型明确声明 continuation、置信度足够、存在唯一成功同类任务且本轮附件类型匹配时有限恢复；uncertain、缺少任务、多任务歧义、失败任务或附件冲突继续澄清，不新增省略词正则表。

任务摘要作为私有字段与现有 SQL turn 回执原子提交，不新增记忆系统或表，不改变 Redis TTL。公开返回、SQL 幂等重放和 Redis 回执不携带此私有字段；每次仅在服务端 context_loader 内读取当前用户、当前会话的上一终态任务。Redis 丢失仍能恢复；上一终态失败不继承更早成功任务。更新前的旧会话可从当前会话最近完成轮次的真实 InspectionPerceptionResult 恢复分割任务，不相信历史助手自称成功或仅有上传记录。

新增 `tests/test_inspection_task_continuation.py` 覆盖图片/PDF 延续、原理咨询切换、模糊澄清、受限 unknown 恢复、当前附件与旧 ID 隔离、跨会话/跨用户、Redis 丢失和旧分割记录恢复。真实既有 Qwen3-8B 分类记录见 `docs/experiments/inspection-task-continuation-qwen.json`；该记录使用合成服务端上下文，证明分类调用成功，不代表 GPU 推理联调。

多轮变更验证记录：Inspection 全量 434 项通过（200.905 秒）；补充旧会话 SQL 证据恢复及最终执行校验后，定向 114 项通过（78.079 秒），最终意图/路由/多轮复查 43 项通过（10.430 秒）。真实 Qwen 四个样例全部通过，SegMAN 工具链测试使用 Mock，本次未重新开展 GPU 推理联调。测试注入 Redis、RAG、自动命名等故障时的日志属于回归预期，不改变相应系统实现。
