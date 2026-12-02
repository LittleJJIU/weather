"""Fixed audited synthetic inputs; mock or real Qwen Composer, no live business tools.

PYTHONPATH=. python -m evaluation.runners.composer_compact --output FILE
--live makes exactly one real Composer call; --baseline-file loads the prior composer.
"""
import argparse
import importlib.util
import json
import sys
from pathlib import Path
from unittest.mock import Mock


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--baseline-file', type=Path)
    parser.add_argument('--live', action='store_true')
    args = parser.parse_args()
    from dotenv import load_dotenv
    load_dotenv('.env')
    from app.services.inspection_agent import response_composer as composer
    from app.services.inspection_agent.chat_debug import build_debug_summary
    from app.services.inspection_agent.request_control import RequestControl, OrchestrationLimits
    from tests.fixtures.composer_compact_fixtures import inputs, QUESTION
    from tests.unit.test_inspection_composer_compact import response
    if args.baseline_file:
        name = 'app.services.inspection_agent._baseline_composer'
        spec = importlib.util.spec_from_file_location(name, args.baseline_file)
        composer = importlib.util.module_from_spec(spec)
        sys.modules[name] = composer
        spec.loader.exec_module(composer)
    data, original = inputs()
    base = composer.deterministic_compose(original.routing, data.agent_results, QUESTION)
    cases = []
    for variant in (['qwen'] if args.live else ['llm', 'json', 'quota', 'timeout', 'evidence']):
        control = RequestControl(OrchestrationLimits())
        if args.live:
            complete = None
        else:
            value = response('共999条危险裂缝告警。') if variant == 'evidence' else response()
            if variant == 'json': value = {'content':'invalid JSON'}
            complete = Mock(return_value=(value, 'mock'), side_effect=TimeoutError('synthetic timeout') if variant=='timeout' else None)
            if variant == 'quota':
                for _ in range(control.limits.max_model_calls): control.reserve_model()
        before = control.model_calls
        result = composer.ResponseComposer(complete).compose(data, base, control)
        debug = None if args.baseline_file else build_debug_summary(result).dict()
        cases.append({'question':QUESTION, 'variant':variant, 'mode':result.composer_mode,
            'reason':result.composer_fallback_reason, 'status':result.status, 'model':result.model,
            'answer':result.content, 'length':len(result.content), 'sources':result.sources,
            'composer_model_calls':control.model_calls-before, 'debug':debug})
        print(json.dumps({k:cases[-1][k] for k in ('variant','mode','reason','length','composer_model_calls')}, ensure_ascii=False), flush=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({'baseline':bool(args.baseline_file),
        'scope':'Real Qwen Composer with fixed synthetic audited evidence' if args.live else 'Mock Composer with fixed synthetic audited evidence',
        'cases':cases}, ensure_ascii=False, indent=2))

if __name__ == '__main__': main()
