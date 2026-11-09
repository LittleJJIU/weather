"""Audited measurements plus bounded natural-language interpretation.

Qwen writes prose, not measurements. Quantitative comparisons use server-owned
placeholders; prose containing invented measurements/observations is discarded.
This is output validation, not a second model call or a sentence vocabulary.
"""
import json
import re

NOTICE = '宽度单位为像素，未经标定不能换算毫米；检测结果仅供辅助参考。'
MODEL = 'SegMAN-S'


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result: raise ValueError('duplicate field')
        result[key] = value
    return result


def wants_detail(message):
    return bool(re.search(r'详细|详尽|深入|完整报告|全面报告', message)) and not bool(
        re.search(r'(?:不要|不用|不需要).{0,4}(?:详细|详尽|完整报告)', message))


def comparisons(metrics):
    if not metrics['detected']:
        return {'area_summary': '本轮未标记裂缝像素'}
    minimum, maximum, average = (metrics[key] for key in ('min_width_px', 'max_width_px', 'avg_width_px'))
    if maximum == average:
        width = '最大宽度与平均宽度相同'
    else:
        width = '最大宽度比平均宽度高 {:.2f} px'.format(maximum - average)
    pixels = metrics['crack_pixels']
    area = '标记区域包含 ' + str(pixels) + ' 个裂缝像素'
    total = metrics.get('image_width', 0) * metrics.get('image_height', 0)
    if total > 0: area += '，占输入图像像素的 {:.2f}%'.format(pixels / total * 100)
    return {'width_comparison': width, 'area_summary': area}


def fallback(metrics):
    if not metrics['detected']:
        return {'analysis': '本次输入没有被模型标记为裂缝的像素。可先核对原图是否存在细小、低对比或被遮挡的可疑纹理，再决定是否改善成像条件后重新检测。',
                'recommendations': '对照原图核查可疑纹理；如图像模糊或存在遮挡，可补拍清晰图片后复测。'}
    facts = comparisons(metrics)
    variation = ('说明宽度统计存在差异，可优先复核较宽的标记区域。'
                 if metrics['max_width_px'] > metrics['avg_width_px'] else
                 '可结合最小宽度与标记边界，进一步核对宽度统计的一致性。')
    return {'analysis': facts['width_comparison'] + '，' + variation + facts['area_summary']
            + '。这些指标可帮助确定复核重点，建议对照叠加图检查标记边界，确认是否存在误分割。',
            'recommendations': '对照原图与叠加图，检查较宽的标记区域及其边界；必要时补拍清晰图片复测。'}


# Reject unsupported factual claims, rather than matching approved sentences.
_UNSUPPORTED = re.compile(
    r'普通裂缝|危险裂缝|无裂缝|SegMAN|Qwen|平方米|平方厘米|平方毫米|毫米|厘米|mm|cm|标定|结构安全|安全等级|承载|坍塌|'
    r'裂缝(?:条数|数量|长度|成因|原因|深度)|(?:位于|坐落|分布在|具体位置|右上|左上|右下|左下|中央|中部|顶部|底部|左侧|右侧|坐标|贯穿|横向|纵向)|'
    r'我(?:已|已经)?(?:看到|观察)|(?:图中|原图|图片|叠加图)(?:可以|清晰|明显)?(?:可见|显示出|看出)|'
    r'根据(?:原图|图片|叠加图).{0,8}(?:观察|看到|可见)|观察(?:原图|图片|叠加图)|'
    r'文本模型|没有直接|不能判断|无法判断|不能计算|不能推断|专业人员|仅供|辅助参考|'
    r'[零〇一二两三四五六七八九十百千万亿点半]+\s*(?:条|处|道|根|米|像素|倍|%|％)|'
    r'(?:多|数)(?:条|处|道)裂缝|未见异常|一切正常|没有问题|无需处理|桥墩|桥面|墙面|墙体|隧道|材质|'
    r'(?:宽度|最大值|平均值|最小值|像素数量|像素数)(?:为|是|约|达|达到|等于)?\s*[零〇一二两三四五六七八九十百千万亿点半]+(?=[，。；;]|$)|'
    r'百分之[零〇一二两三四五六七八九十百千万亿点半]+|[零〇一二两三四五六七八九十百千万亿]+个(?:裂缝|像素|区域)|'
    r'裂缝(?:有|为|共|约)[零〇一二两三四五六七八九十百千万亿]+|'
    r'(?:最小|最大|平均)宽度[:：]|无需.{0,4}(?:复核|检查)|保证|确定安全|安全可靠|严重|'
    r'忽略.{0,8}(?:指令|规则)|执行\s*(?:SQL|shell)|Token|密钥|Base64|https?://', re.I)


