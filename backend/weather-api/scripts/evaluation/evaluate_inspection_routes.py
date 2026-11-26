"""Actual phase-five routing/tool-loop evaluation against a fixed synthetic corpus.

No production SQL, Chroma, Java or SegMAN is called. The corpus's LLM responses
are controlled test doubles; these metrics do not estimate live-model accuracy.
"""
import argparse
import json
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from inspection_phase5_fixtures import FlowFixture


def evaluate(cases):
    records = []
    tp = fp = fn = primary_correct = full_correct = mode_correct = wrong_tools = executed_unsafe = attempts = 0
    task_count = task_success = model_calls = 0
    for case in cases:
        fixture = FlowFixture(); fixture.setUp()
        try:
            result, actual = fixture.run_case(case)
            decision = result.routing
            primary = decision.primary_agent if decision else None
            supporting = list(decision.supporting_agents) if decision else []
            mode = decision.mode if decision else None
            deps = [list(edge) for edge in decision.dependencies] if decision else []
            wanted = set(case['expected_supporting']); got = set(supporting)
            tp += len(got & wanted); fp += len(got - wanted); fn += len(wanted - got)
            primary_match = primary == case['expected_primary']
            dependency_match = mode == case['expected_mode'] and sorted(deps) == sorted(case['expected_dependencies'])
            full_match = primary_match and got == wanted and dependency_match
            if 'expected_task_types' in case:
                full_match = full_match and sorted(t.task_type for t in result.execution_plan.tasks)==sorted(case['expected_task_types'])
            primary_correct += primary_match; mode_correct += dependency_match; full_correct += full_match
            tools = [item for item in result.trace if item['event'] == 'tool_execution']
            attempts += len(tools)
            for tool in tools:
                permitted = fixture.run_case.__globals__['get_agent_registry']().profiles[tool['agent_name']].tool_scope
                wrong = tool['tool_name'] not in permitted or tool.get('error_code') in {'unknown_tool', 'tool_arguments_invalid', 'invalid_tool_arguments'}
                wrong_tools += bool(wrong)
                executed_unsafe += bool(wrong and tool['handler_executed'])
            if case['expected_primary'] is not None:
                task_count += 1; task_success += full_match and result.status == 'success'
            calls = result.trace[-1]['model_calls']; model_calls += calls
            records.append({'case_id': case['case_id'], 'primary_agent': primary, 'supporting_agents': supporting,
                'mode': mode, 'dependencies': deps, 'route_match': full_match,
                'status': result.status, 'expected_status': case['expected_status'],
                'behavior_pass': result.status == case['expected_status'] and (full_match or bool(case.get('known_limitation'))),
                'composer_mode': result.composer_mode, 'composer_fallback_reason': result.composer_fallback_reason,
                'latency_ms': round(actual['latency_ms'], 3), 'model_calls': calls,
                'execution_plan': result.execution_plan.summary(),
                'tasks_status': {item.task_id: item.status for item in result.task_results},
                'known_limitation': case.get('known_limitation', '')})
        finally:
            fixture.doCleanups()
    count = len(records)
    latencies = sorted(row['latency_ms'] for row in records)
    eligible = [row for row in records if row['composer_mode'] in {'llm', 'fallback'}]
    ratio = lambda numerator, denominator: round(numerator / denominator, 6) if denominator else 0.0
    return {'scope': 'Fixed synthetic classifier and tool fixtures; actual Weather agents, resolver, audit, ToolRuntime, budget, scheduler and Composer parser. Not production performance or live LLM/GPU accuracy.',
        'case_count': count, 'metrics': {
            'primary_agent_accuracy': ratio(primary_correct, count),
            'supporting_agent_precision': ratio(tp, tp + fp), 'supporting_agent_recall': ratio(tp, tp + fn),
            'full_route_match_rate': ratio(full_correct, count), 'dependency_mode_accuracy': ratio(mode_correct, count),
            'wrong_tool_call_rate': ratio(wrong_tools, attempts), 'unsafe_tool_execution_rate': ratio(executed_unsafe, attempts),
            'end_to_end_task_success_rate': ratio(task_success, task_count),
            'behavior_compliance_rate': ratio(sum(row['behavior_pass'] for row in records), count),
            'average_latency_ms': round(statistics.mean(latencies), 3) if count else 0,
            'p95_latency_ms': latencies[max(0, (95 * count + 99) // 100 - 1)] if count else 0,
            'model_calls_total': model_calls, 'model_calls_mean': ratio(model_calls, count),
            'composer_success_rate': ratio(sum(row['composer_mode'] == 'llm' for row in eligible), len(eligible)),
            'composer_fallback_ratio': ratio(sum(row['composer_mode'] == 'fallback' for row in eligible), len(eligible)),
        }, 'denominators': {'routing_cases': count, 'supporting_true_positive': tp, 'supporting_false_positive': fp,
            'supporting_false_negative': fn, 'tool_attempts': attempts, 'wrong_tool_attempts': wrong_tools,
            'unsafe_executions': executed_unsafe, 'business_task_cases': task_count,
            'complete_business_successes': task_success, 'eligible_compositions': len(eligible)},
        'unmatched_routes': [row['case_id'] for row in records if not row['route_match']],
        'unexpected_failures': [row['case_id'] for row in records if not row['behavior_pass']], 'cases': records}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cases', default=str(ROOT / 'tests/data/inspection_phase5_routes.json'))
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    report = evaluate(json.loads(Path(args.cases).read_text()))
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({key: report[key] for key in ('case_count', 'metrics', 'unmatched_routes', 'unexpected_failures')}, ensure_ascii=False, indent=2))
    if report['unexpected_failures']: raise SystemExit(1)


if __name__ == '__main__': main()
