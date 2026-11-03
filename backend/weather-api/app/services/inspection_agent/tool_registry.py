"""Explicit tool specifications and dispatch; no reflection or model-selected URLs."""
import json
from dataclasses import dataclass
from typing import Callable

from .time_ranges import ToolInputError, normalize_range
from .tools.alarms import get_recent_alarms
from .alarm_contract import ALARM_TYPES, TYPE_NAMES, type_code


@dataclass(frozen=True)
class AgentToolSpec:
    name: str
    description: str
    input_schema: dict
    handler: Callable

    def openai_schema(self):
        return {'type': 'function', 'function': {
            'name': self.name, 'description': self.description, 'parameters': self.input_schema,
        }}


def make_tool(name, description, properties, handler):
    return AgentToolSpec(name, description, {
        'type': 'object', 'properties': properties, 'additionalProperties': False,
    }, handler)


ALARM_TOOL = make_tool(
    'get_recent_alarms',
    '只读查询授权的真实裂缝告警。明确普通/危险裂缝时传对应type；未指定类型则省略。'
    '没有时间要求时省略时间参数，后端默认最近7天；不可猜测日期。',
    {
        'days': {'type': 'integer', 'description': '用户明确要求的最近天数；未指定时间则省略', 'minimum': 1, 'maximum': 90},
        'start_time': {'type': 'string', 'description': '用户指定的起始日期或时间，YYYY-MM-DD 或 YYYY-MM-DD HH:mm:ss，上海时区'},
        'end_time': {'type': 'string', 'description': '用户指定的结束日期或时间；日期包含当天23:59:59，须与start_time一起使用'},
        'limit': {'type': 'integer', 'description': '返回的明细条数，默认5，总数另见total', 'minimum': 1, 'maximum': 20},
        'type': {'type': 'string', 'enum': list(ALARM_TYPES),
                 'description': '用户要求的类型编码：普通裂缝=NORMAL，危险裂缝=DANGER；未指定则省略'},
    }, get_recent_alarms,
)
TOOLS = {ALARM_TOOL.name: ALARM_TOOL}


def resolved_time_message(query_context):
    """Turn server-confirmed structured time back into validator input.

    This also covers the server's known default window. A model may omit that
    window or repeat the exact value, but it cannot replace it with another one.
    """
    value = query_context.time_range
    if isinstance(value, dict) and set(value) == {'days'} and type(value['days']) is int:
        return '最近' + str(value['days']) + '天'
    if (isinstance(value, dict) and set(value) == {'start_time', 'end_time'}
            and all(isinstance(value[name], str) for name in ('start_time', 'end_time'))):
        return value['start_time'] + '到' + value['end_time']
    raise ToolInputError('服务端解析的查询时间无效，请重新明确时间范围。')


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ToolInputError('JSON 参数不能有重复字段。')
        result[key] = value
    return result


def validate_arguments(spec, raw, user_message, now, query_context=None):
    try:
        args = json.loads(raw, object_pairs_hook=unique_object,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError, TypeError, RecursionError):
        raise ToolInputError('工具参数必须是合法 JSON 对象，且无重复字段。')
    if not isinstance(args, dict) or set(args) - set(spec.input_schema['properties']):
        raise ToolInputError('工具参数必须为对象且不能包含未注册字段。')
    if query_context is not None and query_context.is_query:
        if query_context.clarification:
            raise ToolInputError('查询条件尚未确定，请先向用户澄清。')
        # Python resolved the scope from authenticated server history. Model
        # time/type values are untrusted suggestions: never let stale context
        # change the current query or force another model round. The model may
        # still choose a bounded display limit.
        canonical = {}
        if 'limit' in args:
            value = args['limit']
            rule = spec.input_schema['properties']['limit']
            if type(value) is not int or not rule['minimum'] <= value <= rule['maximum']:
                raise ToolInputError(f'limit 必须为 {rule["minimum"]} 到 {rule["maximum"]} 的整数。')
            canonical['limit'] = value
        if 'type' in args:
            try:
                proposed_type = type_code(args['type'])
            except ValueError:
                raise ToolInputError('type 必须为 NORMAL（普通裂缝）或 DANGER（危险裂缝）。')
            if proposed_type != query_context.alarm_type:
                raise ToolInputError('工具类型参数与用户要求不一致；只查询明确指定的类型，未指定则查询全部裂缝。')
        canonical.update(query_context.time_range)
        normalized = normalize_range(canonical, resolved_time_message(query_context), now)
        normalized['default_time_range_applied'] = query_context.default_time
        return {**normalized, 'type': query_context.alarm_type}
    for name, value in args.items():
        rule = spec.input_schema['properties'][name]
        if name == 'type':
            try:
                value = args[name] = type_code(value)
            except ValueError:
                raise ToolInputError('type 必须为 NORMAL（普通裂缝）或 DANGER（危险裂缝）。')
        if rule['type'] == 'integer':
            if type(value) is not int or not rule['minimum'] <= value <= rule['maximum']:
                raise ToolInputError(f'{name} 必须为 {rule["minimum"]} 到 {rule["maximum"]} 的整数。')
        elif not isinstance(value, str):
            raise ToolInputError(f'{name} 必须是字符串。')
        if 'enum' in rule and value not in rule['enum']:
            raise ToolInputError(f'{name} 必须为 NORMAL 或 DANGER。')
    requested_types = [alarm_type for alarm_type in ALARM_TYPES if TYPE_NAMES[alarm_type] in user_message]
    expected_type = requested_types[0] if len(requested_types) == 1 else None
    if 'type' in args and args['type'] != expected_type:
        raise ToolInputError('工具类型参数与用户要求不一致；只查询明确指定的类型，未指定则查询全部裂缝。')
    # Parse even if mismatched so malformed values never reach a handler.
    # Bind an omitted type to the user's explicit request, never to model guesses.
    return {**normalize_range(args, user_message, now), 'type': expected_type}
