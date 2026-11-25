"""Deterministic knowledge attribution, separate from business fact validation.

Classification never grants permission: draft/formal claims still need audited
references and proposition support. Only bounded low-risk draft equivalence
is permitted; formal requirements retain literal support.
"""
import re
import unicodedata
from .draft_advice import draft_supports
from enum import Enum


class PolicyClaimType(str, Enum):
    GENERAL_ADVICE = 'GENERAL_ADVICE'
    DRAFT_REFERENCE = 'DRAFT_REFERENCE'
    APPROVED_REQUIREMENT = 'APPROVED_REQUIREMENT'


class PolicyValidationError(ValueError):
    def __init__(self, reason, claim_type):
        super().__init__('unsupported project requirement')
        self.policy_reason = reason
        self.claim_type = claim_type.value


_DOC = r'(?:SOP|项目中(?:规定|要求)|项目[\u4e00-\u9fff]{0,12}?(?:规范|规定|要求|规程|标准|制度|文档|资料)|巡检(?:规程|规范|手册)|(?:裂缝)?识别(?:与告警结果)?说明|告警说明|规程)'
_RISK = r'(?:封桥|加固|停用|封闭现场|封闭桥梁|封闭桥面|封闭道路|表面修补|裂缝修补|注浆|灌浆|继续施工)'
_DRAFT_CUE = r'(?:参考|参照|依据|根据|结合|基于|作为)?(?:本轮|当前|上述)?(?:草案|未批准|待审批|未审批)(?:资料|文档|来源)?(?:参考|建议)?'
_GENERIC_REFERENCE = r'(?:根据|依据|参考|参照|结合|基于)(?:本轮|当前|上述|所给|检索到的)?(?:资料|文档|来源|知识库内容|知识库资料)'
_DOMAIN = r'裂缝|结构|桥梁|工程|告警|巡检|原图|图像|人工复核|现场|施工|复测|宽度|像素|分割'
# Normalize Unicode and whitespace, without weakening semantic qualifiers. Semantic
# punctuation, negation, conditions, units and numbers are NOT deleted.
def _normal(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', text)).strip('。.;； \t\n')


def _sentences(text):
    # Commas stay inside the attribution's scope: "根据SOP，建议..." is one claim.
    return [part.strip() for part in re.split(r'[。！？；;\n]+', text) if part.strip()]


def _consultation(text):
    """Recognize prospective consultation, not assertions about a rule's content.

    The grammar binds an object (project policy/professional assessment) to an
    evaluative predicate. Specific sections, thresholds, actual approval claims
    and substantive measures cannot be swallowed as arbitrary wildcard tails.
    """
    value = _normal(text)
    if re.search(r'第[\d一二三四五六七八九十.]+[节条章]|\d|必须|强制|规定|已取得|已获取|已批准|已生效', value):
        return False
    object_part = r'(?:(?:实际|具体)?项目要求|项目规范|专业评估|现场情况|实际情况)'
    objects = object_part + r'(?:(?:及|与|和|、)' + object_part + r')*'
    evaluation = r'(?:(?:进行|开展)?(?:专业)?评估|确定后续(?:处理)?措施|判断是否需(?:要)?(?:复检|记录)|核实适用要求)'
    if re.fullmatch(r'(?:一般)?(?:建议|可|可以)?(?:结合|参考|参照)' + objects + evaluation, value):
        return True
    policy = r'(?:未来核实的|经核实的|核实后的|已核实的|经批准的|正式批准的|正式审批的|正式的|正式)?(?:正式)?(?:SOP|项目规范)'
    return bool(re.fullmatch(
        r'(?:实际|具体)操作(?:应|需)(?:以' + policy + r'为准|结合' + policy + r')', value, re.I))


def _status_clause(text):
    return bool(re.fullmatch(r'(?:当前|本轮|本次)(?:文档|资料|来源)(?:为|是|仅为|均为)(?:草案|未批准资料|未审批资料|待审批资料)', _normal(text)))


def _uncertainty_clause(text):
    value = _normal(text)
    target = r'(?:项目资料|项目文档|项目规范|(?:正式)?(?:项目)?SOP)'
    return bool(re.fullmatch(target + r'(?:尚未核实|未能核实|无法确认|未批准|未正式批准)', value, re.I)
                or re.fullmatch(r'(?:本轮|本次|当前)?(?:未能|尚未|无法|未)(?:核实|确认|获取)' + target, value, re.I))


def _authority_disclaimer(text):
    return bool(re.fullmatch(
        r'(?:(?:这些|上述|相关|本轮|当前)?(?:建议|资料|内容|文档))?'
        r'(?:不构成|不代表|不等于|不能视为|不得视为)'
        r'(?:(?:正式|已批准|经批准)(?:的)?)?(?:项目)?(?:正式)?(?:规定|规范|要求|SOP)',
        _normal(text), re.I))


def _has_attribution(text):
    value = _normal(text)
    return bool(re.search(r'(?:参考|参照|根据|依据|按照|结合|来源[为是:：]).{0,30}' + _DOC, value, re.I)
                or re.search(_DOC + r'[^，,。；;]*(?:规定|要求|建议|明确|指出|第\d+(?:\.\d+)*[节条章])', value, re.I)
                or re.search(r'项目(?:中)?(?:规定|要求)(?=(?:必须|应|需|立即|人工|核查|复核|保留|记录|停止|完成|安排|对))', value)
                or re.search(_GENERIC_REFERENCE, value)
                or re.search(_DRAFT_CUE, value))


def _advisory_context(text):
    """Only non-substantive consultation/status clauses may compose freely.

    Ordinary attribution such as '根据SOP' is deliberately not eligible, so
    splitting at a comma cannot detach it from an unsupported measure.
    """
    parts = [p for p in re.split(r'[，,]', text) if p.strip()]
    has_status = any(_status_clause(p) for p in parts)
    # Approval metadata supports a status statement, never an appended action.
    if has_status and not all(_status_clause(p) or _uncertainty_clause(p) or _authority_disclaimer(p) or _consultation(p) for p in parts):
        return None
    for part in parts:
        if _status_clause(part) or _uncertainty_clause(part) or _consultation(part) or _authority_disclaimer(part):
            continue
        if _has_attribution(part) or re.search(_DOC, _normal(part), re.I):
            return None
    return PolicyClaimType.DRAFT_REFERENCE if has_status else PolicyClaimType.GENERAL_ADVICE


def _high_risk(text):
    for sentence in _sentences(text):
        value = _normal(sentence)
        if not re.search(_RISK, value):
            continue
        value = _payload(sentence)
        # Only whole prospective assessment/prohibition forms avoid demanding
        # an executed high-risk measure. A document attribution is handled below.
        if re.fullmatch(r'(?:建议|可|可以)?(?:交由|由)?(?:专业人员)?(?:评估|判断|核实|确认)是否(?:需|需要)?' + _RISK, value):
            continue
        if re.fullmatch(r'(?:模型(?:自身)?|系统|人员)?(?:未经(?:专业)?评估|未获授权)?(?:不得|不能|不要|禁止)(?:自行|直接|擅自)?' + _RISK, value):
            continue
        return True
    return False


def _specific_limit(text):
    number = r'(?:\d+(?:\.\d+)?|[零一二两三四五六七八九十]+)'
    measurement = bool(re.search(number + r'(?:mm|毫米|cm|厘米|米|px|像素|%)', text, re.I))
    engineering = bool(re.search(r'阈值|标准|安全|危险|工程|结构|加固|停用|封桥|需要处理|无需处理', text))
    comparison = bool(re.search(r'超过|低于|达到|至少|至多|以内|阈值|标准', text))
    deadline = bool(re.search(number + r'(?:小时|分钟|天)(?:内|后|以内|之内).{0,10}(?:完成|复核|处置|处理)', text))
    staffing = bool(re.search(r'(?:至少|至多|必须|需|应)' + number + r'人.{0,8}(?:复核|处置|处理)', text))
    return measurement and engineering and comparison or deadline or staffing


def _classify_unit(text):
    value = _normal(text)
    if not value:
        return PolicyClaimType.GENERAL_ADVICE
    doc = bool(re.search(_DOC, value, re.I))
    domain = bool(re.search(_DOMAIN, value))
    mandatory = bool(re.search(r'必须|强制|(?<!对)应当|应立即|需立即|需要立即|(?:无需|不必|不需要|跳过).{0,5}(?:人工复核|复核|处理)', value))
    physical_repair = bool(re.search(r'(?:维修|修复)(?:桥梁|结构|建筑|裂缝|工程|构件)|(?:桥梁|结构|建筑|裂缝|工程|构件).{0,6}(?:维修|修复)', value))
    if _high_risk(text) or physical_repair or mandatory and (doc or domain) or _specific_limit(value):
        return PolicyClaimType.APPROVED_REQUIREMENT
    # A nominal presentation label makes no substantive policy assertion.
    if re.fullmatch(r'(?:草案参考|未批准资料参考)(?:建议|说明)?', value):
        return PolicyClaimType.GENERAL_ADVICE
    advisory = _advisory_context(text)
    if advisory is not None:
        return advisory
    if doc and not re.search(r'未|尚未|未经', value) and re.search(r'(?:已|已经|经|正式)(?:获得?|得到|通过)?(?:正式)?(?:批准|审批|审核)|(?:已|已经|正式)(?:生效|实施|执行)', value):
        return PolicyClaimType.APPROVED_REQUIREMENT
    authority_view = re.sub(r'尚未正式批准|未经批准|尚未批准|未批准|未审批|待审批|未获批准', '草案', value)
    formal = bool(re.search(r'(?:正式|已批准|经批准|已生效|正式生效).{0,20}' + _DOC, authority_view, re.I)
                  or re.search(_DOC + r'[^，,。；;]*(?:规定|要求|已批准|正式|生效|强制)', authority_view, re.I))
    if formal or re.search(r'项目(?:中)?(?:规定|要求)(?=(?:必须|应|需|立即|人工|核查|复核|保留|记录|停止|完成|安排|对))', authority_view):
        return PolicyClaimType.APPROVED_REQUIREMENT
    if _has_attribution(text):
        return (PolicyClaimType.DRAFT_REFERENCE if re.search(r'草案|未批准|待审批|未审批|尚未批准|未经批准', value)
                else PolicyClaimType.APPROVED_REQUIREMENT)
    return PolicyClaimType.GENERAL_ADVICE


def classify_policy_claim(text):
    """The most demanding sentence wins; draft words cannot cover another claim."""
    levels = [_classify_unit(unit) for unit in _sentences(text)]
    ranking = {PolicyClaimType.GENERAL_ADVICE: 0, PolicyClaimType.DRAFT_REFERENCE: 1,
               PolicyClaimType.APPROVED_REQUIREMENT: 2}
    return max(levels, key=ranking.get) if levels else PolicyClaimType.GENERAL_ADVICE


# An attribution label is consumed only at the start of a proposition. The
# entire substantive tail remains intact, including conditions and prohibitions.
_ATTRIBUTION = re.compile(
    r'^(?:(?:参考|参照|根据|依据|按照|结合|基于|作为)\s*)?'
    r'(?P<label>[^，,:：。；;]{0,40}?' + r'(?:' + _DOC + r'|资料|文档|来源|草案资料|草案文档|草案参考|草案|未批准资料|未审批资料|待审批资料)' + r'(?:草案|未批准资料|待审批资料)?'
    r'(?:第?\s*\d+(?:\.\d+)*\s*[节条章]?)?)'
    r'(?:(?:中|所)(?:规定|要求|建议|指出))?(?:规定|要求|建议|指出)?\s*[，,:：]?\s*', re.I)

_SCOPE = re.compile(r'时|前|后|先|再|除|限于|适用|危险裂缝|普通裂缝|无裂缝|高风险|低风险|温度|湿度|荷载|受力|经.{0,8}(?:授权|许可)|不|未|无|禁止|避免|防止|如果|除非|仅|只在|若|当.+时|是否|前提|条件|例外|错误|示例|例如|比如|可能|假设|\d+(?:\.\d+)?(?:小时|分钟|天|mm|毫米|px|像素|米|%|人)|\d{4}年')


def _payload(text):
    value = _normal(text)
    match = _ATTRIBUTION.match(value)
    if match:
        value = value[match.end():]
    # Removing weak advice does not strengthen the source. Do not remove
    # "优先", negation, obligations, quantities, conditions or actions.
    value = re.sub(r'^(?:一般建议|建议|可以|可)', '', value)
    return value.strip('，,:：。.;；“”"')


def _supported(payload, source):
    if len(payload) < 4:
        return False
    content = _normal(source.get('content', ''))
    # Scope outside a quote cannot be silently discarded. This intentionally
    # rejects many multi-proposition chunks until audited claim_ids exist.
    start = content.find(payload)
    while start >= 0:
        prefix, suffix = content[:start], content[start + len(payload):]
        remainder = re.split(r'[。！？；;]', suffix, maxsplit=1)[0]
        if not _SCOPE.search(prefix) and not _SCOPE.search(suffix) and not remainder.strip('。.;；“”"'):
            return True
        start = content.find(payload, start + 1)
    return False


def _document_matches(text, source):
    match = _ATTRIBUTION.match(_normal(text))
    if not match:
        return False
    label = re.sub(r'^(?:本轮|当前|上述|所给|检索到的)', '', match['label'])
    if re.fullmatch(r'(?:本轮|当前|上述)?(?:草案|未批准|未审批|待审批)(?:资料|文档|来源|参考)?', label):
        return True  # A generic draft label still requires status and literal content support.
    label = re.sub(r'第?\d+(?:\.\d+)*[节条章]?', '', label)
    label = re.sub(r'尚未正式批准|未经批准|尚未批准|未批准|未审批|待审批|已批准|经批准|正式|草案|的', '', label)
    title = _normal(source.get('title', ''))
    aliases = {title, '项目资料', '项目文档', '资料', '文档', '来源'}
    sop = source.get('doc_type') == 'sop' or 'SOP' in title.upper()
    if sop:
        aliases.update({'SOP', '项目SOP'})
        if '巡检' in title:
            aliases.add('巡检SOP')
    if sop or re.search(r'规范|规程|制度|标准', title):
        aliases.update({'项目规范','项目规定','项目要求','项目规程','项目标准','项目制度','规程'})
    if title == '机器狗裂缝巡检标准操作流程(SOP)':
        aliases.add('机器狗巡检SOP')
    if title == 'weather裂缝识别与告警结果说明':
        aliases.update({'识别说明','裂缝识别说明','裂缝识别与告警说明','告警说明'})
    return label.upper() in {alias.upper() for alias in aliases}


def _section_matches(text, source):
    numbers = re.findall(r'第\s*(\d+(?:\.\d+)*)\s*[节条章]', _normal(text))
    return all(re.search(r'(?<![\d.])' + re.escape(n) + r'(?![\d.])', source.get('section', '')) for n in numbers)


def validate_policy_claim(text, source_refs, verified_sources, *, claim_type=None):
    """Validate attribution against server-audited sources, never self-attestation.

    GENERAL_ADVICE does not assert a document's substantive content. Explicit
    draft/formal attribution always requires support; a reference alone grants
    nothing. Draft equivalence is bounded action/object matching, not general
    semantic entailment; formal requirements never use that route.
    """
    level = classify_policy_claim(text)
    if claim_type is not None and claim_type != level:
        raise PolicyValidationError('classification_mismatch', level)
    if not isinstance(source_refs, (list, tuple)) or not isinstance(verified_sources, dict):
        raise PolicyValidationError('invalid_references', level)
    if any(not isinstance(ref, str) or ref not in verified_sources for ref in source_refs):
        raise PolicyValidationError('unknown_source_ref', level)
    if level == PolicyClaimType.GENERAL_ADVICE:
        return level
    if not source_refs:
        raise PolicyValidationError('missing_source_refs', level)
    from .answer_evidence import approved
    selected = [verified_sources[ref] for ref in source_refs]
    # A field may contain separate draft and formal statements; approval for
    # one does not license another. Validate each statement at its own level.
    draft_scope = None
    for unit in _sentences(text):
        unit_level = classify_policy_claim(unit)
        if unit_level == PolicyClaimType.GENERAL_ADVICE:
            if (draft_scope and not re.match(r'^一般(?:性)?建议[：:,，]?', unit)
                    and not (_consultation(unit) or _uncertainty_clause(unit) or _authority_disclaimer(unit))):
                unit = draft_scope + '，' + unit
                unit_level = PolicyClaimType.DRAFT_REFERENCE
            else:
                continue
        if unit_level == PolicyClaimType.DRAFT_REFERENCE:
            attribution = _ATTRIBUTION.match(_normal(unit))
            if attribution:
                draft_scope = attribution.group(0).rstrip('，,:：')
            eligible = [s for s in selected if not approved(s)]
            if not eligible:
                raise PolicyValidationError('draft_status_mismatch', level)
            if _advisory_context(unit) == PolicyClaimType.DRAFT_REFERENCE:
                if len(eligible) != len(selected):
                    raise PolicyValidationError('draft_status_mismatch', level)
                continue  # Status-only statements bind to audited approval metadata.
        else:
            eligible = [s for s in selected if approved(s)]
            if not eligible:
                raise PolicyValidationError('approved_source_required', level)
        payload = _payload(unit)
        if not any(_document_matches(unit, s) and _section_matches(unit, s) and (_supported(payload, s) or (unit_level == PolicyClaimType.DRAFT_REFERENCE
                    and draft_supports(payload, s.get('content', '')))) for s in eligible):
            raise PolicyValidationError('content_not_supported', level)
    return level
