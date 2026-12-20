"""Resolve query conditions before model/tool execution, using user turns only."""
import re
from dataclasses import dataclass
from typing import Optional

from .alarm_contract import TYPE_NAMES
from .time_ranges import DATE_TOKEN, ToolInputError, explicit_time, normalize_range, normalize_time_semantic


ALARM_TIME_SCOPE = (r'(?:(?:最近|近|过去)\s*[0-9一二两三四五六七八九十]+\s*(?:天|周|星期|个?月)'
                    r'|今天|昨天|前天|本周|上周|这周|本月|这个月|上月|上个月|本季度|上季度|今年|去年'
                    rf'|{DATE_TOKEN}(?:\s*(?:到|至)\s*{DATE_TOKEN})?)')
ALARM_SUBJECT = r'(?:(?:普通|危险)?裂缝)?(?:告警|报警)'
_TYPE_WORDS = r'(危险|普通)(?:的)?(?:裂缝)?|(?:全部|所有)(?:类型)?'
_KNOWLEDGE = r'是什么|什么是|为什么|怎么|如何|原理|定义'
_COUNTS = r'多少(?:条|处|个)|几条|几处|几个|有无|有没有|有哪些'
_REFERENCE = r'^\s*(?:那|那么|再看|再查|只看|还是|同样|继续)|呢[\s。！？?!…]*$'
_CLARIFY = '无法确定这次追问的查询条件。请明确时间范围和裂缝类型，例如“最近三天的危险裂缝告警”。'
_KNOWLEDGE_REQUEST = r'建议|解释|原理|定义|区别|SOP|知识库|手册|规范|如何|怎么|为什么|解读|注意|方案|分析报告|处置|讲解|处理'
_NEGATED_REQUEST = r'不要|不需要|不用|别(?=\s*(?:给|做|讲|解释|建议|分析|查|统计))|禁止|并非|不是要|假如|假设|例如|比如|[“"「]'
_OTHER_TASK_REQUEST = (r'(?:检测|分割|识别|分析|查看).{0,12}(?:图片|照片|视频|画面|附件|文件|文档)'
                       r'|(?:图片|照片|视频|画面|附件|文件|文档).{0,12}(?:检测|分割|识别|分析|总结|解读)'
                       r'|(?:开始|启动|停止|暂停|恢复|取消|执行).{0,12}(?:巡检|巡逻|任务)'
                       r'|(?:设备|机器狗|机器人).{0,12}(?:状态|电量|在线|离线|位置)'
                       r'|(?:查询|获取|列出).{0,12}(?:报告|报表)')


@dataclass(frozen=True)
class QueryResolution:
    effective_query: str
    is_query: bool = False
    time_range: Optional[dict] = None
    alarm_type: Optional[str] = None
    inherited_time: bool = False
    inherited_type: bool = False
    default_time: bool = False
    clarification: Optional[str] = None
    time_semantic: Optional[dict] = None
    alarm_type_mode: str = 'unspecified'
    evidence: Optional[dict] = None


def requires_alarm_query(message):
    if not re.search(r'告警|报警|裂缝', message):
        return False
    if re.search(_KNOWLEDGE, message) and not re.search(_COUNTS, message):
        return False
    if re.search(r'查|多少|几条|几处|几个|列出|统计|数量|总数|有无|有没有|有哪些|检测到|发现了', message):
        return True
    suffix = r'(?:数据|记录|明细|列表|情况|信息)?[\s。！？?!…]*'
    return bool(re.fullmatch(rf'\s*(?:{ALARM_TIME_SCOPE}\s*的?\s*)?{ALARM_SUBJECT}{suffix}', message)
                or re.fullmatch(rf'\s*{ALARM_TIME_SCOPE}\s*的?\s*(?:普通|危险)?裂缝{suffix}', message))


def requires_knowledge_search(message):
    """Legacy topic hint for callers/tests; never a run_agent execution gate."""
    if re.search(r'巡检\s*(?:SOP|sop)|裂缝(?:识别|分割)(?:说明|输出|结果)?|使用手册', message):
        return True
    document_topic = bool(re.search(
        r'Go1|go1|机器狗|裂缝(?:识别|分割|检测|宽度|原理|定义|如何处理|怎么处理)'
        r'|像素宽度|巡检\s*(?:SOP|sop|流程|规范|步骤|处置|操作)|SOP|sop', message))
    knowledge_wording = bool(re.search(
        r'怎么|如何|是什么|什么是|为什么|原理|说明|手册|使用|连接|配置|排障|输出|结果'
        r'|置信|宽度|操作|流程|步骤|规范|处置|处理|依据',
        message))
    return document_topic and knowledge_wording


