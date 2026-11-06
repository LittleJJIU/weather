"""Evaluation metric edge cases; no live models or database opened."""
import unittest

from evaluate_inspection_rag_real import quality, percentile


class RealRetrievalMetricTest(unittest.TestCase):
    def test_multi_label_recall_is_not_hit_rate(self):
        values = quality(['x', 'a', 'y', 'b', 'z'], ['a', 'b', 'c'])
        self.assertEqual(values['hit_at_3'], 1)
        self.assertEqual(values['hit_at_5'], 1)
        self.assertAlmostEqual(values['recall_at_3'], 1 / 3)
        self.assertAlmostEqual(values['recall_at_5'], 2 / 3)
        self.assertEqual(values['reciprocal_rank'], .5)

    def test_no_answer_has_no_quality_denominator(self):
        self.assertTrue(all(value is None for value in quality(['near'], []).values()))

    def test_failure_and_beyond_top_five_are_zero(self):
        self.assertEqual(quality([], ['a'])['reciprocal_rank'], 0)
        self.assertEqual(quality(['x'] * 5 + ['a'], ['a'])['reciprocal_rank'], 0)

    def test_percentile_is_nearest_rank(self):
        self.assertEqual(percentile(list(range(1, 101)), .95), 95)
        self.assertEqual(percentile([100], .95), 100)


if __name__ == '__main__':
    unittest.main()
