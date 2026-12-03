"""Live Qwen Agent with existing RAG and isolated SQLite history only.

No production Redis/MySQL writes. This is orchestration/answer evaluation,
not authenticated production HTTP/MySQL acceptance. Run AFTER retrieval study.
"""
import argparse
import json
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

from dotenv import load_dotenv
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from evaluation.runners.archive.rag_ablation_live import (
    BACKEND, ROOT, FIXTURE, CASES, REPORTS, ExistingKnowledgeBase, dump, inventory,
    live_preflight, load_cases,
)
from app.core.database import Base
from app.models import models
from app.models import inspection as inspection_models
from app.services.inspection_agent import orchestrator
from app.services.inspection_agent.memory.conversations import ConversationRepository
from app.services.inspection_agent.rag import InspectionKnowledgeRetriever, RetrievalConfig
from app.services.inspection_agent.tools import knowledge


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--retrieval-run', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=REPORTS / 'live-agent')
    args = parser.parse_args()
    prior = json.loads((args.retrieval_run / 'run-config.json').read_text())
    if prior.get('index_sha256_after') != prior['index_sha256_before']:
        raise RuntimeError('Complete unchanged-index retrieval study required first')
    args.output.mkdir(parents=True, exist_ok=False)
    load_dotenv(BACKEND / '.env')
    kb = ExistingKnowledgeBase()
    before = inventory(kb)[1]
    if before != prior['index_sha256_after']:
        raise RuntimeError('Index changed since retrieval study')
    live_preflight(kb)
    retriever = InspectionKnowledgeRetriever(kb, RetrievalConfig(
        top_k=3, candidate_k=10, timeout_seconds=10, rewrite_enabled=False, rerank_enabled=False))
    # Process-local dependency binding to the actual read-only KnowledgeBase;
    # no fake Qwen/Embedding/tool result and no core file is changed.
    original_getter = knowledge.get_knowledge_retriever
    knowledge.get_knowledge_retriever = lambda: retriever
    cases = {c['query_id']: c for c in load_cases(CASES)}
    selected = ['Q01','Q04','Q09','Q10','Q17','Q18','Q23','Q31','Q32','Q33','Q34','Q35']
    questions = [('G01', '你好，请简短介绍你能提供的帮助。')] + [(i, cases[i]['query']) for i in selected]
    records = []
    try:
        with tempfile.TemporaryDirectory(prefix='rag-real-agent-') as folder:
            engine = create_engine('sqlite:///' + str(Path(folder) / 'history.sqlite'))
            Base.metadata.create_all(engine)
            sessions = sessionmaker(bind=engine)
            with sessions() as db:
                # Local ephemeral owner for repository scoping, no real account.
                db.add(models.User(id=987654, username='isolated_rag_eval',
                                   hashed_password='not-a-login-credential', role='user'))
                db.commit()
                repo = ConversationRepository(db, 987654)
                cid = repo.create('isolated real Qwen evaluation').id
            for index, (ident, question) in enumerate(questions + [
                ('M01', '请记住，本轮测试项目叫作蓝杉，仅用于本次对话。'),
                ('M02', '本轮测试项目叫什么名字？')]):
                # Each ordinary case is independent; the last two share history.
                messages = [{'role': 'user', 'content': question}]
                if ident == 'M02':
                    messages = [*memory_messages, *messages]
                trace, sources = [], []
                started = time.perf_counter()
                answer, error, model = None, None, None
                try:
                    answer, model = orchestrator.run_agent(
                        messages, 'real-eval-' + ident,
                        SimpleNamespace(id=987654, role='user'), '', trace, sources)
                except HTTPException as exc:
                    error = exc.detail.get('code') if isinstance(exc.detail, dict) else 'http_error'
                duration = (time.perf_counter() - started) * 1000
                if ident == 'M01' and answer is not None:
                    memory_messages = [{'role': 'user', 'content': question},
                                       {'role': 'assistant', 'content': answer}]
                elif ident == 'M01':
                    memory_messages = []
                chunks = {r['chunk_id']: r for r in kb.get_chunks()}
                identity_valid = all(s['chunk_id'] in chunks and
                    chunks[s['chunk_id']]['document_id'] == s['document_id'] for s in sources)
                row = {'case_id': ident, 'question': question, 'answer': answer, 'model': model,
                       'error': error, 'latency_ms': duration, 'sources': sources,
                       'source_identities_valid': identity_valid,
                       'model_calls': sum(e['event'] == 'model' for e in trace), 'trace': trace,
                       'human_review': {key: 'pending' for key in (
                           'factually_correct','evidence_supported','complete','no_hallucination',
                           'document_status_correct','tool_choice_correct')},
                       'production_mysql_history_tested': False}
                if answer is not None:
                    # Use fresh connections for completion/recovery/replay.
                    rid = 'eval-local-' + ident
                    response = {'message': answer, 'conversationId': cid, 'requestId': rid,
                                'model': model, 'sources': sources}
                    with sessions() as db:
                        repo = ConversationRepository(db, 987654)
                        turn_id, receipt = repo.reserve(cid, rid, question)
                        repo.complete(cid, turn_id, response)
                    with sessions() as db:
                        repo = ConversationRepository(db, 987654)
                        _, replay = repo.reserve(cid, rid, question)
                        history = repo.detail(cid, 100, None)
                        row['isolated_replay_equal'] = replay == response
                        row['isolated_history_sources_equal'] = history['messages'][-1]['sources'] == sources
                        if ident == 'M01':
                            memory_messages = [{k: item[k] for k in ('role','content')}
                                               for item in history['messages'][-2:]]
                records.append(row)
                dump(args.output / 'agent-results.json', records)
                print(ident, f'{duration:.0f}ms', 'calls=', row['model_calls'], 'error=', error, flush=True)
            engine.dispose()
    finally:
        knowledge.get_knowledge_retriever = original_getter
        retriever.close()
    if inventory(kb)[1] != before:
        raise RuntimeError('Business knowledge index changed')
    dump(args.output / 'agent-run.json', {
        'model': prior['preflight']['served_model'], 'index_sha256_before': before,
        'index_sha256_after': inventory(kb)[1], 'scope': 'real Qwen + real BGE + existing Chroma; isolated SQLite repository',
        'cases': len(records), 'no_production_redis_mysql_writes': True,
        'blocked': ['Authenticated live alarm/mixed/follow-up: controlled test credentials not supplied',
                    'Production MySQL replay/recovery: prohibited production-history writes; isolate environment required'],
        'failure_injection_scope': 'Separate engineering regression only; excluded from live quality scores'})


if __name__ == '__main__':
    main()
