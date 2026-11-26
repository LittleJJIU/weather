"""Small typed fact/source ledger for free prose, not another intent recognizer.

IDs establish provenance, not entailment: quantities are bound to labeled fields,
units and current results; ordinary knowledge prose is left to the model.
Sources/approval and concrete engineering requirements retain separate guards.
"""
import re
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo
from .alarm_contract import TYPE_NAMES, ALARM_TYPES
from .numeric_facts import SegmentationFacts, InvalidMeasurement, QUALIFIER, FACT_LABELS, WIDTH_REFS
from .policy_claims import PolicyValidationError, validate_policy_claim


PAGE_COUNT_PREFIX = r'(?:返回|(?:当前页|本页).{0,6}显示|[仅只]显示)(?:了)?\s*$'
CATEGORIES = r'(?P<category>普通裂缝|危险裂缝|无裂缝)'
# Explicit subjects and predicates only. Mentioning a category or "当前" does
# not establish that the speaker is asserting a current image result.
IMAGE_CATEGORY_CLAIM = re.compile(
    r'(?P<subject>(?:图像|图片|该图|这张图)(?:的)?(?:(?:检测|分割)(?:结果|类别|结论)?)?|'
    r'(?:(?:检测|分割)(?:结果|类别|结论)|图像检测类别|裂缝类型|裂缝类别|裂缝分类|分类结果|分级结果|系统像素宽度分级))'
    r'\s*(?:显示|表明|为|是|属于|判定为|[:：])\s*(?:图像中|图片中)?(?:存在|为|属于)?\s*' + CATEGORIES)
IMAGE_ACTION_CLAIM = re.compile(r'(?:本次|本轮|当前)(?:图像|图片)?(?:检测到|检测出|识别出)\s*' + CATEGORIES)
ALARM_TYPE_CLAIM = re.compile(r'告警(?:查询)?类型\s*(?:为|是|[:：])\s*(普通裂缝|危险裂缝|全部类型)')
ALL_ALARM_CATEGORY_CLAIM = re.compile(r'(?:所有|全部)(?:告警|记录)(?:都|均)?(?:为|是)\s*' + CATEGORIES)


@dataclass(frozen=True)
class FactDescriptor:
    key: str
    domain: str
    value_type: str
    label: str
    unit: str = None
    authoritative: bool = True


# Metadata only: all values continue to come from this request's Ledger.
FACT_DESCRIPTORS = {
    ref: FactDescriptor(ref, 'segmentation_result', 'number' if ref in WIDTH_REFS else 'derived',
                        label, '%' if ref.endswith('crack_pixel_ratio') else 'px', ref in WIDTH_REFS)
    for ref, label in FACT_LABELS.items()
}
FACT_DESCRIPTORS.update({item.key: item for item in (
    FactDescriptor('alarm_result.total', 'alarm_result', 'number', '告警总数', '条'),
    FactDescriptor('alarm_result.returned_count', 'alarm_result', 'number', '当前页记录数', '条'),
    FactDescriptor('alarm_result.type', 'alarm_result', 'category', '告警查询类型（筛选条件）'),
    FactDescriptor('alarm_result.start_time', 'alarm_result', 'time', '查询开始时间'),
    FactDescriptor('alarm_result.end_time', 'alarm_result', 'time', '查询结束时间'),
    FactDescriptor('alarm_result.query_status', 'alarm_result', 'status', '告警查询状态'),
    FactDescriptor('segmentation_result.category', 'segmentation_result', 'category', '图像检测类别'),
    FactDescriptor('segmentation_result.pixels', 'segmentation_result', 'number', '裂缝像素数量', '个像素'),
    FactDescriptor('segmentation_result.detected', 'segmentation_result', 'status', '图像检测状态'),
    FactDescriptor('segmentation_result.result_id', 'segmentation_result', 'identifier', '检测结果编号',
                   authoritative=False),
)})
DOMAIN_AGENTS = {'alarm_result': 'inspection_agent', 'segmentation_result': 'perception_agent'}


