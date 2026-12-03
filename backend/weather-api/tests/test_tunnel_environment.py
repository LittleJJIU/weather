"""Environment storage, ingestion and state transitions against an isolated DB."""
import json
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi import FastAPI, HTTPException
from app.api.v1 import tunnel_environment as api
from app.api.v1.auth import get_current_user
from app.core.database import Base, get_db
from app.models.tunnel_environment import TunnelReading, TunnelSection, TunnelSensor
from app.models.tunnel_monitoring import TunnelAlert, TunnelCamera
from app.services.tunnel import environment as service
from app.services.tunnel.environment_schemas import ReadingBatch, SectionInput, SensorInput
from test_tunnel import ApiClient


class EnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        Base.metadata.create_all(self.engine,tables=[TunnelSection.__table__,TunnelSensor.__table__,TunnelReading.__table__,TunnelCamera.__table__,TunnelAlert.__table__])
        self.sessions=sessionmaker(bind=self.engine)
        self.db=self.sessions()
        self.application=FastAPI();self.application.include_router(api.router,prefix='/api/v1')
        def session():
            db=self.sessions()
            try: yield db
            finally: db.close()
        self.application.dependency_overrides[get_db]=session
        self.client=ApiClient(self.application)
        self.role='admin'
        self.now=datetime.utcnow().replace(microsecond=0)

    def tearDown(self):
        self.db.close();self.engine.dispose()

    def login(self):
        self.application.dependency_overrides[get_current_user]=lambda:SimpleNamespace(id=1,role=self.role)

    def request(self,method,path,value=None):
        return self.client.request(method,'/api/v1/tunnel/environment'+path,
              content=json.dumps(value,allow_nan=False).encode() if value is not None else b'',
              headers={'Content-Type':'application/json'})

    def configure(self,**patch):
        section=service.save_section(self.db,SectionInput(name='一区',tunnel_name='测试隧道'))
        value=dict(section_id=section['id'],name='粉尘测点',kind='dust',unit='mg/m³',upper_limit=10,
                   duration_seconds=10,stale_seconds=60,offline_seconds=300)
        value.update(patch)
        sensor=service.save_sensor(self.db,SensorInput(**value));self.db.commit()
        return section,sensor

    def batch(self,sensor,points):
        return ReadingBatch(readings=[{'sensor_id':sensor['id'],'recorded_at':service.iso(t),'value':v,
                                      'quality':quality} for t,v,quality in points])

    def test_permissions_and_empty_snapshot(self):
        self.assertEqual(self.request('GET','/snapshot').status_code,401)
        self.login();self.role='viewer'
        self.assertEqual(self.request('GET','/snapshot').status_code,403)
        self.role='user';response=self.request('GET','/snapshot')
        self.assertEqual(response.status_code,200)
        self.assertFalse(response.json()['can_manage']);self.assertEqual(response.json()['sensors'],[])
        self.assertEqual(self.request('POST','/sections',{'name':'一区','tunnel_name':'测试隧道'}).status_code,403)
        self.role='admin';self.assertEqual(self.request('POST','/sections',{'name':'一区','tunnel_name':'测试隧道'}).status_code,201)

    def test_continuous_excursion_recovery_and_gaps(self):
        _,sensor=self.configure();row=self.db.get(TunnelSensor,sensor['id']);start=self.now-timedelta(seconds=30)
        self.assertEqual(service.sensor_state(row,self.now),'no_data');self.assertIsNone(row.last_value)
        service.ingest(self.db,self.batch(sensor,[(start,12,'valid'),(start+timedelta(seconds=9),13,'valid')]),now=self.now)
        self.assertEqual(service.sensor_state(row,self.now),'pending')
        service.ingest(self.db,self.batch(sensor,[(start+timedelta(seconds=10),14,'valid')]),now=self.now)
        self.assertEqual(service.sensor_state(row,self.now),'abnormal')
        service.ingest(self.db,self.batch(sensor,[(start+timedelta(seconds=11),8,'valid')]),now=self.now)
        self.assertEqual(service.sensor_state(row,self.now),'normal')
        service.ingest(self.db,self.batch(sensor,[(start+timedelta(seconds=12),None,'invalid')]),now=self.now)
        self.assertEqual(service.sensor_state(row,self.now),'invalid')
        self.assertIsNone(row.last_value)
        row.last_sample_at=self.now-timedelta(seconds=61)
        self.assertEqual(service.sensor_state(row,self.now),'stale')
        self.assertEqual(service.sensor_state(row,self.now+timedelta(seconds=301)),'offline')
        row.enabled=False;self.assertEqual(service.sensor_state(row,self.now),'disabled')

    def test_gap_and_direction_do_not_count_as_continuous_evidence(self):
        _,sensor=self.configure(lower_limit=2,duration_seconds=10,stale_seconds=5)
        start=self.now-timedelta(seconds=14)
        service.ingest(self.db,self.batch(sensor,[(start,12,'valid'),(start+timedelta(seconds=10),12,'valid')]),now=self.now)
        row=self.db.get(TunnelSensor,sensor['id'])
        self.assertEqual(service.sensor_state(row,self.now),'pending')
        service.ingest(self.db,self.batch(sensor,[(start+timedelta(seconds=11),1,'valid')]),now=self.now)
        self.assertEqual(row.abnormal_since,start+timedelta(seconds=11))

    def test_batch_rollback_duplicates_and_chronology(self):
        self.login();_,sensor=self.configure()
        payload={'readings':[{'sensor_id':sensor['id'],'recorded_at':service.iso(self.now),'value':3}]}
        self.assertEqual(self.request('POST','/readings',payload).json()['accepted'],1)
        self.assertEqual(self.request('POST','/readings',payload).json()['duplicates'],1)
        payload['readings'][0]['value']=4
        self.assertEqual(self.request('POST','/readings',payload).status_code,409)
        for stamp in (self.now-timedelta(seconds=1),self.now+timedelta(seconds=600)):
            payload['readings'][0]['recorded_at']=service.iso(stamp)
            self.assertIn(self.request('POST','/readings',payload).status_code,(409,422))
        payload={'readings':[{'sensor_id':sensor['id'],'recorded_at':service.iso(self.now+timedelta(seconds=1)),'value':4},
                             {'sensor_id':sensor['id'],'recorded_at':service.iso(self.now+timedelta(seconds=2)),'value':-1}]}
        self.assertEqual(self.request('POST','/readings',payload).status_code,422)
        self.db.expire_all();self.assertEqual(self.db.query(TunnelReading).count(),1)
        self.assertEqual(self.db.get(TunnelSensor,sensor['id']).last_value,3)

    def test_units_limits_and_payload_boundaries(self):
        self.login();section,sensor=self.configure()
        self.assertEqual(self.request('POST','/sections',{'name':'区域','tunnel_name':'隧道','camera_ids':['device:traffic-camera']}).status_code,422)
        value=dict(section_id=section['id'],name='湿度',kind='humidity',unit='ppm')
        self.assertEqual(self.request('POST','/sensors',value).status_code,422)
        value.update(unit='%',lower_limit=20,upper_limit=10)
        self.assertEqual(self.request('POST','/sensors',value).status_code,422)
        self.assertEqual(self.request('POST','/readings',{'readings':[{'sensor_id':sensor['id'],'recorded_at':'2026-12-02T10:00:00','value':2}]}).status_code,422)
        self.assertEqual(self.request('POST','/readings',{'readings':[{'sensor_id':sensor['id'],'recorded_at':service.iso(self.now),'value':'NaN'}]}).status_code,422)
        response=self.client.post('/api/v1/tunnel/environment/readings',content=b'x'*65537,headers={'Content-Type':'application/json'})
        self.assertEqual(response.status_code,413)

    def test_history_aggregates_extremes_and_invalid_samples(self):
        _,sensor=self.configure();start=self.now.replace(second=0,microsecond=0)-timedelta(minutes=2)
        service.ingest(self.db,self.batch(sensor,[(start,2,'valid'),(start+timedelta(seconds=10),8,'valid'),
                       (start+timedelta(seconds=20),None,'invalid')]),now=self.now)
        result=service.history(self.db,sensor['id'],start,self.now)
        self.assertEqual(result['raw_count'],3);self.assertEqual(len(result['points']),1)
        self.assertEqual(result['points'][0]['value'],5)
        self.assertEqual(result['points'][0]['min'],2);self.assertEqual(result['points'][0]['max'],8)
        self.assertEqual(result['points'][0]['invalid_count'],1)

    def test_config_and_deletion_preserve_history_integrity(self):
        self.login();section,sensor=self.configure()
        service.ingest(self.db,self.batch(sensor,[(self.now,8,'valid')]),now=self.now);self.db.commit()
        value={k:sensor[k] for k in SensorInput.__fields__};value['unit']='μg/m³'
        self.assertEqual(self.request('PUT','/sensors/'+sensor['id'],value).status_code,409)
        self.assertEqual(self.request('DELETE','/sections/'+section['id']).status_code,409)
        self.assertEqual(self.request('DELETE','/sensors/'+sensor['id']).status_code,204)
        self.db.expire_all();self.assertEqual(self.db.query(TunnelReading).count(),0)
        self.assertEqual(self.request('DELETE','/sections/'+section['id']).status_code,204)


if __name__=='__main__': unittest.main()
