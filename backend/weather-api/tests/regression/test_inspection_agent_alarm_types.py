"""Class totals must come from Spring's filtered page total, not page records."""
import json
import unittest
from datetime import timedelta
from unittest.mock import MagicMock

from app.services.inspection_agent import tool_registry as registry
from app.services.inspection_agent.alarm_contract import type_code, TYPE_NAMES
from app.services.inspection_agent.time_ranges import ToolInputError, normalize_range
import tests.integration.test_inspection_agent_tools as agent_tests


class AlarmTypeFilterTest(unittest.TestCase):
    run_loop = agent_tests.AgentToolTest.run_loop

    def setUp(self):
        from tests.fixtures.tool_runtime_fixtures import install_runtime
        self.tool_runtime = install_runtime(self)
        agent_tests.AgentToolTest.setUp(self)
        # The first page contains four ordinary cracks and just one dangerous
        # crack. The other two dangerous cracks fall on the second page.
        self.records = [
            {'id': index + 1, 'type': '危险裂缝' if index in {4, 5, 6} else '普通裂缝',
             'createTime': (agent_tests.NOW - timedelta(hours=index + 1)).strftime('%Y-%m-%d %H:%M:%S')}
            for index in range(8)
        ]
        for index in (0, 2, 4, 6):
            self.records[index]['type'] = type_code(self.records[index]['type'])
        self.records += [
            {'id': 9, 'type': '危险裂缝',
             'createTime': (agent_tests.NOW - timedelta(days=8)).strftime('%Y-%m-%d %H:%M:%S')},
            {'id': 10, 'type': '无裂缝', 'createTime': agent_tests.NOW.strftime('%Y-%m-%d %H:%M:%S')},
        ]

    def spring_session(self):
        """Model the existing read-only GET contract against in-memory records."""
        session = agent_tests.http_session()

        def get(url, *, params, headers, timeout, allow_redirects):
            self.assertEqual(url, 'http://127.0.0.1:8081/api/getAlarms')
            self.assertEqual(params['cracksOnly'], 'true')
            self.assertEqual(headers['Authorization'], 'Bearer user-token')
            rows = [row for row in self.records
                    if type_code(row['type']) in {'NORMAL', 'DANGER'}
                    and params['startTime'] <= row['createTime'] <= params['endTime']
                    and ('type' not in params or type_code(row['type']) == params['type'])]
            start = (params['page'] - 1) * params['size']
            response = MagicMock(status_code=200)
            response.json.return_value = {'code': 200, 'message': 'OK', 'data': {
                'total': len(rows), 'current': params['page'], 'size': params['size'],
                'records': [{**row, 'typeCode': type_code(row['type']), 'type': TYPE_NAMES[type_code(row['type'])]}
                            for row in rows[start:start + params['size']]],
            }}
            return response

        session.get.side_effect = get
        return session

    def test_filtered_totals_are_8_3_5_with_a_page_size_of_five(self):
        for label, alarm_type, total, returned in [
                ('裂缝告警', None, 8, 5), ('危险裂缝', '危险裂缝', 3, 3),
                ('普通裂缝', '普通裂缝', 5, 5)]:
            with self.subTest(type=alarm_type):
                raw = {'days': 7, 'limit': 5}
                if alarm_type is not None:
                    raw['type'] = alarm_type
                content = f'模型自由组织的回答：最近一周有 {total} 条{label}。'
                result, trace, wire, session, model = self.run_loop(
                    f'最近一周有多少条{label}？', session=self.spring_session(), replies=[
                        agent_tests.call(json.dumps(raw, ensure_ascii=False)), agent_tests.final(content)])
                params = session.get.call_args.kwargs['params']
                self.assertEqual(params, {
                    'startTime': '2026-10-23 12:30:00', 'endTime': '2026-10-30 12:30:00',
                    'page': 1, 'size': 5, 'cracksOnly': 'true',
                    **({'type': type_code(alarm_type)} if alarm_type is not None else {}),
                })
                tool = json.loads(wire[1][-1]['content'])
                self.assertEqual(wire[1][-1]['role'], 'tool')
                self.assertEqual(wire[1][-1]['tool_call_id'], 'call-1')
                self.assertEqual(tool['type'], type_code(alarm_type) if alarm_type else None)
                self.assertEqual(tool['total'], total)
                self.assertEqual(tool['returned_count'], returned)
                self.assertEqual(len(tool['records']), returned)
                self.assertEqual(tool['start_time'], params['startTime'])
                self.assertEqual(tool['end_time'], params['endTime'])
                self.assertFalse(tool['default_time_range_applied'])
                self.assertEqual(result[0], content)
                self.assertTrue(trace[1]['alarm_query_succeeded'])
                self.assertEqual(model.call_count, 2)
                if alarm_type is None:
                    self.assertEqual(sum(row['type'] == '危险裂缝' for row in tool['records']), 1)
                    self.assertEqual(tool['total'], 8)  # Not the five returned rows.
                else:
                    self.assertTrue(all(row['type'] == alarm_type for row in tool['records']))

    def test_omitted_type_is_bound_to_the_users_explicit_request(self):
        for alarm_type, total in [('危险裂缝', 3), ('普通裂缝', 5)]:
            with self.subTest(type=alarm_type):
                _, trace, _, session, _ = self.run_loop(
                    f'最近一周有多少条{alarm_type}？', '{"days":7}', self.spring_session())
                self.assertEqual(trace[1]['raw_arguments'], '{"days":7}')
                self.assertEqual(trace[1]['validated_arguments']['type'], type_code(alarm_type))
                self.assertEqual(session.get.call_args.kwargs['params']['type'], type_code(alarm_type))
                self.assertEqual(trace[1]['result']['total'], total)

    def test_typed_total_is_independent_of_the_detail_limit(self):
        for alarm_type, total, limit in [('危险裂缝', 3, 1), ('普通裂缝', 5, 2)]:
            with self.subTest(type=alarm_type):
                raw = json.dumps({'days': 7, 'type': alarm_type, 'limit': limit}, ensure_ascii=False)
                _, trace, wire, session, _ = self.run_loop(
                    f'最近一周有多少条{alarm_type}？', raw, self.spring_session())
                tool = json.loads(wire[1][-1]['content'])
                self.assertEqual(session.get.call_args.kwargs['params']['size'], limit)
                self.assertEqual(tool['total'], total)
                self.assertEqual(tool['returned_count'], limit)
                self.assertEqual(len(tool['records']), limit)

    def test_type_without_time_keeps_the_seven_day_default(self):
        _, trace, _, session, _ = self.run_loop(
            '查一下危险裂缝告警', '{"type":"危险裂缝"}', self.spring_session())
        result = trace[1]['result']
        self.assertTrue(result['default_time_range_applied'])
        self.assertEqual(result['days'], 7)
        self.assertEqual(result['type'], 'DANGER')
        self.assertEqual(result['total'], 3)
        self.assertEqual(session.get.call_args.kwargs['params']['startTime'], '2026-10-23 12:30:00')

    def test_absolute_time_and_type_are_validated_independently(self):
        raw = '{"start_time":"2026-10-28","end_time":"2026-10-30","type":"危险裂缝"}'
        _, trace, _, session, _ = self.run_loop(
            '查询2026-10-28到2026-10-30的危险裂缝', raw, self.spring_session())
        params = session.get.call_args.kwargs['params']
        self.assertEqual(params['startTime'], '2026-10-28 00:00:00')
        self.assertEqual(params['endTime'], '2026-10-30 23:59:59')
        self.assertEqual(params['type'], 'DANGER')
        self.assertEqual(trace[1]['result']['total'], 3)

    def test_normalize_range_does_not_treat_type_as_time(self):
        result = normalize_range({'type': '危险裂缝', 'limit': 5}, '查询危险裂缝', agent_tests.NOW)
        self.assertTrue(result['default_time_range_applied'])
        self.assertEqual(result['days'], 7)
        self.assertNotIn('type', result)

    def test_invalid_types_and_conflicting_filters_never_reach_spring(self):
        for question, alarm_type in [
                ('查询危险裂缝', '普通裂缝'), ('查询普通裂缝', '危险裂缝'),
                ('查询裂缝告警', '危险裂缝'), ('查询危险裂缝', '无裂缝'),
                ('查询危险裂缝', '全部裂缝'), ('查询危险裂缝', ''),
                ('查询危险裂缝', 1), ('查询危险裂缝', None)]:
            with self.subTest(question=question, type=alarm_type):
                _, trace, _, session, _ = self.run_loop(
                    question, json.dumps({'type': alarm_type}), expect_incomplete=True)
                session.get.assert_not_called()
                self.assertEqual(trace[1]['result']['code'], 'invalid_tool_arguments')
                self.assertFalse(trace[1]['handler_executed'])

    def test_conflicting_type_can_be_corrected_within_three_rounds(self):
        result, trace, _, session, model = self.run_loop(
            '最近一周有多少条危险裂缝？', session=self.spring_session(), replies=[
                agent_tests.call('{"days":7,"type":"普通裂缝"}'),
                agent_tests.call('{"days":7,"type":"危险裂缝"}', ident='call-2'),
                agent_tests.final(),
            ])
        self.assertFalse(trace[1]['handler_executed'])
        self.assertEqual(trace[3]['result']['total'], 3)
        session.get.assert_called_once()
        self.assertEqual(model.call_count, 3)
        self.assertEqual(result[0], agent_tests.MODEL_ANSWER)

    def test_unfiltered_upstream_records_are_rejected_for_a_typed_query(self):
        session = agent_tests.http_session(agent_tests.page(8, self.records[:5]))
        _, trace, _, _, _ = self.run_loop(
            '最近一周有多少条危险裂缝？', '{"days":7,"type":"危险裂缝"}', session,
            expect_incomplete=True)
        self.assertEqual(trace[1]['result']['code'], 'alarm_invalid_response')
        self.assertFalse(trace[1]['alarm_query_succeeded'])

    def test_schema_exposes_only_the_two_optional_codes(self):
        schema = registry.ALARM_TOOL.openai_schema()['function']['parameters']
        self.assertEqual(schema['properties']['type']['enum'], ['NORMAL', 'DANGER'])
        self.assertNotIn('type', schema.get('required', []))
        with self.assertRaises(ToolInputError):
            registry.validate_arguments(registry.ALARM_TOOL, '{"type":true}', '查询危险裂缝', agent_tests.NOW)


if __name__ == '__main__':
    unittest.main()
