"""Real configured Qwen; explicitly synthetic business/RAG handlers. No forced intents."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
from unittest.mock import patch
import time

CASES = [
 ('alarm','查询最近三天危险裂缝告警。',False,False,()),
 ('followup','普通的呢',False,False,('查询最近三天危险裂缝告警。',)),
 ('image','帮我检测这张图片中的裂缝。',True,False,()),
 ('both','查询最近三天危险告警，同时检测当前图片。',True,False,()),
 ('alarm_sop','查询最近三天危险告警，并根据项目SOP给出人工复核建议。',False,False,()),
 ('image_explanation','检测图片，并解释裂缝宽度及需要注意的问题。',True,False,()),
 ('knowledge','解释语义分割的基本原理。',False,False,()),
 ('parallel_theory','检测这张图片，同时独立解释语义分割的基本原理。',True,False,()),
 ('failure_independent','检测这张图片，同时独立解释语义分割的基本原理。',True,True,()),
 ('failure_dependent','检测这张图片，根据本次检测结果给出复核建议。',True,True,()),
 ('width_difference','检测图片，最大宽度与平均宽度相差多少？',True,False,()),
 ('veto','不要检测图片，只解释语义分割的基本原理。',True,False,()),
]

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True);p.add_argument('--only',nargs='*');args=p.parse_args()
    from dotenv import load_dotenv
    load_dotenv('.env')
    from tests.fixtures.inspection_phase5_fixtures import FlowFixture, IMAGE
    from tests.integration.test_inspection_agent_tools import USER
    from tests.unit.test_inspection_routing import context_for
    from tests.integration.test_inspection_multi_agent import alarm_result
    from tests.integration.test_inspection_agent_rag_tool import knowledge_result
    from tests.unit.test_inspection_unified_facts import METRICS
    from app.services import inspection_llm
    from app.services.inspection_agent import execution,orchestrator
    from app.services.inspection_agent.execution_planner import ExecutionPlanner
    from app.services.inspection_agent.business_agents import get_agent_registry
    from app.services.inspection_agent.tool_registry import ALARM_TOOL,SEGMENT_TOOL,KNOWLEDGE_TOOL
    from app.services.inspection_agent.request_timing import MODEL_STAGE
    complete=inspection_llm._complete;records=[]
    args.output.parent.mkdir(parents=True,exist_ok=True)
    for ident,message,image,failure,history in CASES:
        if args.only and ident not in args.only:continue
        flow=FlowFixture();flow.setUp();calls=[];tools_called=[];started=time.monotonic()
        def observe(messages,request_id,*a,**kw):
            row={'stage':MODEL_STAGE.get(),'started_ms':round((time.monotonic()-started)*1000,3)};calls.append(row)
            try:
                response,model=complete(messages,request_id,*a,**kw);row['model']=model
                if row['stage']=='knowledge_agent': row['proposal']=response.get('content')
                return response,model
            finally:row['finished_ms']=round((time.monotonic()-started)*1000,3)
        def alarm(ctx,arguments):
            tools_called.append({'tool':'get_recent_alarms','at_ms':round((time.monotonic()-started)*1000,3)})
            return alarm_result(arguments)
        def segment(ctx,arguments):
            tools_called.append({'tool':'segment_crack_image','at_ms':round((time.monotonic()-started)*1000,3)})
            if failure:raise RuntimeError('synthetic segmentation failure')
            return {'success':True,'result_id':'e'*32,'attachment_id':IMAGE['id'],'overlay_attachment_id':'f'*32,
                'metrics':dict(METRICS),'result_url':'/api/v1/agent/inspection/perception-results/'+'e'*32}
        def knowledge(ctx,arguments):
            tools_called.append({'tool':'search_inspection_knowledge','at_ms':round((time.monotonic()-started)*1000,3)})
            value=knowledge_result();value['chunks'][0]['content']='建议对照原图复查分割边界，保留同尺度复测记录，交专业人员评估。';return value
        tools={ALARM_TOOL.name:replace(ALARM_TOOL,handler=alarm),SEGMENT_TOOL.name:replace(SEGMENT_TOOL,handler=segment),KNOWLEDGE_TOOL.name:replace(KNOWLEDGE_TOOL,handler=knowledge,cache_ttl=0)}
        context=context_for(*history,message)
        if image:context.attachments=(IMAGE,)
        try:
            with patch.object(execution,'TOOLS',tools),patch.object(inspection_llm,'_complete',side_effect=observe):
                result=orchestrator.AgentOrchestrator(scheduler=flow.scheduler,resolver=ExecutionPlanner(get_agent_registry(),tools)).run(
                    message,'task-smoke-'+ident,USER,'synthetic-eval-token',context_loader=lambda:context)
            row={'case':ident,'message':message,'history':history,'scope':'real Qwen / synthetic authorized context and business/RAG handlers',
                'plan':result.execution_plan.summary(),'task_results':[{'task_id':r.task_id,'task_type':r.task_type,'agent':r.agent_name,'status':r.status,'error_code':r.error_code} for r in result.task_results],
                'task_order':[e for e in result.trace if e['event']=='task_execution'],'tools':tools_called,'actual_model_calls':len(calls),
                'budget_model_calls':result.trace[-1]['model_calls'],'rag_internal_model_calls':0,'model_calls':calls,
                'composer_llm_calls':sum(c['stage']=='composer' for c in calls),'technical_llm_calls':sum(c['stage']=='technical_agent' for c in calls),
                'status':result.status,'composer_mode':result.composer_mode,'fallback_reason':result.composer_fallback_reason,
                'timing':result.timing,'final_answer':result.content}
            records.append(row)
            args.output.write_text(json.dumps({'scope':__doc__,'limits':{'seconds':60,'budget':7,'concurrency':2},'cases':records},ensure_ascii=False,indent=2)+'\n')
            print(json.dumps({key:row[key] for key in ('case','status','actual_model_calls','budget_model_calls','composer_mode')},ensure_ascii=False),flush=True)
        finally:flow.doCleanups()

if __name__=='__main__':main()
