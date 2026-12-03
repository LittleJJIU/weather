"""Short reference labels without changing audited source identities or content."""
import unittest
from copy import deepcopy
from dataclasses import replace
from app.services.inspection_agent.answer_evidence import EvidenceLedger
from app.services.inspection_agent.response_composer import _sources_content, _source_label, deterministic_compose
from tests.fixtures.composer_compact_fixtures import inputs


class SourceLabelsTest(unittest.TestCase):
    def test_real_section_paths_use_only_known_short_title_and_numbers(self):
        title = '机器狗裂缝巡检标准操作流程（SOP）'
        root = title + ' > 7. 告警识别、人工复核与建议处置 > '
        data, _ = inputs()
        sources = [dict(data.verified_sources[i], title=title, section=root+section) for i, section in enumerate(
            ('7.1 区分模型分级与业务结论', '7.2 建议复核顺序'))]
        other = dict(sources[0], document_id='other-doc', chunk_id='other-chunk',
                     title='weather 裂缝识别与告警结果说明',
                     section='weather 裂缝识别与告警结果说明 > 8. 使用与复核建议')
        ledger = EvidenceLedger.build(replace(data, verified_sources=tuple(sources+[other])))
        before = deepcopy(ledger.sources)
        labels = _sources_content(ledger)
        self.assertEqual(labels, ['巡检 SOP 第 7.1、7.2 节（草案，尚未正式批准）',
                                  '裂缝识别与告警说明 第 8 节（草案，尚未正式批准）'])
        self.assertEqual(ledger.sources, before)
        self.assertNotIn('>', '；'.join(labels))
        self.assertNotIn(sources[0]['content'], '；'.join(labels))

    def test_number_parsing_dedup_and_non_numeric_sections(self):
        for sections in (['7.1','7.2'], ['7.1 复核','7.1 记录','7.2 建议'], ['第 7.1 节','第 7.2 节']):
            self.assertEqual(_source_label('巡检 SOP', sections), '巡检 SOP 第 7.1、7.2 节')
        self.assertEqual(_source_label('设备 v2 手册', ['设备 v2 手册 > 注意事项']), '设备 v2 手册 / 注意事项')
        self.assertEqual(_source_label('设备 v2 手册', ['设备 v2 手册']), '设备 v2 手册')
        self.assertEqual(_source_label('其他 SOP', ['2.3 使用说明']), '其他 SOP 第 2.3 节')
        self.assertEqual(_source_label('其他 SOP', ['7.1a 参数']), '其他 SOP / 7.1a 参数')

    def test_final_reference_does_not_change_sources_or_append_original_text(self):
        data, base = inputs()
        result = deterministic_compose(base.routing, data.agent_results, data.user_request)
        self.assertEqual(result.sources, base.sources)
        self.assertIn('参考：巡检 SOP 第 7.1、7.2 节', result.content)
        self.assertNotIn(data.verified_sources[0]['content'], result.content)
        self.assertNotIn('原文：', result.content)
        self.assertNotIn('> ', result.content)
