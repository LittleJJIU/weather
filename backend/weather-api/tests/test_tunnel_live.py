"""Independent scheduling, real tracking, evidence and authorization boundaries."""
from datetime import datetime,timedelta
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import json
import threading
import time
import unittest
import logging
from unittest.mock import Mock,patch
import cv2
import numpy as np
from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.core.database import Base,get_db
from app.api.v1.auth import get_current_user
from app.api.v1 import tunnel_monitoring as api
from app.models.models import Device
from app.models.tunnel_environment import TunnelSection,TunnelSensor,TunnelReading
from app.models.tunnel_monitoring import TunnelAlert,TunnelCamera
from app.services.tunnel.live.scheduler import TunnelScheduler
from app.services.tunnel.live.schemas import Configuration,SchedulePolicy
from app.services.tunnel.live.rules import ProtectionEngine
from app.services.tunnel.live import storage
from app.services.tunnel.live.evidence import EvidenceWriter
from app.services.tunnel.live.alerts import create_alert
from app.services.tunnel.live.manager import TunnelManager
from app.services.tunnel.live.worker import CameraWorker
from app.services.tunnel.live.access_log import TunnelFrameAccessFilter
from app.services.tunnel import environment
from app.services.tunnel.environment_schemas import SectionInput,SensorInput,ReadingBatch
from test_tunnel import ApiClient


