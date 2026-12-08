# Inspection RAG retrieval fixture

本目录中的资料是为检索评测编写的合成 Fixture，不是 Unitree 官方资料、生产模型说明或已经生效的 SOP。

`cases.json` 包含 20 条问题，其中 17 条具有章节标注，3 条无标注问题不参与 Recall@3 和 MRR。`baseline.json` 记录一次本机真实 BGE 加确定性 Qwen 接口替身的运行结果；它验证检索编排，不代表真实 Qwen 的质量或延迟。

从 `backend/weather-api` 运行：

```bash
PYTHONPATH=. python -m evaluation.runners.archive.rag_synthetic_legacy
```
