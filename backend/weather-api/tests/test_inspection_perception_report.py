"""Audited measurements and fail-closed qualitative composition."""
import json
import unittest
from dataclasses import replace
from app.services.inspection_agent.perception_report import COMMENTARY, EMPTY_COMMENTARY, render_report
from app.services.inspection_agent.agent_schemas import AgentResult
from app.services.inspection_agent.orchestrator import AgentOrchestrator
from app.services.inspection_agent.routing import PERCEPTION, KNOWLEDGE, RoutingDecision

METRICS = dict(detected=True, type='普通裂缝', min_width_px=2.125, max_width_px=4.875,
               avg_width_px=3.333, crack_pixels=123, width_unit='px')


def commentary(vocab=COMMENTARY):
    return json.dumps({key: list(lines) for key, lines in vocab.items()}, ensure_ascii=False)


class PerceptionReportTest(unittest.TestCase):
    def test_detailed_commentary_retained_with_exact_facts(self):
        text = render_report(METRICS, commentary())
        for lines in COMMENTARY.values():
            for line in lines: self.assertIn(line, text)
        for line in ('最小宽度：2.12 px', '最大宽度：4.88 px', '平均宽度：3.33 px', '裂缝像素数量：123'):
            self.assertIn(line, text)
        self.assertIn('系统像素宽度分级：普通裂缝', text)
        self.assertNotIn('123.0', text)

    def test_fabrication_and_invalid_json_fall_back(self):
        for bad in ('宽度999毫米，五条裂缝，结构安全。', '{"analysis": ["safe"]}', '[]', 'null', '[' * 2000 + ']' * 2000, 'x' * 16001,
                    commentary().replace(COMMENTARY['analysis'][0], '看图可知裂缝长九米'),
                    commentary()[:-1] + ',"extra":"危险裂缝"}',
                    commentary()[:-1] + ',"analysis":[]}'):
            with self.subTest(bad=bad):
                text = render_report(METRICS, bad)
                for wrong in ('999', '五条', '九米', '看图可知', '系统像素宽度分级：危险裂缝'):
                    self.assertNotIn(wrong, text)
                self.assertIn('最小宽度：2.12 px', text)
                self.assertIn(COMMENTARY['analysis'][0], text)

    def test_empty_template_omits_inapplicable_width_analysis(self):
        metrics = {**METRICS, 'detected': False, 'type': '无裂缝', 'crack_pixels': 0,
                   'min_width_px': 0, 'max_width_px': 0, 'avg_width_px': 0}
        text = render_report(metrics, commentary(EMPTY_COMMENTARY))
        self.assertIn('宽度统计：不适用', text)
        self.assertIn('裂缝像素数量：0', text)
        self.assertIn(EMPTY_COMMENTARY['analysis'][0], text)
        self.assertNotIn('最小宽度：', text)
        self.assertNotIn('系统像素宽度分级：', text)
        self.assertNotIn(COMMENTARY['analysis'][0], render_report(metrics, commentary()))

    def test_single_and_compound_preserve_knowledge_and_safe_report(self):
        perception = AgentResult(PERCEPTION, 'success', commentary(), evidence={
            'perception_succeeded': True, 'tool_executions': [{'name': 'segment_crack_image',
            'result': {'success': True, 'metrics': METRICS}}]}, model='mock')
        decision = RoutingDecision(primary_agent=PERCEPTION, requires_perception=True)
        single = AgentOrchestrator._compose(decision, [perception])
        self.assertEqual(single.status, 'success')
        self.assertIn(COMMENTARY['analysis'][-1], single.content)
        knowledge = AgentResult(KNOWLEDGE, 'success', '经过独立核实的知识内容', model='mock')
        compound = AgentOrchestrator._compose(decision, [perception, knowledge])
        self.assertIn(knowledge.content, compound.content)
        self.assertIn('平均宽度：3.33 px', compound.content)
        failed = AgentOrchestrator._compose(decision, [replace(perception, status='failed'), knowledge])
        self.assertEqual(failed.status, 'failed')
        self.assertNotIn('3.33', failed.content)