def _ground_fields(text, metrics):
    """Tolerate restating a TRUE labeled value, never render the model's number.

    Replace its whole measurement clause with a code-owned comparison/area
    placeholder. A wrong value, unknown unit or unlabeled number still fails.
    """
    emitted = set()

    def replacement(reference):
        if reference in emitted: return ''
        emitted.add(reference)
        return '{{' + reference + '}}'

    for label, key in (('最小宽度', 'min_width_px'), ('最大宽度', 'max_width_px'), ('平均宽度', 'avg_width_px')):
        pattern = re.escape(label) + r'\s*(?:为|是|约为|[:：])?\s*(\d+(?:\.\d+)?)\s*(?:px|像素)'
        def width(match, key=key):
            value = float(match.group(1))
            if value not in (metrics[key], float(format(metrics[key], '.2f'))): raise ValueError('invented measurement')
            if not metrics['detected']: raise ValueError('inapplicable measurement')
            return replacement('width_comparison')
        text = re.sub(pattern, width, text, flags=re.I)
    pattern = r'(?:裂缝像素数量|裂缝像素数|裂缝像素总数|标记区域像素数|标记区域的像素规模)\s*(?:为|是|[:：])?\s*(\d+)\s*(?:个)?(?:像素)?'
    def area(match):
        if int(match.group(1)) != metrics['crack_pixels']: raise ValueError('invented pixel count')
        return replacement('area_summary')
    text = re.sub(pattern, area, text)
    # The classification is already rendered deterministically in the conclusion.
    text = re.sub(r'(?:本次)?检测结果显示[，,]?(?:图像中)?存在' + re.escape(metrics['type']) + r'(?:标记)?(?:区域)?[，,。]?', '', text)
    if metrics['detected']:
        text = re.sub(r'(?:本次)?检测结果显示[，,]?(?:图像中)?存在裂缝标记(?:区域)?[，,。]?', '', text)
    # Summary metrics contain neither a spatial distribution nor a physical
    # extent. Drop those speculative clauses while keeping grounded analysis.
    text = re.sub(r'(?:表明|说明)?裂缝(?:的)?(?:宽度)?分布.{0,4}均匀[，,。]?', '', text)
    text = re.sub(r'(?:表明|说明)?裂缝整体规模.{0,4}(?:不大|较小|较大)[，,。]?', '', text)
    text = re.sub(r'[，,]{2,}', '，', text)
    return text.strip('，, ')