def requests_independent_knowledge(message):
    """Whether this turn explicitly asks for a separate explanation/advice task."""
    clauses = re.split(r'[，,。；;！!？?\n]|同时|并且', message)
    return any((re.search(_KNOWLEDGE_REQUEST, clause, re.I)
                or (re.search(r'分析', clause) and re.search(r'告警|报警', clause)))
               and not re.search(_NEGATED_REQUEST, clause, re.I) for clause in clauses)


def is_pure_alarm_request(message, resolution):
    """Server-owned guard for a fully resolved alarm-only request."""
    return bool(resolution and resolution.is_query and not resolution.clarification
                and (requires_alarm_query(message)
                     or resolution.inherited_time or resolution.inherited_type)
                and not requests_independent_knowledge(message)
                and not re.search(_OTHER_TASK_REQUEST, message, re.I))


def _canonical(time_range, alarm_type):
    scope = ''
    if time_range:
        if 'days' in time_range:
            scope = '最近' + str(time_range['days']) + '天'
        else:
            scope = time_range['start_time'] + '到' + time_range['end_time']
    return '查询' + scope + (TYPE_NAMES[alarm_type] if alarm_type else '') + '告警'


def executed_query(data, mode):
    bounds = {key: data[key] for key in ('start_time', 'end_time')}
    alarm_type = data['type']
    return QueryResolution(_canonical(bounds, alarm_type), is_query=True, time_range=bounds,
                           alarm_type=alarm_type, alarm_type_mode='specific' if alarm_type else mode,
                           time_semantic={'kind': 'absolute', 'start': bounds['start_time'],
                                          'end': bounds['end_time'], 'raw_text': '已执行时间范围'})


def _semantic_dict(value):
    return value.dict(exclude_none=True) if hasattr(value, 'dict') else dict(value or {})


def _legacy_semantic(resolution):
    if not resolution or not resolution.time_range:
        return None
    value = resolution.time_range
    if set(value) == {'days'}:
        return {'kind': 'rolling', 'unit': 'day', 'amount': value['days'], 'raw_text': '最近时间范围'}
    if set(value) == {'start_time', 'end_time'}:
        return {'kind': 'absolute', 'start': value['start_time'], 'end': value['end_time'], 'raw_text': '已确认时间范围'}
    return None


def _alarm_modifiers(text):
    """Resolve only supported qualifiers, including complements of the two crack types."""
    if re.search(r'未处理|已处理|待处理|处理中|处理状态|排序|升序|降序', text):
        return None, '当前告警查询不支持处理状态筛选或自定义排序，请调整条件。'
    if re.search(r'(?:启动|开始|停止|暂停|恢复|执行|取消).{0,12}(?:巡检|巡逻|机器狗|机器人)', text):
        return None, '当前不能控制机器狗，未执行操作。请单独提出告警查询。'
    aliases = re.findall(r'(?:严重|一般)(?=的?(?:裂缝|告警|报警|类型|级别))', text)
    words = re.findall(r'危险|普通', text) + ['危险' if word == '严重' else '普通' for word in aliases]
    if re.search(r'排除|不含|不包括|除.{0,12}(?:以外|之外|外)', text):
        if len(words) != 1 or not re.search(
                r'(?:排除|不含|不包括|除)(?:了)?\s*(?:危险|普通|严重|一般)', text):
            return None, '请明确要保留的裂缝告警类型。'
        return ('NORMAL' if words[0] == '危险' else 'DANGER'), None
    if aliases and len(set(words)) > 1:
        return None, '请明确需要查询的裂缝告警类型。'
    if aliases:
        return ('DANGER' if words[0] == '危险' else 'NORMAL'), None
    return None, None


