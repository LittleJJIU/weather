"""Conservative full-request patterns for fast path and fallback recall."""
from dataclasses import dataclass
import re

from .intent_schemas import IntentEntities, IntentEvidence, IntentType
from .query_context import QueryResolution, requires_alarm_query, resolve_query_context


DOCUMENT_PATTERN = r'(?:分析|总结|解读|摘要|对比|阅读).*(?:文件|文档|附件|PDF)|(?:上传|附件).*(?:总结|分析|解读)'
PERCEPTION_PATTERN = r'(?:分析|查看|看看|识别|检测|描述|分割).*(?:图片|照片|图像|视频|画面|摄像头)|(?:图片|照片|图像|视频|画面).*(?:什么|裂缝|异常|检测|分析|分割)'
NON_REQUEST_PATTERN = (r'不要|不需要|不用|别(?=\s*(?:查|统计|列出|检测|分割|识别|分析|开始|启动|停止|暂停|恢复'
                       r'|执行|控制|让|给|帮|再|去|把|做|用|看|获取|取消|巡检))'
                       r'|禁止|并非|不是要|假如|假设|例如|比如|[“"「]')


@dataclass(frozen=True)
class PatternCandidate:
    intent: IntentType
    rule_id: str
    level: str
    evidence: str

    def diagnostic(self):
        return {'intent': self.intent.value, 'rule_id': self.rule_id,
                'level': self.level, 'evidence': self.evidence}


@dataclass(frozen=True)
class PatternMatch:
    primary_intent: IntentType
    secondary_intents: tuple
    rule_id: str
    level: str
    evidence: str
    conflict: bool = False
    entities: IntentEntities = IntentEntities()


def clauses(text):
    return [item.strip() for item in re.split(
        r'[，,。；;！!？?\n]|(?:并且|然后|同时|另外)', text) if item.strip()]


def is_pure_greeting(message):
    """Only a whole-message greeting may bypass business intent recognition."""
    return isinstance(message, str) and bool(re.fullmatch(
        r'\s*(?:你好|您好|嗨|hello|hi|谢谢|多谢|再见|早上好|下午好|晚上好)[！!。？?，,、…～~\s]*', message, re.I))


def _positive(text):
    return not re.search(NON_REQUEST_PATTERN, text, re.I)


def _single_business_clause(text):
    parts = clauses(text)
    business = [part for part in parts if re.search(
        r'告警|报警|裂缝|图片|照片|图像|文档|附件|PDF|SOP|手册|设备|机器狗|巡检|报告', part, re.I)]
    if len(business) > 1:
        return False
    # Independent requests may be joined without punctuation ("并根据...").
    # Fast path must cover the whole request rather than stop at the alarm/image
    # subquestion and silently discard an explanation or SOP task.
    knowledge = bool(re.search(r'如何|怎么|为什么|是什么|原理|定义|SOP|知识库|手册|规范|流程|建议|处置', text, re.I))
    alarm = bool(re.search(r'告警|报警', text))
    perception = bool(re.search(PERCEPTION_PATTERN, text, re.I))
    document = bool(re.search(DOCUMENT_PATTERN, text, re.I))
    return sum((alarm, perception, document)) <= 1 and not (knowledge and (alarm or perception or document))


def _alarm_entities(message, resolution):
    alarm_word = next((word for word in ('告警', '报警', '裂缝告警') if word in message), message[:160])
    type_word = None
    if resolution.alarm_type == 'NORMAL':
        type_word = next((word for word in ('普通', '一般') if word in message), None)
    elif resolution.alarm_type == 'DANGER':
        type_word = next((word for word in ('危险', '严重') if word in message), None)
    elif resolution.alarm_type_mode == 'all':
        type_word = next((word for word in ('全部类型', '所有类型', '全部', '所有') if word in message), None)
    return IntentEntities(time_range=resolution.time_range, alarm_type=resolution.alarm_type,
        alarm_type_mode=resolution.alarm_type_mode,
        evidence=IntentEvidence(alarm_text=alarm_word, alarm_type_text=type_word))


