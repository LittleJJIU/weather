"""Opt-in real Weather/Spring/Qwen business acceptance with interactive login.

Only conversations created by this run are deleted. Existing passwords, profiles
and conversations are never reset. Never pass passwords on the command line.
"""
import argparse
import getpass
import json
import os
import secrets
import sys
from pathlib import Path
from uuid import uuid4

import requests
from dotenv import load_dotenv


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true')
    parser.add_argument('--ordinary-only', action='store_true',
                        help='provision two dedicated ordinary users; admin real login remains unverified')
    parser.add_argument('--credentials-output', help='optional NEW private JSON path for browser acceptance users')
    parser.add_argument('--credentials-file', type=Path, help='existing private test credentials manifest; no passwords on CLI')
    args = parser.parse_args()
    if not args.run:
        parser.print_help(); return 2
    if args.credentials_output and Path(args.credentials_output).exists():
        print('未执行：凭据输出文件已存在；请选择新的私有路径，避免重复创建测试用户。')
        return 2
    root = Path(__file__).resolve().parents[2]
    load_dotenv(root / '.env')
    base = 'http://127.0.0.1:' + os.getenv('WEATHER_API_PORT', '8002')
    spring = os.getenv('INSPECTION_ALARM_BASE_URL', 'http://127.0.0.1:8081').rstrip('/')
    session = requests.Session(); session.trust_env = False
    created, accounts, checks = [], [], []

    def check(ok, label):
        if not ok: raise RuntimeError(label)
        checks.append(label); print('PASS:', label, flush=True)

    def api(method, path, account=None, **kwargs):
        return session.request(method, base + '/api/v1' + path,
                               headers=account['headers'] if account else {}, timeout=(3, 120), **kwargs)

    try:
        if args.credentials_file:
            if args.credentials_file.stat().st_mode & 0o077:
                raise RuntimeError('Test credentials file must be private')
            accounts = json.loads(args.credentials_file.read_text())['accounts']
            if not any(account['role'] == 'admin' for account in accounts):
                print('admin real login: NOT VERIFIED (no credentials supplied)', flush=True)
        elif args.ordinary_only:
            sys.path.insert(0, str(root))
            from app.core.database import SessionLocal
            from scripts.admin.create_user import create_user
            tag = uuid4().hex[:10]
            for index in range(2):
                username, password = 'inspection_e2e_' + tag + '_' + str(index), secrets.token_urlsafe(24)
                with SessionLocal() as db:
                    db.get_bind().hide_parameters = True
                    create_user(db, username, password)
                accounts.append({'username': username, 'password': password, 'role': 'user'})
            print('admin real login: NOT VERIFIED (no credentials supplied)', flush=True)
        else:
            if not sys.stdin.isatty():
                raise RuntimeError('Interactive terminal required for hidden password input')
            for label, role in [('admin', 'admin'), ('普通用户 A', 'user'), ('普通用户 B', 'user')]:
                accounts.append({'username': input(label + ' 用户名：').strip(),
                                 'password': getpass.getpass(label + ' 密码（隐藏）：'), 'role': role})
        for account in accounts:
            login = api('POST', '/auth/login', data={key: account[key] for key in ('username', 'password')})
            check(login.status_code == 200, account['role'] + ' real password login')
            account['headers'] = {'Authorization': 'Bearer ' + login.json()['access_token']}
            owner = api('GET', '/auth/me', account)
            check(owner.status_code == 200 and owner.json()['role'] == account['role'], 'server identity and role')
            account['id'] = owner.json()['id']
        if args.credentials_output:
            path = Path(args.credentials_output).resolve()
            # New test credentials only. Exclusive creation prevents overwrite.
            with open(path, 'x', opener=lambda p, flags: os.open(p, flags, 0o600)) as handle:
                json.dump({'base': base, 'accounts': [
                    {key: account[key] for key in ('username', 'password', 'role', 'id')}
                    for account in accounts]}, handle)
            print('Private browser-test credentials saved; no credential values logged.', flush=True)
        users = [account for account in accounts if account['role'] == 'user']
        a, b = users[:2]
        for owner in accounts:
            response = api('POST', '/agent/inspection/conversations', owner, json={'title': '步骤七专用验收 ' + uuid4().hex[:6]})
            check(response.status_code == 201, 'create dedicated server conversation')
            cid = response.json()['id']; created.append((owner, cid))
            request_id = uuid4().hex
            body = {'message': '你好，请简短回答。', 'conversationId': cid, 'clientRequestId': request_id}
            reply = api('POST', '/agent/inspection/chat', owner, json=body)
            check(reply.status_code == 200, owner['role'] + ' real Qwen ordinary chat')
            replay = api('POST', '/agent/inspection/chat', owner, json=body)
            check(replay.status_code == 200 and replay.json() == reply.json(), 'durable same-ID replay')
            history = api('GET', '/agent/inspection/conversations/' + cid, owner).json()
            check(history['messageCount'] == 2 and len(history['messages']) == 2, 'MySQL canonical history reload')
            alarms = api('POST', '/agent/inspection/chat', owner, json={
                'message': '最近一周的裂缝告警', 'conversationId': cid, 'clientRequestId': uuid4().hex})
            check(alarms.status_code == 200, owner['role'] + ' real authorized read-only alarm query')
        cid = next(cid for owner, cid in created if owner is a)
        for outsider in [account for account in accounts if account is not a]:
            for method in ('GET', 'PATCH', 'DELETE'):
                kwargs = {'json': {'title': '不得改写'}} if method == 'PATCH' else {}
                check(api(method, '/agent/inspection/conversations/' + cid, outsider, **kwargs).status_code == 404,
                      outsider['role'] + ' cannot access another user conversation ' + method)
            check(api('POST', '/agent/inspection/chat', outsider, json={
                'conversationId': cid, 'clientRequestId': uuid4().hex, 'message': '不得继续私有会话'}).status_code == 404,
                  outsider['role'] + ' cannot continue another user conversation')
        check(api('GET', '/agent/inspection/conversations').status_code == 401, 'anonymous denied')
        check(api('PUT', '/settings/anomaly', a, json={}).status_code == 403, 'ordinary config writes denied')
        body = {'message': '最近三天的裂缝告警', 'conversationId': cid, 'clientRequestId': uuid4().hex}
        check(api('POST', '/agent/inspection/chat', a, json=body).status_code == 200, 'real read-only alarm agent query')
        body.update(message='危险的呢', clientRequestId=uuid4().hex)
        check(api('POST', '/agent/inspection/chat', a, json=body).status_code == 200, 'real three-day danger follow-up')
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo('Asia/Shanghai'))
        params = {'startTime': (now - timedelta(days=3)).strftime('%Y-%m-%d %H:%M:%S'),
                  'endTime': now.strftime('%Y-%m-%d %H:%M:%S'), 'type': 'DANGER', 'page': 1, 'size': 5, 'cracksOnly': 'true'}
        result = session.get(spring + '/api/getAlarms', params=params, headers=a['headers'], timeout=(3, 15))
        check(result.status_code == 200 and result.json().get('code') == 200, 'real Spring read-only query with ordinary JWT')
        print('Actual Spring scope:', json.dumps(params, ensure_ascii=False), 'total=', result.json()['data']['total'], flush=True)
        check(api('PATCH', '/agent/inspection/conversations/' + cid, a, json={'title': '验收重命名'}).status_code == 200,
              'server rename')
        print('Completed checks:', len(checks), flush=True)
        return 0
    except Exception as failure:
        # Never print HTTP bodies, login arguments, tokens or DB exception text.
        print('Acceptance incomplete:', str(failure) if isinstance(failure, RuntimeError) else type(failure).__name__, flush=True)
        return 1
    finally:
        for owner, cid in created:
            try:
                status = api('DELETE', '/agent/inspection/conversations/' + cid, owner).status_code
                print('Dedicated conversation cleanup:', cid, status, flush=True)
            except Exception:
                print('Dedicated conversation cleanup pending:', cid, flush=True)
        session.close()


if __name__ == '__main__':
    raise SystemExit(main())