def merge_query_context(intent, message, previous, now):
    """Bind one classified alarm request to trusted history and validated SQL bounds."""
    kinds = {intent.primary_intent.value, *(item.value for item in intent.secondary_intents)}
    if 'alarm_query' not in kinds:
        return QueryResolution(message)
    modifier, invalid = _alarm_modifiers(message)
    if invalid:
        return QueryResolution(message, is_query=True, clarification=invalid)
    entities = intent.entities
    evidence = entities.evidence.binding_evidence()
    for value in evidence.values():
        if value not in message:
            return QueryResolution(message, is_query=True,
                clarification='无法核对本轮查询条件的原文依据，请重新说明需要查询的时间和类型。')
    semantic = _semantic_dict(entities.time_semantic)
    raw = semantic.get('raw_text')
    if raw is not None and raw not in message:
        return QueryResolution(message, is_query=True,
            clarification='无法核对本轮时间表达，请重新说明要查询的时间范围。')
    updates = set(entities.explicit_updates)
    explicit_time = semantic.get('kind') != 'unspecified'
    explicit_type = entities.alarm_type_mode != 'unspecified'
    if ('time' in updates) != explicit_time or ('alarm_type' in updates) != explicit_type:
        return QueryResolution(message, is_query=True,
            clarification='本轮查询条件不完整，请重新说明需要更新的时间或类型。')
    trusted_previous = previous if isinstance(previous, QueryResolution) and previous.is_query and not previous.clarification else None
    inherited_time = inherited_type = False
    default_time = False
    if semantic.get('kind') == 'ambiguous':
        return QueryResolution(message, is_query=True,
            clarification='时间表达无法准确理解，请说明要查询的时间范围。')
    if not explicit_time:
        if entities.is_follow_up:
            if trusted_previous is None:
                return QueryResolution(message, is_query=True,
                    clarification='本轮是查询条件追问，但没有可信的上轮告警查询条件。请补充时间范围。')
            semantic = _legacy_semantic(trusted_previous) or trusted_previous.time_semantic
            inherited_time = True
        else:
            semantic = {'kind': 'rolling', 'unit': 'day', 'amount': 7, 'raw_text': '服务端默认最近7天'}
            default_time = True
    try:
        time_range = normalize_time_semantic(semantic, now)
    except ToolInputError as failure:
        return QueryResolution(message, is_query=True, clarification=str(failure))
    if modifier:
        alarm_type, type_mode = modifier, 'specific'
    elif explicit_type:
        alarm_type = entities.alarm_type if entities.alarm_type_mode == 'specific' else None
        type_mode = entities.alarm_type_mode
    elif entities.is_follow_up:
        if trusted_previous is None:
            return QueryResolution(message, is_query=True,
                clarification='本轮是查询条件追问，但没有可信的上轮告警查询条件。请说明要查询的裂缝类型。')
        alarm_type = trusted_previous.alarm_type
        type_mode = ('specific' if alarm_type is not None and trusted_previous.alarm_type_mode == 'unspecified'
                     else trusted_previous.alarm_type_mode)
        inherited_type = True
    else:
        alarm_type, type_mode = None, 'unspecified'
    return QueryResolution(_canonical(time_range, alarm_type), is_query=True, time_range=time_range,
        alarm_type=alarm_type, inherited_time=inherited_time, inherited_type=inherited_type,
        default_time=default_time, time_semantic=semantic, alarm_type_mode=type_mode,
        evidence=evidence)


