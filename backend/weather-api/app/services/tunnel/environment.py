"""Persistent environment data, independent of video and inference runtimes."""
from datetime import datetime, timedelta
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy import Integer, case, cast, func, literal_column
from app.models.tunnel_environment import TunnelReading, TunnelSection, TunnelSensor
from .environment_schemas import LABELS, UNITS, SectionInput, SensorInput, ReadingBatch


def iso(value):
    return value.isoformat(timespec='milliseconds') + 'Z' if value else None


def section_dict(row):
    return {**{k: getattr(row, k) for k in ('id', 'name', 'tunnel_name', 'location')},
            'camera_ids':[identity for identity in row.camera_ids if identity.startswith(('local:', 'tunnel:'))]}


def sensor_state(sensor, now):
    if not sensor.enabled:
        return 'disabled'
    if sensor.last_sample_at is None:
        return 'no_data'
    if (now - sensor.last_received_at).total_seconds() > sensor.offline_seconds:
        return 'offline'
    if (now - sensor.last_sample_at).total_seconds() > sensor.stale_seconds:
        return 'stale'
    if sensor.last_quality != 'valid':
        return 'invalid'
    if sensor.abnormal_since is not None:
        duration = (sensor.last_sample_at - sensor.abnormal_since).total_seconds()
        return 'abnormal' if duration >= sensor.duration_seconds else 'pending'
    return 'normal'


def sensor_dict(row, now):
    result = {k: getattr(row, k) for k in ('id', 'section_id', 'name', 'kind', 'unit', 'enabled',
              'lower_limit', 'upper_limit', 'duration_seconds', 'stale_seconds', 'offline_seconds')}
    result.update(value=row.last_value, recorded_at=iso(row.last_sample_at),
                  received_at=iso(row.last_received_at), status=sensor_state(row, now),
                  abnormal_since=iso(row.abnormal_since))
    return result


def get_section(db, identity, lock=False):
    query = db.query(TunnelSection).filter_by(id=identity)
    row = (query.with_for_update() if lock else query).first()
    if row is None:
        raise HTTPException(404, '区段不存在')
    return row


def get_sensor(db, identity, lock=False):
    query = db.query(TunnelSensor).filter_by(id=identity)
    row = (query.with_for_update() if lock else query).first()
    if row is None:
        raise HTTPException(404, '传感器不存在')
    return row


def snapshot(db, can_manage, now=None):
    now = now or datetime.utcnow()
    return {'sections': [section_dict(s) for s in db.query(TunnelSection).order_by(TunnelSection.tunnel_name, TunnelSection.name)],
            'sensors': [sensor_dict(s, now) for s in db.query(TunnelSensor).order_by(TunnelSensor.name)],
            'catalog': [{'kind': key, 'name': LABELS[key], 'units': units} for key, units in UNITS.items()],
            'can_manage': can_manage, 'server_time': iso(now)}


def save_section(db, value: SectionInput, identity=None):
    if identity:
        row = get_section(db, identity, lock=True)
    else:
        if db.query(TunnelSection).count() >= 100:
            raise HTTPException(409, '区段数量已达上限')
        row = TunnelSection(id=uuid4().hex)
        db.add(row)
    for key, item in value.dict().items():
        setattr(row, key, item)
    db.flush()
    return section_dict(row)


def side(sensor, value, quality):
    if quality != 'valid' or value is None:
        return None
    if sensor.lower_limit is not None and value < sensor.lower_limit:
        return 'low'
    if sensor.upper_limit is not None and value > sensor.upper_limit:
        return 'high'
    return None


def save_sensor(db, value: SensorInput, identity=None):
    get_section(db, value.section_id, lock=True)
    row = get_sensor(db, identity, lock=True) if identity else TunnelSensor(id=uuid4().hex)
    if not identity:
        if db.query(TunnelSensor).count() >= 300:
            raise HTTPException(409, '传感器数量已达上限')
        db.add(row)
    elif row.last_sample_at and (row.kind != value.kind or row.unit != value.unit):
        raise HTTPException(409, '已有读数的传感器不能修改类型或单位，请新建通道')
    # Changed thresholds/timing/enabled state require fresh evidence. Metadata
    # edits preserve a currently established continuous excursion.
    reset = not identity or any(getattr(row, key) != getattr(value, key) for key in
              ('lower_limit', 'upper_limit', 'duration_seconds', 'stale_seconds', 'enabled'))
    for key, item in value.dict().items():
        setattr(row, key, item)
    if reset:
        row.abnormal_side = side(row, row.last_value, row.last_quality)
        row.abnormal_since = row.last_sample_at if row.abnormal_side else None
    db.flush()
    return sensor_dict(row, datetime.utcnow())


