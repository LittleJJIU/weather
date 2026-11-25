"""Low-risk draft summaries: positive equivalence and fail-closed boundaries."""
import unittest
from app.services.inspection_agent.policy_claims import validate_policy_claim, PolicyValidationError
from app.services.inspection_agent.answer_evidence import EvidenceLedger, InconsistentAnswer
from test_inspection_policy_claims import source
from composer_compact_fixtures import inputs

BODY='对危险裂缝告警，应结合原始图像进行人工核查，并记录复核结果。'
PREFIX='参考巡检SOP草案第7.2节，'

class DraftParaphraseTest(unittest.TestCase):
    def allow(self, advice, body=BODY):
        return validate_policy_claim(PREFIX+advice, ['s'], {'s':source(content=body)})

    def reject(self, advice, body=BODY):
        with self.assertRaises(PolicyValidationError):self.allow(advice,body)

    def test_general_user_examples_without_sources(self):
        for text in ('建议核对告警对应的原始图像。','建议安排人工复核并保留记录。',
                     '建议结合实际项目要求及专业评估确定后续措施。','具体操作应以经核实的正式SOP为准。'):
            with self.subTest(text=text):validate_policy_claim(text,[],{})

    def test_user_synonym_summary(self):
        self.allow('建议核实告警对应的原始图像，并保存人工复核记录。')

    def test_equivalent_actions_and_objects(self):
        for verb in ('核对','核查','核实','复核'):
            for image in ('原图','原始图像','原始画面'):
                with self.subTest(verb=verb,image=image):self.allow('建议'+verb+image+'，并留存复核记录。')

    def test_human_review_and_record_summary(self):
        self.allow('建议安排人工复核并保留记录。')
        self.allow('建议保存原始图像。','保留原图。')

    def test_each_object_and_action_needs_support(self):
        self.reject('建议核实原始图像并保存复核记录。','核查原始图像。')
        self.reject('建议核实原始图像和告警位置。')
        self.reject('建议保存原始图像。')
        self.reject('建议留存复核记录。','记录原始图像。')
        self.reject('建议保留复核记录。','保留同尺度复测记录。')

    def test_new_measure_or_trailing_predicate_is_not_ignored(self):
        for tail in ('安装监测传感器','安排超声检测','每天进行巡检','删除告警记录','确认结构安全'):
            with self.subTest(tail=tail):self.reject('建议核查原始图像，并'+tail+'。')
        self.reject('建议核查原始图像保证结构安全。')

    def test_unrelated_real_source_is_not_support(self):
        self.reject('建议核实原始图像并留存复核记录。','裂缝分割使用像素单位展示宽度。')

    def test_negation_condition_exception_and_sequence_cannot_be_lost(self):
        for body in ('不得核查原始图像。','仅在负责人授权后核查原始图像。',
                     '如果图像可溯源，核查原始图像。','核查原始图像，但不得保存复核记录。',
                     '错误示例：核查原始图像。','核查原始图像前应完成授权。',
                     '只有负责人可核查原始图像。','先保留复核记录再核查原始图像。',
                     '正常情况下，核查原始图像。','核查原始图像。必须双人执行。',
                     '核查原始图像，除特殊情况外适用。'):
            with self.subTest(body=body):self.reject('建议核实原始图像。',body)
        self.reject('建议优先核实原始图像。','核查原图。')

    def test_target_cannot_reverse_negation_or_scope(self):
        self.reject('无需核查原始图像。')
        self.reject('建议不保存复核记录。')
        self.reject('建议所有情况下都核查原始图像。')
        self.reject('建议核查普通裂缝告警的原始图像。')

    def test_refs_document_section_and_approval_are_still_required(self):
        for refs,sources in (([],{}),(['invented'],{'s':source(content=BODY)})):
            with self.subTest(refs=refs),self.assertRaises(PolicyValidationError):
                validate_policy_claim(PREFIX+'建议核实原图。',refs,sources)
        for s in (source(content=BODY,section='7.1'),source(content=BODY,approved=True),
                  {**source(content=BODY),'title':'识别说明','doc_type':'guide'}):
            with self.subTest(source=s),self.assertRaises(PolicyValidationError):
                validate_policy_claim(PREFIX+'建议核实原图。',['s'],{'s':s})

    def test_hard_requirements_do_not_enter_relaxed_path(self):
        for text in ('建议24小时内完成复核。','建议立即封桥。','根据正式SOP必须立即加固。',
                     '建议宽度超过3mm就停用。','项目已经批准SOP，必须加固。'):
            with self.subTest(text=text):self.reject('建议核实原图，'+text)
        with self.assertRaises(PolicyValidationError):
            validate_policy_claim('SOP要求核实告警对应的原始图像。',['s'],{'s':source(content=BODY,approved=True)})

    def test_following_sentences_cannot_borrow_draft_support(self):
        self.reject('建议核查原始图像。建议安装监测传感器。')
        self.allow('建议核查原始图像。建议保存复核记录。')
        self.allow('建议核查原始图像。具体操作应以经核实的正式SOP为准。')
        self.allow('建议核查原始图像。一般建议结合实际项目要求及专业评估确定后续处理措施。')

    def test_ledger_keeps_numbers_units_and_execution_guards(self):
        ledger=EvidenceLedger.build(inputs()[0]);ledger.sources={'s':source(content=BODY)}
        self.assertIn('保存人工复核记录',ledger.render_prose(PREFIX+'建议核实原始图像，并保存人工复核记录。',['s']))
        for tail in ('共有2条独立裂缝。','宽度为3.2mm。','已经保存告警。','建议立即封桥。'):
            with self.subTest(tail=tail),self.assertRaises(InconsistentAnswer):
                ledger.render_prose(PREFIX+'建议核实原始图像，'+tail,['s'])

if __name__=='__main__':unittest.main()
