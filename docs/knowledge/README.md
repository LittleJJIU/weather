# Inspection RAG 知识文档

本目录只保存经过人工选择的巡检业务资料，不会由程序递归导入 `docs/` 下的其他文件，也不会接收聊天记录、会话摘要或用户画像。

第一版目录：

- `robot/`：Go1 EDU 使用与排障资料；
- `crack/`：裂缝识别、字段和系统边界说明；
- `sop/`：机器狗巡检流程。未审批的 SOP 只能标记为 `planned`。

## 可信状态

- `verified`：已有可复核来源，并经资料负责人确认；
- `experimental`：实验结论或尚未完成现场验证的能力；
- `planned`：设计、草案、待补充模板或尚未实现的内容。

未声明状态的文档按 `planned` 处理。正式知识库导入必须同时满足：

```yaml
knowledge_status: verified
allow_import: true
```

`allow_import` 只能由资料审核流程明确添加。代码存在、模拟测试通过、历史盘点记录或厂家通用资料均不能自动推导出现场能力已经验证。

建议文档头部使用以下元数据：

```yaml
---
id: kb-example
title: 示例标题
doc_type: robot # robot / crack / sop
version: "1.0"
knowledge_status: planned
allow_import: false
source_type: project-draft
---
```

文档不得包含账号、密码、Token、设备 SN 或其他凭据。缺少证据的硬件参数、模型性能和操作步骤应写为待补充模板，不得伪装成正式知识。

## 本地导入

知识文件不会在服务启动时自动扫描。管理员需从 `backend/weather-api` 显式执行：

```bash
PYTHONPATH=. python scripts/admin/import_inspection_knowledge.py \
  --directory ../../docs/knowledge --dry-run
```

去掉 `--dry-run` 前，文档必须通过上述审批字段，并启用 `INSPECTION_RAG_ENABLED`。原始资料保存在本目录；生成向量保存在被 Git 忽略的 `backend/weather-api/data/inspection-chroma` 中，两者不混放。`README.md` 等目录控制文件不会作为业务知识导入。