class LiveTests(unittest.TestCase):
    def setUp(self):
        self.temporary=TemporaryDirectory();self.addCleanup(self.temporary.cleanup)
        self.engine=create_engine('sqlite:///'+str(Path(self.temporary.name)/'test.sqlite'),connect_args={'check_same_thread':False})
        Base.metadata.create_all(self.engine,tables=[Device.__table__,TunnelSection.__table__,TunnelSensor.__table__,TunnelReading.__table__,TunnelCamera.__table__,TunnelAlert.__table__])
        self.sessions=sessionmaker(bind=self.engine);self.db=self.sessions();self.addCleanup(self.engine.dispose);self.addCleanup(self.db.close)
        patcher=patch.object(storage,'ROOT',Path(self.temporary.name));patcher.start();self.addCleanup(patcher.stop)

    def test_scheduler_uses_measured_cost_caps_and_priority_without_backlog(self):
        scheduler=TunnelScheduler(Path(self.temporary.name)/'schedule.json')
        def camera(identity,priority=1,fps=20):return SimpleNamespace(identity=identity,online=True,processing=True,configuration=Configuration(fps=fps,priority=priority))
        cameras=[camera('a'),camera('b',priority=2),camera('c',fps=2)]
        for item in cameras:scheduler.observe(item.identity,50)
        plan=scheduler.plan(cameras,now=100)
        self.assertLessEqual(sum(plan.values()),18.02)
        self.assertAlmostEqual(plan['c'],2)
        self.assertGreater(plan['b'],plan['a'])
        for _ in range(20):scheduler.observe('a',15)
        updated=scheduler.plan(cameras,now=106)
        self.assertGreater(updated['a'],plan['a'])
        self.assertLessEqual(sum(updated[c.identity]*scheduler.costs[c.identity] for c in cameras),902)
        scheduler.observe('cold',30000)
        self.assertNotIn('cold',scheduler.costs)
        scheduler.observe('cold',4000)
        self.assertEqual(scheduler.costs['cold'],4000)
        scheduler.configure(SchedulePolicy(automatic=False,manual_fps=6))
        self.assertAlmostEqual(sum(scheduler.plan(cameras,now=110).values()),6,places=1)
        self.assertFalse(TunnelScheduler(scheduler.path).policy.automatic)

    def test_frame_access_logging_keeps_failures_and_other_requests(self):
        log_filter=TunnelFrameAccessFilter()
        for path,status,visible in [('/api/v1/tunnel/sources/a/frame?raw=true',200,False),
                                   ('/api/v1/tunnel/frame',200,False),
                                   ('/api/v1/tunnel/sources/a/frame',401,True),
                                   ('/api/v1/tunnel/sources/a/frame',500,True),
                                   ('/api/v1/tunnel/alerts',200,True),('/health',200,True)]:
            record=logging.LogRecord('uvicorn.access',20,'',0,'%s %s %s %s %s',('local','GET',path,'1.1',status),None)
            self.assertEqual(log_filter.filter(record),visible)

    def test_traffic_device_references_are_never_resumed_or_listed(self):
        traffic=Device(id='traffic-only',name='智能监控',type='Camera',ip_address='127.0.0.1',
                       video_path='traffic-private.mp4',ai_enabled=True,status='online')
        legacy=TunnelCamera(id='c'*32,name='旧关联',source_kind='device',source_ref=traffic.id,
                            configuration=Configuration().dict(),running=True)
        self.db.add_all([traffic,legacy]);self.db.commit()
        manager=TunnelManager(self.sessions,scheduler=TunnelScheduler(Path(self.temporary.name)/'isolated.json'))
        self.addCleanup(manager.close)
        with patch.object(manager,'activate') as activate:
            manager.start();activate.assert_not_called()
        manager.close();self.db.expire_all()
        self.assertFalse(self.db.get(TunnelCamera,legacy.id).running)
        self.assertTrue(self.db.get(Device,traffic.id).ai_enabled)
        blocked_db=Mock();blocked_db.query.side_effect=AssertionError('must not read Traffic tables')
        with self.assertRaises(ValueError):manager.resolve(blocked_db,legacy)
        app=FastAPI();app.include_router(api.router,prefix='/api/v1')
        def session():
            with self.sessions() as db:yield db
        app.dependency_overrides[get_db]=session
        app.dependency_overrides[get_current_user]=lambda:SimpleNamespace(id=1,role='admin')
        client=ApiClient(app)
        self.assertEqual(client.get('/api/v1/tunnel/sources').json()['items'],[])
        response=client.request('POST','/api/v1/tunnel/sources',content=json.dumps({
            'name':'不允许关联','source_kind':'device','source_ref':traffic.id}).encode(),headers={'Content-Type':'application/json'})
        self.assertEqual(response.status_code,422)

    def test_rules_require_continuity_and_visible_equipment_regions(self):
        engine=ProtectionEngine();config=Configuration()
        person={'track_id':1,'bbox':[20,20,80,160],'score':.9}
        events=[]
        for t in [1,2,3]:events=engine.evaluate([person],[],100,200,t,config)
        self.assertEqual({e['kind'] for e in events},{'helmet','vest'})
        self.assertEqual(engine.evaluate([person],[],100,200,4,config),[])
        engine.reset()
        helmet={'class_name':'Safety helmet','bbox':[30,22,60,45]}
        vest={'class_name':'Reflective Vest','bbox':[30,70,60,100]}
        for t in [1,2,3]:self.assertEqual(engine.evaluate([person],[helmet,vest],100,200,t,config),[])
        clipped={**person,'bbox':[20,0,80,160]}
        for t in [4,5,6]:self.assertEqual(engine.evaluate([clipped],[],100,200,t,config),[])

    def test_actual_bytetrack_is_separate_per_camera(self):
        a,b=ProtectionEngine(),ProtectionEngine()
        detection=[{'class_name':'person','score':.9,'bbox':[20,20,80,160]}]
        first=a.track(detection,(200,100,3),1,2)
        second=a.track(detection,(200,100,3),2,2)
        self.assertEqual(first[0]['track_id'],second[0]['track_id'])
        self.assertIsNone(b.tracker)

    def test_short_video_waits_for_cold_start_and_shutdown_preserves_run_intent(self):
        path=storage.media_path('media/short.mp4');path.parent.mkdir(parents=True)
        writer=cv2.VideoWriter(str(path),cv2.VideoWriter_fourcc(*'mp4v'),20,(160,120))
        for _ in range(20):writer.write(np.full((120,160,3),80,np.uint8))
        writer.release()
        row=TunnelCamera(id='a'*32,name='short',source_kind='upload',source_ref='media/short.mp4',
                         configuration=Configuration(enhance=True).dict(),running=True)
        self.db.add(row);self.db.commit()
        class Processor:
            def __init__(self,delay):self.delay=delay
            def process(self,payload,variant,sequence,timestamp,detect,confidence,enhance,**kwargs):
                import base64
                delay=self.delay;self.delay=0
                if delay:time.sleep(delay)
                return {'frameId':sequence,'timestamp':timestamp,'image':'data:image/jpeg;base64,'+base64.b64encode(payload).decode(),
                        'width':160,'height':120,'detections':[],'enhancementApplied':enhance}
        manager=TunnelManager(self.sessions,Processor(3.2),TunnelScheduler(Path(self.temporary.name)/'cold.json'))
        self.addCleanup(manager.close);manager.start();worker=manager.workers[row.id]
        start=time.monotonic()
        while worker.processed_sequence<2 and time.monotonic()-start<6:time.sleep(.02)
        self.assertGreaterEqual(worker.processed_sequence,2)
        self.assertTrue(worker.online,'The 1-second clip must not end during the 3-second cold start')
        manager.close();self.db.expire_all();self.assertTrue(self.db.get(TunnelCamera,row.id).running)
        resumed=TunnelManager(self.sessions,Processor(0),TunnelScheduler(Path(self.temporary.name)/'resume.json'))
        self.addCleanup(resumed.close);resumed.start();self.assertIn(row.id,resumed.workers)

    def test_environment_video_link_uses_fresh_measurements_only(self):
        now=datetime.utcnow().replace(microsecond=0)
        section=environment.save_section(self.db,SectionInput(name='一区',tunnel_name='隧道'))
        camera=TunnelCamera(id='b'*32,name='关联相机',section_id=section['id'],source_kind='rtsp',
                            source_ref='rtsp://127.0.0.1/camera',configuration=Configuration().dict(),running=True)
        self.db.add(camera);self.db.commit()
        for name,delay in [('fresh',0),('old',20)]:
            sensor=environment.save_sensor(self.db,SensorInput(section_id=section['id'],name=name,kind='dust',unit='mg/m³',upper_limit=5,duration_seconds=0))
            environment.ingest(self.db,ReadingBatch(readings=[{'sensor_id':sensor['id'],'recorded_at':environment.iso(now-timedelta(seconds=delay)),'value':8}]),now=now)
            alert=self.db.query(TunnelAlert).filter_by(sensor_id=sensor['id']).one()
            self.assertEqual(alert.source_id,camera.id if delay==0 else None)
            self.assertEqual(alert.evidence_status,'waiting' if delay==0 else 'unavailable')

    def test_uploaded_video_repeats_and_processing_switches_remain_independent(self):
        path=storage.media_path('media/loop.mp4');path.parent.mkdir(parents=True)
        writer=cv2.VideoWriter(str(path),cv2.VideoWriter_fourcc(*'mp4v'),10,(160,120))
        for value in [40,80,120,160]:writer.write(np.full((120,160,3),value,np.uint8))
        writer.release()
        config=Configuration()
        self.assertTrue(config.enhance);self.assertTrue(config.detect)
        row=TunnelCamera(id='d'*32,name='loop',source_kind='upload',source_ref='media/loop.mp4',
                         configuration=config.dict(),running=True)
        self.db.add(row);self.db.commit()
        calls=[]
        class Processor:
            def process(self,payload,variant,sequence,timestamp,detect,confidence,enhance,**kwargs):
                import base64
                calls.append((sequence,timestamp,detect,enhance))
                return {'frameId':sequence,'timestamp':timestamp,'image':'data:image/jpeg;base64,'+base64.b64encode(payload).decode(),
                        'width':160,'height':120,'detections':[],'enhancementApplied':enhance}
        manager=TunnelManager(self.sessions,Processor(),TunnelScheduler(Path(self.temporary.name)/'loop.json'))
        self.addCleanup(manager.close);manager.start();worker=manager.workers[row.id]
        original_engine=worker.engine
        def wait_for(condition):
            deadline=time.monotonic()+5
            while not condition() and time.monotonic()<deadline:time.sleep(.02)
            self.assertTrue(condition())
        wait_for(lambda:worker.generation>=2 and len(calls)>=7)
        self.assertIsNot(worker.engine,original_engine)
        self.assertTrue(any(b[1]<a[1] for a,b in zip(calls,calls[1:])))
        self.assertTrue(all(b[0]>a[0] for a,b in zip(calls,calls[1:])))
        self.db.expire_all();self.assertTrue(self.db.get(TunnelCamera,row.id).running)
        config.enhance=False;config.detect=False
        row.configuration=config.dict();self.db.commit();manager.update(row.id)
        time.sleep(.15);count=len(calls);sequence=worker.sequence
        time.sleep(.5)
        self.assertEqual(len(calls),count)
        self.assertGreater(worker.sequence,sequence,'Preview should continue looping with processing disabled')
        self.assertFalse(worker.view()['enhancementApplied'])
        for detect,enhance in [(False,True),(True,False)]:
            config.detect=detect;config.enhance=enhance
            row.configuration=config.dict();self.db.commit();manager.update(row.id)
            wait_for(lambda:calls[-1][2:]==(detect,enhance))
        manager.stop_source(row.id)
        self.assertFalse(worker.thread.is_alive())
        self.db.expire_all();self.assertFalse(self.db.get(TunnelCamera,row.id).running)

    def test_loop_boundary_finishes_evidence_without_joining_video_ends(self):
        row=TunnelCamera(id='e'*32,name='loop evidence',source_kind='upload',source_ref='media/loop.mp4',
                         configuration=Configuration().dict(),running=True)
        self.db.add(row);self.db.commit()
        alert=create_alert(self.db,fingerprint='loop-evidence',kind='zone',title='进入区域',source_id=row.id)
        self.db.commit()
        worker=CameraWorker(row,'unused',Mock());worker.online=True
        worker.segments.clear();worker.segments.extend([0.,11.])
        worker.buffer.extend((t,b'frame') for t in [8.,9.,10.,10.8,11.1,12.])
        worker.pending[alert.id]=10.
        manager=TunnelManager(self.sessions,scheduler=TunnelScheduler(Path(self.temporary.name)/'evidence-loop.json'))
        self.addCleanup(manager.close)
        with patch.object(manager.evidence,'submit') as submit:
            manager.collect_evidence([worker])
        submit.assert_called_once()
        self.assertEqual([frame[0] for frame in submit.call_args.args[1]],[8.,9.,10.,10.8])
        self.assertIn('循环边界',submit.call_args.args[2])
        self.db.expire_all();self.assertEqual(self.db.get(TunnelAlert,alert.id).evidence_status,'recording')

    def test_environment_alert_is_persistent_and_deduplicated(self):
        now=datetime.utcnow().replace(microsecond=0)
        section=environment.save_section(self.db,SectionInput(name='一区',tunnel_name='隧道'))
        sensor=environment.save_sensor(self.db,SensorInput(section_id=section['id'],name='粉尘',kind='dust',unit='mg/m³',upper_limit=5,duration_seconds=2))
        batch=ReadingBatch(readings=[{'sensor_id':sensor['id'],'recorded_at':environment.iso(now-timedelta(seconds=i)),'value':8} for i in (4,2,0)])
        environment.ingest(self.db,batch,now=now);self.db.commit()
        self.assertEqual(self.db.query(TunnelAlert).count(),1)
        row=self.db.query(TunnelAlert).one();self.assertEqual(row.kind,'environment')
        self.assertEqual(row.evidence_status,'unavailable')
        environment.ingest(self.db,batch,now=now);self.db.commit();self.assertEqual(self.db.query(TunnelAlert).count(),1)

    def test_evidence_is_playable_and_private(self):
        alert=create_alert(self.db,fingerprint='test-evidence',kind='zone',title='进入区域');self.db.commit()
        frame=np.full((120,160,3),80,np.uint8);ok,encoded=cv2.imencode('.jpg',frame);self.assertTrue(ok)
        frames=[(10+i/12,encoded.tobytes()) for i in range(13)]
        writer=EvidenceWriter(self.sessions);writer.write(alert.id,frames,'short test');writer.close()
        self.db.expire_all();row=self.db.get(TunnelAlert,alert.id)
        self.assertEqual(row.evidence_status,'ready')
        cap=cv2.VideoCapture(str(storage.media_path(row.video_file)))
        try:self.assertTrue(cap.read()[0]);self.assertGreater(cap.get(cv2.CAP_PROP_FRAME_COUNT),20)
        finally:cap.release()
        with self.assertRaises(Exception):storage.media_path('../escape.mp4')
        application=FastAPI();application.include_router(api.router,prefix='/api/v1')
        def session():
            with self.sessions() as db:yield db
        application.dependency_overrides[get_db]=session
        client=ApiClient(application)
        self.assertEqual(client.get(f'/api/v1/tunnel/alerts/{row.id}/video').status_code,401)
        application.dependency_overrides[get_current_user]=lambda:SimpleNamespace(id=1,role='admin')
        video_path=storage.media_path(row.video_file);snapshot_path=storage.media_path(row.snapshot_file)
        self.assertEqual(client.request('DELETE',f'/api/v1/tunnel/alerts/{row.id}').status_code,204)
        self.assertFalse(video_path.exists());self.assertFalse(snapshot_path.exists())

    def test_api_roles_configuration_evidence_and_deletion(self):
        app=FastAPI();app.include_router(api.router,prefix='/api/v1')
        def session():
            with self.sessions() as db:yield db
        app.dependency_overrides[get_db]=session;client=ApiClient(app);role=['user']
        self.assertEqual(client.get('/api/v1/tunnel/sources').status_code,401)
        app.dependency_overrides[get_current_user]=lambda:SimpleNamespace(id=1,role=role[0])
        response=client.get('/api/v1/tunnel/sources');self.assertEqual(response.status_code,200)
        self.assertFalse(response.json()['can_manage'])
        def request(method,path,value=None):return client.request(method,'/api/v1/tunnel'+path,
            content=json.dumps(value).encode() if value is not None else b'',headers={'Content-Type':'application/json'})
        value={'name':'入口','source_kind':'rtsp','source_ref':'rtsp://127.0.0.1/camera'}
        self.assertEqual(request('POST','/sources',value).status_code,403)
        role[0]='admin';response=request('POST','/sources',value);self.assertEqual(response.status_code,201)
        camera=response.json();self.assertNotIn('source_ref',camera)
        self.assertFalse(camera['running'])
        self.assertIsNone(request('GET','/sources/'+camera['id']+'/frame').json()['packet'])
        self.assertEqual(request('POST','/sources',{**value,'source_ref':'file:///private/file'}).status_code,422)
        alert=create_alert(self.db,fingerprint='api-test',kind='helmet',title='待核对');self.db.commit()
        response=request('PUT','/alerts/'+alert.id,{'status':'confirmed','note':'已核对'})
        self.assertEqual(response.status_code,200);self.assertEqual(response.json()['handling_note'],'已核对')
        self.assertEqual(request('GET','/alerts/'+alert.id+'/video').status_code,404)
        self.assertEqual(request('DELETE','/alerts/'+alert.id).status_code,204)
        self.assertEqual(request('DELETE','/sources/'+camera['id']).status_code,204)


if __name__=='__main__':unittest.main()
