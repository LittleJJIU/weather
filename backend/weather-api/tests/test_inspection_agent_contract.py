import unittest
from app.services.inspection_agent import tool_registry
import test_inspection_agent_tools as base


class AlarmContractTest(unittest.TestCase):
    setUp = base.AgentToolTest.setUp
    run_loop = base.AgentToolTest.run_loop

    def adapted(self, **fields):
        record = {**base.page()['data']['records'][0], **fields}
        _, trace, _, _, _ = self.run_loop('查询裂缝告警', session=base.http_session(base.page(1,[record])))
        return trace[1]['result']['records'][0]

    def test_both_codes_and_names_are_understood(self):
        for value, name in [('NORMAL','普通裂缝'),('DANGER','危险裂缝'),('普通裂缝','普通裂缝'),('危险裂缝','危险裂缝')]:
            item=self.adapted(type=value)
            self.assertEqual(item['type'],name)
            self.assertIn(item['type_code'],['NORMAL','DANGER'])

    def test_image_maximum_is_px_and_never_becomes_average_or_metres(self):
        item=self.adapted(typeCode='DANGER',minWidth=0.8,maxWidth=3.2,widthUnit='px',locationDesc='巡检点B-桥面中央')
        self.assertEqual(item['max_width_px'],3.2)
        self.assertEqual(item['width_unit'],'px')
        self.assertIsNone(item['avg_width_px'])
        self.assertEqual(item['location_desc'],'巡检点B-桥面中央')
        self.assertIsNone(item['distance_m'])
        self.assertNotIn('size',item)

    def test_video_mean_and_maximum_are_distinct(self):
        item=self.adapted(mediaType='video',size=2.5,avgWidthPx=2.5,minWidth=0.8,maxWidth=4.6,widthUnit='px',distanceM=12.5)
        self.assertEqual(item['avg_width_px'],2.5)
        self.assertEqual(item['max_width_px'],4.6)
        self.assertEqual(item['distance_m'],12.5)
        self.assertNotIn('legacy_position', item)

    def test_removed_legacy_fields_are_not_reconstructed_or_returned(self):
        item = self.adapted(position='12.5')
        for field in ['size', 'position', 'legacy_size_value', 'legacy_position', 'legacy_width_metric', 'legacy_width_unit']:
            self.assertNotIn(field, item)
        self.assertIsNone(item['distance_m'])
        self.assertIsNone(item['location_desc'])
        self.assertIsNone(item['width_unit'])
        self.assertIsNone(item['max_width_px'])
        self.assertIsNone(item['avg_width_px'])

    def test_inconsistent_code_name_and_invalid_units_fail_closed(self):
        for fields in [{'typeCode':'NORMAL'}, {'widthUnit':'m'}, {'distanceM':-1}, {'avgWidthPx':float('inf')}]:
            record={**base.page()['data']['records'][0],**fields}
            _, trace, _, _, _=self.run_loop('查询裂缝告警',session=base.http_session(base.page(1,[record])),expect_incomplete=True)
            self.assertFalse(trace[1]['alarm_query_succeeded'])

    def test_chinese_tool_arguments_are_normalized_to_storage_codes(self):
        for value in ['危险裂缝','DANGER']:
            args=tool_registry.validate_arguments(tool_registry.ALARM_TOOL,'{"type":"'+value+'"}','查询危险裂缝',base.NOW)
            self.assertEqual(args['type'],'DANGER')
