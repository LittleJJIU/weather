"""Real D2 rejection: a named pixel-ratio alias, still bound to typed facts."""
import unittest
from dataclasses import replace
from app.services.inspection_agent.answer_evidence import EvidenceLedger,InconsistentAnswer
import tests.integration.test_inspection_phase5 as phase5

class PixelRatioAliasTest(unittest.TestCase):
    def ledger(self):
        data,_=phase5.ComposerContractTest().inputs()
        segment=data.verified_facts[0]
        segment={**segment,'metrics':{**segment['metrics'],'image_width':16,'image_height':12,'crack_pixels':10,
            'min_width_px':2.0,'max_width_px':4.0,'avg_width_px':3.0}}
        return EvidenceLedger.build(replace(data,verified_facts=(segment,)))

    def test_real_composer_named_ratio_alias_is_bound_to_current_image(self):
        value=self.ledger().render_prose('裂缝像素占比5.21%，建议保留原图进行人工复核。')
        self.assertIn('5.21%',value)

    def test_wrong_value_unit_or_different_quantity_still_rejected(self):
        for value in ('裂缝像素占比5.20%。','裂缝像素占比约5.2%。','裂缝像素占比5.21px。',
                      '裂缝面积占比5.21%。','裂缝条数占比5.21%。','裂缝像素占比99%。'):
            with self.subTest(value=value),self.assertRaises(InconsistentAnswer):self.ledger().render_prose(value)

    def test_missing_dimensions_or_pixels_do_not_license_alias(self):
        ledger=self.ledger()
        for key in ('image_width','image_height','crack_pixels'):
            facts={**ledger.facts,'segmentation_result':{**ledger.facts['segmentation_result'],
                'metrics':{k:v for k,v in ledger.facts['segmentation_result']['metrics'].items() if k!=key}}}
            with self.subTest(key=key),self.assertRaises(InconsistentAnswer):replace(ledger,facts=facts).render_prose('裂缝像素占比5.21%。')

    def test_real_composer_parenthesized_width_comparison(self):
        value=self.ledger().render_prose('最大宽度（4.00 px）高于平均值（3.00 px），建议复核分割边界。')
        self.assertIn('4.00 px',value)
        self.assertIn('3.00 px',value)

    def test_parenthesized_comparison_still_checks_fields_units_and_direction(self):
        for value in ('最大宽度（3.00 px）高于平均值（3.00 px）。',
                      '最大宽度（4.00 mm）高于平均值（3.00 px）。',
                      '最大宽度（4.00 px）低于平均值（3.00 px）。',
                      '最小宽度（2.00 px）高于最大值（4.00 px）。',
                      '并非最大宽度（4.00 px）高于平均值（3.00 px）。',
                      '最大宽度（4.00 px）高于平均值（3.00 px）是不成立的。'):
            with self.subTest(value=value),self.assertRaises(InconsistentAnswer):self.ledger().render_prose(value)
