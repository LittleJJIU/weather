import json
import math
import unittest

from app.agent.review.motion import motion_context, motion_note, position_caption
from app.agent.schemas import EvidenceFrame


def observation(x, y, state='observed'):
    return {'bbox': [x - .02, y - .10, x + .02, y], 'state': state}


def frame(index, source=None):
    source = index if source is None else source
    return EvidenceFrame(index=index + 1, sourceFrameIndex=source, timestampSeconds=source / 30)


def rules():
    return {'lanes': [{'label': 'L1', 'polygon': [{'x': 0, 'y': 0}, {'x': 1, 'y': 0},
                                              {'x': 1, 'y': 1}, {'x': 0, 'y': 1}]}],
            'legal_directions': [{'label': 'D1', 'lane': 'L1',
                                  'start': {'x': .4, 'y': .7}, 'end': {'x': .46, 'y': .46}}]}


class ReviewMotionTests(unittest.TestCase):
    def test_opposite_motion_comes_from_sent_boxes_not_arrow_or_alert_label(self):
        entries = {0: observation(.43, .65), 1: observation(.40, .77), 2: observation(.37, .89)}
        context = motion_context([frame(i) for i in range(3)], entries, 1, (1280, 720), rules())
        span = context['segments'][0]
        self.assertEqual(span['net_displacement'], {'x': -.06, 'y': .24})
        self.assertEqual(span['configured_direction_comparisons'][0]['net_angle_degrees'], 180)
        self.assertEqual(span['points'][0]['frame'], '附件1-帧0001')
        self.assertEqual(span['points'][-1]['bottom_center'], [.37, .89])
        self.assertNotIn('verdict', json.dumps(context))
        self.assertIn('180.00度', motion_note(context))
        self.assertIn('非独立证据', motion_note(context))
        self.assertEqual(entries[0], observation(.43, .65), 'Original observations remain unchanged')

    def test_pixel_aspect_ratio_is_applied_before_comparing_directions(self):
        config = rules()
        config['legal_directions'][0]['end'] = {'x': .6, 'y': .9}
        entries = {0: observation(.3, .5), 1: observation(.5, .5)}
        result = motion_context([frame(0), frame(1)], entries, 1, (1000, 500), config)
        angle = result['segments'][0]['configured_direction_comparisons'][0]['net_angle_degrees']
        self.assertAlmostEqual(angle, math.degrees(math.atan(.5)), places=2)

    def test_no_trajectory_is_bridged_over_unsampled_missing_or_clipped_positions(self):
        entries = {0: observation(.3, .6), 1: {}, 2: observation(.4, .7),
                   3: observation(.4, .75), 4: observation(.4, 1), 5: observation(.4, .8),
                   6: observation(.4, .9), 7: observation(.4, .92)}
        result = motion_context([frame(i, i) for i in [0, 2, 4, 6, 7]], entries, 2, (320, 180))
        self.assertEqual(result['excluded_measurement_frames'], 1)
        self.assertEqual([s['point_count'] for s in result['segments']], [1, 1, 2])
        self.assertNotIn('net_displacement', result['segments'][0])
        self.assertEqual(result['segments'][-1]['points'][0]['frame'], '附件2-帧0007')

    def test_lane_change_splits_measurements_and_does_not_compare_other_lanes(self):
        config = rules()
        config['lanes'][0]['polygon'][1]['x'] = .5
        config['lanes'][0]['polygon'][2]['x'] = .5
        entries = {0: observation(.3, .5), 1: observation(.4, .55),
                   2: observation(.6, .6), 3: observation(.7, .65)}
        result = motion_context([frame(i) for i in range(4)], entries, 1, (320, 180), config)
        self.assertEqual(len(result['segments']), 2)
        self.assertEqual(result['segments'][0]['configured_direction_comparisons'][0]['lane'], 'L1')
        self.assertEqual(result['segments'][1]['configured_direction_comparisons'], [])

    def test_data_is_bounded_and_single_trigger_or_missing_hints_are_explicit(self):
        entries = {i: observation(.3, .5) if i % 2 == 0 else {} for i in range(20)}
        result = motion_context([frame(i) for i in range(20)], entries, 1, (320, 180))
        self.assertEqual(len(result['segments']), 4)
        self.assertEqual(result['omitted_segments'], 6)
        self.assertEqual(result['unlocalized_frames'], 10)
        self.assertIn('未提供', position_caption({}))
        self.assertIn('单帧提示', position_caption(observation(.4, .6, 'trigger_hint')))
        entries = {i: observation(.3 + i * .001, .5) for i in range(20)}
        span = motion_context([frame(i) for i in range(20)], entries, 1, (320, 180))['segments'][0]
        self.assertEqual(len(span['points']), 5)
        self.assertEqual(span['points'][0]['frame'], '附件1-帧0001')
        self.assertEqual(span['points'][-1]['frame'], '附件1-帧0020')


if __name__ == '__main__':
    unittest.main()
