"""Reproduce synthetic traces or read live alarms with an existing Weather login.

Run from backend/weather-api with python -m scripts.maintenance.inspection_agent_experiment.
Default --mode mock never accesses services. --mode live requires an existing
INSPECTION_EXPERIMENT_TOKEN; no login creation, writes, or token output.
"""
import argparse
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import requests
from fastapi import HTTPException

from app.models.schemas import UserResponse
from app.services.inspection_agent import orchestrator
from app.services.inspection_agent.time_ranges import now_shanghai
from app.services.inspection_agent.tools import alarms


def run_mock():
    now = now_shanghai()
    payload = {'code': 200, 'message': 'OK', 'data': {'total': 12, 'size': 5, 'current': 1,
        'pages': 3, 'records': [{
            'id': 42, 'type': '危险裂缝', 'createTime': now.strftime('%Y-%m-%d %H:%M:%S'),
            'position': '12米', 'size': 3.2, 'handle': 0, 'picSrc': 'excluded-from-tool.png',
        }]}}
    examples = []
    for label, text, raw, days in [
        ('default', '查一下裂缝告警。', '{}', 7),
        ('explicit', '查询最近三天的裂缝告警。', '{"days":3}', 3),
    ]:
        trace = []
        session = MagicMock()
        session.__enter__.return_value = session
        session.get.return_value.status_code = 200
        session.get.return_value.json.return_value = payload
        reply = {'role': 'assistant', 'content': None, 'tool_calls': [{
            'id': 'call-' + label, 'type': 'function',
            'function': {'name': 'get_recent_alarms', 'arguments': raw}}]}
        content = f'根据巡检系统返回的数据，最近{days}天共有12条裂缝告警。'
        with patch.object(orchestrator, 'now_shanghai', return_value=now), \
                patch.object(orchestrator, 'complete_turn', side_effect=[
                    (reply, 'synthetic-qwen'),
                    ({'role': 'assistant', 'content': content}, 'synthetic-qwen')]), \
                patch.object(alarms.requests, 'Session', return_value=session), \
                patch.dict(os.environ, {'INSPECTION_ALARM_ALLOWED_ROLES': 'admin',
                                       'INSPECTION_ALARM_BASE_URL': 'http://127.0.0.1:8081'}):
            answer, model = orchestrator.run_agent([{'role': 'user', 'content': text}], 'mock-' + label,
                SimpleNamespace(role='admin'), 'synthetic-token-never-transmitted', trace)
        examples.append({'scenario': label, 'user_message': text, 'spring_response': payload,
                         'model': model, 'trace': trace, 'answer': answer})
    return {'mode': 'mock', 'real_model': False, 'real_business_data': False,
            'request_time': now.isoformat(), 'examples': examples}


def run_live():
    token = os.getenv('INSPECTION_EXPERIMENT_TOKEN', '').strip()
    if not token or any(c in token for c in '\r\n'):
        return {'mode': 'live', 'success': False, 'error': '需要已有的 Weather 登录凭证 INSPECTION_EXPERIMENT_TOKEN。'}
    url = os.getenv('WEATHER_AUTH_URL', 'http://127.0.0.1:8002/api/v1/auth/me')
    try:
        with requests.Session() as session:
            session.trust_env = False
            identity = session.get(url, headers={'Authorization': 'Bearer ' + token},
                                   timeout=(2, 8), allow_redirects=False)
        if identity.status_code != 200:
            raise ValueError()
        user = UserResponse.parse_obj(identity.json())
    except (requests.RequestException, ValueError):
        return {'mode': 'live', 'success': False, 'error': '无法验证 Weather 登录身份。'}
    examples = []
    for label, text in [('default', '查一下裂缝告警。'), ('explicit', '查询最近三天的裂缝告警。')]:
        trace = []
        try:
            answer, model = orchestrator.run_agent([{'role': 'user', 'content': text}], 'live-' + label, user, token, trace)
            examples.append({'scenario': label, 'user_message': text, 'model': model, 'trace': trace, 'answer': answer})
        except HTTPException as error:
            examples.append({'scenario': label, 'trace': trace, 'status': error.status_code, 'error': error.detail})
    return {'mode': 'live', 'real_model': True, 'request_time': now_shanghai().isoformat(), 'examples': examples}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=['mock', 'live'], default='mock')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = run_mock() if args.mode == 'mock' else run_live()
    output = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output, encoding='utf-8')
    else:
        print(output, end='')
    if args.mode == 'live':
        examples = result.get('examples', [])
        return 0 if len(examples) == 2 and all(any(
            e['event'] == 'tool' and e['result'].get('success') for e in x['trace'])
            and 'answer' in x for x in examples) else 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
