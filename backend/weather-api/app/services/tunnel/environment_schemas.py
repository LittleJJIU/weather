"""Bounded environment inputs. Thresholds use the configured channel unit."""
from datetime import datetime, timezone
from typing import Literal
from pydantic import BaseModel, Field, confloat, constr, root_validator, validator

UNITS = {'temperature': ['℃'], 'humidity': ['%'], 'dust': ['mg/m³', 'μg/m³'],
         'illuminance': ['lx'], 'gas': ['ppm', '%', 'mg/m³', '%LEL']}
LABELS = {'temperature': '温度', 'humidity': '湿度', 'dust': '粉尘', 'illuminance': '光照度', 'gas': '气体'}
Text = constr(strip_whitespace=True, min_length=1, max_length=80)
Number = confloat(allow_inf_nan=False, ge=-1e9, le=1e9)


class Input(BaseModel):
    class Config:
        extra = 'forbid'


class SectionInput(Input):
    name: Text
    tunnel_name: Text
    location: constr(strip_whitespace=True, max_length=200) = ''
    camera_ids: list[constr(min_length=1, max_length=80)] = Field(default_factory=list, max_items=16)

    @validator('camera_ids')
    def unique_cameras(cls, value):
        if any(not identity.startswith(('local:', 'tunnel:')) for identity in value):
            raise ValueError('只能关联隧道视频源或本机摄像头')
        return list(dict.fromkeys(value))


class SensorInput(Input):
    section_id: constr(regex=r'^[a-f0-9]{32}$')
    name: Text
    kind: Literal['temperature', 'humidity', 'dust', 'illuminance', 'gas']
    unit: constr(min_length=1, max_length=20)
    enabled: bool = True
    lower_limit: Number | None = None
    upper_limit: Number | None = None
    duration_seconds: int = Field(10, ge=0, le=3600)
    stale_seconds: int = Field(60, ge=5, le=86400)
    offline_seconds: int = Field(300, ge=10, le=604800)

    @root_validator
    def limits_and_unit(cls, value):
        if value.get('unit') not in UNITS.get(value.get('kind'), []):
            raise ValueError('传感器类型与单位不匹配')
        lo, hi = value.get('lower_limit'), value.get('upper_limit')
        if lo is not None and hi is not None and lo >= hi:
            raise ValueError('下限必须小于上限')
        if value.get('offline_seconds', 0) < value.get('stale_seconds', 0):
            raise ValueError('离线时间不能小于数据过期时间')
        return value


class ReadingInput(Input):
    sensor_id: constr(regex=r'^[a-f0-9]{32}$')
    recorded_at: datetime
    value: Number | None = None
    quality: Literal['valid', 'invalid'] = 'valid'

    @validator('recorded_at')
    def utc_timestamp(cls, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError('采样时间必须包含时区')
        # Environment channels use one-second resolution, matching the business
        # database DateTime columns. Faster acquisition must aggregate upstream.
        return value.astimezone(timezone.utc).replace(tzinfo=None, microsecond=0)

    @root_validator
    def valid_reading(cls, value):
        if value.get('quality') == 'valid' and value.get('value') is None:
            raise ValueError('有效读数必须提供数值')
        if value.get('quality') == 'invalid':
            value['value'] = None
        return value


class ReadingBatch(Input):
    readings: list[ReadingInput] = Field(..., min_items=1, max_items=200)
