import json
import time
import unittest
from datetime import datetime
from unittest.mock import Mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.agent.registry import Tool, ToolContext, ToolRegistry, traffic_permissions
from app.agent.tools.traffic import DeviceArgs, _event_kind, build_traffic_registry
from app.llm.errors import AgentError
from app.models.event_simulation import EventSimulationJob
from app.models.models import Device, Event, SimulationRecord, TrafficStats


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.registry = ToolRegistry()
        self.handler = Mock(return_value={'ok': True})
        self.registry.register(Tool('safe_query', 'test', DeviceArgs, 'traffic.read', self.handler))
        self.context = ToolContext(7, frozenset({'traffic.read'}), 'test-request')

    def test_permissions_are_checked_before_handler_and_hidden_from_definitions(self):
        denied = ToolContext(7, frozenset(), 'test-request')
        self.assertEqual(self.registry.definitions(denied), [])
        with self.assertRaises(AgentError) as raised:
            self.registry.execute('safe_query', '{}', denied, deadline=time.monotonic() + 5)
        self.assertEqual(raised.exception.status_code, 403)
        self.handler.assert_not_called()

    def test_unknown_tools_and_injected_sql_url_or_user_identity_cannot_execute(self):
        for name, args in [('run_sql', '{}'), ('safe_query', '{"sql":"DELETE FROM events"}'),
                           ('safe_query', '{"url":"http://internal"}'), ('safe_query', '{"user_id":1}'),
                           ('safe_query', '{"limit":10000}'), ('safe_query', 'not-json')]:
            with self.subTest(name=name, args=args), self.assertRaises(AgentError):
                self.registry.execute(name, args, self.context, deadline=time.monotonic() + 5)
        self.handler.assert_not_called()

    def test_audit_has_identity_and_outcome_without_prompt_or_arguments(self):
        with self.assertLogs('uvicorn.error.agent.audit', level='INFO') as logs:
            self.registry.execute('safe_query', '{}', self.context, deadline=time.monotonic() + 5)
        self.assertIn('user_id=7', logs.output[0])
        self.assertIn('tool=safe_query', logs.output[0])
        self.assertNotIn('{}', logs.output[0])


class TrafficQueriesTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        for model in [Device, Event, TrafficStats, SimulationRecord, EventSimulationJob]:
            model.__table__.create(self.engine)
        self.factory = sessionmaker(bind=self.engine, autoflush=False)
        with self.factory() as db:
            db.add_all([Device(id='camera-1', name='Camera', type='Camera', ip_address='private-ip', video_path='rtsp://private-secret'),
                        Event(device_id='camera-1', type='warning', status='pending', title='private-title',
                              description='private-description', meta_data={'plate': 'private-plate'}, video_path='/private-video', timestamp=datetime.now()),
                        TrafficStats(device_id='camera-1', vehicle_count=10, avg_speed=20, congestion_level=.2),
                        TrafficStats(device_id='camera-1', vehicle_count=20, avg_speed=40, congestion_level=.4)])
            db.commit()
        self.registry = build_traffic_registry(self.factory)
        self.context = ToolContext(7, frozenset({'traffic.read'}), 'test')

    def tearDown(self):
        self.engine.dispose()

    def query(self, name, arguments='{}'):
        return json.loads(self.registry.execute(name, arguments, self.context, deadline=time.monotonic() + 5))

    def test_projections_exclude_credentials_media_free_text_and_plates(self):
        data = json.dumps([self.query('list_traffic_devices'), self.query('get_traffic_events')])
        for private in ['private-ip', 'private-secret', 'private-title', 'private-description', 'private-plate', 'private-video']:
            self.assertNotIn(private, data)
        with self.factory() as db:
            self.assertEqual(db.query(Event).count(), 1)
            self.assertEqual(db.query(Device).one().video_path, 'rtsp://private-secret')

    def test_statistics_are_sample_means_and_empty_data_remains_empty(self):
        result = self.query('get_traffic_summary')
        self.assertEqual(result['sample_count'], 2)
        self.assertEqual(result['average_vehicle_count_per_sample'], 15)
        self.assertEqual(result['average_congestion_level'], .3)
        missing = self.query('get_traffic_summary', '{"device_id":"missing"}')
        self.assertEqual(missing['sample_count'], 0)
        self.assertIsNone(missing['average_vehicle_count_per_sample'])

    def test_limits_and_device_filters_are_applied(self):
        self.assertEqual(self.query('list_traffic_devices', '{"limit":1}')['returned'], 1)
        self.assertEqual(self.query('get_traffic_events', '{"device_id":"missing"}')['returned'], 0)
        self.assertEqual(self.query('list_traffic_simulations')['items'], [])

    def test_reconstructions_are_scoped_deduplicated_and_filtered_before_paging(self):
        name = "list_traffic_reconstructions"
        with self.factory() as db:
            jobs = [
                (7, 1, "completed"), (7, 1, "completed"), (7, 1, "failed"),
                (8, 2, "completed"), (7, None, "completed"), (7, 3, "running"), (7, 4, "completed"),
            ]
            for index, (owner, event, status) in enumerate(jobs):
                db.add(EventSimulationJob(
                    id=str(index), owner_id=owner, event_id=event, status=status, fingerprint="secret",
                    source_kind="event" if event else "upload", algorithm_version="test",
                    source_name="private-video", result={"url": "private-path"},
                    created_at=datetime(2026, 12, 13, 10, 0, 0),
                ))
            db.commit()
        self.context = ToolContext(7, traffic_permissions("other"), "unauthorized")
        self.assertNotIn(name, str(self.registry.definitions(self.context)))
        with self.assertRaises(AgentError):
            self.query(name)
        self.context = ToolContext(7, traffic_permissions("user"), "test")
        first = self.query(name, '{"limit":1}')
        self.assertEqual(first["total"], 2)
        self.assertEqual(first["items"][0]["event_id"], 4)
        second = self.query(name, '{"offset":1}')
        self.assertEqual([r["event_id"] for r in second["items"]], [1])
        self.assertEqual(second["items"][0]["status"], "completed")
        self.assertNotIn("private", str(second))
        self.assertEqual(self.query(name, '{"event_id":1,"status":"all"}')["items"][0]["status"], "failed")
        self.assertEqual(self.query(name, '{"event_id":2}')["total"], 0)
        self.assertEqual(self.query(name, '{"status":"running"}')["items"][0]["event_id"], 3)
        with self.assertRaises(AgentError):
            self.query(name, '{"owner_id":8}')

    def test_event_by_id_never_falls_back_to_an_unfiltered_list(self):
        with self.factory() as db:
            ident = db.query(Event).one().id
        result = self.query('get_traffic_events', json.dumps({"event_id": ident}))
        self.assertIsNone(result["since"])
        self.assertEqual([item["id"] for item in result["items"]], [ident])
        self.assertEqual(self.query('get_traffic_events', json.dumps({"event_id": ident + 1}))["items"], [])

    def test_event_classification_uses_canonical_labels_without_free_text(self):
        self.assertEqual(_event_kind('超速 private-plate', 'private-description'), '超速行驶')
        self.assertEqual(_event_kind('违规变道', '车辆长时间停滞 private-description'), '违规停车')
        self.assertEqual(_event_kind('private-title', 'private-description'), '其他交通事件')


if __name__ == '__main__':
    unittest.main()
