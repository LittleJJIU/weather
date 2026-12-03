"""Natural commentary, immutable quantitative clauses and concise safe fallback."""
import json
import re
import unittest
from dataclasses import replace
from app.services.inspection_agent.perception_report import NOTICE, render_report
from app.services.inspection_agent.agent_schemas import AgentResult
from app.services.inspection_agent.orchestrator import AgentOrchestrator
from app.services.inspection_agent.routing import PERCEPTION, KNOWLEDGE, RoutingDecision

METRICS = dict(detected=True, type='普通裂缝', min_width_px=2.125, max_width_px=4.875,
               avg_width_px=3.333, crack_pixels=123, width_unit='px', image_width=100, image_height=100)
ANALYSIS = ('{{width_comparison}}，这表明标记区域的宽度存在变化，可优先核对较宽部分的分割边界。'
            '{{area_summary}}，反映的是本次图像中被标记的区域规模，建议结合叠加图复查边界是否贴合，'
            '以排除局部误分割对宽度统计的影响。')
ADVICE = '先对照原图与叠加图检查较宽区域，再核查标记边界；如画面模糊，可补拍同尺度清晰图像后复测。'
EXPANDED = ('最大宽度描述标记区域中较宽部分，平均宽度则概括整体宽度水平，两者结合能帮助确定复核先后。'
            '复核时可先检查较宽部分，再检查其与周围标记边界的衔接，留意边界是否受到纹理或阴影干扰。'
            '像素规模适合结合当前输入分辨率理解，比较复测结果时宜保持成像尺度一致。'
            '如果复测指标变化，可先核对图像清晰度、取景尺度和采集条件，再检查分割边界的稳定性。')


def commentary(analysis=ANALYSIS, recommendations=ADVICE):
    return json.dumps({'analysis': analysis, 'recommendations': recommendations}, ensure_ascii=False)


