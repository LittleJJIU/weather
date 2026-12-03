"""Real Qwen/RAG, fixed synthetic alarm + SegMAN. Persist no raw model JSON/Chunk.
Run with PYTHONPATH=. python -m evaluation.runners.response_low_risk_study --output DIR.
"""
import argparse,json,hashlib,threading,re
from copy import deepcopy
from dataclasses import replace,asdict
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
QUESTIONS={'B':'查询最近三天危险裂缝告警，并结合 SOP 给出处置建议','D':'检测裂缝图片，并结合裂缝识别说明给出建议'}

def save(folder,rows,metadata):
 (folder/'runs.json').write_text(json.dumps({'metadata':metadata,'runs':rows},ensure_ascii=False,indent=2))
 groups={}
 for case in QUESTIONS:
  rs=[r for r in rows if r['case']==case];called=[r for r in rs if r['composer_called']];timeouts=[r for r in called if 'timeout' in r['fallback_reason']];eligible=[r for r in called if r not in timeouts]
  count=lambda k:{str(v):sum(r[k]==v for r in rs) for v in sorted({r[k] for r in rs},key=str)}
  groups[case]={'requests':len(rs),'called':len(called),'skipped':len(rs)-len(called),'timeouts':len(timeouts),'llm_success':sum(r['composer_mode']=='llm' for r in called),
   'success_rate_all_called':sum(r['composer_mode']=='llm' for r in called)/len(called) if called else None,
   'success_rate_excluding_timeouts':sum(r['composer_mode']=='llm' for r in eligible)/len(eligible) if eligible else None,
   'fallback_reasons':count('fallback_reason'),'failure_stages':count('failure_stage'),
   'upstream_failed_before_composer':sum(not r['composer_called'] and any(a['status']=='failed' for a in r['agents'].values()) for r in rs),
   'composer_mean_ms':sum(r['composer_ms'] for r in called)/len(called) if called else None}
 (folder/'summary.json').write_text(json.dumps(groups,ensure_ascii=False,indent=2))

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True);p.add_argument('--runs',type=int,default=5);args=p.parse_args()
 if args.runs<5:p.error('at least five runs per scenario')
 args.output.mkdir(parents=True,exist_ok=True)
 from dotenv import load_dotenv
 load_dotenv('.env')
 from app.services.inspection_agent import execution,orchestrator
 from app.services.inspection_agent.answer_evidence import EvidenceLedger,InconsistentAnswer,approved
 from app.services.inspection_agent.response_composer import COMPOSER_PROMPT
 from app.services.inspection_agent.request_timing import MODEL_STAGE
 from app.services.inspection_agent.request_control import OrchestrationLimits
 from app.services.inspection_agent.chat_debug import build_debug_summary
 from app.services.inspection_agent.rag import InspectionKnowledgeRetriever,RetrievalConfig
 from app.services.inspection_agent.rag.retrieval import QwenRetrievalClient
 from app.services.inspection_agent.tools import knowledge
 from app.services.inspection_agent.tool_registry import TOOLS,ALARM_TOOL,SEGMENT_TOOL
 from app.services.inspection_agent.segmentation_client import SegmentationClient
 from app.services.inspection_agent.time_ranges import SHANGHAI
 from evaluation.runners.archive.rag_ablation_live import ExistingKnowledgeBase,inventory
 from tests.fixtures.inspection_phase5_fixtures import FlowFixture,IMAGE
 from tests.integration.test_inspection_agent_tools import USER
 from tests.unit.test_inspection_routing import context_for
 from tests.integration.test_inspection_attachments import image_bytes
 from tests.integration.test_inspection_perception import segman_result
 from tests.fixtures.composer_compact_fixtures import inputs
 class Client(QwenRetrievalClient):
  def __init__(self):self.condition=threading.Condition();self.active=0
  def complete(self,*a,**kw):
   with self.condition:self.active+=1
   try:return super().complete(*a,**kw)
   finally:
    with self.condition:self.active-=1;self.condition.notify_all()
  def drain(self):
   with self.condition:
    while self.active:self.condition.wait(1)
 class Retriever(InspectionKnowledgeRetriever):
  def __init__(self,*a,**kw):super().__init__(*a,**kw);self.condition=threading.Condition();self.active=0
  def search(self,*a,**kw):
   with self.condition:self.active+=1
   try:return super().search(*a,**kw)
   finally:
    with self.condition:self.active-=1;self.condition.notify_all()
  def drain(self):
   with self.condition:
    while self.active:self.condition.wait(1)
 kb=ExistingKnowledgeBase();index,digest=inventory(kb);indexed={s['chunk_id']:s for s in index};client=Client();retriever=Retriever(kb,RetrievalConfig.from_env(),client)
 data,_=inputs();alarm_records=deepcopy(data.verified_facts[0]['data']['records']);png=image_bytes();(args.output/'attachment.png').write_bytes(png)
 image={**IMAGE,'size':len(png),'metadata':{'width':16,'height':12}};metrics,_=SegmentationClient.validate(segman_result(),(16,12));fixed=datetime(2026,11,23,tzinfo=SHANGHAI)
 def alarm(_ctx,values):return {'success':True,**values,'total':2,'returned_count':2,'records':deepcopy(alarm_records)}
 def segment(_ctx,values):
  assert values['attachment_id']==image['id']
  from PIL import Image as PILImage
  with PILImage.open(args.output/'attachment.png') as valid:valid.verify()
  return {'success':True,'result_id':'e'*32,'attachment_id':image['id'],'overlay_attachment_id':'f'*32,'metrics':deepcopy(metrics),'result_url':'/api/v1/agent/inspection/perception-results/'+'e'*32}
 metadata={'scope':'Real Qwen + read-only existing BGE/Chroma; synthetic alarm + SegMAN tool outputs','base_commit':'5a013f3',
  'prompt_sha256':hashlib.sha256(COMPOSER_PROMPT.encode()).hexdigest(),'ledger_sha256':hashlib.sha256(Path('app/services/inspection_agent/answer_evidence.py').read_bytes()).hexdigest(),
  'numeric_grammar_sha256':hashlib.sha256(Path('app/services/inspection_agent/numeric_facts.py').read_bytes()).hexdigest(),'prompt_chars':len(COMPOSER_PROMPT),'draft_equivalence_sha256':None,'policy_sha256':hashlib.sha256(Path('app/services/inspection_agent/policy_claims.py').read_bytes()).hexdigest(),
  'index_sha256_before':digest,'index_chunks':len(index),'request_limits':asdict(OrchestrationLimits()),'fixed_business_time':fixed.isoformat(),
  'attachment':{'sha256':hashlib.sha256(png).hexdigest(),'mime':'image/png','width':16,'height':12},'cache_policy':'isolated ToolRuntime per request; unchanged production defaults',
  'claim_excerpt_policy':'first sentence, at most 80 chars of rejected Composer prose for safety review; never in Debug; no raw model JSON/Chunk bodies'}
 rows=[];original_render=EvidenceLedger.render_prose
 try:
  for n in range(1,args.runs+1):
   for case,message in QUESTIONS.items():
    flow=FlowFixture();flow.setUp();review={}
    def render(ledger,text,source_refs=(),**kw):
     try:return original_render(ledger,text,source_refs,**kw)
     except InconsistentAnswer as error:
      if MODEL_STAGE.get()=='composer':
       fragments=re.split(r'[。！？\n]',text if isinstance(text,str) else '')
       selected=fragments[0]
       # Diagnostic-only replay; never accept, suppress or rewrite any clause.
       for fragment in fragments:
        try:original_render(ledger,fragment,source_refs,**kw)
        except InconsistentAnswer as isolated:
         if str(isolated)==str(error):selected=fragment;break
       review.update(rejected_claim_excerpt=selected[:80],rule=str(error).replace(' ','_'),
         policy_reason=getattr(error,'policy_reason',None),policy_level=getattr(error,'claim_type',None),
         excerpt_method='first_sentence_with_same_rejection_code',
         cited_source_approved=[approved(ledger.sources[r]) for r in source_refs if r in ledger.sources],
         available_source_count=len(ledger.sources),approved_source_count=sum(approved(v) for v in ledger.sources.values()))
      raise
    context=context_for(message)
    if case=='D':context.attachments=(image,)
    tools={**TOOLS,ALARM_TOOL.name:replace(ALARM_TOOL,handler=alarm),SEGMENT_TOOL.name:replace(SEGMENT_TOOL,handler=segment)}
    try:
     with patch.object(execution,'TOOLS',tools),patch.object(execution,'get_tool_runtime',return_value=flow.runtime),patch.object(execution,'now_shanghai',return_value=fixed),patch.object(orchestrator,'now_shanghai',return_value=fixed),patch.object(knowledge,'get_knowledge_retriever',return_value=retriever),patch.object(EvidenceLedger,'render_prose',render):
      outcome=orchestrator.AgentOrchestrator(scheduler=flow.scheduler).run(message,'evidence-'+case+'-'+str(n),USER,'synthetic-evaluation-token',context_loader=lambda:context)
      retriever.drain();client.drain()
     diag=outcome.composer_diagnostics;debug=build_debug_summary(outcome).dict() if outcome.routing else None
     valid=all(set(s)=={'document_id','chunk_id','title','section'} and s['chunk_id'] in indexed and all(indexed[s['chunk_id']].get(k)==s[k] for k in s) for s in outcome.sources)
     checks={}
     if case in ('A','B') and any(r.agent_name=='inspection_agent' and r.status=='success' for r in outcome.agent_results):
      checks={v:v in outcome.content for v in ('共查询到2条危险裂缝告警','ID=24','ID=26','2026-11-22 10:12:00','2026-11-20 09:35:00','最大宽度3.2px','最大宽度2.75px')}
     row={'case':case,'run':n,'status':outcome.status,'error_code':outcome.error_code,'composer_called':diag.get('model_called',False),'composer_mode':outcome.composer_mode,'fallback_reason':outcome.composer_fallback_reason,
      'failure_stage':diag.get('failure_stage'),'validation_code':diag.get('validation_code'),'diagnostics':diag,'composer_ms':outcome.timing['composer_ms'],'timing':outcome.timing,
      'agents':{r.agent_name:{'status':r.status,'error_code':r.error_code} for r in outcome.agent_results},'sources':outcome.sources,'source_identity_valid':valid,
      'business_fact_checks':checks,'answer':outcome.content,'answer_chars':len(outcome.content),'review':review,'debug':debug}
     rows.append(row);save(args.output,rows,metadata);print(json.dumps({k:row[k] for k in ('case','run','composer_called','composer_mode','fallback_reason','failure_stage')},ensure_ascii=False),flush=True)
    finally:flow.doCleanups()
  metadata['index_sha256_after']=inventory(kb)[1];metadata['index_unchanged']=metadata['index_sha256_after']==digest;save(args.output,rows,metadata)
 finally:retriever.close()
if __name__=='__main__':main()
