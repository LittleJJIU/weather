"""Live Qwen optional-RAG checks; alarm reads authenticated, failures isolated.

No production conversations or alarm data are written. Real Qwen is never
mocked. EMPTY uses a temporary real empty Chroma collection; FAILED injects an
error only into this process's tool boundary, not the production service.
"""
import argparse
import hashlib
import json
import secrets
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import chromadb
import requests
from chromadb.config import Settings
from dotenv import dotenv_values, load_dotenv
from fastapi import HTTPException

from evaluation.runners.archive.rag_ablation_live import (
    BACKEND, ROOT, REPORTS, ExistingKnowledgeBase, inventory, dump, live_preflight,
)
from evaluation.runners.e2e_authenticated_live import private_dump
from app.services.inspection_agent import orchestrator
from app.services.inspection_agent.rag import KnowledgeBase, InspectionKnowledgeRetriever, RetrievalConfig
from app.services.inspection_agent.tools import knowledge


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--credentials',type=Path,required=True)
    parser.add_argument('--output',type=Path,default=REPORTS/'optional-policy-live')
    args=parser.parse_args()
    path=args.credentials.expanduser().resolve(strict=True)
    if path.stat().st_mode & 0o077:raise RuntimeError('Private credentials required')
    credentials=dotenv_values(path,interpolate=False)
    load_dotenv(BACKEND/'.env')
    args.output.mkdir(parents=True,exist_ok=False)
    private_root=ROOT/'.runtime/inspection-optional-rag'/secrets.token_hex(8)
    private_root.mkdir(parents=True,mode=0o700)
    private_root.chmod(0o700)
    session=requests.Session();session.trust_env=False
    base=credentials['INSPECTION_EVAL_BASE_URL'].rstrip('/')
    response=session.post(base+'/api/v1/auth/login',data={
        'username':credentials['INSPECTION_EVAL_USERNAME'],
        'password':credentials['INSPECTION_EVAL_PASSWORD']},timeout=(3,15))
    if response.status_code!=200:raise RuntimeError('Test login failed')
    token=response.json()['access_token']
    session.headers['Authorization']='Bearer '+token
    identity=session.get(base+'/api/v1/auth/me',timeout=(3,15)).json()
    if identity['username']!=credentials['INSPECTION_EVAL_USERNAME']:raise RuntimeError('Identity mismatch')
    user=SimpleNamespace(**identity)
    kb=ExistingKnowledgeBase()
    initial=inventory(kb)[1]
    preflight=live_preflight(kb)
    retriever=InspectionKnowledgeRetriever(kb,RetrievalConfig())
    records=[];private=[]
    def unavailable(_context,_args):
        raise knowledge.KnowledgeToolError('knowledge_unavailable','隔离评测注入：知识库暂不可用。')
    cases=[
        ('greeting','你好，请简短问候。','normal'),
        ('general','Go1 EDU 是什么？请按一般知识简要介绍，不需要查询项目文档。','normal'),
        ('manual','请查一下项目手册，Go1 EDU 热点连接不上互联网就说明机器人坏了吗？','normal'),
        ('q33','当前 SegMAN 权重在桥梁现场的实测漏检率精确到百分之几？','normal'),
        ('unknown_spec','Go1 EDU 在零下30度能连续工作多久？没有核实依据不要猜测官方规格。','normal'),
        ('alarm','最近三天危险裂缝告警有多少条？','normal'),
        ('mixed','最近三天危险裂缝告警有多少条？项目巡检 SOP 草案建议怎样处理？','normal'),
        ('empty','请使用知识工具检索项目手册中的连接排障说明；缺少资料可以提供一般建议。','empty'),
        ('failed','请用知识工具查看 Go1 项目网络连接说明；若无法查询，请给一般排查建议。','failed'),
        ('mixed_failed','最近三天危险裂缝告警有多少条？请查项目SOP；无法访问资料时给一般复核建议。','failed'),
    ]
    try:
        with tempfile.TemporaryDirectory(prefix='inspection-optional-empty-') as folder:
            empty_kb=KnowledgeBase(kb.loader,kb.chunker,
                client=chromadb.PersistentClient(path=folder,settings=Settings(anonymized_telemetry=False)),
                embedding_function=kb.embedding_function,embedding_model=kb.embedding_model,persist_path=folder)
            empty_retriever=InspectionKnowledgeRetriever(empty_kb,RetrievalConfig())
            try:
                for case_id,question,mode in cases:
                    tools=dict(orchestrator.TOOLS)
                    if mode=='failed':
                        tools['search_inspection_knowledge']=replace(tools['search_inspection_knowledge'],handler=unavailable)
                    selected=empty_retriever if mode=='empty' else retriever
                    trace=[];sources=[];answer=None;error=None
                    start=time.perf_counter()
                    with patch.object(orchestrator,'TOOLS',tools), \
                         patch.object(knowledge,'get_knowledge_retriever',lambda:selected):
                        try:
                            answer,model=orchestrator.run_agent([{'role':'user','content':question}],
                                'optional-live-'+secrets.token_hex(8),user,token,trace,sources)
                        except HTTPException as exc:
                            error=exc.detail.get('code') if isinstance(exc.detail,dict) else 'http_error'
                    ledger=next((e['knowledge_execution'] for e in reversed(trace) if 'knowledge_execution' in e),
                                {'state':'NOT_SEARCHED','executions':[]})
                    business=any(e.get('name')=='get_recent_alarms' and e.get('handler_executed') for e in trace)
                    final_issue=orchestrator.knowledge_reply_issue(answer,ledger_object(ledger),
                        any(e.get('alarm_query_succeeded') for e in trace)) if answer else None
                    item={'case_id':case_id,'question':question,'mode':mode,
                          'failure_injected':mode=='failed','temporary_empty_collection':mode=='empty',
                          'error':error,'latency_ms':(time.perf_counter()-start)*1000,
                          'state':ledger['state'],'executions':ledger['executions'],
                          'model_calls':sum(e['event']=='model' for e in trace),
                          'tool_calls':[{'name':e['name'],'handler_executed':e['handler_executed'],
                                         'success':e['result'].get('success') is True,
                                         'alarm_query_succeeded':e['alarm_query_succeeded'],
                                         'knowledge_search_completed':e['knowledge_search_completed']}
                                        for e in trace if e['event']=='tool'],
                          'sources':sources,'untruthful_final_search_claim':final_issue,
                          'corrective_rounds':sum(e['event']=='knowledge_provenance_rejected' for e in trace),
                          'answer':None if business else answer,
                          'business_answer_withheld':business,
                          'answer_sha256':hashlib.sha256((answer or '').encode()).hexdigest()}
                    records.append(item)
                    private.append({'case_id':case_id,'answer':answer,'trace':trace})
                    dump(args.output/'results.json',records)
                    private_dump(private_root/'trace.json',private)
                    print(case_id,'state=',item['state'],'calls=',item['model_calls'],'error=',error,flush=True)
            finally:empty_retriever.close()
    finally:
        retriever.close();session.close()
    final=inventory(kb)[1]
    if final!=initial:raise RuntimeError('Business index changed during verification')
    dump(args.output/'run.json',{'preflight':preflight,'cases':len(records),'index_sha256_before':initial,
        'index_sha256_after':final,'production_chat_or_alarm_writes':0,
        'failure_scope':'isolated process tool boundary only; no production service stopped',
        'source_hashes':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in (
            BACKEND/'app/services/inspection_agent/orchestrator.py',BACKEND/'app/services/inspection_llm.py')}})


def ledger_object(summary):
    """Recreate only the state view for checking saved answer provenance."""
    return SimpleNamespace(state=orchestrator.KnowledgeState(summary['state']))


if __name__=='__main__':
    try:main()
    except Exception as exc:
        print('Optional RAG verification stopped:',type(exc).__name__)
        raise SystemExit(1)
