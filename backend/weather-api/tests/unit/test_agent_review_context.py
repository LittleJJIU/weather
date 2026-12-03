import unittest

from PIL import Image, ImageChops

from app.agent.review.context import mark_target, project_rules


class ReviewContextTests(unittest.TestCase):
    def test_target_hint_draws_only_a_box_without_text_or_mutating_source(self):
        source = Image.new('RGB', (320, 180), 'red')
        marked = mark_target(source, [.25, .25, .75, .75])
        difference = ImageChops.difference(source, marked)
        left, top, right, bottom = difference.getbbox()
        self.assertGreaterEqual(left, 79)
        self.assertGreaterEqual(top, 44, 'No target label may appear above the box')
        self.assertLessEqual(right, 241)
        self.assertLessEqual(bottom, 136)
        self.assertIsNone(ImageChops.difference(source, Image.new('RGB', source.size, 'red')).getbbox())

    def test_arrow_semantics_use_image_coordinates_and_preserve_endpoint_order(self):
        rules = {'regions': [{'id': 'lane', 'type': 'lane', 'enabled': True,
            'points': [{'x': .2, 'y': .1}, {'x': .9, 'y': .1}, {'x': .4, 'y': .9}]}],
            'lines': [{'id': 'arrow', 'type': 'lane_direction', 'enabled': True, 'lane_id': 'lane',
                'points': [{'x': .49, 'y': .55}, {'x': .56, 'y': .30}]}]}
        projected = project_rules({'rules': rules}, 'camera', source='event_snapshot')
        direction = projected['legal_directions'][0]
        self.assertEqual(direction['label'], 'D1')
        self.assertEqual(direction['image_direction'], '右上方')
        self.assertGreater(direction['delta']['x'], 0)
        self.assertLess(direction['delta']['y'], 0)
        self.assertIn('起点S', direction['meaning'])
        self.assertIn('终点E', direction['meaning'])
        self.assertEqual(projected['coordinate_axes']['y'], '向下增大')


if __name__ == '__main__':
    unittest.main()