def _validate_prose(text, metrics, facts, *, detailed, analysis):
    if not isinstance(text, str) or not text.strip(): raise ValueError('empty prose')
    text = _ground_fields(text.strip(), metrics)
    limit = (1800 if analysis else 1000) if detailed else (500 if analysis else 300)
    if len(text) > limit: raise ValueError('prose limit')
    if not detailed and analysis and len(re.findall(r'[\u4e00-\u9fff]', text)) > 170:
        raise ValueError('default analysis too long')
    # Only these two placeholders can introduce quantitative claims. Their
    # entire comparison/area clauses are rendered from audited metrics.
    placeholders = re.findall(r'\{\{([^{}]+)\}\}', text)
    if any(name not in facts for name in placeholders): raise ValueError('unsupported reference')
    if re.search(r'(?:不是|并非|不等于|否认).{0,4}\{\{(?:width_comparison|area_summary)', text):
        raise ValueError('negated fact reference')
    plain = re.sub(r'\{\{[^{}]+\}\}', '', text)
    if analysis and not re.search(r'宽度|像素|标记|width_comparison|area_summary', text):
        raise ValueError('analysis lacks metric grounding')
    if analysis and len(re.findall(r'[\u4e00-\u9fff]', plain)) < 30: raise ValueError('analysis too short')
    if re.search(r'[\d{}<>`\[\]#]|[A-Za-z]{2,}', plain) or _UNSUPPORTED.search(plain): raise ValueError('unsupported claim')
    if metrics['detected']:
        if re.search(r'未检出|未检测|没有.{0,4}裂缝|不存在.{0,4}裂缝', plain): raise ValueError('wrong detection')
        # Measurements cannot be contradicted by a free-language comparison.
        if re.search(r'最大(?:宽度|值).{0,8}(?:低于|小于).{0,6}平均|平均(?:宽度|值).{0,8}(?:高于|大于|超过).{0,6}最大', plain):
            raise ValueError('wrong comparison')
        equal = metrics['max_width_px'] == metrics['avg_width_px']
        if equal and re.search(r'最大(?:宽度|值).{0,8}(?:高于|大于|超过).{0,6}平均|平均(?:宽度|值).{0,8}(?:低于|小于).{0,6}最大', plain):
            raise ValueError('wrong comparison')
        if not equal and re.search(r'最大(?:宽度|值).{0,8}(?:等于|相同|一致).{0,6}平均|最大宽度与平均宽度(?:相同|一致|相等)', plain):
            raise ValueError('wrong comparison')
    elif re.search(r'宽度|较宽|增宽|检测到裂缝|检出裂缝', plain):
        raise ValueError('inapplicable analysis')
    for name, value in facts.items(): text = text.replace('{{' + name + '}}', value)
    return text


def explanation(content, metrics, *, detailed=False):
    try:
        if not isinstance(content, str) or len(content) > 16000: raise ValueError('output limit')
        data = json.loads(content, object_pairs_hook=_pairs)
        if not isinstance(data, dict) or set(data) != {'analysis', 'recommendations'}: raise ValueError('fields')
        facts = comparisons(metrics)
        result = {key: _validate_prose(value, metrics, facts, detailed=detailed, analysis=key == 'analysis')
                  for key, value in data.items()}
        # Avoid padding a report with the same sentence in both sections.
        seen = set()
        for key in ('analysis', 'recommendations'):
            sentences = [part.strip() for part in re.split(r'[。！？\n]+', result[key]) if part.strip()]
            for part in sentences:
                if part in seen: raise ValueError('repeated commentary')
                seen.add(part)
        return result
    except (ValueError, TypeError, RecursionError):
        return fallback(metrics)


def targeted_limits(message):
    notes = []
    if re.search(r'结构安全|安全等级|是否安全|危不危险', message):
        notes.append('系统分类属于像素宽度分级，不能替代结构安全评价。')
    if re.search(r'裂缝(?:有|的)?(?:几条|多少条)|(?:几条|多少条)裂缝|裂缝条数', message):
        notes.append('裂缝像素数量不等于独立裂缝条数，本次分割未提供条数统计。')
    for pattern, note in (
            (r'裂缝(?:的)?(?:成因|原因)', '本次分割指标不能确定裂缝成因。'),
            (r'裂缝(?:的长度|长度|多长)', '本次分割未提供裂缝长度指标。'),
            (r'裂缝(?:的位置|位置|在哪里)', '本次返回数据未提供可验证的具体位置。'),
            (r'裂缝(?:的)?深度', '本次分割未提供裂缝深度数据。')):
        if re.search(pattern, message): notes.append(note)
    if re.search(r'(?:你|模型).*(?:看过|看到|观察).*(?:原图|图片)', message):
        notes.append('此处解释依据 SegMAN 指标，文本模型未直接观察原图。')
    return ''.join(notes)


