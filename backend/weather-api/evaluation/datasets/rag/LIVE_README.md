# 真实索引评测题集

35 条中文业务问题：Go1 8、裂缝算法/告警 8、SOP 8、跨章节/口语 6、无答案 5。

题目来自已导入的三篇项目资料，不是厂商原版手册或已生效 SOP。`question_spec.json` 先按正文编写问题及期望引用；`--prepare` 只根据正文原句绑定真实 Chunk，从未使用向量 Top-K 作为 Gold。`cases.json` 保存问题、原句、完整证据片段、章节、版本和真实 ID；`index-inventory.json` 保存现有 125 个 Chunk 的完整 ID 清单及内容摘要哈希。

第二遍证据复核：在检索实验前逐题阅读完整证据片段，检查能否支持期望回答。当前 30 道可回答题由同一代理完成第二遍内容核查，标记 `source_reviewed`，尚无独立人工审核；5 道无答案题没有 Gold Chunk。所有 `human_verified=false`，`annotation_review.json` 中人工审核仍 pending。探索性指标仅使用已核对的 30 道题，正式人工 Gold 指标 unavailable；不能称为人工审核基准。无法确定的题应改回 pending 并排除指标。

当前标注给出有限的可支持答案证据集，尚未穷尽不同文档内所有等价相关 Chunk。Recall 的分母为显式标注集合；漏标的等价证据可能使 Hit/MRR 偏低，也可能令 Recall 偏高。需要业务人员扩充/审核后才能发布正式质量结论。正文证据准确不代表其中历史设备信息已重新现场核实。

评测只读既有 Collection；缺库/缺模型即失败。四组使用相同索引哈希和冻结题集，实验结束复查哈希；索引变更则拒绝比较。运行结果存放于 `docs/experiments/inspection-rag/`，不包含凭据。

```bash
cd backend/weather-api
PYTHONPATH=. python -m evaluation.runners.archive.rag_ablation_live
# 单组、重复测量、显式超时覆盖（不改 .env）
PYTHONPATH=. python -m evaluation.runners.archive.rag_ablation_live --groups A C --repeats 3 --timeout 10
```

`--prepare` 会重新生成待审题集和清单，不能在已冻结运行中使用。模型采样沿用服务现有适配器（辅助调用 temperature=0.1），不声称完全确定性。
