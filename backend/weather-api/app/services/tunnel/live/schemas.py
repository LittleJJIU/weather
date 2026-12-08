from typing import Literal
from pydantic import BaseModel, Field, constr, root_validator, validator
from app.services.tunnel.environment_schemas import Input


class Point(Input):
    x: float = Field(..., ge=0, le=1, allow_inf_nan=False)
    y: float = Field(..., ge=0, le=1, allow_inf_nan=False)


class Region(Input):
    id: constr(min_length=1, max_length=64)
    name: constr(strip_whitespace=True, min_length=1, max_length=40)
    kind: Literal['danger', 'work']
    points: list[Point] = Field(..., min_items=3, max_items=32)

    @validator('points')
    def polygon(cls, points):
        from shapely.geometry import Polygon
        shape = Polygon([(p.x, p.y) for p in points])
        if not shape.is_valid or shape.area < .001:
            raise ValueError('区域边界无效')
        return points


class Rules(Input):
    helmet: bool = True
    vest: bool = True
    zone: bool = True
    dwell: bool = False
    dwellSeconds: int = Field(8, ge=1, le=600)
    cooldown: int = Field(30, ge=1, le=3600)
    confirmSeconds: float = Field(2, ge=.5, le=30, allow_inf_nan=False)


class Configuration(Input):
    enhance: bool = True
    detect: bool = True
    variant: Literal['easy', 'medium', 'difficult'] = 'easy'
    confidence: float = Field(.25, gt=0, lt=1, allow_inf_nan=False)
    fps: float = Field(15, ge=1, le=30, allow_inf_nan=False)
    maxEdge: int = Field(1280, ge=320, le=1920)
    priority: int = Field(1, ge=1, le=3)
    rules: Rules = Field(default_factory=Rules)
    regions: list[Region] = Field(default_factory=list, max_items=20)


class CameraInput(Input):
    name: constr(strip_whitespace=True, min_length=1, max_length=80)
    section_id: constr(regex=r'^[a-f0-9]{32}$') | None = None
    source_kind: Literal['rtsp']
    source_ref: constr(strip_whitespace=True, min_length=1, max_length=500)
    configuration: Configuration = Field(default_factory=Configuration)


class CameraUpdate(Input):
    name: constr(strip_whitespace=True, min_length=1, max_length=80)
    section_id: constr(regex=r'^[a-f0-9]{32}$') | None = None
    configuration: Configuration


class RunInput(Input):
    running: bool


class AlertUpdate(Input):
    status: Literal['pending', 'confirmed', 'ignored']
    note: constr(strip_whitespace=True, max_length=500) = ''


class SchedulePolicy(Input):
    automatic: bool = True
    utilization: float = Field(.9, ge=.2, le=.95, allow_inf_nan=False)
    manual_fps: float = Field(20, ge=1, le=120, allow_inf_nan=False)
