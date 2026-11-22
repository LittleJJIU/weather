"""Explicit tool specifications and dispatch; no reflection or model-selected URLs."""
import json
import math
import re
from collections.abc import Mapping
from copy import deepcopy
from types import MappingProxyType
from dataclasses import dataclass, replace
from typing import Callable

from .time_ranges import ToolInputError, normalize_range
from .tools.alarms import get_recent_alarms
from .tools.knowledge import search_inspection_knowledge
from .perception import segment_crack_image
from .alarm_contract import ALARM_TYPES, TYPE_NAMES, type_code


@dataclass(frozen=True)
class AgentToolSpec:
    name: str
    description: str
    input_schema: dict
    handler: Callable
    cache_ttl: float = 0
    timeout_seconds: float = 30
    failure_threshold: int = 5
    recovery_seconds: float = 60

    def __post_init__(self):
        if (not all(type(value) in {int, float} and math.isfinite(value) for value in
                    (self.cache_ttl, self.timeout_seconds, self.recovery_seconds))
                or self.cache_ttl < 0 or self.timeout_seconds <= 0
                or type(self.failure_threshold) is not int or self.failure_threshold < 1 or self.recovery_seconds <= 0):
            raise ValueError('Invalid tool runtime policy')

    def openai_schema(self):
        return {'type': 'function', 'function': {
            'name': self.name, 'description': self.description, 'parameters': deepcopy(self.input_schema),
        }}


def make_tool(name, description, properties, handler, required=(), **policy):
    return AgentToolSpec(name, description, {
        'type': 'object', 'properties': properties, 'required': list(required),
        'additionalProperties': False,
    }, handler, **policy)


@dataclass(frozen=True)
class ToolRegistry(Mapping):
    """Sealed server definitions, separate from execution/runtime state.

    Mapping reads preserve TOOLS.get/items/values compatibility. Schema copies
    prevent a request or a caller from mutating registered parameter definitions.
    Dependency-injected mappings go through the same registration checks.
    """
    _tools: object

    def __init__(self, *specs):
        tools = {}
        for spec in specs:
            self._validate(spec)
            if spec.name in tools:
                raise ValueError('duplicate tool name')
            tools[spec.name] = self._copy(spec)
        object.__setattr__(self, '_tools', MappingProxyType(tools))

    @staticmethod
    def _copy(spec):
        return replace(spec, input_schema=deepcopy(spec.input_schema))

    @staticmethod
    def _validate(spec):
        if (not isinstance(spec, AgentToolSpec) or not isinstance(spec.name, str)
                or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]{0,63}', spec.name)
                or not isinstance(spec.description, str) or not spec.description.strip()
                or not callable(spec.handler)):
            raise ValueError('invalid tool definition')
        schema = spec.input_schema
        if (not isinstance(schema, dict) or schema.get('type') != 'object'
                or not isinstance(schema.get('properties'), dict)
                or schema.get('additionalProperties') is not False):
            raise ValueError('invalid tool parameters')
        properties, required = schema['properties'], schema.get('required', [])
        if (not isinstance(required, list) or any(not isinstance(name, str) for name in required)
                or len(set(required)) != len(required) or set(required) - set(properties)
                or any(not isinstance(name, str) or not name or not isinstance(rule, dict)
                       or not isinstance(rule.get('type'), str)
                       or rule['type'] not in {'string', 'integer', 'number', 'boolean', 'object', 'array'}
                       for name, rule in properties.items())):
            raise ValueError('invalid tool parameter names')
        try:
            json.dumps(schema, allow_nan=False)
        except (ValueError, TypeError, RecursionError) as error:
            raise ValueError('tool parameters must be finite JSON') from error

    @classmethod
    def from_mapping(cls, tools):
        if isinstance(tools, cls): return tools
        if (not isinstance(tools, Mapping)
                or any(not isinstance(spec, AgentToolSpec) or name != spec.name for name, spec in tools.items())):
            raise ValueError('invalid tool mapping')
        return cls(*tools.values())

    def __getitem__(self, name):
        return self._copy(self._tools[name])

    def __iter__(self):
        return iter(self._tools)

    def __len__(self):
        return len(self._tools)

    def for_scope(self, scope):
        if (not isinstance(scope, tuple) or any(not isinstance(name, str) for name in scope)
                or len(set(scope)) != len(scope)):
            raise ValueError('tool scope must be a tuple of unique names')
        # Unknown configuration is an error, never silently filtered out.
        return {name: self[name] for name in scope}

    def for_profile(self, profile):
        return self.for_scope(profile.tool_scope)


