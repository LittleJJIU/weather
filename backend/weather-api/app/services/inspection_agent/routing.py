"""Routing is advisory; realtime evidence and tool permissions remain mandatory."""
import re
from dataclasses import dataclass
from typing import Literal, Optional

from .intent_schemas import IntentType
from .query_context import QueryResolution, requires_alarm_query, resolve_query_context
from .intent_recognizer import _classification_resolution, _NON_REQUEST, _DOCUMENT, _PERCEPTION

KNOWLEDGE = 'knowledge_agent'
INSPECTION = 'inspection_agent'
PERCEPTION = 'perception_agent'
FILE_REFERENCE = r'附件|文件|文档|CSV|PDF|表格|上传|这份|图片|照片'


@dataclass(frozen=True)
class RoutingDecision:
    primary_agent: Optional[str]
    supporting_agents: tuple = ()
    mode: Literal['single', 'parallel', 'sequential', 'clarify', 'unsupported'] = 'single'
    requires_alarm: bool = False
    dependencies: tuple = ()
    unsupported_intents: tuple = ()
    reason: str = ''
    confidence: float = 0
    requires_perception: bool = False
    attachment_metadata: tuple = ()

    @property
    def agent_names(self):
        return ((self.primary_agent,) if self.primary_agent else ()) + self.supporting_agents


def resolve_routing_query(context, message, now):
    """Independently bind realtime requirements, even if intent is misclassified.

    Only current positive user clauses and the server-owned resolution can seed
    conditions. Compound SOP wording must not erase its data subquestion.
    """
    resolution = context.query_resolution or resolve_query_context(context, now)
    resolution = _classification_resolution(message, resolution, now)
    has_files = bool(getattr(context, 'attachments', ()))
    file_scoped = has_files and bool(re.search(FILE_REFERENCE, message, re.I))
    if file_scoped: resolution = QueryResolution(message)
    clauses = re.split(r'[，,。；;！？?!\n]|并且|同时|然后|并(?=按|根据|依据|查询|查|统计|列出)|(?=按照\s*SOP)', message, flags=re.I)
    for clause in clauses:
        if has_files and re.search(FILE_REFERENCE, clause, re.I) and not re.search(r'实时|数据库|系统(?:中|里|的)', clause):
            continue  # Counts in private documents/images are not realtime alarm totals.
        if re.search(_NON_REQUEST, clause):
            continue
        if re.search(_DOCUMENT + '|' + _PERCEPTION, clause, re.I) and not re.search(r'告警|报警', clause):
            continue
        direct = requires_alarm_query(clause)
        explicit_count = re.search(r'(?:告警|报警|裂缝).*(?:有多少|多少条|几条|明细|列表)|(?:查询|列出|统计).*(?:告警|报警)', clause)
        if direct or (explicit_count and not re.search(r'如何|怎么|是什么|原理|定义', clause)):
            candidate = resolve_query_context([{'role': 'user', 'content': clause}], now)
            if candidate.is_query and not resolution.is_query:
                resolution = candidate
            if not resolution.is_query:
                resolution = QueryResolution(clause, is_query=True)
    return resolution


def _base_routing(intent, message, resolution):
    alarm = resolution.is_query and not resolution.clarification
    if intent.recognition_source == 'input_guard':
        return RoutingDecision(None, mode='unsupported', reason='输入守卫拒绝不支持的请求。')
    if resolution.clarification:
        return RoutingDecision(None, mode='clarify', reason='服务端查询条件需要澄清。')
    intents = {intent.primary_intent, *intent.secondary_intents}
    alarm = alarm or IntentType.ALARM_QUERY in intents
    unsupported = tuple(sorted(item.value for item in intents if item in {
        IntentType.DOCUMENT_ANALYSIS, IntentType.PERCEPTION_QUERY, IntentType.DEVICE_QUERY,
        IntentType.REPORT_QUERY, IntentType.PATROL_COMMAND}))
    if not alarm and unsupported:
        return RoutingDecision(None, mode='unsupported', unsupported_intents=unsupported,
                               reason='当前业务 Agent 尚未接入所需工具。', confidence=intent.confidence)
    if not alarm and intent.primary_intent == IntentType.UNKNOWN:
        return RoutingDecision(None, mode='clarify', reason='意图不明确，需要补充需求。', confidence=intent.confidence)
    knowledge = IntentType.KNOWLEDGE_QUERY in intents and (not alarm or bool(re.search(
        r'SOP|手册|知识库|怎么处理|如何处理|原理|定义|解释|流程|处置建议|附件|文件|文档|CSV|表格', message, re.I)))
    if alarm and not knowledge:
        return RoutingDecision(INSPECTION, requires_alarm=True, unsupported_intents=unsupported,
                               reason='实时告警必须由 InspectionAgent 实际查询。', confidence=intent.confidence)
    if not alarm:
        return RoutingDecision(KNOWLEDGE, reason='单一咨询或知识任务。', confidence=intent.confidence)
    dependent = bool(re.search(r'根据.{0,24}(?:查询结果|实际告警|这些告警|本次结果)|'
                               r'依据.{0,24}(?:结果|告警)|查完.{0,20}再|先.{0,40}(?:再|然后)|逐条|逐个|对应的处置', message))
    return RoutingDecision(INSPECTION, (KNOWLEDGE,), 'sequential' if dependent else 'parallel', True,
                           ((INSPECTION, KNOWLEDGE),) if dependent else (), unsupported,
                           '知识任务依赖本轮告警证据。' if dependent else '两个独立只读任务允许受限并行。', intent.confidence)


