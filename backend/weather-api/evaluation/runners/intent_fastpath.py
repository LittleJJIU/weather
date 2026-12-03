"""A-F real orchestration; synthetic domain models/tools, optional real Qwen classifier.

PYTHONPATH=. python -m evaluation.runners.intent_fastpath --output FILE
--live-classifier uses Qwen only for classification; --baseline-dir restores saved modules.
No production SQL, alarm service, RAG or GPU is accessed.
"""
import argparse
import importlib
import importlib.util
import json
import sys
import time
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

CASES=[('A','你好',False,'general_chat',[],['general_agent']),
 ('B','你好',True,'general_chat',[],['general_agent']),
 ('C','危险的呢',True,'alarm_query',[],['inspection_agent']),
 ('D','你好，查询最近三天危险告警',False,'alarm_query',[],['inspection_agent']),
 ('E','查询危险告警并根据 SOP 给建议',False,'alarm_query',['knowledge_query'],['inspection_agent','knowledge_agent']),
 ('F','不用查告警，解释危险裂缝如何处理',False,'knowledge_query',[],['knowledge_agent'])]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--baseline-dir',type=Path)
    parser.add_argument('--live-classifier',action='store_true')
    parser.add_argument('--corpus',action='store_true',help='Compare the existing fixed 79-case synthetic route corpus')
    args=parser.parse_args()
    if args.baseline_dir:
        parent=importlib.import_module('app.services.inspection_agent')
        for name in ('intent_schemas','intent_recognizer','collaboration_resolver','orchestrator','chat_debug'):
            full='app.services.inspection_agent.'+name
            spec=importlib.util.spec_from_file_location(full,args.baseline_dir/(name+'.py'))
            module=importlib.util.module_from_spec(spec);sys.modules[full]=module;spec.loader.exec_module(module)
            setattr(parent,name,module)
    from dotenv import load_dotenv
    load_dotenv('.env')
    from app.services import inspection_llm
    from app.services.inspection_agent import execution,orchestrator
    from app.services.inspection_agent.intent_recognizer import IntentRecognizer
    from app.services.inspection_agent.intent_schemas import parse_model_intent
    from app.services.inspection_agent.chat_debug import build_debug_summary
    from app.services.inspection_agent.collaboration_resolver import CollaborationResolver
    from app.services.inspection_agent.business_agents import get_agent_registry
    from app.services.inspection_agent.response_composer import ResponseComposer
    from app.services.inspection_agent.tool_registry import ALARM_TOOL,KNOWLEDGE_TOOL
    from tests.fixtures.inspection_phase5_fixtures import FlowFixture
    from tests.unit.test_inspection_intent import model_data,reply
    from tests.integration.test_inspection_agent_tools import USER,NOW,call,final
    from tests.integration.test_inspection_agent_rag_tool import PassBudget,knowledge_result
    from tests.integration.test_inspection_multi_agent import alarm_result
    from tests.unit.test_inspection_routing import context_for
    if args.corpus:
        if args.live_classifier: parser.error('--corpus uses fixed synthetic classifiers, not --live-classifier')
        from evaluation.runners.routing_corpus import evaluate,load_cases
        cases=Path(__file__).resolve().parents[2]/'evaluation/datasets/archive/legacy/routing/routes.v1.json'
        report=evaluate(load_cases(cases))
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2))
        print(json.dumps(report['metrics'],ensure_ascii=False))
        return
    original_complete=inspection_llm._complete
    records=[]
    for ident,message,history,primary,secondary,wanted in CASES:
        flow=FlowFixture();flow.setUp()
        observed={'classifier_calls':0,'recognition_ms':None,'raw_classifier':None,'agent_calls':0,'composer_calls':0}
        context=context_for(*(['查询最近三天危险告警并结合项目SOP给建议'] if history else []),message)
        if history:
            context[1]['content']='近三天共查询到2条危险裂缝告警（ID 24、26），最大宽度分别为3.2 px和2.75 px。建议核查原始图像与告警位置，保留资料，联系项目负责人安排人工复核。参考：巡检 SOP 第7.1、7.2节（草案）。'
        class ObservedRecognizer(IntentRecognizer):
            def recognize(self,*a,**kw):
                start=time.perf_counter()
                try: return super().recognize(*a,**kw)
                finally: observed['recognition_ms']=round((time.perf_counter()-start)*1000,3)
        def classify(*a,**kw):
            observed['classifier_calls']+=1
            if args.live_classifier: result=original_complete(*a,**kw)
            else:
                # Controlled reproduction of the exact reported extra alarm intent.
                result=reply(model_data(primary,['alarm_query'] if ident=='B' else secondary))
            try:
                raw=parse_model_intent(result[0].get('content'))
                observed['raw_classifier']={'primary':raw.primary_intent.value,
                    'secondary':[i.value for i in raw.secondary_intents],'confidence':raw.confidence}
            except Exception: pass
            return result
        def agent(messages,_request,**kw):
            observed['agent_calls']+=1
            tools={item['function']['name'] for item in kw.get('tools') or []}
            seen=any(item.get('role')=='tool' for item in messages)
            if ALARM_TOOL.name in tools:
                if ident=='B': return final('你好，有什么可以帮您？'),'mock-domain'
                return (final('本轮告警查询已完成。') if seen else call()),'mock-domain'
            if KNOWLEDGE_TOOL.name in tools:
                if ident=='E' and not seen: return call('{"query":"项目 SOP 处置建议"}',KNOWLEDGE_TOOL.name),'mock-domain'
                return final('一般建议人工复核并保留相关资料。'),'mock-domain'
            return final('你好。'),'mock-domain'
        def compose(messages,*a,**kw):
            observed['composer_calls']+=1
            return {'content':json.dumps({'summary':'','sections':[{'title':'建议','content':'一般建议人工复核并保留相关资料。',
                'fact_refs':[],'source_refs':[]}],'missing_parts':[]},ensure_ascii=False)},'mock-composer'
        tools={ALARM_TOOL.name:replace(ALARM_TOOL,handler=lambda _c,a:alarm_result(a)),
               KNOWLEDGE_TOOL.name:replace(KNOWLEDGE_TOOL,handler=lambda _c,a:knowledge_result(),cache_ttl=0)}
        try:
            registry=get_agent_registry()
            with patch.object(execution,'TOOLS',tools),patch.object(execution,'get_tool_runtime',return_value=flow.runtime), \
                 patch.object(execution,'TokenBudgetManager',return_value=PassBudget()),patch.object(execution,'complete_turn',side_effect=agent), \
                 patch.object(execution,'now_shanghai',return_value=NOW),patch.object(orchestrator,'now_shanghai',return_value=NOW), \
                 patch.object(inspection_llm,'_complete',side_effect=classify):
                start=time.perf_counter()
                result=orchestrator.AgentOrchestrator(recognizer=ObservedRecognizer(),registry=registry,
                    resolver=CollaborationResolver(registry,tools),scheduler=flow.scheduler,composer=ResponseComposer(compose)).run(
                    message,'intent-experiment-'+ident,USER,'synthetic-token',context_loader=lambda:context)
                duration=round((time.perf_counter()-start)*1000,3)
            intent=next((e for e in result.trace if e['event']=='intent'),{})
            route=result.routing
            record={'case':ident,'message':message,'intent':{k:intent.get(k) for k in ('primary_intent','secondary_intents','recognition_source','confidence')},
                'raw_classifier':observed['raw_classifier'],'query_is_query':result.query_resolution.is_query,
                'inherited_time':result.query_resolution.inherited_time,'query_time_range':result.query_resolution.time_range,
                'query_alarm_type':result.query_resolution.alarm_type,
                'routing':{'primary_agent':route.primary_agent,'supporting_agents':list(route.supporting_agents),
                    'supporting_origins':dict(route.supporting_origins),'mode':route.mode},
                'actual_agents':{r.agent_name:r.status for r in result.agent_results},
                'tools':[{k:e[k] for k in ('agent_name','tool_name','success','handler_executed')} for e in result.trace if e['event']=='tool_execution'],
                'expected_agents':wanted,'route_match':list(route.agent_names)==wanted,
                'intent_match':intent.get('primary_intent')==primary and intent.get('secondary_intents')==secondary,
                'unnecessary_agents':len(set(route.agent_names)-set(wanted)),
                'intent_llm_calls':observed['classifier_calls'],'recognition_ms':observed['recognition_ms'],
                'agent_llm_calls':observed['agent_calls'],'composer_llm_calls':observed['composer_calls'],
                'total_model_calls':result.trace[-1]['model_calls'],'request_ms':duration,'status':result.status,
                'alarm_failure_notice':'实时告警查询未完成' in result.content,
                'debug':build_debug_summary(result).dict()}
            records.append(record)
            print(json.dumps({k:record[k] for k in ('case','intent','routing','intent_llm_calls','total_model_calls','request_ms')},ensure_ascii=False),flush=True)
        finally: flow.doCleanups()
    tp=sum(len(set(r['routing']['supporting_agents'])&set(r['expected_agents'][1:])) for r in records)
    fp=sum(len(set(r['routing']['supporting_agents'])-set(r['expected_agents'][1:])) for r in records)
    fn=sum(len(set(r['expected_agents'][1:])-set(r['routing']['supporting_agents'])) for r in records)
    targets={ident:(primary,secondary) for ident,_,_,primary,secondary,_ in CASES}
    itp=sum(len(set(r['intent']['secondary_intents'])&set(targets[r['case']][1])) for r in records)
    ifp=sum(len(set(r['intent']['secondary_intents'])-set(targets[r['case']][1])) for r in records)
    ifn=sum(len(set(targets[r['case']][1])-set(r['intent']['secondary_intents'])) for r in records)
    metrics={'primary_intent_recall_micro':sum(r['intent']['primary_intent']==targets[r['case']][0] for r in records)/len(records),
        'secondary_intent_precision_micro':itp/(itp+ifp) if itp+ifp else 1,
        'secondary_intent_recall_micro':itp/(itp+ifn) if itp+ifn else 1,
        'intent_accuracy':sum(r['intent_match'] for r in records)/len(records),
        'primary_agent_accuracy':sum(r['routing']['primary_agent']==r['expected_agents'][0] for r in records)/len(records),
        'supporting_agent_precision':tp/(tp+fp) if tp+fp else 1,
        'supporting_agent_recall':tp/(tp+fn) if tp+fn else 1,
        'full_route_accuracy':sum(r['route_match'] for r in records)/len(records),
        'unnecessary_agent_calls':sum(r['unnecessary_agents'] for r in records),
        'intent_llm_calls':sum(r['intent_llm_calls'] for r in records),
        'total_model_calls':sum(r['total_model_calls'] for r in records),
        'total_request_ms':round(sum(r['request_ms'] for r in records),3)}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps({'baseline':bool(args.baseline_dir),
        'scope':'Real Qwen classification with synthetic domain models/tools' if args.live_classifier else 'Controlled classifier fault injection; real orchestration and synthetic models/tools',
        'metrics':metrics,'cases':records},ensure_ascii=False,indent=2))

if __name__=='__main__':main()
