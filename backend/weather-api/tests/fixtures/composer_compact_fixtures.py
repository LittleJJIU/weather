"""Synthetic audited alarm/SOP evidence for the compact Composer experiment."""
from app.services.inspection_agent.agent_schemas import AgentResult
from app.services.inspection_agent.response_composer import ComposerInput, deterministic_compose
from app.services.inspection_agent.routing import INSPECTION, KNOWLEDGE, RoutingDecision
from tests.integration.test_inspection_agent_rag_tool import knowledge_result
from tests.integration.test_inspection_multi_agent import alarm_result

QUESTION = '查询最近三天的危险裂缝告警，并结合项目 SOP 给出处置建议。'
ADVICE = ('建议进行人工复核。一般建议开展人工复核。建议保留相关资料。请保存相关资料。'
          '建议联系项目负责人。请联系项目负责人。'
          '优先核实原始图像与告警位置，排除误检和重复记录。'
          '对复测变化进行持续跟踪。'
          '未经标定不能将像素宽度换算为物理宽度。')


def inputs():
    raw = knowledge_result()
    chunk = {**raw['chunks'][0], 'title': '巡检 SOP', 'knowledge_status': 'experimental', 'approval_status': '待审批',
             'content': '巡检人员应核对原始图像与告警位置，保留复测记录，并交负责人安排人工复核。' * 8}
    raw.update(chunks=[{**chunk, 'chunk_id':'sop-'+section, 'section':section} for section in ('7.1','7.2')], returned_count=2)
    sources = [{k:c[k] for k in ('document_id','chunk_id','title','section')} for c in raw['chunks']]
    knowledge = AgentResult(KNOWLEDGE, 'success', ADVICE, sources=sources, evidence={
        'knowledge_execution':{'state':'FOUND'}, 'tool_executions':[{'name':'search_inspection_knowledge',
            'handler_executed':True, 'result':raw}]})
    alarm = alarm_result({'type':'DANGER','start_time':'2026-11-20 00:00:00','end_time':'2026-11-23 00:00:00'})
    alarm.update(total=2, returned_count=2, records=[
        {'id':24,'type_code':'DANGER','createTime':'2026-11-22 10:12:00','min_width_px':1.5,'max_width_px':3.2,'avg_width_px':2.3},
        {'id':26,'type_code':'DANGER','createTime':'2026-11-20 09:35:00','min_width_px':1.2,'max_width_px':2.75,'avg_width_px':None}])
    inspection = AgentResult(INSPECTION, 'success', '共2条危险裂缝告警。'+ADVICE, evidence={
        'alarm_query_succeeded':True,'tool_executions':[{'name':'get_recent_alarms','handler_executed':True,
            'alarm_query_succeeded':True,'result':alarm}]})
    decision = RoutingDecision(INSPECTION, supporting_agents=(KNOWLEDGE,), requires_alarm=True, mode='sequential')
    results = [inspection, knowledge]
    return ComposerInput.from_audited(QUESTION, decision, results), deterministic_compose(decision, results, QUESTION)
