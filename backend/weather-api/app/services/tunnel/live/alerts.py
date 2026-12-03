from datetime import datetime, timedelta
from hashlib import sha256
from uuid import uuid4
from fastapi import HTTPException
from app.models.tunnel_monitoring import TunnelAlert, TunnelCamera
from app.services.tunnel.environment import iso, sensor_state


def create_alert(db, *, fingerprint, kind, title, source_id=None, source_name='', section_id=None, sensor_id=None, details=None, occurred_at=None):
    if db.query(TunnelAlert).filter_by(fingerprint=fingerprint).first(): return None
    alert=TunnelAlert(id=uuid4().hex,fingerprint=fingerprint,kind=kind,title=title,source_id=source_id,
        source_name=source_name,section_id=section_id,sensor_id=sensor_id,details=details or {},
        occurred_at=occurred_at or datetime.utcnow(),status='pending',evidence_status='waiting' if source_id else 'unavailable',
        evidence_note='' if source_id else '触发时没有关联的运行视频源')
    db.add(alert);db.flush();return alert


def environment_alert(db, sensor, now):
    if sensor_state(sensor,now)!='abnormal': return
    fingerprint=sha256(f'environment:{sensor.id}:{iso(sensor.abnormal_since)}'.encode()).hexdigest()
    recent=db.query(TunnelAlert).filter(TunnelAlert.sensor_id==sensor.id,
        TunnelAlert.occurred_at>=now-timedelta(seconds=60)).first()
    if recent:return
    cameras=db.query(TunnelCamera).filter(TunnelCamera.section_id==sensor.section_id,TunnelCamera.running==True,
        TunnelCamera.source_kind.in_(['rtsp','upload'])).order_by(TunnelCamera.id).all()
    timely=abs((now-sensor.last_sample_at).total_seconds())<=5
    source=cameras[0] if cameras and timely else None
    alert=create_alert(db,fingerprint=fingerprint,kind='environment',title=f'{sensor.name}超限',
        source_id=source.id if source else None,source_name=source.name if source else '',section_id=sensor.section_id,
        sensor_id=sensor.id,details={'sensor_name':sensor.name,'value':sensor.last_value,'unit':sensor.unit,
        'lower_limit':sensor.lower_limit,'upper_limit':sensor.upper_limit,'recorded_at':iso(sensor.last_sample_at),
        'abnormal_since':iso(sensor.abnormal_since),'duration_seconds':sensor.duration_seconds,
        'linked_sources':[c.id for c in cameras]},occurred_at=sensor.last_sample_at)
    if alert and cameras and not timely:alert.evidence_note='采样时间超出即时录像关联范围，未使用其他时刻的视频替代'


def alert_dict(row):
    return {**{key:getattr(row,key) for key in ('id','kind','title','source_id','source_name','section_id','sensor_id',
        'status','details','evidence_status','evidence_note','handling_note','handled_by')},
        'occurred_at':iso(row.occurred_at),'handled_at':iso(row.handled_at),
        'video_url':f'/api/v1/tunnel/alerts/{row.id}/video' if row.video_file else None,
        'snapshot_url':f'/api/v1/tunnel/alerts/{row.id}/snapshot' if row.snapshot_file else None}


def get_alert(db, identity):
    row=db.query(TunnelAlert).filter_by(id=identity).first()
    if row is None:raise HTTPException(404,'告警不存在')
    return row