def upgrade_legacy_intent(intent, message, previous, now):
    """Compatibility for old classifier fixtures/responses with no semantic fields.

    A partially structured response never enters this path. It is intentionally
    the same bounded deterministic fallback used when the classifier is down.
    """
    entities = intent.entities
    legacy = (entities.time_semantic.kind == 'unspecified'
              and entities.alarm_type_mode == 'unspecified'
              and not entities.explicit_updates
              and not entities.evidence.dict(exclude_none=True)
              and entities.time_range is None and entities.alarm_type is None)
    if not legacy:
        return intent
    if previous is not None:
        follow_up = resolve_query_context([{'role':'user','content':message}], now, previous=previous)
        if follow_up.is_query and not follow_up.clarification and (follow_up.inherited_time or follow_up.inherited_type):
            intent = intent.copy(update={
                'primary_intent': type(intent.primary_intent)('alarm_query'),
                'secondary_intents': [item for item in intent.secondary_intents if item.value == 'knowledge_query'],
                'confidence': max(intent.confidence, 0.65),
            })
    kinds = {intent.primary_intent.value, *(item.value for item in intent.secondary_intents)}
    updates, evidence, changes = [], {}, {}
    if 'alarm_query' in kinds:
        resolution = resolve_query_context([{'role':'user','content':message}], now, previous=previous)
        if not resolution.is_query:
            for clause in re.split(r'[，,。；;！!？?\n]|同时|并且|然后|(?=按照\s*SOP)', message, flags=re.I):
                if requires_alarm_query(clause):
                    candidate = resolve_query_context([{'role':'user','content':clause}], now, previous=previous)
                    if candidate.is_query:
                        resolution = candidate
                        break
        if not resolution.is_query and intent.primary_intent.value != 'alarm_query':
            secondary = [item for item in intent.secondary_intents if item.value != 'alarm_query']
            intent = intent.copy(update={'secondary_intents': secondary})
            kinds.remove('alarm_query')
        else:
            evidence['alarm_text'] = message
            changes['time_range'] = resolution.time_range if resolution.is_query else None
            changes['alarm_type'] = resolution.alarm_type if resolution.is_query else None
            changes['inherited_time'] = resolution.inherited_time if resolution.is_query else False
            changes['inherited_type'] = resolution.inherited_type if resolution.is_query else False
            changes['is_follow_up'] = bool(resolution.inherited_time or resolution.inherited_type) if resolution.is_query else False
            if changes['is_follow_up']: evidence['follow_up_text'] = message
            if resolution.is_query and resolution.clarification:
                changes['time_semantic'] = {'kind':'ambiguous','raw_text':message}
                updates.append('time'); evidence['time_text'] = message
            elif resolution.is_query and resolution.time_range and not resolution.default_time and not resolution.inherited_time:
                value = resolution.time_range
                changes['time_semantic'] = ({'kind':'rolling','unit':'day','amount':value['days'],'raw_text':message}
                    if set(value)=={'days'} else {'kind':'absolute','start':value['start_time'],'end':value['end_time'],'raw_text':message})
                updates.append('time'); evidence['time_text'] = message
            if resolution.is_query and resolution.alarm_type is not None and not resolution.inherited_type:
                changes['alarm_type_mode'] = 'specific'; updates.append('alarm_type'); evidence['alarm_type_text'] = message
    changes['explicit_updates'] = updates
    changes['evidence'] = evidence
    upgraded = type(entities)(**{**entities.dict(), **changes})
    return with_knowledge_defaults(intent.copy(update={'entities': upgraded}), message)


def with_knowledge_defaults(intent, message):
    """Restore business prerequisites for rule and legacy classifications."""
    kinds = {intent.primary_intent.value, *(item.value for item in intent.secondary_intents)}
    intent_changes = {}
    if 'knowledge_query' in kinds and intent.primary_intent.value != 'knowledge_query':
        independent = re.search(r'原理|定义|通用|一般(?!的?(?:裂缝|告警|报警|类型|级别))', message)
        if not intent.knowledge_dependencies and not independent:
            dependencies = []
            if 'alarm_query' in kinds: dependencies.append('alarm_result')
            if 'perception_query' in kinds: dependencies.append('segmentation_result')
            intent_changes['knowledge_dependencies'] = dependencies
        if intent.knowledge_requirement == 'none' and re.search(r'SOP', message, re.I):
            intent_changes['knowledge_requirement'] = 'project_sop'
    return intent.copy(update=intent_changes)


def _fragment(text):
    """A small condition grammar, allowing time/type in either order."""
    remainder = re.sub(ALARM_TIME_SCOPE, '', text)
    remainder = re.sub(_TYPE_WORDS, '', remainder)
    remainder = re.sub(r'裂缝|告警|报警|那么|那|只看|再看|看看|再查|查一下|查询|改成|改为|换成'
                       r'|怎么样|有多少|有几条|多少|几条|数据|记录|明细|列表|情况|的|呢|和|或者|还是|或', '', remainder)
    return not re.sub(r'[\s，,。！？?!…、]', '', remainder)


