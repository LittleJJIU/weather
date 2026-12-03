# 候选评测数据人工审核清单

这些数据集尚未批准用于 Hybrid 或 Live 正式评测。Runner 会拒绝执行标记为
`pending_human_review` 的候选集；Mock smoke 使用独立测试 fixture。

## 待审核数据集

| 数据集 | 样本数 | 主要覆盖 | 审核重点 |
| --- | ---: | --- | --- |
| `single_turn.v1.json` | 4 | 单轮意图、执行、回复 | 意图标签、最终参数、关键事实与评分下限 |
| `multi_turn.v1.json` | 4 | 追问、覆盖、历史隔离 | history/previous_query 是否可信，继承槽位是否准确 |
| `rag.v1.json` | 3 | 真实检索 | 绑定知识库版本后的 gold chunk/document ID 与人工标注依据 |

## 审核步骤

1. 确认样本没有直接复制 Few-shot，且 `few_shot_overlap_reviewed` 已由审核人填写。
2. 核对问题、历史和 `previous_query`，确认不存在跨会话信息或敏感数据。
3. 核对主意图、最终槽位、执行路线、工具名及严格业务参数。
4. RAG 样本必须在固定知识库版本上补齐人工确认的 gold ID；不得由被评测模型生成。
5. 填写标注人、标注依据、知识库/数据版本和审核日期。
6. 审核通过后迁入正式目录并改为 `review_status: approved`；不要原地覆盖历史版本。

## 当前阻塞项

- RAG 候选集尚未绑定稳定的知识库快照，gold ID 为空。
- 全部候选集仍需业务标注人复核期望工具参数和事实断言。
- Few-shot 重叠检查尚未签字确认。
