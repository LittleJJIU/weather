"""Opt-in real API/GPU verification. No mocks and no alarm writes."""
import argparse
import json
import os
from pathlib import Path

import requests


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--api', required=True, help='Weather API origin, e.g. http://127.0.0.1:8002')
    parser.add_argument('--image', required=True, type=Path)
    parser.add_argument('--segman', required=True, help='The same SegMAN origin configured on Weather API')
    args = parser.parse_args()
    token = os.getenv('INSPECTION_TEST_BEARER_TOKEN', '').strip()
    if not token: parser.error('Set INSPECTION_TEST_BEARER_TOKEN privately; do not put it in command arguments')
    if not args.image.is_file(): parser.error('Image does not exist')
    from urllib.parse import quote
    from uuid import uuid4
    root = args.api.rstrip('/') + '/api/v1/agent/inspection'
    with requests.Session() as session:
        session.trust_env = False
        # Check the deployed CUDA backend before sending Weather credentials.
        health = session.get(args.segman.rstrip('/') + '/health', timeout=60, allow_redirects=False)
        try: state = health.json()
        except ValueError: state = {}
        if (health.status_code != 200 or state.get('status') != 'ok' or state.get('architecture') != 'SegMAN-S'
                or state.get('backend') != 'pytorch-mmseg' or not str(state.get('device', '')).startswith('cuda')):
            raise RuntimeError('SegMAN CUDA service is not ready; real GPU inference has NOT been verified')
        session.headers['Authorization'] = 'Bearer ' + token
        def checked(response):
            if response.status_code not in {200, 201}:
                try: code = response.json().get('detail', {}).get('code', 'request_failed')
                except ValueError: code = 'request_failed'
                raise RuntimeError('Verification failed: HTTP ' + str(response.status_code) + ', ' + str(code))
            return response.json()
        conversation = checked(session.post(root + '/conversations', json={'title': '真实 SegMAN 联调'}, timeout=15))
        with args.image.open('rb') as stream:
            attachment = checked(session.post(root + '/attachments', params={'conversationId': conversation['id']},
                headers={'Content-Type': 'application/octet-stream', 'X-File-Name': quote(args.image.name)},
                data=stream, timeout=120))
        answer = checked(session.post(root + '/chat', json={'conversationId': conversation['id'],
            'clientRequestId': uuid4().hex, 'message': '检测这张图片是否有裂缝，解释真实分割结果，宽度保持px，不保存告警。',
            'attachmentIds': [attachment['id']]}, timeout=180))
        result_ids = [item['metadata']['resultId'] for item in answer.get('attachments', []) if item.get('metadata', {}).get('resultId')]
        if not result_ids: raise RuntimeError('No real persisted segmentation result; this is NOT a successful GPU test')
        result = checked(session.get(root + '/perception-results/' + result_ids[-1], timeout=15))
        if result['metrics']['width_unit'] != 'px': raise RuntimeError('Invalid unit')
        overlay = session.get(root + '/attachments/' + result['overlay']['id'] + '/content', timeout=20)
        if overlay.status_code != 200 or not overlay.content.startswith(b'\x89PNG'):
            raise RuntimeError('Protected overlay verification failed')
        print(json.dumps({'status': 'REAL_SEGMAN_SUCCESS', 'conversationId': conversation['id'],
            'resultId': result['id'], 'metrics': result['metrics'], 'message': answer['message'],
            'alarm_write': 'NOT_EXECUTED'}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    try: main()
    except (requests.RequestException, RuntimeError) as failure:
        # Do not print requests exceptions: they may carry headers/credentials.
        if isinstance(failure, RuntimeError): print(str(failure))
        else: print('Verification failed: network unavailable or timeout')
        raise SystemExit(1)