def _resolve(text, previous, now):
    direct = requires_alarm_query(text)
    if re.search(_KNOWLEDGE, text) and not re.search(_COUNTS, text):
        return QueryResolution(text)
    modifier, invalid = _alarm_modifiers(text)
    if invalid and (direct or (previous and not re.search(_KNOWLEDGE, text) and re.search(r'未处理|已处理|待处理|排序|升序|降序', text))):
        return QueryResolution(text, is_query=True, clarification=invalid)
    type_words = re.findall(r'危险|普通', text)
    if modifier:
        type_words = ['危险' if modifier == 'DANGER' else '普通']
    type_specified = bool(type_words or re.search(r'全部|所有', text))
    time_mentioned = bool(re.search(ALARM_TIME_SCOPE, text))
    reference = bool(re.search(_REFERENCE, text))
    fragment = _fragment(text) and (type_specified or time_mentioned)
    unknown_type_reference = previous is not None and bool(re.fullmatch(
        r'\s*(?:那|那么)?[\u4e00-\u9fff]{1,8}的呢[\s。！？?!…]*', text))
    # Unsupported time/type in an otherwise recognizable follow-up must not
    # silently fall back to old filters or a model's guessed parameters.
    candidate = fragment or (reference and type_specified) or unknown_type_reference
    if not direct and not candidate:
        return QueryResolution(text)
    if candidate and not fragment and not direct:
        return QueryResolution(text, is_query=True, clarification=_CLARIFY)
    follow_up = candidate and (reference or not direct)
    conflicting_types = len(set(type_words)) > 1 and (re.search(r'还是|或', text) or not re.search(r'和|及|与|、', text))
    all_and_specific = type_words and re.search(r'(?:全部|所有)(?:的)?(?:类型|类别)', text)
    if conflicting_types or all_and_specific:
        return QueryResolution(text, is_query=True, clarification='请确认要查询普通裂缝、危险裂缝，还是全部裂缝告警。')
    alarm_type = {'危险': 'DANGER', '普通': 'NORMAL'}[type_words[0]] if len(set(type_words)) == 1 else None
    try:
        # Parse explicit CURRENT conditions first. Invalid current conditions
        # request clarification; they never get replaced with inherited values.
        time_range = explicit_time(text, now)
        if time_range is None and re.search(r'最近|过去|小时|分钟|[上下本这](?:个)?[周月年]', text):
            raise ToolInputError('请将时间范围写为最近 N 天或明确的起止日期。')
        inherited_time = inherited_type = False
        default_time = time_range is None
        if follow_up:
            if previous is None:
                # A fully specified current request needs no prior turn. A
                # referential fragment without its subject does need one.
                if not (re.search(r'告警|报警|裂缝', text) and time_range is not None and type_specified):
                    return QueryResolution(text, is_query=True, clarification=_CLARIFY)
            else:
                if time_range is None:
                    time_range, inherited_time = previous.time_range, True
                    default_time = previous.default_time
                if not type_specified:
                    alarm_type, inherited_type = previous.alarm_type, True
        canonical = _canonical(time_range, alarm_type)
        normalized = normalize_range({}, canonical, now)  # Validate dates, order and 1..90 days.
    except ToolInputError as failure:
        return QueryResolution(text, is_query=True, clarification='请确认查询时间范围：' + str(failure))
    # Preserve independent, explicit questions unless an abbreviated type needs
    # canonicalization. This keeps the phase-one ordinary query contract intact.
    effective = canonical if follow_up or (alarm_type and TYPE_NAMES[alarm_type] not in text) else text
    resolved_range = time_range or {'days': normalized['days']}
    semantic = (previous.time_semantic if inherited_time and previous is not None and previous.time_semantic else
                {'kind':'rolling','unit':'day','amount':resolved_range['days'],'raw_text':text}
                if set(resolved_range)=={'days'} else
                {'kind':'absolute','start':resolved_range['start_time'],'end':resolved_range['end_time'],'raw_text':text})
    mode = (previous.alarm_type_mode if inherited_type and previous is not None else
            'specific' if alarm_type is not None else 'all' if re.search(r'全部|所有', text) else 'unspecified')
    return QueryResolution(effective, is_query=True, time_range=resolved_range, alarm_type=alarm_type,
                           inherited_time=inherited_time, inherited_type=inherited_type, default_time=default_time,
                           time_semantic=semantic, alarm_type_mode=mode)


def resolve_query_context(messages, now, previous=None):
    result = None
    for item in messages:
        if item.get('role') != 'user':
            continue  # Assistant text cannot introduce or replace conditions.
        result = _resolve(item['content'], previous, now)
        previous = result if result.is_query and not result.clarification else None
    return result
