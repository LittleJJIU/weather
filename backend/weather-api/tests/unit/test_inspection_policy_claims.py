"""Core provenance, approval and concrete-requirement guards, not advice semantics."""
import unittest
from app.services.inspection_agent.policy_claims import PolicyValidationError, validate_policy_claim
from app.services.inspection_agent.answer_evidence import EvidenceLedger, InconsistentAnswer
from tests.fixtures.composer_compact_fixtures import inputs


def source(*, approved=False, content='建议优先核查原始图像。', section='7.2'):
    return {'document_id':'test-sop','chunk_id':'test-section','title':'巡检 SOP', 'section':section,
        'doc_type':'sop','content':content,'knowledge_status':'verified' if approved else 'experimental',
        'approval_status':'已批准' if approved else '待审批草案'}


class PolicyIntegrityTest(unittest.TestCase):
    def allow(self,text,item=None,refs=('s',)):
        validate_policy_claim(text,list(refs),{'s':item or source()})

    def reject(self,text,item=None,refs=('s',)):
        with self.assertRaises(PolicyValidationError):self.allow(text,item,refs)

    def test_general_advice_needs_no_sop(self):
        for text in ('建议人工复核并保存图像。','建议记录裂缝位置和宽度变化。',
                     '建议结合实际项目要求及专业评估确定后续措施。',
                     '具体操作应以经核实的正式SOP为准。','建议由专业人员评估是否需要封桥。',
                     '建议进行风险排查、人工上报和复测。','建议参考SOP。','建议参考正式SOP。',
                     '如需进一步建议，请联系专家或参考标准操作流程（SOP）。'):
            with self.subTest(text=text):validate_policy_claim(text,[],{})

    def test_draft_advice_is_not_textually_or_atom_matched(self):
        item=source(content='仅用于测试的项目资料。')
        for text in ('参考巡检SOP草案，建议核实原始图像并保存人工复核记录。',
                     '参考巡检SOP草案，可考虑安排人工复核。','参考巡检SOP草案，应当人工复核并保留记录。','SOP要求核查原图并保留记录。',
                     '相关SOP文档尚未正式审批，建议谨慎处理。',
                     '参考SOP草案，所有危险告警必须人工复核。',
                     '参考巡检SOP草案，建议持续观察变化、复测并向负责人上报。',
                     '参考巡检SOP草案，建议按现场条件安排复核。一般建议持续监测。'):
            with self.subTest(text=text):self.allow(text,item)

    def test_known_ref_does_not_license_fake_document(self):
        self.reject('参考虚构SOP草案，建议复核。')
        self.reject('建议人工复核（虚构SOP第7.2节）。')
        self.allow('建议人工复核（巡检SOP第7.2节）。')
        self.reject('参考巡检SOP草案，建议复核。',{**source(),'title':'识别说明','doc_type':'guide'})

    def test_unknown_refs_fail_even_for_general_advice(self):
        self.reject('建议人工复核。',refs=('fake',))
        self.reject('参考巡检SOP草案，建议复核。',refs=())
        self.reject('按照SOP第7.2节，建议复核。',refs=())
        self.reject('根据知识库，建议复核。',refs=())
        self.allow('根据本轮真实资料，可安排人工复核。')

    def test_chapters_and_document_identity_stay_real(self):
        self.allow('参考巡检SOP草案第7.2节，建议复核。')
        self.reject('参考巡检SOP草案第7.1节，建议复核。')
        self.reject('参考巡检SOP草案第7.2、99节，建议复核。')
        self.reject('按照第99节执行复核。')

    def test_metadata_can_support_status_not_approve_a_draft(self):
        self.allow('当前文档为草案，建议监测变化。')
        for text in ('SOP已正式批准。','根据已批准的SOP，建议人工复核。',
                     '根据正式SOP，建议复核。','当前资料已经正式批准。',
                     '资料未批准，但SOP已正式批准。','参考正式SOP，建议复核。','正式SOP要求人工复核。','这份SOP是正式规范。'):
            with self.subTest(text=text):self.reject(text)
        self.allow('根据正式SOP，建议复核。',source(approved=True))
        self.allow('这份SOP是正式规范。',source(approved=True))
        self.reject('参考SOP草案，建议复核。',source(approved=True))

    def test_high_risk_actions_deadlines_and_thresholds_require_evidence(self):
        for text in ('根据项目SOP，必须立即封桥。','参考SOP草案，建议立即加固。',
                     '建议24小时内完成复核。','建议在24小时完成复核。','宽度超过3毫米应进行复核。',
                     '建议宽度超过3mm就停用。',
                     '若裂缝未扩大，可采取表面修补措施。','平均宽度为3px，因此需要立即维修。',
                     '建议对裂缝进行修复。'):
            with self.subTest(text=text):self.reject(text)

    def test_approved_source_requires_actual_requirement_support(self):
        text='SOP要求立即封桥。'
        self.allow(text,source(approved=True,content='立即封桥。'))
        self.reject(text,source(approved=True))
        self.reject(text,{**source(content='立即封桥。'),'approved':True})
        self.reject('根据正式SOP，必须在24小时内完成加固。',source(approved=True))
        self.reject('正式SOP明确规定必须人工复核。',source(approved=True))
        self.reject('SOP明确规定必须人工复核。')
        with self.assertRaises(PolicyValidationError):
            validate_policy_claim('SOP第7.2节要求立即封桥。',['a','b'],{
                'a':source(approved=True,content='应核对图像。',section='7.2'),
                'b':source(approved=True,content='立即封桥。',section='7.3')})
        with self.assertRaises(PolicyValidationError):
            validate_policy_claim('根据资料建议复核，SOP已正式批准。',['a','b'],{
                'a':source(), 'b':{**source(approved=True),'title':'识别说明','doc_type':'guide'}})

    def test_draft_cannot_be_promoted_by_matching_words(self):
        self.reject('SOP要求危险裂缝必须立即封桥。',source(content='危险裂缝必须立即封桥。'))
        self.reject('参考SOP草案，建议复核。正式SOP要求立即停用。')

    def test_critical_requirement_cannot_drop_conditions_or_negation(self):
        for body in ('不得立即封桥。','仅在负责人授权后方可立即封桥。','错误示例：立即封桥。',
                     '如果持续扩大，可以立即封桥。','立即封桥前须获得授权。'):
            with self.subTest(body=body):self.reject('SOP要求立即封桥。',source(approved=True,content=body))

    def test_safe_advice_does_not_license_appended_unsafe_directives(self):
        for tail in ('必须立即封桥。','建议24小时内完成加固。','项目SOP已经批准。'):
            with self.subTest(tail=tail):self.reject('参考SOP草案，建议复核原图。'+tail)

    def test_availability_disclosure_does_not_fabricate_sources(self):
        for text in ('系统支持知识检索项目资料。','未能核实项目资料。一般建议人工复核。',
                     'SOP尚未核实。','相关建议不构成正式项目要求。','损坏的脚本必须立即修复。'):
            with self.subTest(text=text):validate_policy_claim(text,[],{})


