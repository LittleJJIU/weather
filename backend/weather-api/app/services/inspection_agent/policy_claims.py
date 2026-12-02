"""Core provenance/approval guards; ordinary RAG advice is not semantically judged.

Only concrete requirements, thresholds, deadlines and engineering instructions
need approved textual support. Knowledge interpretation belongs to the LLM.
"""
import re
import unicodedata


class PolicyValidationError(ValueError):
    def __init__(self, reason):
        super().__init__('unsupported project requirement')
        self.policy_reason = reason


_DOC = r'(?:SOP|项目中(?:规定|要求)|项目[\u4e00-\u9fff]{0,12}?(?:规范|规定|要求|规程|标准|制度|文档|资料)|巡检(?:规程|规范|手册)|(?:裂缝)?识别(?:与告警结果)?说明|告警说明|规程)'


_RISK = r'(?:封桥|加固|停用|封闭现场|封闭桥梁|封闭桥面|封闭道路|表面修补|裂缝修补|注浆|灌浆|继续施工)'


_DOMAIN = r'裂缝|结构|桥梁|工程|告警|巡检|原图|图像|人工复核|现场|施工|复测|宽度|像素|分割'


def _normal(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', text)).strip('。.;； \t\n')


def _sentences(text):
    # Commas stay inside the attribution's scope: "根据SOP，建议..." is one claim.
    return [part.strip() for part in re.split(r'[。！？；;\n]+', text) if part.strip()]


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
    deadline = deadline or bool(re.search(number + r'(?:小时|分钟|天)(?:完成|进行|安排)(?:复核|处置|处理|上报)', text))
    threshold = bool(re.search(r'(?:宽度|裂缝).{0,8}(?:超过|大于|低于|小于|达到)' + number
                              + r'(?:mm|毫米|cm|厘米|米|px|像素).{0,8}(?:应|需|必须|则|就|处理|复核)', text, re.I))
    return measurement and engineering and comparison or deadline or staffing or threshold


_ATTRIBUTION = re.compile(
    r'^(?:(?:参考|参照|根据|依据|按照|结合|基于|作为)\s*)?'
    r'(?P<label>[^，,:：。；;]{0,40}?' + r'(?:' + _DOC + r'|知识库(?:资料|内容)?|资料|文档|来源|草案资料|草案文档|草案参考|草案|未批准资料|未审批资料|待审批资料)' + r'(?:草案|未批准资料|待审批资料)?'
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
    label = re.sub(r'^(?:本轮|当前|上述|所给|检索到的|该|这份)', '', match['label'])
    if re.fullmatch(r'(?:本轮|当前|上述)?(?:草案|未批准|未审批|待审批)(?:资料|文档|来源|参考)?', label):
        return True  # Generic labels bind only to the audited source_refs.
    label = label.replace('《', '').replace('》', '')
    label = re.sub(r'第?\d+(?:\.\d+)*[节条章]?', '', label)
    label = re.sub(r'尚未正式批准|未经批准|尚未批准|未批准|未审批|待审批|已批准|经批准|正式|草案|的', '', label)
    title = _normal(source.get('title', ''))
    aliases = {title, '项目资料', '项目文档', '资料', '真实资料', '检索资料', '文档', '来源', '知识库', '知识库资料', '知识库内容'}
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


def _requires_support(text):
    """Hard requirements only; do not classify every ordinary suggestion."""
    value = _normal(text)
    if (_high_risk(value) or _specific_limit(value)
            or re.search(r'(?:维修|修复)(?:桥梁|结构|建筑|裂缝|工程|构件)|(?:桥梁|结构|建筑|裂缝|工程|构件).{0,6}(?:维修|修复)', value)
            or (re.search(r'(?:必须|应立即|需立即|需要立即).{0,4}(?:维修|修复|加固|封桥|停用)', value)
                and re.search(_DOMAIN, value))):
        return True
    return bool(re.search(r'必须|强制', value) and (
        re.search(r'正式|已批准|已生效|本项目|项目(?:中)?(?:明确)?(?:规定|要求)', value)
        or re.search(_DOC + r'[^，,。；;]*(?:规定|要求)[^，,。；;]*(?:必须|强制)', value, re.I)))


def _approval_claim(text):
    value = re.sub(r'(?:尚未|未经|未)(?:正式)?(?:批准|审批|审核|生效)|待审批|尚未核实|未能核实|无法确认',
                   '待核实', _normal(text))
    subject = '(?:' + _DOC + r'|(?:当前|本轮|本次)(?:文档|资料|来源))'
    explicit = re.search(subject + r'[^，,。；;]{0,24}(?:(?:已|已经|正式)(?:获|获得|通过)?(?:正式)?(?:批准|审批|审核|生效)|已获批)', value, re.I)
    references = re.finditer(r'(?:根据|依据|按照)[^，,。；;]{0,30}(?:已批准|经批准|已生效|正式)[^，,。；;]{0,20}' + _DOC, value, re.I)
    return bool(explicit or re.search(_DOC + r'(?:是|为|属于)(?:正式|已生效)(?:的)?(?:规范|SOP|项目要求)', value, re.I)
                or re.match(r'^《?(?:正式|已批准|已生效)(?:的)?' + _DOC, value, re.I)
                or any(not re.search(r'待核实|草案', m[0]) for m in references))


def _citations(text):
    value = _normal(text)
    offsets = [m.start() for m in re.finditer(r'参考|参照|根据|依据|按照|来源[为是:：]', value)]
    if (re.match(r'^(?:SOP|巡检|草案参考|《)', value, re.I)
            or _approval_claim(value) or _requires_support(value)):
        if not re.search(r'尚未核实|未能核实|无法确认|未批准|未正式批准', value):
            offsets.insert(0, 0)
    offsets.extend(m.start(1) for m in re.finditer(
        r'(?:^|[，,（(])([^，,（(）)]*(?:SOP|巡检规程|识别说明)[^，,（(）)]*第\d+(?:\.\d+)*[节条章])', value, re.I))
    offsets.extend(m.start() for m in re.finditer(r'[^，,]+', value) if _approval_claim(m[0]))
    offsets = sorted(set(offsets))
    for index, start in enumerate(offsets):
        fragment = value[start:offsets[index + 1] if index + 1 < len(offsets) else len(value)]
        match = _ATTRIBUTION.match(fragment)
        if match:
            label = match['label']
            prospective = re.search(r'建议|可以|可|请|如需|未来|后续', value[:start])
            generic_lookup = re.fullmatch(r'(?:正式|经核实的)?(?:SOP|标准操作流程\(SOP\)?|项目要求|项目规范)', label, re.I)
            if prospective and generic_lookup and re.match(r'参考|参照', fragment) and not list(_chapter_numbers(fragment)):
                continue  # A suggestion to consult generic rules is not a retrieved citation.
            yield fragment


def _chapter_numbers(text):
    for group in re.findall(r'第\s*(\d+(?:\.\d+)*(?:[、,，和及]+\d+(?:\.\d+)*)*)\s*[节条章]', text):
        yield from re.findall(r'\d+(?:\.\d+)*', group)


def _chapter_in(chapter, source):
    return bool(re.search(r'(?<![\d.])' + re.escape(chapter) + r'(?![\d.])', source.get('section', '')))


def validate_policy_claim(text, source_refs, verified_sources):
    """Validate source identity/status and concrete requirements, not advice prose."""
    if not isinstance(source_refs, (list, tuple)) or not isinstance(verified_sources, dict):
        raise PolicyValidationError('invalid_references')
    if any(not isinstance(ref, str) or ref not in verified_sources for ref in source_refs):
        raise PolicyValidationError('unknown_source_ref')
    from .answer_evidence import approved
    selected = [verified_sources[ref] for ref in source_refs]
    for unit in _sentences(text):
        strict = _requires_support(unit)
        approval = _approval_claim(unit)
        citations = list(_citations(unit))
        if (strict or approval or citations) and not selected:
            raise PolicyValidationError('missing_source_refs')
        cited = []
        for citation in citations:
            candidates = [s for s in selected if _document_matches(citation, s)]
            if not candidates:
                raise PolicyValidationError('unknown_document')
            chapters = list(_chapter_numbers(citation))
            for chapter in chapters:
                if not any(_chapter_in(chapter, source) for source in candidates):
                    raise PolicyValidationError('unknown_section')
            label = _ATTRIBUTION.match(citation)['label']
            groups = [[source for source in candidates if _chapter_in(chapter, source)] for chapter in chapters] or [candidates]
            if re.search(r'草案|未批准|未审批|待审批', label) and not all(any(not approved(source) for source in group) for group in groups):
                raise PolicyValidationError('draft_status_mismatch')
            if (_approval_claim(citation) or _approval_claim('根据' + label)) and not all(any(approved(source) for source in group) for group in groups):
                raise PolicyValidationError('approved_source_required')
            cited.extend(source for source in candidates if not chapters or any(_chapter_in(chapter, source) for chapter in chapters))
        # Bare chapter claims are source assertions too, even without a label.
        for chapter in _chapter_numbers(_normal(unit)):
            if not any(re.search(r'(?<![\d.])' + re.escape(chapter) + r'(?![\d.])', s.get('section', '')) for s in selected):
                raise PolicyValidationError('unknown_section')
        if re.search(r'(?:当前|本轮|本次)(?:文档|资料|来源)(?:为|是|仅为|均为)(?:草案|未批准)', _normal(unit)):
            if not selected or not all(not approved(s) for s in selected):
                raise PolicyValidationError('draft_status_mismatch')
        evidence = cited or selected
        if approval and not ((all(approved(s) for s in evidence) if not citations else any(approved(s) for s in evidence))):
            raise PolicyValidationError('approved_source_required')
        if strict:
            approved_sources = [s for s in evidence if approved(s)]
            if not approved_sources:
                raise PolicyValidationError('approved_source_required')
            chapters = list(_chapter_numbers(_normal(unit)))
            if not any(all(_chapter_in(chapter, source) for chapter in chapters)
                       and _supported(_payload(unit), source) for source in approved_sources):
                raise PolicyValidationError('content_not_supported')
