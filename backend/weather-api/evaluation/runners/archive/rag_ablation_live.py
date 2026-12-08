"""Read-only live BGE/Chroma/Qwen retrieval evaluation; no production writes.

Run from weather-api with PYTHONPATH=.; --prepare resolves source quotations,
not retrieval results, to proposed gold IDs. Human approval remains explicit.
"""
import argparse
import csv
import hashlib
import json
import logging
import os
import statistics
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import chromadb
import requests
from chromadb.config import Settings
from dotenv import load_dotenv

from app.services import inspection_llm
from app.services.inspection_agent.memory import ChineseEmbeddingFunction
from app.services.inspection_agent.rag import (
    DocumentLoader, KnowledgeBase, InspectionKnowledgeRetriever, RetrievalConfig,
    StructuredChunker,
)
from app.services.inspection_agent.rag.retrieval import QwenRetrievalClient
from evaluation.metrics.ranking import percentile, quality

BACKEND = Path(__file__).resolve().parents[2]
ROOT = BACKEND.parents[1]
FIXTURE = BACKEND / 'evaluation/datasets/rag'
CASES = BACKEND / 'evaluation/datasets/archive/legacy/rag/live_retrieval.v1.json'
QUESTION_SPEC = FIXTURE / 'live_question_spec.v1.json'
ANNOTATION_REVIEW = FIXTURE / 'live_annotation_review.v1.json'
INDEX_INVENTORY = FIXTURE / 'live_index_inventory.v1.json'
REPORTS = ROOT / 'docs/experiments/inspection-rag'
GROUPS = {'A': (False, False), 'B': (True, False),
          'C': (False, True), 'D': (True, True)}


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False,
                                     sort_keys=True).encode()).hexdigest()


def load_cases(path=CASES):
    value = json.loads(Path(path).read_text(encoding='utf-8'))
    if isinstance(value, list):
        return value
    return [dict(query_id=item['case_id'], category=next(
                    (tag for tag in item['tags'] if tag not in {'rag','live-corpus','source_reviewed','human_verified'}),
                    'unknown'), query=item['message'],
                 answerable=item['expected'].get('answerable'),
                 expected_answer_points='; '.join(item['expected'].get('response_facts', [])),
                 gold_chunk_ids=item['expected'].get('gold_chunk_ids', []),
                 gold_document_ids=item['expected'].get('gold_document_ids', []),
                 annotation_status=item.get('annotation_status', 'unreviewed'),
                 human_verified=item.get('human_verified', False)) for item in value['cases']]


class ExistingKnowledgeBase(KnowledgeBase):
    """Reuse query implementation without get-or-create, lock mkdir or imports."""
    def __init__(self):
        self.collection_name = 'inspection_knowledge'
        path = KnowledgeBase._configured_path(
            os.getenv('INSPECTION_CHROMA_PATH'), BACKEND / 'data/inspection-chroma', BACKEND)
        if not (path / 'chroma.sqlite3').is_file():
            raise RuntimeError('Existing Chroma database is required; refusing to create one')
        self.persist_path = str(path)
        self.client = chromadb.PersistentClient(
            path=str(path), settings=Settings(anonymized_telemetry=False))
        self._collection = self.client.get_collection(self.collection_name, embedding_function=None)
        self.embedding_model = self._collection.metadata.get('embedding_model', '')
        if 'bge-small-zh-v1.5' not in self.embedding_model:
            raise RuntimeError('Expected existing BAAI/bge-small-zh-v1.5 model identifier')
        self._validate_collection(self._collection)
        self.embedding_function = ChineseEmbeddingFunction(
            model_name=self.embedding_model,
            device=os.getenv('INSPECTION_RAG_EMBEDDING_DEVICE') or
                   os.getenv('INSPECTION_EMBEDDING_DEVICE', 'cpu'))
        self.embedding_function.local_only = True
        document_root = KnowledgeBase._configured_path(
            os.getenv('INSPECTION_RAG_DOCUMENT_ROOT'), ROOT / 'docs/knowledge', BACKEND)
        self.loader = DocumentLoader([document_root])
        self.chunker = StructuredChunker()
        self.queries = []

    def search(self, query, top_k=5, doc_type=None):
        self.queries.append(query)
        return super().search(query, top_k, doc_type)

    def import_prepared(self, *_args, **_kwargs):
        raise RuntimeError('Read-only evaluation')

    def delete_document(self, *_args, **_kwargs):
        raise RuntimeError('Read-only evaluation')


def inventory(kb):
    rows = kb.get_chunks()
    return rows, digest(rows)