def _query_times(alarm):
    try:
        values = [datetime.fromisoformat(alarm[key]) for key in ('start_time', 'end_time')]
        local = [value.replace(tzinfo=ZoneInfo('Asia/Shanghai')) if value.tzinfo is None
                 else value.astimezone(ZoneInfo('Asia/Shanghai')) for value in values]
        if local[0] > local[1]: return None
        return [value.strftime('%Y-%m-%d %H:%M:%S') for value in local]
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def _hypothetical(sentence):
    return bool(re.match(r'\s*(?:如果|若|假设|例如|当(?!前))', sentence))


class InconsistentAnswer(ValueError):
    pass


def _negative(text):
    return bool(re.search(r'未|没有|不能|无法|尚未|不代表|不等于|不保证', text))


def _number(value):
    if re.fullmatch(r'\d+(?:\.\d+)?', value): return float(value)
    digits = {'零': 0, '〇': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5,
              '六': 6, '七': 7, '八': 8, '九': 9}
    if value in digits: return float(digits[value])
    total = current = 0
    for char in value:
        if char in digits: current = digits[char]
        elif char in {'十', '百', '千'}: total += (current or 1) * {'十': 10, '百': 100, '千': 1000}[char]; current = 0
        else: raise InconsistentAnswer('unbound quantity')
    return float(total + current)


def approved(source):
    # Positive canonical states, rather than substring "approved" (which also
    # occurs in "not approved"). No model-provided status is consulted here.
    status = source.get('approval_status', '').strip().lower()
    return source.get('knowledge_status') == 'verified' and status in {
        'approved', '已批准', '已审批', '已审核', '生效'}


