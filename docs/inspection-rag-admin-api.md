# Inspection RAG 管理员知识库 API

阶段三步骤六在现有 `inspection_knowledge` Collection 上增加管理员 REST API。接口只复用既有 `DocumentLoader`、`StructuredChunker`、`KnowledgeBase` 和 `InspectionKnowledgeRetriever`，不会在服务启动时扫描文档，也不会调用告警工具或写入聊天历史。

## 认证与路径

统一前缀为 `/api/v1/agent/inspection/knowledge`。所有接口在后端通过现有 `require_admin` 依赖校验 Bearer Token：未登录或 Token 无效返回 401，非管理员返回 403。Swagger 位于 Weather API 的 `/docs`，先调用 `/api/v1/auth/login` 获取管理员 access token，再点击 **Authorize** 填入 `Bearer <token>`。

| 方法 | 路径 | 参数 |
|---|---|---|
| POST | `/documents/upload` | multipart：`file`、`doc_type`；可选 `expected_version`、`document_id`、`document_version`、`knowledge_status`、`allow_import`、`approval_status`、`title` |
| GET | `/documents` | 无 |
| GET | `/documents/{document_id}` | 路径中的稳定文档 ID |
| GET | `/documents/{document_id}/chunks` | `offset` 默认 0；`limit` 默认 50、最大 200 |
| DELETE | `/documents/{document_id}` | 只删除该文档索引；Git 文档原件不删除 |
| POST | `/documents/{document_id}/reindex` | JSON：`expected_version` 可选 |
| POST | `/search` | JSON：`query`，`top_k` 默认 3、最大 5 |
| GET | `/stats` | 不返回服务器持久化绝对路径 |

上传支持 `.md`、`.markdown`、`.txt` 和文本型 `.pdf`。默认上限 10 MiB，可通过 `INSPECTION_RAG_UPLOAD_MAX_BYTES` 调整；后端在逐块读取过程中执行限制，不信任 `Content-Length`。扫描 PDF 不执行 OCR，会返回明确的 422 错误。

## 文档身份、版本与审核

Markdown 可在 YAML 头部声明稳定 `document_id`；TXT/PDF 可通过表单显式提供。未提供时，后端根据 `doc_type` 与规范化原文件名生成稳定 ID，不使用临时文件名。`expected_version` 与当前索引版本不一致返回 409，同一内容重复上传返回 `unchanged`，内容变化会替换旧 Chunk 并清理过期 Chunk。

上传本身不会批准资料。表单默认 `knowledge_status=planned`、`allow_import=false`、`approval_status=未审批`，因此缺少明确审批字段的 TXT/PDF 不会进入正式索引。Markdown 已有 YAML 审核字段继续生效。`knowledge_status=verified` 只表示技术资料已经核实；SOP 的 `approval_status` 仍独立表示业务/安全审批。未审批、待审核或草案 SOP 即使技术内容已核实，也不能表述为已生效的现场安全规程，上传响应会携带 `approval_warning`。

## 私有原件与失败恢复

管理 API 上传的原件保存在 `INSPECTION_RAG_DOCUMENT_ROOT/_admin_uploads`，该目录已被 Git 忽略，且没有挂载到 `/uploads` 或其他静态 URL。服务器不使用客户端文件名拼接存储路径；临时文件、原件、清单和锁均位于受控目录，拒绝路径穿越、绝对路径和符号链接。

新原件通过同文件系统原子替换安装。索引写入或版本检查失败时恢复旧原件和旧清单；KnowledgeBase 继续使用文档级锁、旧索引快照与恢复逻辑。删除时先成功删除目标文档索引，再清理由管理 API 上传且由该文档独占的原件；位于 `docs/knowledge` 的 Git 文档不会由 API 删除。

## Swagger 验收顺序

1. 使用管理员 Token 上传明确批准的测试 Fixture；不要使用生产知识文档做删除测试。
2. 通过文档列表、详情与 Chunk 分页核对 `document_id` 和数量。
3. 调用 `/search`，确认返回真实 `document_id`、`chunk_id`、向量分数与排名。
4. 携带当前 `expected_version` 更新或 reindex；使用旧版本验证 409。
5. 删除测试 Fixture，并确认检索不再命中。
6. 使用普通用户 Token 重试任一接口，确认 403；无 Token 和失效 Token 确认 401。

本 API 不允许客户端指定服务器路径、Collection、Embedding 模型、URL、SQL 或动态执行参数。它不改变现有 Inspection 聊天 `sources` 契约、三轮 Agent 调用、Memory Collection 或前端展示。
