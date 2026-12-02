"""Read-only real service probes; never imply authenticated production acceptance."""
import argparse
import json
from pathlib import Path
import tempfile
import time


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    from dotenv import load_dotenv
    load_dotenv('.env')
    from sqlalchemy import text
    from app.core.database import engine
    from app.services.inspection_agent.segmentation_client import SegmentationClient
    from app.services.inspection_agent.tools.knowledge import search_inspection_knowledge
    from app.services.inspection_agent.request_control import RequestControl,OrchestrationLimits,request_scope,timing_phase
    from PIL import Image
    report={'scope':__doc__,'authenticated_sql_alarm_acceptance':{'status':'not_completed','reason':'No dedicated authenticated test account/session supplied for this run.'},'services':{}}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    def save():args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    def probe(name,callback):
        start=time.monotonic()
        try:result={'status':'passed',**callback()}
        except Exception as e:result={'status':'failed','error_type':type(e).__name__,'error_code':getattr(e,'code','service_unavailable')}
        result['duration_ms']=round((time.monotonic()-start)*1000,3);report['services'][name]=result;save();print(name,result['status'],flush=True)
    def sql():
        with engine.connect() as connection:value=connection.execute(text('SELECT 1')).scalar()
        return {'operation':'SELECT 1','result':value,'limit':'Connectivity only; no business authorization or alarm query proven.'}
    def seg():
        with tempfile.TemporaryDirectory(prefix='weather-real-segman-') as folder:
            path=Path(folder)/'input.png';Image.new('RGB',(512,512),'white').save(path)
            metrics,overlay=SegmentationClient().segment(path,(512,512))
        return {'operation':'real POST /upload_image with synthetic white PNG','metrics':metrics,'validated_overlay_bytes':len(overlay),
                'limit':'Real service contract only; synthetic image, no detection accuracy or authenticated attachment/API persistence claim.'}
    def rag():
        control=RequestControl(OrchestrationLimits());start=time.monotonic()
        try:
            with request_scope(control),timing_phase('rag_total_ms'):
                value=search_inspection_knowledge(None,{'query':'巡检 SOP 人工复核','top_k':3})
            return {'operation':'real configured retriever/embedding/Chroma/Rewrite/Rerank','found':value['found'],'returned_count':value['returned_count'],
                    'limit':'Real read-only retrieval; not authenticated HTTP chat acceptance.'}
        finally:
            control.close();report['rag_timing']=control.timing.snapshot(total_ms=round((time.monotonic()-start)*1000,3),budget_calls=control.model_calls,request_started=start,agent_times={});save()
    probe('mysql_connectivity',sql);probe('segman_contract',seg);probe('rag_retrieval',rag)

if __name__=='__main__':main()