def delete_section(db, identity):
    row = get_section(db, identity, lock=True)
    if db.query(TunnelSensor).filter_by(section_id=identity).with_for_update().first():
        raise HTTPException(409, '请先移除或迁移该区段的传感器')
    from app.models.tunnel_monitoring import TunnelCamera
    if db.query(TunnelCamera).filter_by(section_id=identity).with_for_update().first():
        raise HTTPException(409, '请先移除或迁移该区段的视频源')
    db.delete(row)


def delete_sensor(db, identity):
    row = get_sensor(db, identity, lock=True)
    db.query(TunnelReading).filter_by(sensor_id=identity).delete(synchronize_session=False)
    db.delete(row)


def ingest(db, batch: ReadingBatch, now=None):
    now = now or datetime.utcnow()
    accepted, duplicates = 0, 0
    # Lock in stable ID order across batches; all rows commit atomically.
    sensors = {key: get_sensor(db, key, lock=True) for key in sorted({r.sensor_id for r in batch.readings})}
    for item in sorted(batch.readings, key=lambda r: (r.sensor_id, r.recorded_at)):
        sensor = sensors[item.sensor_id]
        if not sensor.enabled:
            raise HTTPException(409, '停用的传感器不接收读数')
        if item.recorded_at > now + timedelta(seconds=60) or item.recorded_at < now - timedelta(days=30):
            raise HTTPException(422, '采样时间超出接收范围')
        if item.quality == 'valid':
            if sensor.kind == 'humidity' and not 0 <= item.value <= 100:
                raise HTTPException(422, '湿度必须在 0～100 之间')
            if sensor.kind in {'dust', 'illuminance', 'gas'} and item.value < 0:
                raise HTTPException(422, '浓度和光照度不能为负数')
        previous = db.query(TunnelReading).filter_by(sensor_id=sensor.id, recorded_at=item.recorded_at).first()
        if previous:
            if previous.value != item.value or previous.quality != item.quality:
                raise HTTPException(409, '同一采样时间已存在不同读数')
            duplicates += 1
            continue
        if sensor.last_sample_at and item.recorded_at < sensor.last_sample_at:
            raise HTTPException(409, '请按时间顺序上报，旧读数不能覆盖最新状态')
        direction = side(sensor, item.value, item.quality)
        continuous = sensor.last_sample_at is not None and (item.recorded_at - sensor.last_sample_at).total_seconds() <= sensor.stale_seconds
        if not direction:
            sensor.abnormal_since = None
        elif not continuous or direction != sensor.abnormal_side or sensor.abnormal_since is None:
            sensor.abnormal_since = item.recorded_at
        sensor.abnormal_side = direction
        sensor.last_sample_at, sensor.last_received_at = item.recorded_at, now
        sensor.last_value, sensor.last_quality = item.value, item.quality
        db.add(TunnelReading(sensor_id=sensor.id, recorded_at=item.recorded_at, received_at=now,
                            value=item.value, quality=item.quality))
        db.flush()
        accepted += 1
    from app.services.tunnel.live.alerts import environment_alert
    for sensor in sensors.values():environment_alert(db,sensor,now)
    return {'accepted': accepted, 'duplicates': duplicates, 'received_at': iso(now)}


def history(db, identity, start, end):
    sensor = get_sensor(db, identity)
    # Aggregate in the database, so high-frequency telemetry is never loaded
    # unbounded into Python or sent as an unbounded chart response.
    seconds = 60 if (end - start).total_seconds() <= 6 * 3600 else 120
    mysql = db.get_bind().dialect.name == 'mysql'
    epoch = func.timestampdiff(literal_column('SECOND'), datetime(1970, 1, 1), TunnelReading.recorded_at) if mysql else cast(func.strftime('%s', TunnelReading.recorded_at), Integer)
    bucket = func.floor(epoch / seconds) if mysql else cast(epoch / seconds, Integer)
    valid = case((TunnelReading.quality == 'valid', TunnelReading.value), else_=None)
    rows = db.query(func.max(TunnelReading.recorded_at), func.avg(valid), func.min(valid), func.max(valid),
               func.count(), func.sum(case((TunnelReading.quality != 'valid', 1), else_=0))).filter(
               TunnelReading.sensor_id == identity, TunnelReading.recorded_at >= start,
               TunnelReading.recorded_at <= end).group_by(bucket).order_by(bucket).all()
    points = [{'time': iso(r[0]), 'value': r[1], 'min': r[2], 'max': r[3], 'count': r[4], 'invalid_count': r[5]} for r in rows]
    return {'sensor': sensor_dict(sensor, datetime.utcnow()), 'points': points,
            'start': iso(start), 'end': iso(end), 'bucket_seconds': seconds, 'raw_count': sum(r[4] for r in rows)}
