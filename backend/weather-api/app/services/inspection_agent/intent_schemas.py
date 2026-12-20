"""Strict classification data. An intent is never an authorization or tool call."""
import json
import math
import re
from enum import Enum
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field, StrictBool, StrictInt, constr, root_validator, validator


class IntentType(str, Enum):
    GENERAL_CHAT = 'general_chat'
    KNOWLEDGE_QUERY = 'knowledge_query'
    DOCUMENT_ANALYSIS = 'document_analysis'
    ALARM_QUERY = 'alarm_query'
    PATROL_QUERY = 'patrol_query'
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


class TimeSemantic(StrictSchema):
    kind: Literal['calendar', 'rolling', 'absolute', 'unspecified', 'ambiguous'] = 'unspecified'
    unit: Optional[Literal['day', 'week', 'month', 'quarter', 'year']] = None
    offset: Optional[StrictInt] = None
    amount: Optional[StrictInt] = None
    start: Optional[constr(strict=True, min_length=10, max_length=19)] = None
    end: Optional[constr(strict=True, min_length=10, max_length=19)] = None
    raw_text: Optional[constr(strict=True, min_length=1, max_length=80)] = None

    @root_validator
    def valid_shape(cls, values):
        kind, unit = values.get('kind'), values.get('unit')
        offset, amount = values.get('offset'), values.get('amount')
        start, end, raw = values.get('start'), values.get('end'), values.get('raw_text')
        if kind == 'unspecified':
            if any(value is not None for value in (unit, offset, amount, start, end, raw)):
                raise ValueError('unspecified time cannot contain values')
        elif kind == 'ambiguous':
            if raw is None or any(value is not None for value in (unit, offset, amount, start, end)):
                raise ValueError('ambiguous time only keeps grounded raw_text')
        elif kind == 'calendar':
            if unit is None or type(offset) is not int or not -10 <= offset <= 0 or raw is None:
                raise ValueError('invalid calendar time')
            if any(value is not None for value in (amount, start, end)):
                raise ValueError('calendar time has unexpected fields')
        elif kind == 'rolling':
            if unit not in {'day', 'week', 'month'} or type(amount) is not int or not 1 <= amount <= 366 or raw is None:
                raise ValueError('invalid rolling time')
            if any(value is not None for value in (offset, start, end)):
                raise ValueError('rolling time has unexpected fields')
        elif kind == 'absolute':
            if start is None or end is None or raw is None or any(value is not None for value in (unit, offset, amount)):
                raise ValueError('invalid absolute time')
        return values


class IntentEvidence(StrictSchema):
    def binding_evidence(self):
        return self.dict(exclude_none=True, exclude={'knowledge_text'})

    alarm_text: Optional[constr(strict=True, min_length=1, max_length=160)] = None
    time_text: Optional[constr(strict=True, min_length=1, max_length=80)] = None
    alarm_type_text: Optional[constr(strict=True, min_length=1, max_length=80)] = None
    knowledge_text: Optional[constr(strict=True, min_length=1, max_length=160)] = None
    follow_up_text: Optional[constr(strict=True, min_length=1, max_length=160)] = None
    patrol_text: Optional[constr(strict=True, min_length=1, max_length=160)] = None
    perception_text: Optional[constr(strict=True, min_length=1, max_length=160)] = None
    document_text: Optional[constr(strict=True, min_length=1, max_length=160)] = None


class IntentEntities(StrictSchema):
    time_semantic: TimeSemantic = Field(default_factory=TimeSemantic)
    time_range: Optional[IntentTimeRange] = None
    alarm_type: Optional[Literal['NORMAL', 'DANGER']] = None
    alarm_type_mode: Literal['unspecified', 'specific', 'all'] = 'unspecified'
    is_follow_up: StrictBool = False
    explicit_updates: List[Literal['time', 'alarm_type']] = Field(default_factory=list, max_items=2)
    evidence: IntentEvidence = Field(default_factory=IntentEvidence)
    device_id: Optional[EntityText] = Field(None, description='仅明确设备编号，如 go1-01；机器狗等设备类别不是 ID')
    report_id: Optional[EntityText] = Field(None, description='仅明确报告编号；昨天等时间不是 ID')
    document_id: Optional[EntityText] = Field(None, description='仅明确文件编号或文件名；上传的文件不是 ID')
    location: Optional[EntityText] = Field(None, description='仅明确的实际地点名称；图片、裂缝等不是地点')
    inherited_time: StrictBool = False
    inherited_type: StrictBool = False

    @root_validator(pre=True)
    def legacy_specific_mode(cls, values):
        values = dict(values or {})
        if values.get('alarm_type') is not None and 'alarm_type_mode' not in values:
            values['alarm_type_mode'] = 'specific'
        return values

    @validator('explicit_updates', pre=True)
    def valid_updates(cls, value):
        if not isinstance(value, list) or len(set(value)) != len(value):
            raise ValueError('explicit_updates must be a unique array')
        return value

    @root_validator
    def valid_alarm_semantics(cls, values):
        mode, alarm_type = values.get('alarm_type_mode'), values.get('alarm_type')
        if mode == 'specific' and alarm_type is None:
            raise ValueError('specific alarm type is missing')
        if mode != 'specific' and alarm_type is not None:
            raise ValueError('alarm type requires specific mode')
        return values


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


