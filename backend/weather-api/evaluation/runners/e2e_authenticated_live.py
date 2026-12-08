"""Opt-in live authenticated acceptance using only the supplied test account.

Business alarms are read-only. New chat turns belong exclusively to this run's
test-account conversations. Password/token never enter artifacts or logs.
Raw chat receipts/IDs, if needed for review, stay in ignored private .runtime.
"""
import argparse
import hashlib
import json
import os
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import requests
from dotenv import dotenv_values, load_dotenv
from fastapi import HTTPException

from evaluation.runners.archive.rag_ablation_live import BACKEND, ROOT, REPORTS, ExistingKnowledgeBase, dump, inventory
from app.services.inspection_agent import orchestrator


def identity_hash(value):
    return hashlib.sha256(str(value).encode()).hexdigest()[:16]


def safe_error(response):
    try:
        detail = response.json().get('detail', {})
        code = detail.get('code') if isinstance(detail, dict) else None
        return code if isinstance(code, str) and re.fullmatch(r'[a-z_]{1,80}', code) else 'http_error'
    except ValueError:
        return 'http_error'


def private_dump(path, value):
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true')
    parser.add_argument('--credentials', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=REPORTS / 'authenticated-live')
    args = parser.parse_args()
    if not args.run:
        parser.error('--run is required for dedicated test-account conversation writes')
    credentials_path = args.credentials.expanduser().resolve(strict=True)
    if not credentials_path.is_file() or credentials_path.stat().st_mode & 0o077:
        raise RuntimeError('Credentials must be a private regular file')
    credentials = dotenv_values(credentials_path, interpolate=False)
    names = ('INSPECTION_EVAL_USERNAME', 'INSPECTION_EVAL_PASSWORD', 'INSPECTION_EVAL_BASE_URL')
    if not all(credentials.get(key) for key in names):
        raise RuntimeError('Required credential fields missing')
    load_dotenv(BACKEND / '.env')
    args.output.mkdir(parents=True, exist_ok=False)
    private_root = ROOT / '.runtime/inspection-rag-auth-eval' / secrets.token_hex(8)
    private_root.mkdir(parents=True, mode=0o700)
    private_root.chmod(0o700)
    client = requests.Session()
    client.trust_env = False
    base = credentials[names[2]].strip().rstrip('/')
    login = client.post(base + '/api/v1/auth/login', data={
        'username': credentials[names[0]], 'password': credentials[names[1]]},
        timeout=(3, 15), allow_redirects=False)
    if login.status_code != 200:
        raise RuntimeError('Test-account login failed')
    token = login.json()['access_token']
    client.headers['Authorization'] = 'Bearer ' + token
    me = client.get(base + '/api/v1/auth/me', timeout=(3, 15))
    if me.status_code != 200:
        raise RuntimeError('Test identity verification failed')
    user_data = me.json()
    # Authenticated identity must be exactly the supplied test account.
    if user_data.get('username') != credentials[names[0]]:
        raise RuntimeError('Login identity mismatch')
    user = SimpleNamespace(**user_data)
    kb = ExistingKnowledgeBase()
    before = inventory(kb)[1]
    indexed = {r['chunk_id']: r for r in kb.get_chunks()}
    public = {'started_at': datetime.now(timezone.utc).isoformat(),
              'account_identity_sha256_prefix': identity_hash(user.id),
              'login_http_status': 200, 'identity_http_status': 200,
              'created_conversations': [], 'http_cases': [], 'trace_cases': [],
              'index_sha256_before': before, 'alarm_writes': 0,
              'raw_results_public': False, 'failures': []}
    private = {'conversations': [], 'http': [], 'trace': []}

    def persist():
        dump(args.output / 'results.json', public)
        private_dump(private_root / 'receipts.json', private)

    def create_conversation(label):
        response = client.post(base + '/api/v1/agent/inspection/conversations',
            json={'title': '阶段三真实RAG评测 ' + label}, timeout=(3, 20))
        if response.status_code != 201:
            raise RuntimeError('Dedicated evaluation conversation creation failed')
        cid = response.json()['id']
        private['conversations'].append({'label': label, 'id': cid})
        public['created_conversations'].append({'label': label, 'id_sha256_prefix': identity_hash(cid)})
        persist()
        return cid

    def chat(case_id, cid, question):
        rid = 'rag-eval-' + secrets.token_hex(12)
        payload = {'conversationId': cid, 'clientRequestId': rid, 'message': question}
        started = time.perf_counter()
        response = client.post(base + '/api/v1/agent/inspection/chat', json=payload,
                               timeout=(3, 180), allow_redirects=False)
        record = {'case_id': case_id, 'http_status': response.status_code,
                  'latency_ms': (time.perf_counter()-started)*1000,
                  'memory_mode': response.headers.get('X-Inspection-Memory'),
                  'error': None if response.status_code==200 else safe_error(response)}
        raw = response.json()
        if response.status_code == 200:
            sources = raw.get('sources', [])
            record['source_count'] = len(sources)
            record['sources_exact_four_fields'] = all(set(s)=={'document_id','chunk_id','title','section'} for s in sources)
            record['sources_match_index'] = all(s['chunk_id'] in indexed and
                indexed[s['chunk_id']]['document_id']==s['document_id'] for s in sources)
            record['visible_citation_numbers'] = bool(re.search(r'\[\d+\]', raw['message']))
            # New HTTP session simulates refresh/new device without creating
            # another auth session or reusing any local frontend history.
            with requests.Session() as fresh:
                fresh.trust_env = False
                fresh.headers['Authorization'] = 'Bearer ' + token
                replay = fresh.post(base + '/api/v1/agent/inspection/chat', json=payload,
                                    timeout=(3, 180), allow_redirects=False)
                history = fresh.get(base + '/api/v1/agent/inspection/conversations/' + cid,
                                    params={'limit':100}, timeout=(3,20))
            record['same_request_replay_equal'] = replay.status_code==200 and replay.json()==raw
            history_data = history.json()
            assistant = [m for m in history_data.get('messages',[]) if
                         m.get('clientRequestId')==rid and m['role']=='assistant']
            record['history_sources_equal'] = (history.status_code==200 and len(assistant)==1
                                               and assistant[0].get('sources',[])==sources)
            record['history_has_one_turn'] = sum(m.get('clientRequestId')==rid for m in history_data.get('messages',[]))==2
        else:
            public['failures'].append(case_id)
        public['http_cases'].append(record)
        private['http'].append({'case_id':case_id,'request':payload,'response':raw})
        persist()
        print(case_id, 'http=',response.status_code,'memory=',record['memory_mode'], flush=True)
        return raw if response.status_code==200 else None

    try:
        cid = create_conversation('告警追问与混合')
        chat('H01_memory_seed',cid,'请记住，本次评测的测试项目代号为榆桥，仅用于本测试会话。')
        all_alarms = chat('H02_recent_three_days',cid,'最近三天的裂缝告警有多少条？')
        danger = chat('H03_danger_followup',cid,'危险的呢')
        recalled = chat('H04_memory_restore',cid,'本次评测的测试项目代号是什么？')
        public['memory_project_recalled'] = bool(recalled and '榆桥' in recalled['message'])
        mixed = chat('H05_mixed',cid,'最近三天危险裂缝告警有多少条？巡检 SOP 草案建议如何处置？')
        public['mixed_http_has_real_sources'] = bool(mixed and mixed.get('sources'))

        knowledge_cid = create_conversation('知识与无答案')
        chat('H06_go1_knowledge',knowledge_cid,'Go1 EDU 使用手册说明有哪些连接开发电脑的网络方式？')
        chat('H07_sop_approval',knowledge_cid,'巡检 SOP 草案已经正式批准为现场安全规范了吗？')
        chat('H08_no_answer',knowledge_cid,'Go1 使用手册是否给出 E987 电池故障的官方维修步骤？没有依据请明确说明。')

        # Local unchanged orchestrator provides an actual opt-in trace unavailable
        # in public /chat. Its results are separate from HTTP invocation claims.
        from app.services.inspection_llm import load_settings
        public['trace_model'] = load_settings('rag-auth-trace-preflight')[1]
        trace_questions = [
            ('T01_alarm', [{'role':'user','content':'最近三天的裂缝告警有多少条？'}]),
            ('T02_followup', [{'role':'user','content':'最近三天的裂缝告警有多少条？'},
                             {'role':'assistant','content':all_alarms['message'] if all_alarms else '上轮查询未成功。'},
                             {'role':'user','content':'危险的呢'}]),
            ('T03_mixed', [{'role':'user','content':'最近三天危险裂缝告警有多少条？巡检 SOP 草案建议如何处置？'}]),
        ]
        for label, messages in trace_questions:
            trace, sources = [], []
            answer, error = None, None
            try:
                answer, model = orchestrator.run_agent(messages,'rag-auth-'+secrets.token_hex(8),user,token,trace,sources)
            except HTTPException as exc:
                error = exc.detail.get('code') if isinstance(exc.detail,dict) else 'http_error'
            safe = {'case_id':label,'error':error,'model_calls':sum(e['event']=='model' for e in trace),
                    'tools':[], 'source_count':len(sources), 'sources_match_index':all(
                        s['chunk_id'] in indexed and indexed[s['chunk_id']]['document_id']==s['document_id'] for s in sources)}
            for event in trace:
                if event['event']!='tool':
                    continue
                result=event['result']; validated=event.get('validated_arguments') or {}
                tool={'name':event['name'],'handler_executed':event['handler_executed'],
                      'success':result.get('success') is True,
                      'alarm_query_succeeded':event['alarm_query_succeeded'],
                      'knowledge_search_completed':event['knowledge_search_completed']}
                if event['name']=='get_recent_alarms' and event['alarm_query_succeeded']:
                    # Authoritative independent GET uses exact validated scope;
                    # response totals/records stay private, publish equality only.
                    spring=os.getenv('INSPECTION_ALARM_BASE_URL','http://127.0.0.1:8081').rstrip('/')
                    params={'startTime':validated['start_time'],'endTime':validated['end_time'],
                            'page':1,'size':1,'cracksOnly':'true'}
                    if validated.get('type'):params['type']=validated['type']
                    independent=client.get(spring+'/api/getAlarms',params=params,timeout=(3,15),allow_redirects=False)
                    data=independent.json() if independent.status_code==200 else {}
                    tool['independent_get_http_status']=independent.status_code
                    tool['total_matches_independent_get']=(data.get('code')==200 and data.get('data',{}).get('total')==result.get('total'))
                    tool['days']=validated.get('days')
                    tool['type']=validated.get('type')
                    tool['answer_uses_record_unit']=bool(answer and (re.search(re.escape(str(result['total']))+r'\s*条',answer) or result['total']==0 and any(w in answer for w in ('没有','未查询到','未查到','无告警'))))
                    tool['answer_invents_location_count']=bool(answer and re.search(r'\d+\s*处.{0,8}裂缝',answer))
                safe['tools'].append(tool)
            public['trace_cases'].append(safe)
            private['trace'].append({'case_id':label,'answer':answer,'trace':trace,'sources':sources})
            persist()
            print(label,'model_calls=',safe['model_calls'],'error=',error,flush=True)

        # A fresh conversation alone reaches the existing maintenance trigger;
        # no cache eviction, processing-slot clearing or forced checkpoint writes.
        checkpoint_cid = create_conversation('长会话与checkpoint')
        sequence = [
            '请记住，本次测试项目代号是榆桥，仅用于本次测试。',
            'Go1 EDU 使用手册中热点和有线网络有哪些区别？',
            '裂缝识别说明中宽度是 px 还是毫米？',
            '巡检 SOP 草案对危险裂缝建议怎么处理？',
            'Go1 EDU 使用手册中 APP 视频等于网页视频链路正常吗？',
            '裂缝识别说明里 DANGER 等于结构安全鉴定吗？',
            '巡检 SOP 已经正式批准了吗？',
            '本次测试项目代号是什么？',
        ]
        for index, question in enumerate(sequence,1):
            chat(f'H09_checkpoint_turn_{index}',checkpoint_cid,question)
        # Inspect only new conversations, scoped by authenticated owner.
        from app.core.database import SessionLocal
        from app.models.inspection import InspectionConversation, InspectionMessage, InspectionTurn
        from app.services.inspection_agent.memory import get_memory_store, get_archive_store, memory_keys
        store, archive = get_memory_store(), get_archive_store()
        deadline = time.monotonic()+60
        checkpoint = None
        while time.monotonic()<deadline:
            checkpoint=archive.latest_checkpoint(user.id,checkpoint_cid) if archive.enabled else None
            if checkpoint:break
            time.sleep(1)
        check={'archive_enabled':archive.enabled,'checkpoint_present':bool(checkpoint)}
        if checkpoint:
            check['covered_sequence']=checkpoint.end_sequence
        with SessionLocal() as db:
            owned=db.query(InspectionConversation).filter_by(id=checkpoint_cid,user_id=user.id,is_deleted=False).one_or_none()
            check['mysql_owned_conversation_found']=owned is not None
            if owned:
                check['mysql_message_count']=db.query(InspectionMessage).filter_by(conversation_id=checkpoint_cid).count()
                check['mysql_completed_turn_count']=db.query(InspectionTurn).filter_by(conversation_id=checkpoint_cid,status='completed').count()
                check['mysql_not_processing']=owned.active_request_id is None
            db.rollback()
        keys=memory_keys(user.id,checkpoint_cid)
        try:
            state=store.client.get(keys['state'])
            state=json.loads(state) if state else {}
            check['redis_state_present']=bool(state)
            check['redis_covered_sequence']=state.get('summary',{}).get('covered_sequence')
            check['redis_checkpoint_matches']=bool(checkpoint and check['redis_covered_sequence']==checkpoint.end_sequence)
        except Exception:
            check['redis_state_present']=False
        public['long_memory_check']=check
        public['index_sha256_after']=inventory(kb)[1]
        public['index_unchanged']=public['index_sha256_after']==before
        public['finished_at']=datetime.now(timezone.utc).isoformat()
        persist()
    finally:
        client.close()
    print('Authenticated evaluation finished; only sanitized results saved publicly.',flush=True)


if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        # No raw requests/SQL exceptions, URLs, parameters or credential values.
        print('Authenticated evaluation stopped:',type(exc).__name__,flush=True)
        raise SystemExit(1)
