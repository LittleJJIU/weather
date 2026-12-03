"""Request-local performance study. Real Qwen + existing read-only BGE/Chroma, synthetic alarms.

PYTHONPATH=. python -m evaluation.runners.performance_study --mode live --runs 5 --output DIR
Use --mode mock for offline contract experiments. --ablation adds R2/R3/R4 five-run D groups.
All request limits, tool timeouts and production RAG defaults remain unchanged.
"""
import argparse
import json
import math
import statistics
import threading
import time
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

QUESTIONS={'A':'你好','B':'查询最近三天危险裂缝告警','C':'危险裂缝应该如何人工复核？',
           'D':'查询最近三天危险裂缝告警，并结合 SOP 给出处置建议'}
FIELDS=('total_ms','intent_ms','general_agent_ms','inspection_agent_ms','knowledge_agent_ms','rag_total_ms',
        'rag_rewrite_ms','rag_retrieval_ms','rag_rerank_ms','knowledge_agent_model_ms','composer_remaining_ms','composer_ms')


def stats(values):
    values=sorted(v for v in values if v is not None)
    if not values:return {'n':0,'mean':None,'p50':None,'p95':None,'max':None}
    return {'n':len(values),'mean':round(statistics.mean(values),3),'p50':round(statistics.median(values),3),
        'p95':round(values[max(0,math.ceil(len(values)*.95)-1)],3),'max':round(max(values),3)}


