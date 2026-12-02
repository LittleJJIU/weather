"""Natural knowledge summaries no longer need an action dictionary or literal proof."""
import unittest
from app.services.inspection_agent.policy_claims import validate_policy_claim, PolicyValidationError
from app.services.inspection_agent.answer_evidence import EvidenceLedger,InconsistentAnswer
from tests.unit.test_inspection_policy_claims import source
from tests.fixtures.composer_compact_fixtures import inputs

class NaturalKnowledgeAdviceTest(unittest.TestCase):
    def test_free_draft_summary_with_real_sources(self):
        for text in ('参考巡检SOP草案，建议核实危险告警对应的原始图像，并保留复核记录。',
                     '参考巡检SOP草案，可结合现场情况复测、监测变化并人工上报。',
                     '参考巡检SOP草案，建议排查风险。后续可联系负责人讨论处理方案。'):
            with self.subTest(text=text):validate_policy_claim(text,['s'],{'s':source(content='项目草案参考资料。')})

    def test_source_status_and_refs_are_independent_from_wording(self):
        for refs,item in (([],source()),(['fake'],source()),(['s'],source(approved=True))):
            with self.subTest(refs=refs),self.assertRaises(PolicyValidationError):
                validate_policy_claim('参考巡检SOP草案，建议人工复核。',refs,{'s':item})

    def test_general_advice_with_no_source(self):
        validate_policy_claim('建议安排人工复核、保留图像并持续观察变化。',[],{})
        validate_policy_claim('具体操作应以经核实的正式SOP为准。',[],{})

    def test_critical_requirements_are_not_relaxed(self):
        for tail in ('必须立即封桥。','应立即加固。','需在24小时内停用。','SOP已经正式批准。'):
            with self.subTest(tail=tail),self.assertRaises(PolicyValidationError):
                validate_policy_claim('参考巡检SOP草案，建议复核。'+tail,['s'],{'s':source()})

    def test_ledger_still_checks_all_business_facts(self):
        ledger=EvidenceLedger.build(inputs()[0])
        for tail in ('共有2条独立裂缝。','宽度为3.2mm。','已经保存告警。','已经完成图像检测。'):
            with self.subTest(tail=tail),self.assertRaises(InconsistentAnswer):
                ledger.render_prose('参考巡检SOP草案，建议复核并保留记录。'+tail,['source_1'])
