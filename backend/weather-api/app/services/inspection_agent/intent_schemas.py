"""Strict classification data. An intent is never an authorization or tool call."""
import json
import math
from enum import Enum
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field, StrictBool, StrictInt, constr, root_validator, validator


class IntentType(str, Enum):
    GENERAL_CHAT = 'general_chat'
    KNOWLEDGE_QUERY = 'knowledge_query'
    DOCUMENT_ANALYSIS = 'document_analysis'
    ALARM_QUERY = 'alarm_query'
    DEVICE_QUERY = 'device_query'
    REPORT_QUERY = 'report_query'
    PERCEPTION_QUERY = 'perception_query'
    PATROL_COMMAND = 'patrol_command'
    UNKNOWN = 'unknown'


class StrictSchema(BaseModel):
    class Config:
        extra = 'forbid'
        allow_mutation = False


class IntentTimeRange(StrictSchema):
    days: Optional[StrictInt] = None
    start_time: Optional[constr(strict=True, max_length=19)] = None
    end_time: Optional[constr(strict=True, max_length=19)] = None

    @root_validator
    def valid_range(cls, values):
        from .time_ranges import normalize_range, now_shanghai
        data = {key: value for key, value in values.items() if value is not None}
        if not data:
            raise ValueError('empty time range')
        text = ('最近' + str(data['days']) + '天' if 'days' in data else
                str(data.get('start_time', '')) + '到' + str(data.get('end_time', '')))
        normalize_range(data, text, now_shanghai())
        return values


EntityText = constr(strict=True, min_length=1, max_length=160)


class IntentEntities(StrictSchema):
    time_range: Optional[IntentTimeRange] = None
    alarm_type: Optional[Literal['NORMAL', 'DANGER']] = None
    device_id: Optional[EntityText] = Field(None, description='仅明确设备编号，如 go1-01；机器狗等设备类别不是 ID')
    report_id: Optional[EntityText] = Field(None, description='仅明确报告编号；昨天等时间不是 ID')
    document_id: Optional[EntityText] = Field(None, description='仅明确文件编号或文件名；上传的文件不是 ID')
    location: Optional[EntityText] = Field(None, description='仅明确的实际地点名称；图片、裂缝等不是地点')
    inherited_time: StrictBool = False
    inherited_type: StrictBool = False


class ModelIntent(StrictSchema):
    primary_intent: IntentType
    secondary_intents: List[IntentType] = Field(..., max_items=7)
    confidence: float = Field(..., ge=0, le=1)
    entities: IntentEntities
    reason: constr(strict=True, min_length=1, max_length=400)
    analysis_required: StrictBool = False
    knowledge_requirement: Literal['none', 'general', 'project_sop'] = 'none'
    knowledge_dependencies: List[Literal['alarm_result', 'segmentation_result']] = Field(default_factory=list, max_items=2)
    knowledge_condition: Literal['always', 'alarm_nonempty'] = 'always'
    requested_calculations: List[Literal['max_avg_difference', 'width_difference', 'crack_pixel_ratio']] = Field(default_factory=list, max_items=3)
    synthesis_required: StrictBool = False

    @validator('entities', pre=True)
    def object_only(cls, value):
        if not isinstance(value, (dict, IntentEntities)):
            raise ValueError('entities must be an object')
        return value

    @validator('confidence', pre=True)
    def finite_number(cls, value):
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError('confidence must be a finite number')
        return value

    @validator('secondary_intents', 'knowledge_dependencies', 'requested_calculations', pre=True)
    def array_only(cls, value):
        if not isinstance(value, list):
            raise ValueError('secondary_intents must be an array')
        if len(set(value)) != len(value): raise ValueError('duplicate semantic values')
        return value

    @root_validator
    def distinct_intents(cls, values):
        primary, secondary = values.get('primary_intent'), values.get('secondary_intents', [])
        if len(set(secondary)) != len(secondary) or primary in secondary:
            raise ValueError('duplicate intents')
        if IntentType.UNKNOWN in secondary or (primary == IntentType.UNKNOWN and secondary):
            raise ValueError('unknown cannot be a compound intent')
        return values


RecognitionSource = Literal['llm', 'rule_fastpath', 'rule_fallback', 'context', 'input_guard']


class IntentResult(ModelIntent):
    recognition_source: RecognitionSource


def parse_model_intent(raw: str) -> ModelIntent:
    """Reject fences, trailing prose, duplicate keys, NaN and unknown fields."""
    if not isinstance(raw, str) or len(raw) > 8192:
        raise ValueError('invalid intent response')

    def unique_object(pairs):
        data: Dict = {}
        for key, value in pairs:
            if key in data:
                raise ValueError('duplicate JSON key')
            data[key] = value
        return data

    def invalid_constant(value):
        raise ValueError('non-finite JSON number')

    data = json.loads(raw, object_pairs_hook=unique_object, parse_constant=invalid_constant)
    if not isinstance(data, dict):
        raise ValueError('intent response must be an object')
    return ModelIntent.parse_obj(data)