def prepare_cases(kb, rows):
    specs = json.loads(QUESTION_SPEC.read_text(encoding='utf-8'))
    cases, reviews = [], []
    for index, (category, query, document_id, quotations, answer) in enumerate(specs, 1):
        evidence = []
        for quote in quotations:
            matches = [r for r in rows if r['document_id'] == document_id and quote in r['content']]
            if not matches:
                raise ValueError(f'Q{index:02d}: source quotation does not exist: {quote}')
            evidence.extend({key: r.get(key) for key in (
                'document_id', 'chunk_id', 'section', 'document_version', 'content_hash')}
                | {'quote': quote, 'evidence_text': r['content']} for r in matches)
        by_id = {r['chunk_id']: r for r in evidence}
        case = dict(query_id=f'Q{index:02d}', category=category, query=query,
                    answerable=document_id is not None,
                    expected_answer_points=answer, evidence=list(by_id.values()),
                    gold_chunk_ids=sorted(by_id),
                    gold_document_ids=sorted({r['document_id'] for r in evidence}),
                    annotation_status='pending_independent_review', human_verified=False)
        cases.append(case)
        reviews.append(dict(query_id=case['query_id'], status='pending_independent_review',
                            human_review='pending', notes='Source quotations resolved without vector search.'))
    proposal = REPORTS / ('annotation-proposal-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    proposal.mkdir(parents=True, exist_ok=False)
    dump(proposal / 'cases.json', cases)
    dump(proposal / 'annotation_review.json', {
        'method': 'Source-authored questions and exact quotation binding; independent semantic review required.',
        'human_review_complete': False, 'reviews': reviews})
    dump(proposal / 'index-inventory.json', {
        'collection': kb.collection_name, 'snapshot_sha256': digest(rows),
        'document_count': kb.stats().document_count, 'chunk_count': len(rows),
        'embedding_model_id': kb.embedding_model,
        'chunks': [{key: r.get(key) for key in (
            'chunk_id', 'document_id', 'title', 'section', 'page', 'source',
            'chunk_index', 'document_version', 'knowledge_status', 'approval_status',
            'content_hash')} for r in rows]})
    print(f'Prepared {len(cases)} proposed cases at {proposal}; versioned gold was not overwritten.')


class LiveQwen(QwenRetrievalClient):
    """Calls the unchanged production adapter and audits completed calls."""
    def __init__(self):
        self.calls = []
        self.active = 0
        self.condition = threading.Condition()

    def complete(self, prompt, system_prompt, request_id):
        started = time.perf_counter()
        record = {'stage': 'rewrite' if '改写器' in system_prompt else 'rerank',
                  'success': False, 'error': None, 'token_usage': 'unavailable'}
        with self.condition:
            self.active += 1
            self.calls.append(record)
        try:
            text = super().complete(prompt, system_prompt, request_id)
            record['success'] = True
            record['response'] = text[:12000]
            return text
        except Exception as exc:
            record['error'] = type(exc).__name__
            raise
        finally:
            record['latency_ms'] = (time.perf_counter() - started) * 1000
            with self.condition:
                self.active -= 1
                self.condition.notify_all()

    def drain(self):
        # Existing timeout cancellation cannot stop an in-flight requests call.
        # Drain it before the next query, avoiding accidental concurrent load.
        with self.condition:
            if not self.condition.wait_for(lambda: self.active == 0, timeout=115):
                raise RuntimeError('Previous live Qwen request remains active; stop evaluation')


class AuditLog(logging.Handler):
    def __init__(self):
        super().__init__()
        self.events = []

    def emit(self, record):
        if 'failed;' in record.getMessage():
            self.events.append(record.getMessage())


def live_preflight(kb):
    if QwenRetrievalClient.complete.__module__ != 'app.services.inspection_agent.rag.retrieval':
        raise RuntimeError('Patched/mock Qwen boundary rejected')
    if inspection_llm._complete.__module__ != 'app.services.inspection_llm':
        raise RuntimeError('Patched/mock model adapter rejected')
    if requests.sessions.Session.request.__module__ != 'requests.sessions':
        raise RuntimeError('Patched/mock HTTP transport rejected')
    base, model, key = inspection_llm.load_settings('rag-real-preflight')
    with requests.Session() as session:
        session.trust_env = False
        reply = session.get(base + '/models', headers={'Authorization': 'Bearer ' + key},
                            timeout=(3, 10), allow_redirects=False)
        reply.raise_for_status()
        available = [item['id'] for item in reply.json()['data']]
    if model not in available or 'qwen3' not in model.lower():
        raise RuntimeError('Configured real Qwen3 model not served')
    started = time.perf_counter()
    vector = kb._embed(['巡检知识库预热'])
    probe = LiveQwen()
    probe.complete('只回复：就绪', '你是测试助手。/no_think', 'rag-real-warmup')
    return {'served_model': model, 'embedding_dimension': len(vector[0]),
            'warmup_ms': (time.perf_counter() - started) * 1000,
            'qwen_boundary': 'production QwenRetrievalClient -> complete_summary -> HTTP',
            'token_usage': 'unavailable; production adapter discards upstream usage'}



def summarize(records):
    summary = {}
    for group in sorted({r['group'] for r in records}):
        items = [r for r in records if r['group'] == group]
        eligible = [r for r in items if r['quality_eligible']]
        human = [r for r in eligible if r['human_verified']]
        latencies = [r['latency_ms'] for r in items]
        scores = {key: statistics.mean(r[key] for r in eligible) if eligible else None
                  for key in ('hit_at_3', 'hit_at_5', 'recall_at_3', 'recall_at_5', 'reciprocal_rank')}
        doc_scores = {key: statistics.mean(r['document_metrics'][key] for r in eligible)
                      if eligible else None for key in scores}
        by_stage = {}
        for stage in ('rewrite', 'rerank'):
            attempted = [r for r in items if r[stage + '_attempted']]
            successes = sum(r[stage + '_success'] is True for r in attempted)
            by_stage[stage] = {'attempts': len(attempted), 'successes': successes,
                               'fallbacks': len(attempted) - successes,
                               'success_rate': successes / len(attempted) if attempted else None}
        summary[group] = {
            'observations': len(items), 'exploratory_labeled_observations': len(eligible),
            'human_verified_observations': len(human),
            'exploratory_chunk_metrics': scores, 'exploratory_document_metrics': doc_scores,
            'formal_human_verified_metrics': None if not human else {
                key: statistics.mean(r[key] for r in human) for key in scores},
            'mean_latency_ms': statistics.mean(latencies),
            'p50_latency_ms': statistics.median(latencies),
            'p95_latency_ms': percentile(latencies, .95), 'max_latency_ms': max(latencies),
            'errors': sum(bool(r['error']) for r in items),
            'retrieval_timeouts': sum(r['retrieval_timeout'] for r in items),
            'qwen_calls': sum(len(r['qwen_calls']) for r in items),
            'qwen_calls_per_question': statistics.mean(len(r['qwen_calls']) for r in items),
            'qwen_http_failures': sum(not c['success'] for r in items for c in r['qwen_calls']),
            'qwen_timeout_fallbacks': sum('Timeout' in event for r in items for event in r['fallback_events']),
            'token_usage': 'unavailable', **by_stage}
    return summary


def evaluate(kb, cases, args, output):
    rows, original_digest = inventory(kb)
    expected = json.loads(INDEX_INVENTORY.read_text())
    if expected['snapshot_sha256'] != original_digest:
        raise RuntimeError('Index differs from annotation snapshot; refusing stale gold')
    known = {r['chunk_id'] for r in rows}
    for case in cases:
        if not set(case['gold_chunk_ids']) <= known:
            raise RuntimeError('Gold references missing chunks')
    metadata = {
        'git_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        'started_at': datetime.now(timezone.utc).isoformat(), 'index_sha256_before': original_digest,
        'collection': kb.collection_name, 'embedding_model': 'BAAI/bge-small-zh-v1.5',
        'stored_embedding_model_id': kb.embedding_model, 'documents': kb.list_documents(),
        'chunk_count': len(rows), 'questions': len(cases),
        'cases_sha256': digest(cases), 'repeats': args.repeats,
        'timeout_seconds': args.timeout, 'candidate_k': 10, 'top_k': 5,
        'rewrite_count': 2, 'rerank_summary_chars': 300,
        'quality_status': 'exploratory unless explicitly human_verified',
        'preflight': live_preflight(kb)}
    dump(output / 'run-config.json', metadata)
    records = []
    for repetition in range(args.repeats):
        for index, case in enumerate(cases):
            order = list(args.groups)
            shift = (index + repetition) % len(order)
            order = order[shift:] + order[:shift]
            for group in order:
                rewrite, rerank = GROUPS[group]
                config = RetrievalConfig(top_k=5, candidate_k=10,
                    timeout_seconds=args.timeout, rewrite_count=2, rerank_summary_chars=300,
                    rewrite_enabled=rewrite, rerank_enabled=rerank)
                qwen = LiveQwen()
                if type(qwen) is not LiveQwen:
                    raise RuntimeError('Mock Qwen rejected')
                retriever = InspectionKnowledgeRetriever(kb, config, qwen)
                audit = AuditLog()
                log = logging.getLogger('app.services.inspection_agent.rag.retrieval')
                log.addHandler(audit)
                kb.queries = []
                started = time.perf_counter()
                error, results, timeout = None, [], False
                try:
                    results = retriever.search(case['query'], 5)
                except Exception as exc:
                    error = type(exc).__name__
                    timeout = isinstance(exc.__cause__, TimeoutError)
                latency = (time.perf_counter() - started) * 1000
                qwen.drain()
                retriever.close()
                log.removeHandler(audit)
                ids = [r['chunk_id'] for r in results]
                docs = list(dict.fromkeys(r['document_id'] for r in results))
                eligible = (case['answerable'] and case['annotation_status'] in
                            {'source_reviewed', 'human_verified'} and bool(case['gold_chunk_ids']))
                metrics = quality(ids, case['gold_chunk_ids'] if eligible else [])
                record = {
                    'query_id': case['query_id'], 'query': case['query'], 'category': case['category'],
                    'group': group, 'repetition': repetition + 1, 'answerable': case['answerable'],
                    'quality_eligible': eligible, 'human_verified': case['human_verified'],
                    'retrieved_chunk_ids': ids, 'retrieved_document_ids': docs,
                    'gold_chunk_ids': case['gold_chunk_ids'], 'rank': list(range(1, len(ids)+1)),
                    **metrics, 'document_metrics': quality(docs, case['gold_document_ids'] if eligible else []),
                    'latency_ms': latency, 'error': error, 'retrieval_timeout': timeout,
                    'rewrite_attempted': rewrite,
                    'rewrite_success': (len(kb.queries) > 1 and not any('rewrite failed' in e for e in audit.events)) if rewrite else None,
                    'rerank_attempted': rerank and any(c['stage'] == 'rerank' for c in qwen.calls),
                    'rerank_success': bool(results and results[0]['reranked']) if rerank else None,
                    'executed_queries': list(kb.queries), 'qwen_calls': qwen.calls,
                    'fallback_events': audit.events,
                    'results': [{key: r.get(key) for key in (
                        'chunk_id', 'document_id', 'title', 'section', 'document_version',
                        'vector_score', 'rank', 'reranked')} for r in results]}
                records.append(record)
                dump(output / 'retrieval-detail.json', records)
                print(f"{case['query_id']} {group} {latency:.0f}ms rewrite={record['rewrite_success']} rerank={record['rerank_success']} error={error}", flush=True)
        # A concurrent administrator edit invalidates a comparison; preserve partial data.
        if inventory(kb)[1] != original_digest:
            raise RuntimeError('Index changed during experiment; results invalid')
    metadata['index_sha256_after'] = inventory(kb)[1]
    metadata['finished_at'] = datetime.now(timezone.utc).isoformat()
    dump(output / 'run-config.json', metadata)
    dump(output / 'retrieval-summary.json', summarize(records))
    fields = ['query_id','query','group','repetition','retrieved_chunk_ids','retrieved_document_ids',
              'gold_chunk_ids','rank','hit_at_3','hit_at_5','recall_at_3','recall_at_5',
              'reciprocal_rank','latency_ms','rewrite_success','rerank_success','error']
    with (output / 'retrieval-results.csv').open('w', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for record in records:
            writer.writerow({k: json.dumps(record[k], ensure_ascii=False) if isinstance(record[k], list)
                             else record[k] for k in fields})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepare', action='store_true')
    parser.add_argument('--cases', type=Path, default=CASES)
    parser.add_argument('--groups', nargs='+', choices=GROUPS, default=list(GROUPS))
    parser.add_argument('--repeats', type=int, choices=range(1, 4), default=1)
    parser.add_argument('--timeout', type=float, default=10)
    parser.add_argument('--limit', type=int, help='Explicit pilot only; not full comparison')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    load_dotenv(BACKEND / '.env')
    kb = ExistingKnowledgeBase()
    if args.prepare:
        prepare_cases(kb, inventory(kb)[0])
        return
    output = args.output or REPORTS / ('run-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    output.mkdir(parents=True, exist_ok=False)
    cases = load_cases(args.cases)
    if args.limit:
        cases = cases[:args.limit]
    evaluate(kb, cases, args, output)


if __name__ == '__main__':
    main()
