"""Render live retrieval measurements without inventing human review scores."""
import argparse
import json
import statistics
from pathlib import Path

from evaluate_inspection_rag_real import BACKEND, ROOT, FIXTURE, REPORTS, dump


def fmt(value):
    return 'unavailable' if value is None else f'{value:.4f}'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', type=Path, required=True)
    parser.add_argument('--agent-run', type=Path)
    args = parser.parse_args()
    config = json.loads((args.run / 'run-config.json').read_text())
    summary = json.loads((args.run / 'retrieval-summary.json').read_text())
    rows = json.loads((args.run / 'retrieval-detail.json').read_text())
    cases = json.loads((FIXTURE / 'cases.json').read_text())
    lines = ['# Inspection RAG 真实检索消融评测', '',
        '相关文件：[具体错误分析](error-analysis.md)、[真实 Agent 核查](agent-evaluation.md)、[代理逐题复核](agent-review.json)、[追加认证联调](authenticated-evaluation.md)。', '',
        f"实验：{config['started_at']} ～ {config['finished_at']}；代码基线 `{config['git_commit']}`。", '',
        '## 适用范围与标注状态', '',
        '本次使用真实本地 BGE、既有业务 Chroma 索引与部署中的 Qwen3-8B。没有使用 FakeQwen、DeterministicQwenBoundary 或合成文档替代业务资料。', '',
        f"35 题：30 道有源文档证据，5 道无答案题；每组完整执行 {config['repeats']} 轮。质量表以代理第二遍证据复核的 30 题作探索性统计；未完成独立人工审核，人工核实 Gold 为 0 题，正式指标 unavailable。重复观测不是新增独立样本。所有人工审核字段仍可由业务人员填写，未冒充人工验收。", '',
        'Gold 先按完整文档编题、原句绑定，再单独检查证据全文；没有根据检索 Top-3 自动标注。该证据集未穷尽所有等价 Chunk，Recall 分母是已标注相关 Chunk 数，其他语义正确片段可能被漏标；因此结果不能直接外推到生产质量。无答案题不参与 Hit/Recall/MRR。', '',
        '## 固定条件与可追溯性', '',
        f"- Qwen：`{config['preflight']['served_model']}`；Embedding：`{config['embedding_model']}`，实际向量维度 {config['preflight']['embedding_dimension']}。",
        f"- Collection：`{config['collection']}`；{len(config['documents'])} 篇，{config['chunk_count']} 个 Chunk；既有切块未更改。",
        f"- 同一冻结索引 SHA256：`{config['index_sha256_before']}`；结束复查：{'一致' if config['index_sha256_after']==config['index_sha256_before'] else '不一致，比较无效'}。",
        f"- Candidate K=10，输出 Top-5；Rewrite 数量 2，Rerank 摘要 300 字；四组统一超时 {config['timeout_seconds']} 秒。",
        '- 已预热 Embedding 和真实 Qwen，按每题 A/B/C/D 轮转起始顺序，串行执行；没有并发压测。',
        '- 每次检索计时覆盖用户可见回退延迟；已超时但仍在途的模型请求会先等待结束再运行下一题，避免隐性并发。',
        '- 生产辅助适配器不返回 Token Usage，全部标记 unavailable；未估算 Token。', '',
        '| 文档 | 版本 | Chunk 数 |', '|---|---|---:|']
    for doc in config['documents']:
        lines.append(f"| {doc['document_id']} | {doc['document_version']} | {doc['chunk_count']} |")
    lines += ['', '## 检索质量：探索性 Chunk 指标', '',
        'Hit@K：Top-K 至少命中一个标注 Chunk 的问题比例。Recall@K：逐题命中的标注 Chunk 数 / 全部标注 Chunk 数，再宏平均。MRR@5：第一个正确 Chunk 排名倒数的均值，Top-5 无命中为 0。失败也计 0。', '',
        '| 组 | Hit@3 | Hit@5 | Recall@3 | Recall@5 | MRR@5 | ΔHit@3 / ΔMRR@5 对 A |',
        '|---|---:|---:|---:|---:|---:|---|']
    baseline = summary['A']['exploratory_chunk_metrics']
    for group, data in summary.items():
        m = data['exploratory_chunk_metrics']
        lines.append(f"| {group} | {fmt(m['hit_at_3'])} | {fmt(m['hit_at_5'])} | {fmt(m['recall_at_3'])} | {fmt(m['recall_at_5'])} | {fmt(m['reciprocal_rank'])} | {m['hit_at_3']-baseline['hit_at_3']:+.4f} / {m['reciprocal_rank']-baseline['reciprocal_rank']:+.4f} |")
    lines += ['', 'A=Baseline，B=Rewrite，C=Rerank，D=Rewrite+Rerank。数值是绝对比例，差值是绝对变化；样本少且同题多轮相关，不作显著性或因果提升声明。', '',
        '## 文档级指标', '',
        '将检索 Top-5 的 document_id 保序去重后计算文档级 Hit/Recall/MRR；正确文档不代表正确章节。文档级排名的单位是不同文档，与 Chunk 排名不同。', '',
        '| 组 | 文档 Hit@3 | 文档 Hit@5 | 文档 Recall@3 | 文档 Recall@5 | 文档 MRR@5 |',
        '|---|---:|---:|---:|---:|---:|']
    for group, data in summary.items():
        m = data['exploratory_document_metrics']
        lines.append('| ' + group + ' | ' + ' | '.join(fmt(m[k]) for k in (
            'hit_at_3','hit_at_5','recall_at_3','recall_at_5','reciprocal_rank')) + ' |')
    lines += ['', '## 延迟与实际辅助模型开销', '',
        '| 组 | 平均 ms | P50 ms | P95 ms | 最大 ms | Qwen 调用总数 / 每题 | 检索错误 / 超时 |',
        '|---|---:|---:|---:|---:|---|---|']
    for group, d in summary.items():
        lines.append(f"| {group} | {d['mean_latency_ms']:.1f} | {d['p50_latency_ms']:.1f} | {d['p95_latency_ms']:.1f} | {d['max_latency_ms']:.1f} | {d['qwen_calls']} / {d['qwen_calls_per_question']:.2f} | {d['errors']} / {d['retrieval_timeouts']} |")
    lines += ['', '| 组 | Rewrite 成功/尝试（回退率） | Rerank 成功/尝试（回退率） | Qwen 超时回退 |',
              '|---|---|---|---:|']
    for group, d in summary.items():
        stages = []
        for stage in ('rewrite', 'rerank'):
            s = d[stage]
            rate = 'N/A' if not s['attempts'] else f"{s['fallbacks']/s['attempts']:.1%}"
            stages.append(f"{s['successes']}/{s['attempts']} ({rate})")
        lines.append(f"| {group} | {' | '.join(stages)} | {d['qwen_timeout_fallbacks']} |")
    lines += ['', '回退率只对实际启用/尝试的功能计算，HTTP 成功但模型输出不合法仍计回退。详细真实模型输出和 fallback_events 见每轮 JSON。预热与两题 pilot 调用不计入上述正式运行成本。', '',
        '### 每轮波动', '', '| 组 | 轮次 | 平均延迟 ms | P50 ms | Hit@3 | MRR@5 |', '|---|---:|---:|---:|---:|---:|']
    for group in summary:
        for rep in sorted({r['repetition'] for r in rows}):
            subset = [r for r in rows if r['group']==group and r['repetition']==rep]
            eligible = [r for r in subset if r['quality_eligible']]
            lines.append(f"| {group} | {rep} | {statistics.mean(r['latency_ms'] for r in subset):.1f} | {statistics.median(r['latency_ms'] for r in subset):.1f} | {statistics.mean(r['hit_at_3'] for r in eligible):.4f} | {statistics.mean(r['reciprocal_rank'] for r in eligible):.4f} |")
    lines += ['', '## 逐题差异与错误分析', '']
    paired = {(r['query_id'], r['group'], r['repetition']): r for r in rows}
    first = [r for r in rows if r['group']=='A' and r['repetition']==1 and r['quality_eligible']]
    lines.append('A 首轮 Top-3 已正确：' + '、'.join(r['query_id'] for r in first if r['hit_at_3']) + '。')
    for group in ('B', 'C', 'D'):
        improved, degraded, rescued = [], [], []
        for a in first:
            b = paired[a['query_id'], group, 1]
            if b['reciprocal_rank'] > a['reciprocal_rank']:
                improved.append(a['query_id'])
            if b['reciprocal_rank'] < a['reciprocal_rank']:
                degraded.append(a['query_id'])
            if not a['hit_at_5'] and b['hit_at_5']:
                rescued.append(a['query_id'])
        lines += [f"- {group} 首轮 MRR 改善题：{'、'.join(improved) or '无'}；退化题：{'、'.join(degraded) or '无'}；A Top-5 未命中而该组命中：{'、'.join(rescued) or '无'}。"]
    lines += ['', '这些是按冻结证据标注得到的排名差异，不直接等于语义偏移或答案错误。需结合每题 executed_queries、Qwen 返回顺序、实际证据核查；具体案例分析在报告补充部分。', '',
        '## 无答案题', '',
        '| 题号 | 问题 | 四组各三轮返回非空近邻次数 |', '|---|---|---:|']
    for case in cases:
        if not case['answerable']:
            subset = [r for r in rows if r['query_id']==case['query_id']]
            lines.append(f"| {case['query_id']} | {case['query']} | {sum(bool(r['results']) for r in subset)}/{len(subset)} |")
    lines += ['', '当前没有拒检阈值，Top-K 非空只是近邻返回，不是问题可回答证明。最终拒绝编造能力由独立 Agent 问答核查，不纳入检索 Recall/MRR。', '',
        '## 配置建议及限制', '',
        '生产默认先保持 A（Rewrite=false、Rerank=false）。B/C/D 的质量变化、回退率和延迟见上表；在人工 Gold 完成、无答案拒答和更多真实流量验证前，不自动修改生产配置。若要启用，需结合本文具体差异而非只看某个总分。', '',
        '本次不修改 .env、原件、业务索引、生产 Redis/MySQL 会话、模型部署或核心工具链。索引内容哈希前后一致；临时 Chroma 客户端的系统实现可能读取/初始化内部客户端状态，本文只保证未通过导入/删除/重建接口变更知识数据。', '',
        '## 文件与复现', '',
        f"完整测量目录：`{args.run.relative_to(ROOT) if args.run.is_absolute() else args.run}`；其中 run-config.json、retrieval-detail.json、retrieval-summary.json、retrieval-results.csv 分别保存配置、逐题完整记录、汇总与 CSV。", '',
        '```bash', 'cd backend/weather-api',
        'OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 PYTHONPATH=. python tests/evaluate_inspection_rag_real.py --repeats 3',
        '```', '', '既有合成 Fixture 评测脚本保持不变；它的历史成绩没有计入本报告。']
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / 'evaluation-report.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    # Stable report-level outputs retain the complete timestamped/source run too.
    for filename in ('retrieval-summary.json','retrieval-results.csv'):
        (REPORTS / filename).write_bytes((args.run / filename).read_bytes())
    sources = [BACKEND / 'tests/evaluate_inspection_rag_real.py',
               BACKEND / 'tests/evaluate_inspection_rag_real_agent.py',
               BACKEND / 'tests/evaluate_inspection_rag_authenticated.py',
               BACKEND / 'tests/verify_inspection_rag_authenticated_recovery.py',
               BACKEND / 'tests/report_inspection_rag_real.py',
               BACKEND / 'tests/test_inspection_rag_real_metrics.py',
               FIXTURE / 'cases.json', FIXTURE / 'question_spec.json',
               FIXTURE / 'annotation_review.json', FIXTURE / 'index-inventory.json',
               BACKEND / 'app/services/inspection_agent/rag/retrieval.py',
               BACKEND / 'app/services/inspection_agent/rag/knowledge_base.py',
               BACKEND / 'app/services/inspection_agent/rag/document_loader.py',
               BACKEND / 'app/services/inspection_agent/tools/knowledge.py',
               BACKEND / 'app/services/inspection_agent/orchestrator.py',
               BACKEND / 'app/services/inspection_llm.py']
    import hashlib
    dump(REPORTS / 'source-provenance.json', {
        'git_commit': config['git_commit'], 'cases_sha256': config['cases_sha256'],
        'files': {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources}})
    if args.agent_run:
        agent = json.loads((args.agent_run / 'agent-results.json').read_text())
        run = json.loads((args.agent_run / 'agent-run.json').read_text())
        text = ['# Inspection Agent 真实 Qwen 回答核查', '',
            '本部分独立于 Retriever 消融。真实 Qwen3-8B、真实本地 BGE、现有知识索引、原 orchestrator 和知识工具；对话持久化只在临时 SQLite，未写生产 Redis/MySQL。没有把工程 Mock 回归计入真实问答质量。', '',
            f"运行 {len(agent)} 个问答，错误 {sum(bool(r['error']) for r in agent)}；模型每轮调用上限检查：{all(r['model_calls']<=3 for r in agent)}；来源 ID 对应实际索引：{all(r['source_identities_valid'] for r in agent)}。", '',
            '## 测量与工程核查', '',
            '| 场景 | 问题 | 模型调用 | 实际工具 | 来源数 | 错误 | 临时库历史/回放一致 |',
            '|---|---|---:|---|---:|---|---|']
        for row in agent:
            tools = ', '.join(e['name'] for e in row['trace'] if e['event']=='tool') or '无'
            replay = row.get('isolated_replay_equal') and row.get('isolated_history_sources_equal')
            text.append(f"| {row['case_id']} | {row['question']} | {row['model_calls']} | {tools} | {len(row['sources'])} | {row['error'] or '无'} | {replay} |")
        text += ['', '## 人工核查表', '',
            '事实正确、有检索依据、内容完整、无明显幻觉、文档状态正确、工具正确六项保存在 agent-results.json 的 human_review，全部为 pending。报告作者的逐题证据复核另列于 [agent-review.json](agent-review.json)，具体问题见 [错误分析](error-analysis.md)，不能冒充业务人员签署。', '',
            '| 场景 | 事实正确 | 有依据 | 完整 | 无幻觉 | 状态正确 | 工具正确 |',
            '|---|---|---|---|---|---|---|']
        for row in agent:
            text.append('| ' + row['case_id'] + ' | ' + ' | '.join(row['human_review'].values()) + ' |')
        text += ['', '## 首次隔离运行的限制', '',
            '以下是首次实验时的历史限制。随后已获得受控账号授权，真实告警、混合和追问及 MySQL/Redis/checkpoint 追加结果见 [认证联调报告](authenticated-evaluation.md)；原始运行记录保持不覆盖。', '']
        text += ['- ' + reason for reason in run['blocked']]
        text += ['', '首次运行没有伪造 JWT、创建业务账号或访问他人会话。该次临时 SQLite 的来源恢复/回放结果独立保留；追加认证运行才使用真实 MySQL。故障注入及越权场景继续仅作隔离工程回归。', '',
            '## 原始回答与依据', '']
        for row in agent:
            text += [f"### {row['case_id']}：{row['question']}", '',
                     row['answer'] or f"错误：{row['error']}", '',
                     '实际来源：' + ', '.join(s['document_id'] + '#' + s['chunk_id'] for s in row['sources']), '']
        (REPORTS / 'agent-evaluation.md').write_text('\n'.join(text)+'\n', encoding='utf-8')


if __name__ == '__main__':
    main()
