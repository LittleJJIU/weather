import unittest
from app.services.inspection_agent import tool_registry
import tests.integration.test_inspection_agent_tools as base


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


class ToolRegistryContractTest(unittest.TestCase):
    def test_all_tools_register_once_without_changing_runtime_policies(self):
        tools = tool_registry.TOOLS
        self.assertEqual(set(tools), {'get_recent_alarms', 'search_inspection_knowledge', 'segment_crack_image'})
        for name, ttl, timeout in [('get_recent_alarms', 0, 12),
                ('search_inspection_knowledge', 300, 35), ('segment_crack_image', 0, 45)]:
            spec = tools[name]
            self.assertEqual((spec.cache_ttl, spec.timeout_seconds, spec.failure_threshold, spec.recovery_seconds),
                             (ttl, timeout, 5, 60))
            self.assertTrue(callable(spec.handler))
        self.assertIsNone(tools.get('not_registered'))

    def test_duplicate_and_invalid_definition_fail_at_registration(self):
        from dataclasses import replace
        register, spec = tool_registry.register_tools, tool_registry.KNOWLEDGE_TOOL
        with self.assertRaises(ValueError): register(spec, replace(spec, description='different'))
        invalid = [replace(spec, name='bad name'), replace(spec, description=''), replace(spec, handler=None),
            replace(spec, input_schema={'type':'object','properties':{},'required':['missing'],'additionalProperties':False}),
            replace(spec, input_schema={'type':'object','properties':{'query':{}},'required':[],'additionalProperties':False}),
            replace(spec, input_schema={'type':'array'}),
            replace(spec, input_schema={'type':'object','properties':{'query':{'type':['string']}},'additionalProperties':False}),
            replace(spec, input_schema={'type':'object','properties':{},'required':[],'additionalProperties':True})]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError): register(value)
        with self.assertRaises(ValueError): tool_registry.ToolRegistry.from_mapping({'wrong_key': spec})

    def test_registry_and_schema_reads_cannot_modify_global_registration(self):
        from dataclasses import FrozenInstanceError
        tools = tool_registry.TOOLS
        with self.assertRaises(TypeError): tools['new'] = tool_registry.ALARM_TOOL
        with self.assertRaises(TypeError): del tools['get_recent_alarms']
        with self.assertRaises(FrozenInstanceError): tools._tools = {}
        spec = tools['search_inspection_knowledge']
        spec.input_schema['properties']['query']['maxLength'] = 99999
        payload = tools['search_inspection_knowledge'].openai_schema()
        payload['function']['parameters']['properties']['query']['maxLength'] = 99999
        self.assertEqual(tools['search_inspection_knowledge'].input_schema['properties']['query']['maxLength'], 500)

    def test_profile_lookup_is_order_independent_and_does_not_expand_others(self):
        from app.services.inspection_agent.business_agents import get_agent_registry
        tools = tool_registry.TOOLS
        reversed_tools = tool_registry.register_tools(*reversed(tuple(tools.values())))
        for profile in get_agent_registry().profiles.values():
            first, second = tools.for_profile(profile), reversed_tools.for_profile(profile)
            self.assertEqual(tuple(first), profile.tool_scope)
            self.assertEqual([s.openai_schema() for s in first.values()], [s.openai_schema() for s in second.values()])
        with self.assertRaises(KeyError): tools.for_scope(('not_registered',))
        for invalid in (['get_recent_alarms'], ('get_recent_alarms',)*2):
            with self.assertRaises(ValueError): tools.for_scope(invalid)

    def test_source_schema_mutation_and_extended_registry_are_isolated(self):
        from dataclasses import replace
        from copy import deepcopy
        source = replace(tool_registry.KNOWLEDGE_TOOL, name='fixture_extra_tool',
            input_schema=deepcopy(tool_registry.KNOWLEDGE_TOOL.input_schema))
        extended = tool_registry.register_tools(*tool_registry.TOOLS.values(), source)
        source.input_schema['required'].clear()
        self.assertEqual(extended[source.name].input_schema['required'], ['query'])
        self.assertNotIn(source.name, tool_registry.TOOLS)
        from app.services.inspection_agent.business_agents import KnowledgeAgent
        self.assertEqual(tuple(extended.for_profile(KnowledgeAgent.profile)), ('search_inspection_knowledge',))