@dataclass
class EvidenceLedger:
    facts: dict = field(default_factory=dict)
    sources: dict = field(default_factory=dict)
    execution_status: dict = field(default_factory=dict)
    retrieval_state: str = 'NOT_SEARCHED'
    requires_business_evidence: bool = False

    @classmethod
    def build(cls, data):
        facts = {}
        for item in data.verified_facts:
            kind = item.get('fact_type') or {'inspection_agent': 'alarm_result', 'perception_agent': 'segmentation_result'}.get(item.get('agent'))
            if kind in facts: raise InconsistentAnswer('duplicate fact instance')
            if kind == 'alarm_result': facts[kind] = item['data']
            if kind == 'segmentation_result': facts[kind] = item
        status = dict(data.execution_status)
        for item in data.verified_facts:
            kind = item.get('fact_type')
            if kind and item.get('task_id', '').startswith('task_'):
                status[kind] = status.get(item.get('task_id'), 'failed')
        return cls(facts, {'source_' + str(index + 1): source for index, source in enumerate(data.verified_sources)},
                   status, next((item.evidence.get('knowledge_execution', {}).get('state', 'NOT_SEARCHED')
                       for item in data.agent_results if item.agent_name == 'knowledge_agent'), 'NOT_SEARCHED'),
                   any(getattr(item, 'task_type', '') in {'alarm_query', 'perception_query'} or item.agent_name in {'inspection_agent', 'perception_agent'} for item in data.agent_results))

    def fact_status(self, kind):
        return self.execution_status.get(kind, self.execution_status.get(DOMAIN_AGENTS[kind], 'failed'))

    @property
    def verified_derived_facts(self):
        return SegmentationFacts(self.facts.get('segmentation_result', {}).get('metrics')).derived

    def values(self):
        values = {}
        alarm = self.facts.get('alarm_result')
        if alarm:
            total, count = alarm.get('total'), alarm.get('returned_count')
            if (type(total) is int and type(count) is int and 0 <= count <= total
                    and isinstance(alarm.get('records'), list) and len(alarm['records']) == count):
                values.update({'alarm_result.total': str(total), 'alarm_result.returned_count': str(count)})
            if 'type' in alarm and (alarm['type'] is None or alarm['type'] in ALARM_TYPES):
                values['alarm_result.type'] = '全部类型' if alarm['type'] is None else TYPE_NAMES[alarm['type']]
            times = _query_times(alarm)
            if times:
                values.update(zip(('alarm_result.start_time', 'alarm_result.end_time'), times))
            if self.fact_status('alarm_result') in {'success', 'degraded'}:
                values['alarm_result.query_status'] = '查询成功'
        segment = self.facts.get('segmentation_result')
        if segment:
            metrics = segment['metrics']
            typed = SegmentationFacts(metrics)
            for field_name, label in [('min_width', '最小'), ('max_width', '最大'), ('avg_width', '平均')]:
                if label in typed.widths: values['segmentation_result.' + field_name] = typed.widths[label].display
            values.update({'segmentation_result.' + key: value for key, value in SegmentationFacts(metrics).slots().items()})
            detected, pixels = metrics.get('detected'), metrics.get('crack_pixels')
            if (type(detected) is bool and isinstance(metrics.get('type'), str) and metrics.get('type') in
                    ({'普通裂缝', '危险裂缝'} if detected else {'无裂缝'})):
                values['segmentation_result.category'] = metrics['type']
            if type(detected) is bool:
                values['segmentation_result.detected'] = '已检出裂缝标记' if detected else '未检出裂缝标记'
            if type(pixels) is int and pixels >= 0 and type(detected) is bool and detected == (pixels > 0):
                width, height = metrics.get('image_width'), metrics.get('image_height')
                if not (type(width) is int and type(height) is int) or 0 <= pixels <= width * height:
                    values['segmentation_result.pixels'] = str(pixels)
            result_id = segment.get('result_id')
            if isinstance(result_id, str) and re.fullmatch(r'[a-f0-9]{32}', result_id):
                values['segmentation_result.result_id'] = result_id
        return values

    def validate_references(self, fact_refs, source_refs):
        if (not isinstance(fact_refs, list) or not isinstance(source_refs, list)
                or any(not isinstance(ref, str) or ref not in self.facts and ref not in self.values() for ref in fact_refs)
                or any(not isinstance(ref, str) or ref not in self.sources for ref in source_refs)):
            raise InconsistentAnswer('unknown evidence reference')

    def _available_facts(self):
        # One transient projection per read, not a cached second source of
        # truth. Avoid reparsing measurements/times for every descriptor.
        values = self.values()
        return {ref: (descriptor, values[ref]) for ref, descriptor in FACT_DESCRIPTORS.items()
                if ref in values and descriptor.domain in self.facts and
                self.fact_status(descriptor.domain) in {'success', 'degraded'}}

    def presentation_catalog(self):
        """One typed presentation directory, backed by the existing fact slots."""
        return {ref: {'domain': descriptor.domain, 'value_type': descriptor.value_type,
                      'label': descriptor.label, 'unit': descriptor.unit,
                      'rendered_by_server': descriptor.authoritative}
                for ref, (descriptor, _) in self._available_facts().items()}

    def resolve_fact(self, ref):
        if not isinstance(ref, str) or ref not in FACT_DESCRIPTORS:
            raise InconsistentAnswer('unknown fact field')
        fact = self._available_facts().get(ref)
        if fact is None: raise InconsistentAnswer('missing fact evidence')
        return fact

    def authoritative_fact_keys(self):
        return {ref for ref, fact in self.presentation_catalog().items() if fact['rendered_by_server']}

    def render_fact_request(self, ref):
        descriptor, value = self.resolve_fact(ref)
        if ref in FACT_LABELS:
            typed = SegmentationFacts(self.facts['segmentation_result']['metrics'])
            return typed.render_fact_request(ref)
        if descriptor.value_type == 'time': value += '（Asia/Shanghai）'
        elif descriptor.unit: value += descriptor.unit
        return descriptor.label + '：' + value

    def render_fact_requests(self, facts_to_show, comparisons, seen):
        if (not isinstance(facts_to_show, list) or len(facts_to_show) > 12
                or not isinstance(comparisons, list) or len(comparisons) > 6):
            raise InconsistentAnswer('invalid fact request')
        metrics = (self.facts.get('segmentation_result', {}).get('metrics')
                   if self.fact_status('segmentation_result') in {'success', 'degraded'} else None)
        typed = SegmentationFacts(metrics)
        rendered = []
        try:
            for ref in facts_to_show:
                text = self.render_fact_request(ref)  # Validate even duplicates.
                key = typed.request_key(ref)
                if key not in seen:
                    rendered.append(text)
                    seen.add(key)
            for request in comparisons:
                text = typed.render_comparison(request)
                key = typed.comparison_key(request)
                if key not in seen:
                    rendered.append(text)
                    seen.add(key)
        except InvalidMeasurement as error:
            raise InconsistentAnswer(str(error)) from error
        return rendered

    def _validate_category_claims(self, sentence, allow_business_values, *, alarm_record_wording=False):
        if _hypothetical(sentence): return
        claims = [*IMAGE_CATEGORY_CLAIM.finditer(sentence)]
        if not alarm_record_wording: claims.extend(IMAGE_ACTION_CLAIM.finditer(sentence))
        for claim in claims:
            prefix = sentence[:claim.start()]
            if claim.groupdict().get('subject') in {'裂缝类型', '裂缝类别', '裂缝分类'}:
                # A general taxonomy is not the current image classification.
                if not re.search(r'(?:本次|本轮|当前)\s*$', prefix) and not re.search(r'[:：]', claim[0]):
                    continue
            if re.search(r'(?:并非|不是|不代表|不能判断|无法判断)\s*$', prefix): continue
            if 'segmentation_result' not in self.facts:
                raise InconsistentAnswer('unexecuted perception')
            if claim['category'] != self.values().get('segmentation_result.category'):
                raise InconsistentAnswer('wrong category')
            if not allow_business_values: raise InconsistentAnswer('free text business value')
        for claim in ALARM_TYPE_CLAIM.finditer(sentence):
            if 'alarm_result' not in self.facts: raise InconsistentAnswer('false alarm completion')
            if claim[1] != self.values().get('alarm_result.type'):
                raise InconsistentAnswer('wrong alarm type')
            if not allow_business_values: raise InconsistentAnswer('free text business value')
        for claim in ALL_ALARM_CATEGORY_CLAIM.finditer(sentence):
            alarm = self.facts.get('alarm_result')
            if not alarm: raise InconsistentAnswer('false alarm completion')
            # A filter can guarantee a homogeneous set; an unfiltered partial
            # page cannot establish the categories of every matched record.
            if not alarm.get('total') or alarm.get('type') not in ALARM_TYPES or claim['category'] != TYPE_NAMES[alarm['type']]:
                raise InconsistentAnswer('wrong alarm type')
            if not allow_business_values: raise InconsistentAnswer('free text business value')

    def render_prose(self, text, source_refs=(), *, speaker=None, allow_business_values=True):
        if not isinstance(text, str) or len(text) > 6000 or re.search(r'[\ue000-\uf8ff]', text):
            raise InconsistentAnswer('invalid prose')
        values = self.values()
        # Hold typed values until all free-language assertions have been checked.
        held = {}
        def protect(value):
            if not allow_business_values:
                raise InconsistentAnswer('free text business value')
            key = '«' + chr(0xE000 + len(held)) + '»'; held[key] = value; return key
        def reference(match):
            key = match.group(1)
            if key not in values: raise InconsistentAnswer('unknown fact field')
            # A valid reference under a false label is still a false claim.
            prefix = match.string[max(0, match.start() - 20):match.start()]
            for label, expected in [('最小宽度', 'min_width'), ('最大宽度', 'max_width'), ('平均宽度', 'avg_width'),
                                    ('裂缝像素数量', 'pixels'), ('裂缝类型', 'category'), ('宽度范围', 'width_range_px')]:
                if re.search(re.escape(label) + QUALIFIER + '$', prefix) and key != 'segmentation_result.' + expected:
                    raise InconsistentAnswer('mislabelled fact reference')
            for label, expected in [('告警类型', 'alarm_result.type'), ('告警查询类型', 'alarm_result.type'),
                                    ('检测类别', 'segmentation_result.category'), ('图像检测类别', 'segmentation_result.category')]:
                if re.search(re.escape(label) + QUALIFIER + '$', prefix) and key != expected:
                    raise InconsistentAnswer('mislabelled fact reference')
            try:
                SegmentationFacts(self.facts.get('segmentation_result', {}).get('metrics')).verify_reference(prefix, values[key])
            except InvalidMeasurement as error:
                raise InconsistentAnswer(str(error)) from error
            if re.search(PAGE_COUNT_PREFIX, prefix) and key != 'alarm_result.returned_count':
                raise InconsistentAnswer('mislabelled page count reference')
            if re.search(r'告警总数' + QUALIFIER + '$', prefix) and key != 'alarm_result.total':
                raise InconsistentAnswer('mislabelled alarm total reference')
            suffix = match.string[match.end():match.end() + 5]
            if re.match(r'\s*(?:毫米|mm|米|厘米|处)', suffix, re.I) or (key.startswith('segmentation_result.') and re.match(r'\s*条', suffix)):
                raise InconsistentAnswer('wrong referenced unit')
            try:
                return protect(SegmentationFacts.bind_reference_unit(key, values[key], match.group(2)))
            except InvalidMeasurement as error:
                raise InconsistentAnswer(str(error)) from error
        try:
            text = SegmentationFacts(self.facts.get('segmentation_result', {}).get('metrics')).ground_ranges(text, protect, values)
        except InvalidMeasurement as error:
            raise InconsistentAnswer(str(error)) from error
        text = re.sub(r'\{\{([^{}]+)\}\}(?:\s*(px|像素|mm|毫米|cm|厘米|%|％|条|个像素|个))?', reference, text, flags=re.I)
        if '{{' in text or '}}' in text: raise InconsistentAnswer('malformed reference')
        segment = self.facts.get('segmentation_result', {}).get('metrics')
        try:
            text = SegmentationFacts(segment).ground(text, protect)
        except InvalidMeasurement as error:
            raise InconsistentAnswer(str(error)) from error
        num = r'[\d零〇一二两三四五六七八九十百千]+'
        # A quantity from a source quote is rendered separately, never silently
        # treated as a measurement of the current image or query.
        def alarm_count(match):
            alarm = self.facts.get('alarm_result')
            prefix = match.string[max(0, match.start() - 16):match.start()]
            expected = alarm.get('returned_count') if alarm and re.search(PAGE_COUNT_PREFIX, prefix) else alarm.get('total') if alarm else None
            if not alarm or _number(match.group(1)) != expected: raise InconsistentAnswer('wrong alarm total')
            kind = TYPE_NAMES.get(alarm.get('type'))
            if kind and (('危险' in match.group(2) and '危险' not in kind) or ('普通' in match.group(2) and '普通' not in kind)):
                raise InconsistentAnswer('wrong alarm type')
            return protect(str(expected)) + match.group(2)
        text = re.sub('(' + num + r')(\s*(?:条|起)\s*(?:(?:危险|普通)?裂缝|危险|普通)?告警)', alarm_count, text)
        text = re.sub(r'(?:告警总数|告警数量|告警共|告警有)\s*(?:为|是|[:：])?\s*(' + num + r')',
                      lambda m: self._total(m, protect), text)
        def page_count(match):
            alarm = self.facts.get('alarm_result')
            if not alarm or _number(match.group(2)) != alarm['returned_count']:
                raise InconsistentAnswer('wrong returned record count')
            return match.group(1) + protect(str(alarm['returned_count'])) + '条明细'
        text = re.sub(r'((?:返回|显示)(?:了)?\s*)(' + num + r')\s*条(?:明细|记录)', page_count, text)
        def pixel_count(match):
            if not segment or _number(match.group(1)) != segment.get('crack_pixels'):
                raise InconsistentAnswer('wrong pixel count')
            return '裂缝像素数量为' + protect(str(segment.get('crack_pixels')))
        text = re.sub(r'(?:裂缝像素数量|裂缝像素数)\s*(?:为|是|[:：])?\s*(' + num + r')(?:\s*(?:个)?像素)?', pixel_count, text)
        alarm = self.facts.get('alarm_result')
        for ident in re.findall(r'(?<![A-Za-z0-9_])ID\s*[:=：]\s*(\d+)', text, re.I):
            if not alarm or str(ident) not in {str(item['id']) for item in alarm['records']}:
                raise InconsistentAnswer('unknown alarm record')
            if not allow_business_values: raise InconsistentAnswer('free text business value')
        validate_dates = self.requires_business_evidence or bool(re.search(r'告警|报警', text))
        for date in re.findall(r'\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2}:\d{2})?', text):
            if not validate_dates: continue  # Ordinary conversation dates are not realtime query facts.
            alarm = self.facts.get('alarm_result')
            if not alarm or date not in {alarm['start_time'], alarm['end_time'], alarm['start_time'][:10], alarm['end_time'][:10]}:
                raise InconsistentAnswer('wrong query time')
            text = text.replace(date, protect(date))
        from datetime import datetime
        allowed_dates = set()
        if alarm:
            for key in ('start_time', 'end_time'):
                day = datetime.fromisoformat(alarm[key])
                allowed_dates.update({f'{day.year}年{day.month}月{day.day}日', f'{day.month}月{day.day}日'})
        for date in re.findall(r'(?:\d{4}年)?\d{1,2}月\d{1,2}日', text):
            if validate_dates and date not in allowed_dates: raise InconsistentAnswer('wrong localized query date')
            text = text.replace(date, protect(date))
        for sentence in re.split(r'[。！？；;，,\n]|但是|然而|不过|但', text):
            if not sentence.strip(): continue
            negative = _negative(sentence)
            hypothetical = _hypothetical(sentence)
            if re.search(r'(?:没有|未发现|未检索到|无).{0,10}告警(?:记录)?', sentence) and not re.search(r'不能(?:判断|说明)|无法(?:判断|确定)', sentence):
                if not alarm or alarm['total'] != 0: raise InconsistentAnswer('unsupported empty alarm claim')
            empty_knowledge = (re.search(r'(?:未找到|未检索到|没有找到).{0,12}(?:SOP|项目资料|知识库)', sentence, re.I)
                or re.fullmatch(r'(?:本次|本轮|当前)?(?:知识库(?:检索)?|项目资料|SOP)(?:没有|未找到|未检索到|无)(?:任何|相关)?(?:内容|资料|规范|结果)[。]?', sentence.strip(), re.I))
            if empty_knowledge and self.retrieval_state in {'NOT_SEARCHED', 'FAILED'}:
                raise InconsistentAnswer('retrieval failure or absence misreported as empty')
            if self.requires_business_evidence and re.search(r'(?:工程(?:危险|风险|安全)?等级|结构安全等级)\s*(?:为|是|达到|[:：])\s*(?:[\d一二三四五六七八九十IVXABCⅠⅡⅢⅣ]+|高|中|低|严重|安全)', sentence, re.I):
                raise InconsistentAnswer('unverified engineering grade')
            if re.search(r'无需处理|未达到.{0,8}(?:处理|危险|安全).{0,3}标准', sentence):
                raise InconsistentAnswer('unsupported engineering threshold')
            if speaker in {'knowledge_agent', 'general_agent'} and not negative and re.search(
                    r'(?:我|我们|本Agent)(?:已|已经|刚刚|重新)(?:完成|执行)?(?:查询|检测|分割).{0,10}(?:告警|图片|图像|裂缝)', sentence, re.I):
                raise InconsistentAnswer('wrong executing agent')
            if speaker == 'general_agent' and not negative and re.search(r'(?:已|已经)(?:调用|完成).{0,12}(?:SegMAN|分割)', sentence, re.I):
                raise InconsistentAnswer('wrong executing agent')
            completed_image_operation = re.search(
                r'(?:已|已经)(?:完成|执行)?(?:图像|图片|裂缝)?(?:检测|分割)|(?:检测|分割)(?:已|已经)?完成', sentence)
            claimed_crack_detection = re.search(r'(?:检测到|检测出|识别出).{0,6}裂缝', sentence)
            alarm_record_wording = (alarm and re.search(r'裂缝告警|裂缝报警', sentence)
                                    and not re.search(r'图像|图片|原图|分割', sentence))
            if not segment and not negative and not hypothetical and (completed_image_operation or (claimed_crack_detection and not alarm_record_wording)):
                raise InconsistentAnswer('unexecuted perception')
            if not alarm and not negative and not hypothetical and re.search(
                    r'(?:已|已经)(?:完成|执行)?(?:查询.{0,6}告警|告警查询)|(?:告警查询|查询告警)(?:已|已经)?完成', sentence):
                raise InconsistentAnswer('false alarm completion')
            if not negative and re.search(r'(?:已|已经)(?:自动)?(?:保存告警|写入告警|控制机器狗|下发巡检)', sentence):
                raise InconsistentAnswer('unexecuted write')
            if not negative and re.search(r'(?:全部|所有).{0,5}(?:完成|成功)', sentence):
                if any(status not in {'success', 'degraded'} for status in self.execution_status.values()):
                    raise InconsistentAnswer('false completion')
            if not negative and '告警查询成功' in sentence and self.fact_status('alarm_result') != 'success':
                raise InconsistentAnswer('false alarm completion')
            if self.requires_business_evidence and not negative and re.search(r'(?:换算|等于|相当于).{0,10}(?:毫米|厘米|mm\b)', sentence, re.I):
                raise InconsistentAnswer('uncalibrated conversion')
            if not negative and re.search(r'(?:检测出|识别出|存在|共有|共计)\s*[\d零一二两三四五六七八九十]+\s*个\s*裂缝|(?:裂缝位置|结构安全等级)\s*(?:为|是|[:：])', sentence):
                raise InconsistentAnswer('unmeasured image property')
            if not negative and re.search(r'(?:本次|当前|图中|该图|这张图|检测结果).{0,15}(?:位于|分布在|可见)|结构安全可靠|不存在安全隐患|(?:我|模型)(?:已|已经)?(?:观察|看到|看见)', sentence):
                raise InconsistentAnswer('unsupported visual or structural observation')
            self._validate_category_claims(sentence, allow_business_values, alarm_record_wording=alarm_record_wording)
            if not negative and re.search(r'(?:已|已经)(?:查阅|检索|找到|核实).{0,12}(?:SOP|项目资料|知识库)', sentence) and not source_refs:
                raise InconsistentAnswer('unverified retrieval')
        # Quantities left outside named fields are not licensed by the mere
        # presence of an evidence ID. General prose and list numbers remain free.
        if re.search(r'(?:document_id|chunk_id|attachment_id|result_id|overlay_id)\s*[:=：]|[a-f0-9]{32}|\[(?:S|source_)\w+\]', text, re.I):
            raise InconsistentAnswer('free-form source or result identity')
        if self.requires_business_evidence and re.search(num + r'\s*(?:px\b|像素|毫米|mm\b|厘米|cm\b|条|处|米|%)', text, re.I):
            raise InconsistentAnswer('unbound business quantity')
        if re.search(r'(?:裂缝像素数量|宽度|告警总数).{0,3}(?:为|是|达)\s*' + num, text):
            raise InconsistentAnswer('unbound business field')
        for token, value in held.items(): text = text.replace(token, value)
        # Provenance/approval checks never bypass any numeric, execution or safety
        # checks above. Keep the public fallback code stable; details are internal.
        try:
            validate_policy_claim(text, source_refs, self.sources)
        except PolicyValidationError as error:
            failure = InconsistentAnswer('unsupported project requirement')
            failure.policy_reason = error.policy_reason
            raise failure from error
        return text.strip()

    def _total(self, match, protect):
        alarm = self.facts.get('alarm_result')
        if not alarm or _number(match.group(1)) != alarm['total']: raise InconsistentAnswer('wrong total')
        return '告警总数为' + protect(str(alarm['total']))