def fast_match(message, *, attachments=(), now=None):
    """Return only high-certainty matches that cover the complete request."""
    if is_pure_greeting(message):
        return PatternMatch(IntentType.GENERAL_CHAT, (), 'greeting.full.v1', 'exact', message.strip())
    if not _positive(message) or not _single_business_clause(message):
        return None
    # Complete read-only alarm requests require both a query object and a query
    # action/count/list expression. Bare nouns and ambiguous follow-ups stay LLM-bound.
    if (re.fullmatch(r'\s*(?:(?:请|帮我|麻烦)?\s*(?:查询|查一下|查|统计|列出|显示|查看)\s*)?'
                    r'.*(?:告警|报警).*(?:有多少|多少条|几条|明细|记录|列表|情况|查询|统计|列出|显示|查看)?[？?。！!\s]*', message, re.I | re.S)
            and (re.search(r'查询|查一下|查|统计|列出|显示|查看|有多少|多少条|几条|明细|记录|列表', message)
                 or re.search(r'(?:最近|近|过去|本|上)(?:\d+|[一二两三四五六七八九十两]*)(?:天|周|月|季度|年)', message))):
        resolution = resolve_query_context([{'role': 'user', 'content': message}], now)
        if resolution.is_query and not resolution.clarification:
            return PatternMatch(IntentType.ALARM_QUERY, (), 'alarm.full.read.v1', 'exact', message.strip(),
                                entities=_alarm_entities(message, resolution))
    images = [item for item in attachments if item.get('kind') == 'image'
              and item.get('available') is not False and not item.get('metadata', {}).get('derived')]
    if (len(images) == 1 and re.fullmatch(r'\s*(?:请|帮我|麻烦)?\s*(?:检测|分析|识别|分割|查看|看看)'
            r'.*(?:这|当前|上传)?\s*(?:张)?\s*(?:图片|照片|图像).*[？?。！!\s]*', message, re.I | re.S)):
        return PatternMatch(IntentType.PERCEPTION_QUERY, (), 'perception.single_authorized_image.v1',
                            'exact', message.strip(), entities=IntentEntities(
                                evidence=IntentEvidence(perception_text=message[:160])))
    return None


def match_candidates(message, *, now=None):
    """Recall candidates without granting execution or inventing confidence."""
    resolution = resolve_query_context([{'role': 'user', 'content': message}], now)
    found = []
    for part in clauses(message) or [message]:
        if not _positive(part):
            continue
        if re.search(DOCUMENT_PATTERN, part, re.I):
            found.append(PatternCandidate(IntentType.DOCUMENT_ANALYSIS, 'document.action_object.v1', 'candidate', part))
            continue
        if re.search(PERCEPTION_PATTERN, part, re.I):
            found.append(PatternCandidate(IntentType.PERCEPTION_QUERY, 'perception.action_object.v1', 'candidate', part))
            continue
        if requires_alarm_query(part):
            found.append(PatternCandidate(IntentType.ALARM_QUERY, 'alarm.query_object.v1', 'candidate', part))
        if re.search(r'如何|怎么|为什么|是什么|什么是|原理|定义|SOP|知识库|手册|规范|流程|建议|处置', part, re.I):
            found.append(PatternCandidate(IntentType.KNOWLEDGE_QUERY, 'knowledge.request.v1', 'candidate', part))
        if re.search(r'(?:查询|查|查看|列出|获取).*(?:巡检|巡逻)(?:任务|记录|计划)|(?:巡检|巡逻)(?:任务|记录|计划).*(?:有哪些|列表|状态|进度)', part):
            found.append(PatternCandidate(IntentType.PATROL_QUERY, 'patrol.read.v1', 'candidate', part))
        elif re.search(r'(?:开始|启动|停止|暂停|恢复|取消|执行).*(?:巡检|巡逻|任务)|(?:让|控制|命令)机器狗.*(?:前进|后退|转向|回充)', part):
            found.append(PatternCandidate(IntentType.PATROL_COMMAND, 'patrol.control.v1', 'candidate', part))
        if re.search(r'(?:查|看|获取|列出).*(?:报告|报表)|(?:报告|报表).*(?:在哪|有哪些|列表)', part):
            found.append(PatternCandidate(IntentType.REPORT_QUERY, 'report.read.v1', 'candidate', part))
        if re.search(r'(?:设备|机器狗|机器人|Go1).*(?:状态|电量|在线|离线|位置)|(?:状态|电量).*(?:设备|机器狗)', part, re.I):
            found.append(PatternCandidate(IntentType.DEVICE_QUERY, 'device.read.v1', 'candidate', part))
    if resolution.is_query and not resolution.clarification:
        found.insert(0, PatternCandidate(IntentType.ALARM_QUERY, 'alarm.resolution.v1', 'candidate', message[:160]))
    if not found and is_pure_greeting(message):
        found.append(PatternCandidate(IntentType.GENERAL_CHAT, 'greeting.full.v1', 'exact', message.strip()))
    unique = {}
    for item in found:
        unique.setdefault((item.intent, item.rule_id), item)
    return tuple(unique.values())