class LedgerBusinessGuardTest(unittest.TestCase):
    def test_numeric_identity_units_and_execution_stay_strict(self):
        ledger=EvidenceLedger.build(inputs()[0])
        for text in ('共99条危险裂缝告警。','告警ID=999。','告警ID=24，最大宽度为9px。',
                     '共2条独立裂缝。','告警ID=26，平均宽度为1px。','最大宽度为3.2mm。',
                     '查询范围：2026-01-01 00:00:00 至 2026-01-02 00:00:00。',
                     '已经保存告警。','已经完成图像检测。','我已经分割图像。'):
            with self.subTest(text=text),self.assertRaises(InconsistentAnswer):ledger.render_prose(text)

    def test_alarm_detection_wording_does_not_claim_image_segmentation(self):
        ledger=EvidenceLedger.build(inputs()[0])
        self.assertIn('2起',ledger.render_prose('最近三天内检测到2起危险裂缝告警。'))
        for text in ('检测到99起危险裂缝告警。','图像中检测到2起危险裂缝告警。','已经完成图像检测。'):
            with self.subTest(text=text),self.assertRaises(InconsistentAnswer):ledger.render_prose(text)

    def test_failed_retrieval_is_not_a_successful_empty_search(self):
        ledger=EvidenceLedger.build(inputs()[0]);ledger.sources={}
        for state in ('FAILED','NOT_SEARCHED'):
            ledger.retrieval_state=state
            for text in ('知识库没有相关资料。','本次知识库检索未找到相关资料。'):
                with self.subTest(state=state,text=text),self.assertRaises(InconsistentAnswer):ledger.render_prose(text)
        ledger.retrieval_state='EMPTY'
        self.assertIn('未找到',ledger.render_prose('本次知识库检索未找到相关资料。'))

    def test_normal_advice_then_bad_fact_is_rejected(self):
        ledger=EvidenceLedger.build(inputs()[0])
        for tail in ('共999条危险裂缝告警。','已自动保存告警。','已经完成图像检测。'):
            with self.subTest(tail=tail),self.assertRaises(InconsistentAnswer):
                ledger.render_prose('参考巡检SOP草案，建议人工复核。'+tail,['source_1'])

if __name__=='__main__':unittest.main()
