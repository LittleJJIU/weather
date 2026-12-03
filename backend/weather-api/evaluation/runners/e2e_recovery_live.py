"""Follow up ONLY the new test-account checkpoint conversation of a prior run."""
import argparse
import json
import secrets
from pathlib import Path

import requests
from dotenv import dotenv_values, load_dotenv

from evaluation.runners.archive.rag_ablation_live import BACKEND, dump
from evaluation.runners.e2e_authenticated_live import identity_hash, private_dump


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--credentials',type=Path,required=True)
    parser.add_argument('--private-receipts',type=Path,required=True)
    parser.add_argument('--results',type=Path,required=True)
    args=parser.parse_args()
    cp=args.credentials.expanduser().resolve(strict=True)
    if cp.stat().st_mode & 0o077 or args.private_receipts.stat().st_mode & 0o077:
        raise RuntimeError('Private file permissions required')
    credentials=dotenv_values(cp,interpolate=False)
    raw=json.loads(args.private_receipts.read_text())
    public=json.loads(args.results.read_text())
    own=next(c for c in raw['conversations'] if c['label']=='长会话与checkpoint')
    if not any(c['id_sha256_prefix']==identity_hash(own['id']) for c in public['created_conversations']):
        raise RuntimeError('Conversation does not belong to the recorded evaluation run')
    load_dotenv(BACKEND/'.env')
    with requests.Session() as client:
        client.trust_env=False
        base=credentials['INSPECTION_EVAL_BASE_URL'].rstrip('/')
        login=client.post(base+'/api/v1/auth/login',data={
            'username':credentials['INSPECTION_EVAL_USERNAME'],
            'password':credentials['INSPECTION_EVAL_PASSWORD']},timeout=(3,15))
        if login.status_code!=200:raise RuntimeError('Login failed')
        client.headers['Authorization']='Bearer '+login.json()['access_token']
        identity=client.get(base+'/api/v1/auth/me',timeout=(3,15)).json()
        if identity['username']!=credentials['INSPECTION_EVAL_USERNAME'] or identity_hash(identity['id'])!=public['account_identity_sha256_prefix']:
            raise RuntimeError('Test-account identity mismatch')
        cid=own['id']
        before=client.get(base+'/api/v1/agent/inspection/conversations/'+cid,timeout=(3,20))
        if before.status_code!=200:raise RuntimeError('Cannot access own evaluation conversation')
        question='请根据已经保存的本次测试会话，告诉我本次测试项目代号是什么？'
        payload={'conversationId':cid,'clientRequestId':'rag-eval-recovery-'+secrets.token_hex(12),'message':question}
        response=client.post(base+'/api/v1/agent/inspection/chat',json=payload,timeout=(3,180))
        outcome={'http_status':response.status_code,'memory_mode':response.headers.get('X-Inspection-Memory')}
        if response.status_code==200:
            body=response.json()
            outcome['project_recalled_after_checkpoint']='榆桥' in body['message']
            replay=client.post(base+'/api/v1/agent/inspection/chat',json=payload,timeout=(3,180))
            detail=client.get(base+'/api/v1/agent/inspection/conversations/'+cid,params={'limit':100},timeout=(3,20))
            outcome['replay_equal']=replay.status_code==200 and replay.json()==body
            outcome['history_message_count']=detail.json().get('messageCount')
            raw['http'].append({'case_id':'H10_after_checkpoint_recovery','request':payload,'response':body})
        # Read MySQL/Redis/Chroma using fresh objects; no eviction or fault injection.
        from app.core.database import SessionLocal
        from app.models.inspection import InspectionConversation
        from app.services.inspection_agent.memory import get_archive_store,get_memory_store,memory_keys
        with SessionLocal() as db:
            owner=db.query(InspectionConversation).filter_by(id=cid,user_id=identity['id'],is_deleted=False).one_or_none()
            outcome['mysql_owner_confirmed']=owner is not None
            db.rollback()
        checkpoint=get_archive_store().latest_checkpoint(identity['id'],cid)
        outcome['checkpoint_covered_sequence']=checkpoint.end_sequence if checkpoint else None
        state=get_memory_store().client.get(memory_keys(identity['id'],cid)['state'])
        state=json.loads(state) if state else {}
        outcome['redis_covered_sequence']=state.get('summary',{}).get('covered_sequence')
        outcome['cold_cache_recovery_tested']=False
        public['post_checkpoint_recovery']=outcome
        private_dump(args.private_receipts,raw)
        dump(args.results,public)
        print('Post-checkpoint recovery HTTP status:',outcome['http_status'])
        print('Test project recalled:',outcome.get('project_recalled_after_checkpoint'))
        print('Request replay equal:',outcome.get('replay_equal'))


if __name__=='__main__':
    try:main()
    except Exception as exc:
        print('Recovery verification stopped:',type(exc).__name__)
        raise SystemExit(1)
