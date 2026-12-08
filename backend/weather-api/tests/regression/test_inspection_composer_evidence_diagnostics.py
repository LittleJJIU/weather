"""Composer stages, safe admin projection and unchanged evidence rejection."""
import json
import unittest
from dataclasses import replace
from unittest.mock import patch
from app.services.inspection_agent.response_composer import ResponseComposer,ComposerInput,deterministic_compose
from app.services.inspection_agent.request_control import RequestControl,OrchestrationLimits
from app.services.inspection_agent.answer_evidence import EvidenceLedger,InconsistentAnswer
from app.services.inspection_agent.chat_debug import build_debug_summary,ComposerDebugSummary
from tests.fixtures.composer_compact_fixtures import inputs


def packet(**changes):
    value={'summary':'','sections':[{'title':'处理建议','content':'建议人工复核裂缝真实性，并保留原始图像。','fact_refs':[],'source_refs':['source_1']}],'missing_parts':[]}
    value.update(changes)
    return value


class ComposerEvidenceDiagnosticsTest(unittest.TestCase):
    def compose(self,value=None,*,raw=None,error=None):
        data,base=inputs();control=RequestControl(OrchestrationLimits());calls=[]
        def model(*a,**kw):
            calls.append(kw)
            if error:raise error
            return {'content':raw if raw is not None else json.dumps(value or packet(),ensure_ascii=False)},'mock'
        result=ResponseComposer(model).compose(data,base,control)
        self.assertEqual(len(calls),1)
        ComposerDebugSummary(**result.composer_diagnostics)
        return result

    def test_each_validation_stage_and_constant_code(self):
        cases=[('json_parse','composer_json_invalid',None,'{'),
         ('schema','composer_inconsistent_fields',{'summary':''},None),
         ('references','composer_inconsistent_unknown_evidence_reference',packet(sections=[{'title':'建议','content':'一般建议人工复核。','fact_refs':[],'source_refs':['source_unknown']}]),None),
         ('summary','composer_inconsistent_wrong_alarm_total',packet(summary='99条危险裂缝告警'),None),
         ('section_title','composer_inconsistent_unexecuted_write',packet(sections=[{'title':'已经保存告警','content':'建议人工复核。','fact_refs':[],'source_refs':[]}]),None),
         ('section_content','composer_inconsistent_unsupported_project_requirement',packet(sections=[{'title':'建议','content':'根据项目SOP，必须立即封桥。','fact_refs':[],'source_refs':['source_1']}]),None),
         ('missing_parts','composer_inconsistent_unexecuted_write',packet(missing_parts=['已经保存告警']),None),
         ('result_construction','composer_inconsistent_empty_synthesis',packet(sections=[{'title':'','content':'','fact_refs':[],'source_refs':[]}]),None)]
        for stage,code,value,raw in cases:
            with self.subTest(stage=stage):
                r=self.compose(value,raw=raw)
                self.assertEqual(r.composer_fallback_reason,code)
                self.assertEqual(r.composer_diagnostics['failure_stage'],stage)
                self.assertEqual(r.composer_diagnostics['validation_code'],code.removeprefix('composer_inconsistent_'))
                self.assertIn('ID=24',r.content);self.assertIn('最大宽度2.75px',r.content)

    def test_model_response_and_transport(self):
        import requests
        r=self.compose(error=requests.Timeout('PRIVATE'))
        self.assertEqual(r.composer_diagnostics['failure_stage'],'model_request')
        self.assertNotIn('PRIVATE',json.dumps(r.composer_diagnostics))
        self.assertIsNone(r.composer_diagnostics['output_chars'])
        r=self.compose(raw='x'*16001)
        self.assertEqual(r.composer_diagnostics['failure_stage'],'model_response')
        self.assertEqual(r.composer_diagnostics['output_chars'],16001)

    def test_references_counts_and_approved_status(self):
        r=self.compose(packet(sections=[{'title':'建议','content':'SOP正式规定必须立即封桥。','fact_refs':['alarm_result'],'source_refs':['source_1','source_2']}]))
        self.assertEqual(r.composer_diagnostics['section_index'],0)
        self.assertEqual(r.composer_diagnostics['fact_ref_count'],1)
        self.assertEqual(r.composer_diagnostics['source_ref_count'],2)
        self.assertEqual(r.composer_mode,'fallback')

    def test_generic_advice_remains_allowed_without_project_authority(self):
        for text in ('建议人工复核裂缝真实性，并保留原始图像。',):
            r=self.compose(packet(sections=[{'title':'处理建议','content':text,'fact_refs':[],'source_refs':['source_1']}]))
            self.assertEqual(r.composer_mode,'llm')
            self.assertIsNone(r.composer_diagnostics['failure_stage'])
            self.assertIn('尚未正式批准',r.content)
            self.assertEqual(r.content.count('ID=24'),1)

    def test_free_draft_paraphrase_needs_real_sources_not_literal_support(self):
        result=self.compose(packet(sections=[{'title':'建议','content':'参考巡检SOP草案，可优先核查原始图像。',
            'fact_refs':[],'source_refs':['source_1']}]))
        self.assertEqual(result.composer_mode,'llm')

    def test_safety_rules_remain_independent_of_source_identity(self):
        data,_=inputs();ledger=EvidenceLedger.build(data)
        for text in ('根据项目SOP，必须立即封桥。','SOP正式生效要求立即封桥。','宽度为3.2mm。','已经保存告警。','99条危险裂缝告警'):
            with self.subTest(text=text),self.assertRaises(InconsistentAnswer):ledger.render_prose(text,['source_1'])
        with self.assertRaises(InconsistentAnswer):ledger.validate_references([],['source_unknown'])
        no_sources=replace(ledger,sources={})
        with self.assertRaises(InconsistentAnswer):no_sources.render_prose('根据项目SOP，必须立即封桥。')

    def test_real_deference_statement_does_not_claim_approved_project_source(self):
        ledger=EvidenceLedger.build(inputs()[0])
        value=ledger.render_prose('当前文档为草案，实际操作应结合正式 SOP。',['source_1'])
        self.assertIn('草案',value)
        self.assertIn('正式 SOP',value)

    def test_deference_cannot_license_unrelated_requirements_or_facts(self):
        ledger=EvidenceLedger.build(inputs()[0])
        for text in ('实际操作应结合正式SOP，必须立即封桥。',
                     '实际操作应结合正式SOP立即封桥。',
                     '实际操作应结合正式SOP，已保存告警。',
                     '实际操作应结合正式SOP，宽度为3.2mm。',
                     '项目SOP已正式批准，必须立即封桥。'):
            with self.subTest(text=text),self.assertRaises(InconsistentAnswer):ledger.render_prose(text,['source_1'])

    def test_safe_diagnostics_reject_arbitrary_payloads(self):
        r=self.compose();diag=r.composer_diagnostics
        for changes in ({'validation_code':'PRIVATE_EXCEPTION'},{'failure_stage':'PRIVATE_PROMPT'},{'prompt':'PRIVATE_PROMPT'},{'output_chars':'PRIVATE_MODEL_OUTPUT'}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):ComposerDebugSummary(**{**diag,**changes})

    def test_source_scope_is_server_computed_and_keeps_references(self):
        data,base=inputs()
        knowledge=replace(data.agent_results[1],content='项目SOP已经正式批准生效。')
        data=replace(data,agent_results=(data.agent_results[0],knowledge))
        observed=[]
        def model(messages,_request,prompt,**kwargs):
            observed.append(json.loads(messages[0]['content']))
            self.assertIn('草案/未批准资料参考',prompt)
            return {'content':json.dumps(packet(),ensure_ascii=False)},'mock'
        result=ResponseComposer(model).compose(data,base,RequestControl(OrchestrationLimits()))
        self.assertEqual(result.composer_mode,'llm')
        self.assertEqual(result.composer_diagnostics['source_scope'],'reference_only')
        self.assertEqual(observed[0]['source_scope']['approved_source_refs'],[])
        self.assertEqual(observed[0]['source_scope']['reference_source_refs'],['source_1','source_2'])
        self.assertEqual(result.sources,base.sources)
        self.assertEqual(len(observed),1)

    def test_failed_knowledge_cannot_supply_sources_to_composer(self):
        data,base=inputs()
        failed=replace(data.agent_results[1],status='failed',error_code='agent_model_failed')
        results=[data.agent_results[0],failed]
        audited=ComposerInput.from_audited(data.user_request,base.routing,results)
        partial=deterministic_compose(base.routing,results,data.user_request)
        self.assertEqual(audited.verified_sources,())
        reply=packet()
        result=ResponseComposer(lambda *_a,**_k:({'content':json.dumps(reply)},'mock')).compose(
            audited,partial,RequestControl(OrchestrationLimits()))
        self.assertEqual(result.composer_fallback_reason,'composer_inconsistent_unknown_evidence_reference')
        self.assertEqual(result.composer_diagnostics['source_scope'],'no_sources')
        self.assertEqual(result.sources,[])
        self.assertIn('ID=24',result.content)
        self.assertIn('未能核实所需资料',result.content)
        self.assertEqual(result.completion_status,'partial')

    def test_source_less_document_citation_in_prose_is_rejected(self):
        data,base=inputs()
        results=[data.agent_results[0],replace(data.agent_results[1],status='failed',error_code='agent_model_failed')]
        data=ComposerInput.from_audited(data.user_request,base.routing,results)
        base=deterministic_compose(base.routing,results,data.user_request)
        value=packet(sections=[{'title':'建议','content':'参考巡检SOP草案第7.1节，建议人工复核。',
            'fact_refs':[],'source_refs':[]}])
        result=ResponseComposer(lambda *_a,**_k:({'content':json.dumps(value)},'mock')).compose(
            data,base,RequestControl(OrchestrationLimits()))
        self.assertEqual(result.composer_mode,'fallback')
        self.assertEqual(result.composer_diagnostics['failure_stage'],'section_content')

    def test_true_source_refs_still_support_draft_citation_and_deference_needs_none(self):
        result=self.compose(packet(sections=[{'title':'建议','content':'参考巡检SOP草案第7.1节，建议人工复核。',
            'fact_refs':[],'source_refs':['source_1']}]))
        self.assertEqual(result.composer_mode,'llm')
        ledger=replace(EvidenceLedger.build(inputs()[0]),sources={})
        self.assertIn('正式SOP',ledger.render_prose('实际操作应结合正式SOP。'))

if __name__=='__main__':unittest.main()
