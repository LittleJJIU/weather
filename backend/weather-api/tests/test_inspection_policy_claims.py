"""Tiered policy attribution, support scope, and unchanged business guards."""
import unittest
from copy import deepcopy
from dataclasses import replace
from app.services.inspection_agent.policy_claims import (
    PolicyClaimType as T, PolicyValidationError, classify_policy_claim, validate_policy_claim)
from app.services.inspection_agent.answer_evidence import EvidenceLedger,InconsistentAnswer
from composer_compact_fixtures import inputs


def source(*, approved=False, content='建议优先核查原始图像。', section='7.2'):
    return {'document_id':'test-sop','chunk_id':'test-section','title':'巡检 SOP', 'section':section,
        'doc_type':'sop','content':content,'knowledge_status':'verified' if approved else 'experimental',
        'approval_status':'已批准' if approved else '待审批草案'}


class PolicyClassificationTest(unittest.TestCase):
    def test_general_advice_and_future_consultation(self):
        for text in ('建议人工复核并保存图像。','建议记录裂缝位置和宽度变化。',
                     '建议结合实际项目要求进行评估。','建议结合实际项目要求及专业评估确定后续处理措施。',
                     '具体操作应以未来核实的正式 SOP 为准。','具体操作应以经核实的正式SOP为准。',
                     '实际操作应结合正式SOP。','具体操作应以经批准的正式SOP为准。',
                     '建议由专业人员评估是否需要封桥。'):
            with self.subTest(text=text):
                self.assertEqual(classify_policy_claim(text),T.GENERAL_ADVICE)
                validate_policy_claim(text,[],{})

    def test_formal_and_risk_take_priority_over_soft_words(self):
        for text in ('根据SOP，建议立即封桥。','参考SOP草案，必须立即封桥。',
                     '若裂缝未扩大，可采取表面修补措施。','普通裂缝的处理应以监测与表面修补为主。',
                     '项目要求人工复核。','SOP已经获得批准。','巡检SOP已获批准。',
                     '根据正式SOP，必须在24小时内完成复核。','建议24小时内完成复核。',
                     '项目SOP已正式批准，必须停用。','参考SOP草案，可核查图像。SOP要求加固。',
                     '建议结合项目要求评估后立即封桥。','建议评估是否需要封桥，然后立即封桥。'):
            with self.subTest(text=text):
                self.assertEqual(classify_policy_claim(text),T.APPROVED_REQUIREMENT)
                with self.assertRaises(PolicyValidationError):validate_policy_claim(text,['source_1'],{'source_1':source()})

    def test_project_subject_and_versioned_document_attribution_are_not_general(self):
        for text in ('项目中要求对普通裂缝进行人工复核，评估是否需要复检。',
                     '依据项目安全管理规定启动人工上报流程。',
                     '《机器狗裂缝巡检标准操作流程（SOP）》（文档版本：0.9-for-review）中规定了普通裂缝的复核与处置要求。'):
            with self.subTest(text=text):
                self.assertEqual(classify_policy_claim(text),T.APPROVED_REQUIREMENT)
                with self.assertRaises(PolicyValidationError):
                    validate_policy_claim(text,['s'],{'s':source()})

    def test_explicit_draft_level_and_no_model_self_grant(self):
        text='参考巡检 SOP 草案第 7.2 节，可优先核查原始图像。'
        self.assertEqual(classify_policy_claim(text),T.DRAFT_REFERENCE)
        self.assertEqual(validate_policy_claim(text,['source_1'],{'source_1':source()}),T.DRAFT_REFERENCE)
        with self.assertRaises(PolicyValidationError) as caught:
            validate_policy_claim('根据SOP，必须立即封桥。',['source_1'],{'source_1':source()},claim_type=T.GENERAL_ADVICE)
        self.assertEqual(caught.exception.policy_reason,'classification_mismatch')

    def test_missing_or_forged_draft_references(self):
        text='参考巡检SOP草案第7.2节，可优先核查原始图像。'
        for refs,sources in (([],{}),(['fake'],{'source_1':source()})):
            with self.subTest(refs=refs),self.assertRaises(PolicyValidationError):validate_policy_claim(text,refs,sources)

    def test_draft_requires_content_document_and_section_support(self):
        cases=[source(content='仅说明像素单位。'),source(section='7.1'),
               {**source(),'title':'裂缝识别说明','doc_type':'guide'},
               source(content='建议核查图像。')]
        text='参考巡检SOP草案第7.2节，可优先核查原始图像。'
        for item in cases:
            with self.subTest(source=item),self.assertRaises(PolicyValidationError):validate_policy_claim(text,['s'],{'s':item})
        with self.assertRaises(PolicyValidationError):validate_policy_claim('参考虚构SOP草案第7.2节，可优先核查原始图像。',['s'],{'s':source()})

    def test_draft_cannot_be_promoted_even_with_matching_content(self):
        item=source(content='危险裂缝必须立即封桥。')
        for text in ('SOP要求危险裂缝必须立即封桥。','根据已批准的SOP，危险裂缝必须立即封桥。'):
            with self.subTest(text=text),self.assertRaises(PolicyValidationError):validate_policy_claim(text,['s'],{'s':item})

    def test_approved_requirement_needs_support_not_just_status(self):
        text='SOP要求保留同尺度复测记录并核对分割边界。'
        item=source(approved=True,content='复核人员应保留同尺度复测记录并核对分割边界。')
        self.assertEqual(validate_policy_claim(text,['s'],{'s':item}),T.APPROVED_REQUIREMENT)
        with self.assertRaises(PolicyValidationError):validate_policy_claim(text,['s'],{'s':source(approved=True)})
        spoof={**item,'knowledge_status':'experimental','approved':True}
        with self.assertRaises(PolicyValidationError):validate_policy_claim(text,['s'],{'s':spoof})

    def test_negation_condition_exception_and_example_cannot_be_trimmed(self):
        text='SOP要求立即封桥。'
        for body in ('不得立即封桥。','仅在负责人授权后方可立即封桥。',
                     '错误示例：立即封桥。','如果持续扩大，可以立即封桥。','立即封桥前须获得授权。'):
            with self.subTest(body=body),self.assertRaises(PolicyValidationError):
                validate_policy_claim(text,['s'],{'s':source(approved=True,content=body)})
        full='参考巡检SOP草案第7.2节，仅在图像可溯源的条件下优先核查原始图像。'
        validate_policy_claim(full,['s'],{'s':source(content='仅在图像可溯源的条件下优先核查原始图像。')})

    def test_generic_draft_label_does_not_license_unrelated_advice(self):
        text='草案参考：建议保留复测记录。'
        self.assertEqual(classify_policy_claim(text),T.DRAFT_REFERENCE)
        with self.assertRaises(PolicyValidationError):
            validate_policy_claim(text,['s'],{'s':source()})
        validate_policy_claim(text,['s'],{'s':source(content='建议保留复测记录。')})

    def test_general_capability_failure_and_quantity_context_are_not_policy(self):
        for text in ('系统支持由知识 Agent 按权限检索项目资料。',
                     '损坏的脚本必须立即修复。','知识库暂不可用，未能核实项目资料。',
                     '本次查询到4条裂缝告警，该总数对应当前筛选条件。',
                     '相关建议不构成正式项目要求。'):
            with self.subTest(text=text):
                self.assertEqual(classify_policy_claim(text),T.GENERAL_ADVICE)

    def test_conditions_and_scope_outside_payload_cannot_be_dropped(self):
        for body in ('危险裂缝应保留复测记录。','保留复测记录，但仅限于已授权范围。',
                     '温度超过限制时应保留复测记录。'):
            with self.subTest(body=body),self.assertRaises(PolicyValidationError):
                validate_policy_claim('SOP要求保留复测记录。',['s'],{'s':source(approved=True,content=body)})

    def test_draft_metadata_does_not_support_an_appended_action(self):
        validate_policy_claim('当前文档为草案。',['s'],{'s':source()})
        with self.assertRaises(PolicyValidationError):
            validate_policy_claim('当前文档为草案，建议保留复测记录。',['s'],{'s':source()})

    def test_each_sentence_keeps_its_own_approval_requirement(self):
        draft=source();official=source(approved=True,content='保留复测记录。')
        text='参考巡检SOP草案第7.2节，可优先核查原始图像。SOP要求保留复测记录。'
        validate_policy_claim(text,['d','a'],{'d':draft,'a':official})
        with self.assertRaises(PolicyValidationError):
            validate_policy_claim(text,['d'],{'d':draft})

    def test_generic_source_attribution_still_requires_literal_support(self):
        text='根据本轮资料，可优先核查原始图像。'
        validate_policy_claim(text,['s'],{'s':source(approved=True)})
        with self.assertRaises(PolicyValidationError):
            validate_policy_claim(text,['s'],{'s':source(approved=True,content='仅说明像素单位。')})

    def test_no_clause_or_source_stitching(self):
        text='参考巡检SOP草案第7.2节，可优先核查原始图像并保留复测记录。'
        with self.assertRaises(PolicyValidationError):validate_policy_claim(text,['a','b'],{
            'a':source(content='优先核查原始图像。'),'b':source(content='保留复测记录。')})


class PolicyLedgerIntegrationTest(unittest.TestCase):
    def test_general_consultation_no_longer_requires_approved_chunk(self):
        ledger=EvidenceLedger.build(inputs()[0])
        self.assertIn('专业评估',ledger.render_prose('建议结合实际项目要求及专业评估确定后续处理措施。'))

    def test_remaining_business_checks_still_run(self):
        ledger=EvidenceLedger.build(inputs()[0])
        for text in ('建议结合实际项目要求进行评估，共有2条独立裂缝。',
                     '具体操作应以经核实的正式SOP为准，宽度为3.2mm。',
                     '建议人工复核，已经保存告警。'):
            with self.subTest(text=text),self.assertRaises(InconsistentAnswer):ledger.render_prose(text)

if __name__=='__main__':unittest.main()