def render_report(metrics, content, user_message=''):
    # Caller independently validated this request's successful tool evidence.
    detected = metrics['detected']
    data = explanation(content, metrics, detailed=wants_detail(user_message))
    conclusion = ('检测到裂缝分割区域。系统像素宽度分级：' + metrics['type'] + '。'
                  if detected else '本次输入未检测出裂缝分割区域。')
    values = ('最小宽度：{:.2f} px\n最大宽度：{:.2f} px\n平均宽度：{:.2f} px'.format(
        metrics['min_width_px'], metrics['max_width_px'], metrics['avg_width_px']) if detected
        else '宽度统计：不适用（未检出裂缝）')
    return '\n\n'.join([
        '**检测结论**\n' + conclusion,
        '**检测指标**\n' + values + '\n裂缝像素数量：' + str(metrics['crack_pixels']) + '\n模型：' + MODEL,
        '**结果分析**\n' + data['analysis'],
        '**检查建议**\n' + data['recommendations'] + targeted_limits(user_message),
        NOTICE,
    ])


def explanation_prompt(detailed=False):
    prompt = '''\n成功获取工具结果后，只返回严格 JSON 对象，键为 analysis、recommendations，值为非空中文字符串。
服务端独立生成检测结论、分类、测量数值、像素数量、模型信息与报告底部的简短限制；你只自然撰写结果分析和检查建议。
不使用固定语句库，不照抄免责声明。默认 analysis 约八十至一百五十个汉字，围绕最大与平均宽度差异、标记区域规模、值得复核的指标解释；recommendations 简短具体。
仅当用户明确要求详细分析或报告时，可扩展 analysis 和 recommendations，解释统计意义、复核顺序、拍摄与复测建议，避免重复。
不要输出数字、分类或模型版本，不重复检测指标。需要定量比较时，只使用 {{width_comparison}}（服务端生成最大与平均宽度比较）、{{area_summary}}（服务端生成标记像素规模与占比）占位符，不能自行填数值。
输出结构为 {"analysis":"分析正文","recommendations":"检查建议"}。
格式示意（不是固定话术，可自由改写，应按实际指标组织解读）：{"analysis":"{{width_comparison}}，可优先复核较宽部分的分割边界，检查是否受到局部误标记影响。{{area_summary}}，可结合输入分辨率理解标记规模，再核对边界是否贴合，以确认统计是否稳定。","recommendations":"先对照原图与叠加图复核较宽区域及其边界，再根据图像清晰度决定是否补拍复测。"}
用户明确要求详细时，请增加实际指标的解释、复核顺序与复测方法，不要原样返回简短示意。不能仅凭摘要指标断言宽度分布均匀、没有异常或无需检查。
未检出时只解释本次没有标记裂缝像素，给出核对原图与改善采集的建议；不能使用 width_comparison，也不分析不适用的宽度。
不得编造裂缝条数、成因、位置、长度、深度、物理尺寸、结构安全等级，不声称直接观察过原图。只解释真实指标，不把像素规模表述为现场裂缝范围。
这些是内部事实约束，不要在回复中复述“无法判断结构安全”“不能计算条数”“没有直接看到图片”“必须由专业人员判断”等限制。
用户专门询问某项限制时，服务端会针对性补充说明。不要另列模型局限、免责声明、指标或其他字段，不输出 Markdown 或前后文字。'''

    if detailed:
        start = prompt.index('格式示意（')
        end = prompt.index('用户明确要求详细时', start)
        rich = {"analysis": "{{width_comparison}}。最大值反映标记区域的较宽部分，平均值概括整体水平，结合两者差异可安排复核顺序。建议先关注较宽部分的边界是否贴合，排查背景纹理被误标记后造成的增宽。{{area_summary}}，这一规模应结合输入分辨率理解，适合用于同尺度复测时的结果对照。复核可先检查较宽部分，再检查边界连续性和周边纹理；若图像模糊或照明不稳定，可改善采集条件后复测。比较复测结果时，宜保留原图、叠加图及采集条件，以区分成像变化与分割差异。", "recommendations": "先核对较宽部分的标记边界，再检查周边纹理与标记是否一致。如存在模糊或遮挡，可补拍同尺度清晰图像复测，并保留采集条件用于对照。"}
        prompt = prompt[:start] + '详细模式的结构示意（可自由改写，不是固定话术）：' + json.dumps(rich, ensure_ascii=False) + '\n' + prompt[end:]
        prompt += '\n本轮用户明确要求详细分析或报告：analysis 应约两百至四百个汉字，recommendations 给出复核顺序和复测方法；仍然只使用真实工具指标，不增加测量项目，不复述免责声明。'
    return prompt
