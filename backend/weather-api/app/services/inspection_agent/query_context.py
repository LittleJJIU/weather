"""Resolve query conditions before model/tool execution, using user turns only."""
import re
from dataclasses import dataclass
from typing import Optional

from .alarm_contract import TYPE_NAMES
from .time_ranges import DATE_TOKEN, ToolInputError, explicit_time, normalize_range


ALARM_TIME_SCOPE = (r'(?:(?:最近|近|过去)\s*[0-9一二两三四五六七八九十]+\s*(?:天|周|星期)'
                    r'|今天|昨天|前天|本周|上周|这周|本月|上月'
                    rf'|{DATE_TOKEN}(?:\s*(?:到|至)\s*{DATE_TOKEN})?)')
ALARM_SUBJECT = r'(?:(?:普通|危险)?裂缝)?(?:告警|报警)'
_TYPE_WORDS = r'(危险|普通)(?:的)?(?:裂缝)?|(?:全部|所有)(?:类型)?'
_KNOWLEDGE = r'是什么|什么是|为什么|怎么|如何|原理|定义'
_COUNTS = r'多少(?:条|处|个)|几条|几处|几个|有无|有没有|有哪些'
_REFERENCE = r'^\s*(?:那|那么|再看|再查|只看|还是|同样|继续)|呢[\s。！？?!…]*$'
_CLARIFY = '无法确定这次追问的查询条件。请明确时间范围和裂缝类型，例如“最近三天的危险裂缝告警”。'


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


def _canonical(time_range, alarm_type):
    scope = ''
    if time_range:
        if 'days' in time_range:
            scope = '最近' + str(time_range['days']) + '天'
        else:
            scope = time_range['start_time'] + '到' + time_range['end_time']
    return '查询' + scope + (TYPE_NAMES[alarm_type] if alarm_type else '') + '告警'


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
    type_words = re.findall(r'危险|普通', text)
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
    return QueryResolution(effective, is_query=True, time_range=time_range or {'days': normalized['days']}, alarm_type=alarm_type,
                           inherited_time=inherited_time, inherited_type=inherited_type, default_time=default_time)


def resolve_query_context(messages, now, previous=None):
    result = None
    for item in messages:
        if item.get('role') != 'user':
            continue  # Assistant text cannot introduce or replace conditions.
        result = _resolve(item['content'], previous, now)
        previous = result if result.is_query and not result.clarification else None
    return result
