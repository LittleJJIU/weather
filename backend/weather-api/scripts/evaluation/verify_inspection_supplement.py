"""Optional real Qwen smoke checks: isolated SQL/files, no live alarm/GPU/Java writes.
Run with PYTHONPATH=.:tests python scripts/evaluation/verify_inspection_supplement.py --output FILE
"""
import argparse
import json
import time
from unittest.mock import patch
from app.api.v1 import inspection_agent as api
from app.services.inspection_agent import orchestrator
import test_inspection_perception as fixtures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    fixture = fixtures.PerceptionApiTest(); fixture.setUp()
    records, outcomes = [], []
    original = orchestrator.AgentOrchestrator
    class Observed(original):
        def run(self, *args, **kwargs):
            value = super().run(*args, **kwargs); outcomes.append(value); return value
    try:
        with patch.object(api, 'routing_enabled', return_value=True), patch.object(api, 'AgentOrchestrator', side_effect=Observed):
            for index, message in enumerate(('你好', '你是谁？', '你能做什么？', '谢谢', '今天有点累')):
                cid = fixture.fixture.create(user='admin')
                start = time.monotonic()
                response = fixture.fixture.chat(cid, user='admin', message=message, request_id='supplement-' + str(index))
                value = outcomes[-1]
                tools = [item for item in value.trace if item['event'] == 'tool_execution']
                record = {'message': message, 'http_status': response.status_code, 'status': value.status,
                    'agents': list(value.routing.agent_names) if value.routing else [], 'tool_count': len(tools),
                    'composer_mode': value.composer_mode, 'model_calls': value.trace[-1]['model_calls'],
                    'duration_ms': round((time.monotonic() - start) * 1000, 3),
                    'response': response.json().get('message', ''), 'error_code': value.error_code}
                records.append(record)
                print(json.dumps({key: record[key] for key in ('message', 'status', 'agents', 'model_calls', 'tool_count')}, ensure_ascii=False), flush=True)
        passed = all(row['http_status'] == 200 and row['status'] == 'success' and row['agents'] == ['general_agent']
                     and row['tool_count'] == 0 and row['composer_mode'] == 'single' for row in records)
        with open(args.output, 'w') as stream:
            json.dump({'scope': 'Existing real Qwen classification and Agent calls; isolated Weather TestClient, SQL and files. No production alarm/RAG/GPU/control/write inference test.',
                       'passed': passed, 'cases': records}, stream, ensure_ascii=False, indent=2)
        if not passed: raise SystemExit(1)
    finally:
        fixture.doCleanups()


if __name__ == '__main__': main()