class PerceptionReportTest(unittest.TestCase):
    def test_natural_analysis_is_retained_without_sentence_vocabulary(self):
        text = render_report(METRICS, commentary())
        self.assertIn('以排除局部误分割对宽度统计的影响', text)
        self.assertIn(ADVICE, text)
        self.assertIn('最大宽度比平均宽度高 1.54 px', text)
        self.assertIn('占输入图像像素的 1.23%', text)
        for line in ('最小宽度：2.12 px', '最大宽度：4.88 px', '平均宽度：3.33 px', '裂缝像素数量：123', '模型：SegMAN-S'):
            self.assertIn(line, text)
        analysis = text.split('**结果分析**\n')[1].split('\n\n')[0]
        self.assertTrue(80 <= len(re.findall(r'[\u4e00-\u9fff]', analysis)) <= 170)
        self.assertEqual(re.findall(r'\*\*(.*?)\*\*', text), ['检测结论', '检测指标', '结果分析', '检查建议'])

    def test_true_literal_measurements_are_verified_then_replaced_by_code_clauses(self):
        prose = ('最大宽度为4.875px，平均宽度为3.333px，说明宽度统计包含较宽部分，可优先复核标记边界。'
                 '裂缝像素数量为123个像素，建议结合当前图像分辨率理解区域规模，再核查是否存在误标记。')
        text = render_report(METRICS, commentary(prose))
        self.assertIn('最大宽度比平均宽度高 1.54 px', text)
        self.assertIn('说明宽度统计包含较宽部分', text)
        self.assertNotIn('4.875px', text)
        self.assertNotIn('3.333px', text)
        self.assertIn('标记区域包含 123 个裂缝像素', text)
        wrong = render_report(METRICS, commentary(prose.replace('4.875px', '999px')))
        self.assertNotIn('说明宽度统计包含较宽部分', wrong)
        self.assertNotIn('999', wrong)

    def test_unsupported_distribution_clause_does_not_replace_useful_analysis(self):
        prose = ('本次检测结果显示，图像中存在裂缝标记区域。最大宽度为4.875px，平均宽度为3.333px，可优先复核较宽的标记边界，表明裂缝宽度分布较为均匀。'
                 '标记区域的像素规模为123，说明裂缝整体规模不大。建议结合输入分辨率核对边界是否贴合，再确定复测重点。')
        text = render_report(METRICS, commentary(prose), '详细分析')
        self.assertIn('可优先复核较宽的标记边界', text)
        self.assertNotIn('分布较为均匀', text)
        self.assertNotIn('**结果分析**\n区域。', text)
        self.assertNotIn('裂缝整体规模', text)
        self.assertIn('标记区域包含 123 个裂缝像素', text)

    def test_disclaimer_is_only_the_requested_short_footer(self):
        for content in (commentary(), 'invalid output'):
            text = render_report(METRICS, content)
            self.assertEqual(text.count(NOTICE), 1)
            for obsolete in ('模型与测量局限', '专业人员', '不能计算', '不能判断', '没有直接', '结构安全', '裂缝条数', '裂缝成因'):
                self.assertNotIn(obsolete, text)
            self.assertLess(len(text), 550)

    def test_fabricated_numbers_types_locations_lengths_and_observations_fall_back(self):
        for bad in ('最大宽度为999毫米。', '检测到了三条裂缝。', '裂缝长九米。', '裂缝位于左上角。',
                    '图中可见裂缝贯穿墙体。', '我看到原图中有明显裂缝。', '系统应改为危险裂缝。',
                    '这处裂缝结构安全，没有问题。', 'there are two cracks', '{{unknown_measurement}}', '覆盖百分之五的区域。', '存在三道裂缝。', '最大宽度为九百九十九。', '最大宽度九百九十九，平均为零。',
                    '最大宽度小于平均宽度，表明检测指标可以进一步进行比较与复核。'):
            content = commentary(ANALYSIS + bad)
            text = render_report(METRICS, content)
            self.assertNotIn(bad, text)
            self.assertNotIn('以排除局部误分割', text)  # Entire invalid commentary is discarded.
            self.assertIn('最大宽度：4.88 px', text)
            self.assertIn('平均宽度：3.33 px', text)
            self.assertEqual(text.count(NOTICE), 1)

    def test_extra_metrics_fields_and_duplicate_keys_are_rejected(self):
        for bad in ('[]', 'null', '[' * 2000 + ']' * 2000, 'x' * 16001,
                    commentary()[:-1] + ',"max_width_px":999}',
                    commentary()[:-1] + ',"analysis":"假的"}',
                    commentary()[:-1] + ',"limitations":"不需要"}',
                    '{"analysis": [], "recommendations": "test"}'):
            text = render_report(METRICS, bad)
            self.assertNotIn('999', text)
            self.assertIn('最大宽度：4.88 px', text)
            self.assertNotIn('以排除局部误分割', text)

    def test_repeated_disclaimer_or_repeated_sentences_use_short_fallback(self):
        for analysis in (ANALYSIS + NOTICE, ANALYSIS + '不能判断结构安全。', ANALYSIS + '专业人员必须判断。',
                         ANALYSIS + '需要核对分割边界。需要核对分割边界。'):
            text = render_report(METRICS, commentary(analysis))
            self.assertEqual(text.count(NOTICE), 1)
            self.assertNotIn('以排除局部误分割', text)

    def test_empty_result_uses_appropriate_analysis_without_widths(self):
        metrics = {**METRICS, 'detected': False, 'type': '无裂缝', 'crack_pixels': 0,
                   'min_width_px': 0, 'max_width_px': 0, 'avg_width_px': 0}
        analysis = '本次输入没有被标记为裂缝的像素。可先核对原图中的可疑纹理是否清晰，再检查是否存在遮挡或低对比情况，以便决定是否需要补拍复测。'
        text = render_report(metrics, commentary(analysis, '先核查原图中的可疑纹理，再根据图像清晰度决定是否补拍复测。'))
        self.assertIn(analysis, text)
        self.assertIn('宽度统计：不适用', text)
        self.assertIn('裂缝像素数量：0', text)
        self.assertNotIn('最小宽度：', text)
        self.assertNotIn('结构安全', text)
        wrong = render_report(metrics, commentary())
        self.assertNotIn('最大宽度比', wrong)
        self.assertNotIn('以排除局部误分割', wrong)

    def test_detailed_request_can_retain_richer_natural_interpretation(self):
        content = commentary(ANALYSIS + EXPANDED)
        detailed = render_report(METRICS, content, '请提供详细检测报告')
        normal = render_report(METRICS, content)
        self.assertIn(EXPANDED, detailed)
        self.assertNotIn(EXPANDED, normal)
        self.assertGreater(len(detailed), len(normal))
        self.assertEqual(detailed.count(NOTICE), 1)
        self.assertNotIn('模型与测量局限', detailed)
        declined = render_report(METRICS, content, '不要详细报告')
        self.assertNotIn(EXPANDED, declined)

    def test_requested_limit_is_explained_only_when_asked(self):
        normal = render_report(METRICS, commentary())
        text = render_report(METRICS, commentary(), '能否判断结构安全，裂缝有几条？')
        self.assertNotIn('结构安全', normal)
        self.assertNotIn('独立裂缝条数', normal)
        self.assertEqual(text.count('不能替代结构安全评价'), 1)
        self.assertEqual(text.count('独立裂缝条数'), 1)
        self.assertEqual(text.count(NOTICE), 1)

    def test_equal_widths_are_not_reported_as_varying(self):
        metrics = {**METRICS, 'min_width_px': 3, 'max_width_px': 3, 'avg_width_px': 3}
        text = render_report(metrics, 'invalid')
        self.assertIn('最大宽度与平均宽度相同', text)
        self.assertNotIn('存在差异', text)
        wrong = render_report(metrics, commentary(ANALYSIS + '最大宽度高于平均宽度。'))
        self.assertNotIn('以排除局部误分割', wrong)

    def test_single_and_compound_keep_knowledge_and_pass_detail_request(self):
        perception = AgentResult(PERCEPTION, 'success', commentary(ANALYSIS + EXPANDED), evidence={
            'perception_succeeded': True, 'tool_executions': [{'name': 'segment_crack_image', 'handler_executed': True, 'handler_executed': True,
            'result': {'success': True, 'metrics': METRICS, 'attachment_id': 'b'*32, 'result_id': 'e'*32, 'overlay_attachment_id': 'f'*32,
                       'result_url': '/api/v1/agent/inspection/perception-results/'+'e'*32}}]}, model='mock')
        decision = RoutingDecision(primary_agent=PERCEPTION, requires_perception=True)
        single = AgentOrchestrator._compose(decision, [perception], message='详细分析')
        self.assertEqual(single.status, 'success')
        self.assertIn(EXPANDED, single.content)
        knowledge = AgentResult(KNOWLEDGE, 'success', '经过独立核实的知识内容', model='mock')
        compound = AgentOrchestrator._compose(decision, [perception, knowledge], message='详细分析')
        self.assertIn(knowledge.content, compound.content)
        self.assertIn('平均宽度：3.33 px', compound.content)
        self.assertIn(EXPANDED, compound.content.replace('\n', ''))
        failed = AgentOrchestrator._compose(decision, [replace(perception, status='failed'), knowledge])
        self.assertEqual(failed.status, 'degraded')
        self.assertIn(knowledge.content, failed.content)
        self.assertNotIn('3.33', failed.content)