def decide_routing(intent, message, resolution, attachments=()):
    from dataclasses import replace
    metadata = tuple({'id': item['id'], 'kind': item['kind'], 'mime': item['mime'],
                      'size': item['size'], 'metadata': item.get('metadata', {})} for item in attachments)
    original_intents = {intent.primary_intent, *intent.secondary_intents}
    images = [item for item in attachments if item['kind'] == 'image' and item.get('available') is not False
              and not item.get('metadata', {}).get('derived')]
    documents = any(item['kind'] == 'text' for item in attachments)
    if documents and (IntentType.DOCUMENT_ANALYSIS in original_intents or (
            intent.primary_intent != IntentType.UNKNOWN and re.search(FILE_REFERENCE, message, re.I) and not resolution.is_query)):
        primary = intent.primary_intent
        if primary == IntentType.DOCUMENT_ANALYSIS or not resolution.is_query: primary = IntentType.KNOWLEDGE_QUERY
        secondary = [IntentType.KNOWLEDGE_QUERY if item == IntentType.DOCUMENT_ANALYSIS else item
                     for item in intent.secondary_intents]
        if not resolution.is_query: secondary = [item for item in secondary if item != IntentType.ALARM_QUERY]
        intent = intent.copy(update={'primary_intent': primary,
            'secondary_intents': list(dict.fromkeys(item for item in secondary if item != primary))})
    base = _base_routing(intent, message, resolution)
    # Semantics belong to the recognizer. No positive action keyword gate here.
    visual = bool(images) and IntentType.PERCEPTION_QUERY in original_intents
    denied = bool(re.search(r'(?:不要|不需要|不用|别|禁止|不做).{0,8}(?:检测|分割|识别|分析图片)|'
                            r'只(?:需|要)?(?:解释|讲解|讨论).{0,8}(?:原理|方法)', message))
    conflict = IntentType.PATROL_COMMAND in original_intents
    if visual and (denied or conflict):
        if base.requires_alarm:
            return replace(base, attachment_metadata=metadata)
        return RoutingDecision(None, mode='clarify', reason='当前要求与图像操作存在冲突，请明确是否执行本轮图片检测。',
                               attachment_metadata=metadata)
    if intent.recognition_source == 'input_guard' or resolution.clarification:
        return replace(base, attachment_metadata=metadata)
    if not visual:
        if IntentType.PERCEPTION_QUERY in original_intents:
            return RoutingDecision(None, mode='clarify', reason='需要上传单张图片；当前视频仅支持安全存储。',
                                   attachment_metadata=metadata)
        return replace(base, attachment_metadata=metadata)
    if len(images) != 1:
        return RoutingDecision(None, mode='clarify', reason='第一版单图检测，请只附加一张待检测图片。',
                               attachment_metadata=metadata)
    knowledge = IntentType.KNOWLEDGE_QUERY in original_intents or bool(re.search(r'SOP|处置|怎么处理|如何处理|原理', message, re.I))
    if base.requires_alarm:
        return RoutingDecision(INSPECTION, (PERCEPTION,), 'parallel', True,
            unsupported_intents=('knowledge_query',) if knowledge else (),
            reason='实时告警与授权单图分割分别取得真实证据。', confidence=intent.confidence,
            requires_perception=True, attachment_metadata=metadata)
    if knowledge:
        independent = bool(re.search(r'一般原理|通用原理|独立|不依赖', message))
        return RoutingDecision(PERCEPTION, (KNOWLEDGE,), 'parallel' if independent else 'sequential',
            dependencies=() if independent else ((PERCEPTION, KNOWLEDGE),),
            reason='知识建议使用真实分割证据；一般原理可独立回答。', confidence=intent.confidence,
            requires_perception=True, attachment_metadata=metadata)
    return RoutingDecision(PERCEPTION, reason='对当前授权单图调用已有 SegMAN 服务。',
                           confidence=intent.confidence, requires_perception=True, attachment_metadata=metadata)