def register_tools(*specs):
    """Single registration entry; extensions construct a new sealed mapping."""
    return ToolRegistry(*specs)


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
    }, get_recent_alarms, timeout_seconds=12,
)

KNOWLEDGE_TOOL = make_tool(
    'search_inspection_knowledge',
    '只读检索项目知识库中的巡检 SOP、Go1 EDU 使用资料、裂缝检测说明等文档。'
    '适合核实项目具体规定、设备使用要求，或依据本轮检测/告警结果寻找处置规范；通用定义和一般方法可以不检索。'
    'query 应聚焦需要查证的知识主题和关键实体，不照搬图片检测或实时告警查询命令。'
    '返回相关 Chunk 正文、文档及章节、版本、knowledge_status 和 approval_status；有 Chunk 不等于支持本题或已批准，需核对正文与状态。'
    '成功但无 Chunk 才表示本次未找到资料；工具错误不等于空结果，未调用也不等于查无资料。不查询实时告警，不执行设备操作。',
    {
        'query': {'type': 'string', 'description': '由当前知识需求、必要的已审计业务背景和关键实体组织的检索短语，最多500字符；不是业务操作命令',
                  'minLength': 1, 'maxLength': 500},
        'top_k': {'type': 'integer', 'description': '最多返回的相关知识块，默认3，最大5',
                  'minimum': 1, 'maximum': 5},
    }, search_inspection_knowledge, required=('query',), cache_ttl=300, timeout_seconds=35,
)
SEGMENT_TOOL = make_tool('segment_crack_image',
    '使用已有 SegMAN-S 服务分割本轮已授权单张图片；不能修改告警或分析视频，不接受文件路径或 URL。',
    {'attachment_id': {'type': 'string', 'description': '当前消息服务端授权的图片附件 ID',
                       'pattern': '^[a-f0-9]{32}$'}}, segment_crack_image,
    required=('attachment_id',), cache_ttl=0, timeout_seconds=45)
TOOLS = register_tools(ALARM_TOOL, KNOWLEDGE_TOOL, SEGMENT_TOOL)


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


def _parse_arguments(spec, raw):
    try:
        args = json.loads(raw, object_pairs_hook=unique_object,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError, TypeError, RecursionError):
        raise ToolInputError('工具参数必须是合法 JSON 对象，且无重复字段。')
    if not isinstance(args, dict) or set(args) - set(spec.input_schema['properties']):
        raise ToolInputError('工具参数必须为对象且不能包含未注册字段。')
    missing = set(spec.input_schema.get('required', ())) - set(args)
    if missing:
        raise ToolInputError('工具缺少必需参数：' + '、'.join(sorted(missing)) + '。')
    return args


def _validate_knowledge_arguments(spec, args):
    query = args.get('query')
    if not isinstance(query, str) or not query.strip():
        raise ToolInputError('query 必须为非空字符串。')
    query = query.strip()
    rule = spec.input_schema['properties']['query']
    if not rule['minLength'] <= len(query) <= rule['maxLength']:
        raise ToolInputError(f'query 长度必须为 {rule["minLength"]} 到 {rule["maxLength"]} 个字符。')
    top_k = args.get('top_k', 3)
    rule = spec.input_schema['properties']['top_k']
    if type(top_k) is not int or not rule['minimum'] <= top_k <= rule['maximum']:
        raise ToolInputError(f'top_k 必须为 {rule["minimum"]} 到 {rule["maximum"]} 的整数。')
    return {'query': query, 'top_k': top_k}


def _validate_alarm_arguments(spec, args, user_message, now, query_context=None):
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


def validate_arguments(spec, raw, user_message, now, query_context=None):
    args = _parse_arguments(spec, raw)
    if spec.name == SEGMENT_TOOL.name:
        import re
        if not isinstance(args.get('attachment_id'), str) or not re.fullmatch(r'[a-f0-9]{32}', args['attachment_id']):
            raise ToolInputError('需要当前消息中已授权的图片附件 ID。')
        return args
    if spec.name == ALARM_TOOL.name:
        return _validate_alarm_arguments(spec, args, user_message, now, query_context)
    if spec.name == KNOWLEDGE_TOOL.name:
        return _validate_knowledge_arguments(spec, args)
    raise ToolInputError('工具不在允许调用的白名单中。')