def write_report(folder, records, metadata):
    groups={}
    for row in records: groups.setdefault(row['group']+'-'+row['case'],[]).append(row)
    summary={}
    lines=['# Multi-Agent 阶段耗时与 Composer 超时诊断','',json.dumps(metadata,ensure_ascii=False,indent=2),'',
      '同一部署依次执行；A/B/C/D 按轮次交错。每场景至少五次。P95 使用 nearest-rank，n=5 时等于最大值，仅供诊断。',
      'live：分类、领域 Agent、Composer、Rewrite/Rerank 均使用真实 Qwen，检索使用既有本机 BGE/Chroma；告警数据为固定合成值。mock：模型/向量结果均为替身。不是生产告警服务验收。',
      '所有耗时都是客户端墙钟时间。并行/后台阶段可重叠，不能相加得到 total_ms。null 表示未执行；incomplete_stages 为截至请求关闭的未完成测量。',
      'model_calls 是已启动的模型适配器尝试总数；budget_model_calls 保留原控制器计数。两者差异来自原有 RAG 线程池中的独立模型调用，不是本轮新增调用。',
      '缓存每次请求隔离以保持可比；Embedding 模型/索引对象复用。首轮包含冷启动。后台已超时调用在样本之间等待排空，drain_ms 不计入请求耗时。','']
    for key,rows in groups.items():
        summary[key]={'samples':len(rows),'timing':{f:stats([r['timing'].get(f) for r in rows]) for f in FIELDS},
            'model_calls':stats([r['timing'].get('model_calls') for r in rows]),
            'timeouts':sum(r['timed_out'] for r in rows),'composer_modes':{m:sum(r['composer_mode']==m for r in rows) for m in sorted({r['composer_mode'] for r in rows})},
            'fallback_reasons':{m:sum(r['composer_fallback_reason']==m for r in rows) for m in sorted({r['composer_fallback_reason'] for r in rows})},
            'rag_calls':sum(r['rag_calls'] for r in rows),'chunks':stats([r['returned_chunks'] for r in rows]),
            'topic_precision':stats([r['topic_precision'] for r in rows]),'source_identity_valid':all(r['source_identity_valid'] for r in rows),
            'answers_with_sources':sum(bool(r['sources']) for r in rows)}
        lines+=['## '+key,'','|阶段 ms|n|均值|P50|P95|最大|','|---|---:|---:|---:|---:|---:|']
        for field in FIELDS:
            value=summary[key]['timing'][field]
            lines.append('|'+field+'|'+'|'.join(str(value[k]) for k in ('n','mean','p50','p95','max'))+'|')
        lines+=['', '超时次数：'+str(summary[key]['timeouts'])+'；Composer：'+json.dumps(summary[key]['composer_modes'],ensure_ascii=False)+
            '；fallback：'+json.dumps(summary[key]['fallback_reasons'],ensure_ascii=False),'',
            '|轮次|总耗时 ms|模型总/预算|各阶段模型次数|Agent 状态|Composer|原因|召回 Chunk|主题相关比例|剩余预算 ms|',
            '|---|---:|---|---|---|---|---|---:|---|---:|']
        for r in rows:
            t=r['timing'];lines.append('|'+ '|'.join(map(str,(r['run'],t['total_ms'],str(t['model_calls'])+'/'+str(t['budget_model_calls']),
              json.dumps(t['model_calls_by_stage']),json.dumps(r['agents']),r['composer_mode'],r['composer_fallback_reason'],r['returned_chunks'],r['topic_precision'],t['composer_remaining_ms'])))+'|')
        lines+=['']
    lines+=['## 质量检查边界','',
      '主题相关性为预先声明的代理指标：SOP 第7.1/7.2节和裂缝说明第8节；按返回 Chunk 的文档类型与章节判断，不以速度推断相关性。不能替代独立人工盲审。',
      '最终 sources 身份与索引逐条核对；没有审计来源不计为引用成功。source_identity_valid 对空列表为真，必须与 sources 数量/answers_with_sources 一起看。',
      '本轮没有调整超时、预算、主辅路由、工具权限或检索策略；消融只替换本实验 retriever 实例的两个开关。未采集逐请求服务端排队时长/纯 GPU 推理分解，模型调用墙钟时间包含分词预算处理、HTTP、服务端排队和生成。','']
    (folder/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    (folder/'report.md').write_text('\n'.join(lines).replace('|None', '|null'))
    (folder/'runs.json').write_text(json.dumps({'metadata':metadata,'runs':records},ensure_ascii=False,indent=2))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode',choices=('live','mock'),required=True)
    parser.add_argument('--runs',type=int,default=5)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--ablation',action='store_true')
    parser.add_argument('--ablation-only',action='store_true',help='Run R2/R3/R4 D groups, reusing a separately recorded R1 baseline')
    args=parser.parse_args()
    if args.runs<5:parser.error('At least five runs are required')
    args.output.mkdir(parents=True,exist_ok=True)
    from dotenv import load_dotenv
    load_dotenv('.env')
    from app.services.inspection_agent import execution,orchestrator
    from app.services.inspection_agent.rag import InspectionKnowledgeRetriever,RetrievalConfig
    from app.services.inspection_agent.rag.retrieval import QwenRetrievalClient
    from app.services.inspection_agent.tools import knowledge
    from app.services.inspection_agent.tool_registry import TOOLS,ALARM_TOOL
    from app.services.inspection_agent.request_control import OrchestrationLimits
    from app.services.inspection_agent.time_ranges import SHANGHAI
    from tests.fixtures.inspection_phase5_fixtures import FlowFixture
    from tests.integration.test_inspection_agent_tools import USER,final,call
    from tests.integration.test_inspection_agent_rag_tool import PassBudget
    from tests.unit.test_inspection_intent import reply,model_data
    from tests.unit.test_inspection_routing import context_for
    from tests.fixtures.composer_compact_fixtures import inputs
    from tests.integration.test_inspection_rag_retrieval import FakeKnowledgeBase,FakeQwen
    live=args.mode=='live'; before_hash=None
    if live:
        from evaluation.runners.archive.rag_ablation_live import ExistingKnowledgeBase,inventory
        kb=ExistingKnowledgeBase();index,before_hash=inventory(kb)
    else:
        kb=FakeKnowledgeBase(); index=[]
    class Client(QwenRetrievalClient):
        def __init__(self):self.condition=threading.Condition();self.active=0;self.calls=[]
        def complete(self,prompt,system_prompt,request_id):
            record={'stage':'rag_rewrite' if '改写器' in system_prompt else 'rag_rerank','success':False}
            with self.condition:self.active+=1;self.calls.append(record)
            start=time.monotonic()
            try:
                result=super().complete(prompt,system_prompt,request_id) if live else FakeQwen().complete(prompt,system_prompt,request_id)
                record['success']=True;return result
            finally:
                record['duration_ms']=round((time.monotonic()-start)*1000,3)
                with self.condition:self.active-=1;self.condition.notify_all()
        def drain(self):
            with self.condition:
                while self.active:self.condition.wait(1)
    class Retriever(InspectionKnowledgeRetriever):
        def __init__(self,*a,**kw):super().__init__(*a,**kw);self.observed=[];self.active=0;self.condition=threading.Condition()
        def search(self,*a,**kw):
            record={'count':0,'topic_count':0}
            with self.condition:self.active+=1;self.observed.append(record)
            try:
                result=super().search(*a,**kw);record['count']=len(result)
                record['topic_count']=sum((r.get('doc_type')=='sop' and ('7.1' in r['section'] or '7.2' in r['section'])) or
                    ('裂缝' in r['title'] and '8.' in r['section']) for r in result)
                record['sources']=[{k:r[k] for k in ('document_id','chunk_id','title','section')} for r in result]
                return result
            finally:
                with self.condition:self.active-=1;self.condition.notify_all()
        def drain(self):
            with self.condition:
                while self.active:self.condition.wait(1)
    config=RetrievalConfig.from_env()
    clients={};retrievers={}
    groups={'R1':(config.rewrite_enabled,config.rerank_enabled)}
    if args.ablation or args.ablation_only:groups.update(R2=(False,True),R3=(True,False),R4=(False,False))
    for group,(rewrite,rerank) in groups.items():
        clients[group]=Client();retrievers[group]=Retriever(kb,replace(config,rewrite_enabled=rewrite,rerank_enabled=rerank),clients[group])
    data,_=inputs();alarm_records=deepcopy(data.verified_facts[0]['data']['records'])
    def alarm(_ctx,values):return {'success':True,'source':'synthetic-performance-fixture',**values,'total':2,'returned_count':2,'records':deepcopy(alarm_records)}
    fixed=datetime(2026,11,23,tzinfo=SHANGHAI)
    indexed={r['chunk_id']:r for r in index}
    metadata={'mode':args.mode,'scope':'Real Qwen and read-only BGE/Chroma; synthetic alarms' if live else 'Mock models and retrieval; real orchestration',
        'request_limits':asdict(OrchestrationLimits()),'rag_config':asdict(config),'index_sha256_before':before_hash,
        'quality_rubric':'SOP sections 7.1/7.2 or crack guide section 8; metadata proxy, not human blind relevance judgment',
        'cache_policy':'fresh isolated test ToolRuntime per request','cold_first_round':True,'ablation_only':args.ablation_only,'rag_groups':groups,'fixed_business_time':fixed.isoformat()}
    records=[]
    schedule=([(group,'D',n) for n in range(1,args.runs+1) for group in ('R2','R3','R4')] if args.ablation_only
              else [('R1',case,n) for n in range(1,args.runs+1) for case in QUESTIONS])

    try:
        for group,case,n in schedule:
            flow=FlowFixture();flow.setUp(); retriever=retrievers[group]; client=clients[group]
            observed_start=len(retriever.observed);calls_start=len(client.calls)
            vector_start=len(kb.queries) if live else len(kb.calls)
            tools={**TOOLS,ALARM_TOOL.name:replace(ALARM_TOOL,handler=alarm)}
            patches=[patch.object(execution,'TOOLS',tools),patch.object(execution,'get_tool_runtime',return_value=flow.runtime),
                patch.object(execution,'now_shanghai',return_value=fixed),patch.object(orchestrator,'now_shanghai',return_value=fixed),
                patch.object(knowledge,'get_knowledge_retriever',return_value=retriever)]
            if not live:
                from app.services import inspection_llm
                def complete(messages,request_id,**kw):
                    names={t['function']['name'] for t in kw.get('tools') or []};seen=any(m.get('role')=='tool' for m in messages)
                    if 'get_recent_alarms' in names:return (final('查询已完成。') if seen else call()),'mock'
                    if 'search_inspection_knowledge' in names:
                        if case=='D' and not seen:return call('{"query":"巡检 SOP 人工复核"}','search_inspection_knowledge'),'mock'
                        return final('一般建议人工复核并保留相关资料。'),'mock'
                    return final('你好。'),'mock'
                def model(messages,request_id,prompt,**kw):
                    name=kw.get('response_format',{}).get('json_schema',{}).get('name')
                    if name=='inspection_intent':return reply(model_data({'B':'alarm_query','C':'knowledge_query','D':'alarm_query'}.get(case,'general_chat'),['knowledge_query'] if case=='D' else []))
                    return {'content':json.dumps({'summary':'','sections':[{'title':'建议','content':'一般建议人工复核并保留相关资料。','fact_refs':[],'source_refs':[]}],'missing_parts':[]},ensure_ascii=False)},'mock'
                patches += [patch.object(execution,'TokenBudgetManager',return_value=PassBudget()),patch.object(execution,'complete_turn',side_effect=complete),
                            patch.object(inspection_llm,'_complete',side_effect=model)]
            try:
                for p in patches:p.start()
                outcome=orchestrator.AgentOrchestrator(scheduler=flow.scheduler).run(QUESTIONS[case],'timing-'+case+'-'+str(n),USER,'synthetic-token',context_loader=lambda:context_for(QUESTIONS[case]))
                drain_start=time.monotonic();retriever.drain();client.drain();drain_ms=round((time.monotonic()-drain_start)*1000,3)
                hits=retriever.observed[observed_start:];returned=sum(h['count'] for h in hits);relevant=sum(h['topic_count'] for h in hits)
                valid=all(set(s)=={'document_id','chunk_id','title','section'} and s['chunk_id'] in indexed and all(indexed[s['chunk_id']].get(k)==s.get(k)
                          for k in ('document_id','chunk_id','title','section')) for s in outcome.sources) if live else True
                row={'group':group,'case':case,'run':n,'timing':outcome.timing,'agents':{r.agent_name:r.status for r in outcome.agent_results},
                    'routing':{'primary_agent':outcome.routing.primary_agent,'supporting_agents':outcome.routing.supporting_agents,'mode':outcome.routing.mode},
                    'agent_answer_chars':{r.agent_name:len(r.content) for r in outcome.agent_results},
                    'composer_mode':outcome.composer_mode,'composer_success':outcome.composer_mode=='llm','composer_fallback_reason':outcome.composer_fallback_reason,
                    'status':outcome.status,'error_code':outcome.error_code,'timed_out':'timeout' in (outcome.error_code+' '+outcome.composer_fallback_reason),
                    'rag_calls':len(hits),'vector_queries':(len(kb.queries) if live else len(kb.calls))-vector_start,'returned_chunks':returned,'topic_precision':relevant/returned if returned else None,
                    'sources':outcome.sources,'source_identity_valid':valid,'answer_chars':len(outcome.content),
                    'answer':outcome.content,'reference_shown':bool(outcome.sources) and ('参考：' in outcome.content or '参考依据' in outcome.content),
                    'draft_disclosed':'草案' in outcome.content,'background_drain_ms':drain_ms,'rag_model_attempts':client.calls[calls_start:],
                    'inspection_evidence_preserved':('ID=24' in outcome.content and 'ID=26' in outcome.content) if case in ('B','D') else None}
                records.append(row)
                if args.ablation and group=='R1' and case=='D' and n==args.runs:
                    base=[r for r in records if r['case']=='D']
                    med=lambda key:statistics.median([r['timing'][key] for r in base if r['timing'].get(key) is not None] or [0])
                    k,i,rag=med('knowledge_agent_ms'),med('inspection_agent_ms'),med('rag_total_ms')
                    run_ablation=k>1.25*i and rag>.25*k and any(r['rag_calls'] for r in base)
                    metadata['ablation_decision']={'executed':run_ablation,'knowledge_median_ms':k,'inspection_median_ms':i,'rag_median_ms':rag,
                        'criterion':'knowledge > 1.25 * inspection and RAG > 25% of knowledge, with actual RAG calls'}
                    if run_ablation:schedule.extend((g,'D',number) for number in range(1,args.runs+1) for g in ('R2','R3','R4'))
                write_report(args.output,records,metadata)
                print(json.dumps({'group':group,'case':case,'run':n,'total_ms':outcome.timing.get('total_ms'),'calls':outcome.timing.get('model_calls'),
                    'mode':outcome.composer_mode,'fallback':outcome.composer_fallback_reason,'rag_calls':len(hits)},ensure_ascii=False),flush=True)
            finally:
                for p in reversed(patches):p.stop()
                flow.doCleanups()
        if live:
            metadata['index_sha256_after']=inventory(kb)[1]
            metadata['index_unchanged']=metadata['index_sha256_after']==before_hash
        write_report(args.output,records,metadata)
    finally:
        for r in retrievers.values():r.close()

if __name__=='__main__':main()