RecognitionSource = Literal['llm', 'rule_fastpath', 'rule_fallback', 'embedding_fallback',
                            'hybrid_fallback', 'context', 'input_guard']


class IntentResult(ModelIntent):
    recognition_source: RecognitionSource


def parse_model_intent(raw: str, message: Optional[str] = None) -> ModelIntent:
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
    # Guided JSON guarantees shape, not that an optional conditional field is
    # emitted. Complete only bounded query parameters from the current user
    # text; this never creates an intent, identifier, permission or operation.
    if isinstance(message, str) and isinstance(data.get('entities'), dict):
        entities = data['entities']
        semantic_value = entities.get('time_semantic')
        if isinstance(semantic_value, dict) and semantic_value.get('kind') == 'unspecified':
            # Some guided decoders echo the whole request into raw_text even
            # while selecting `unspecified`; unspecified deliberately carries
            # no range and therefore has no inheritable model value.
            entities['time_semantic'] = {'kind': 'unspecified'}
        primary_alarm = data.get('primary_intent') == IntentType.ALARM_QUERY.value
        structured_alarm = primary_alarm and any(key in entities for key in (
            'time_semantic', 'alarm_type_mode', 'is_follow_up', 'explicit_updates', 'evidence'))
        if structured_alarm:
            for name in ('device_id', 'report_id', 'document_id', 'location'):
                value = entities.get(name)
                if isinstance(value, str) and value not in message:
                    entities.pop(name)
            evidence = entities.setdefault('evidence', {})
            if not isinstance(evidence, dict):
                raise ValueError('evidence must be an object')
            evidence.setdefault('alarm_text', message[:160])
            if entities.get('is_follow_up'):
                evidence.setdefault('follow_up_text', message[:160])
            semantic = entities.get('time_semantic')
            updates = entities.setdefault('explicit_updates', [])
            if not isinstance(updates, list):
                raise ValueError('explicit_updates must be an array')
            if isinstance(semantic, dict) and semantic.get('kind') not in {None, 'unspecified'}:
                if not semantic.get('raw_text') and semantic.get('kind') == 'rolling':
                    from .time_ranges import chinese_integer
                    units = {'day': {'天'}, 'week': {'周', '星期'}, 'month': {'月'}}.get(semantic.get('unit'), set())
                    for match in re.finditer(r'(?:最近|近|过去)\s*([0-9]+|[一二两三四五六七八九十]+)\s*个?(天|周|星期|月)', message):
                        if match.group(2) in units and chinese_integer(match.group(1)) == semantic.get('amount'):
                            semantic['raw_text'] = match.group(0)
                            break
                raw_text = semantic.get('raw_text')
                if isinstance(raw_text, str) and raw_text in message:
                    evidence.setdefault('time_text', raw_text)
                    if 'time' not in updates: updates.append('time')
            mode = entities.get('alarm_type_mode', 'unspecified')
            alarm_type = entities.get('alarm_type')
            candidates = [('DANGER', '危险'), ('NORMAL', '普通')]
            matches = [(code, text) for code, text in candidates if text in message]
            if mode == 'specific' and alarm_type is None and len(matches) == 1:
                alarm_type, word = matches[0]
                entities['alarm_type'] = alarm_type
                evidence.setdefault('alarm_type_text', word)
            elif mode == 'specific' and alarm_type is None and entities.get('is_follow_up') and not matches:
                # The model sometimes copies the previous type's *mode* while
                # correctly omitting its value. Current-turn unspecified means
                # the trusted QueryContext layer, not the model, must inherit it.
                mode = entities['alarm_type_mode'] = 'unspecified'
            elif mode == 'specific' and alarm_type is not None:
                word = next((text for code, text in candidates if code == alarm_type and text in message), None)
                if word: evidence.setdefault('alarm_type_text', word)
            elif mode == 'all':
                word = next((text for text in ('全部类型', '所有类型', '全部', '所有') if text in message), None)
                if word: evidence.setdefault('alarm_type_text', word)
            if mode != 'unspecified' and 'alarm_type' not in updates:
                updates.append('alarm_type')
    return ModelIntent.parse_obj(data)
