"""Render audited facts and fail-closed, model-composed qualitative commentary.

A sentence vocabulary deliberately prevents even spelled-out fabricated measurements,
visual observations and safety assessments. Qwen selects/order sentences, never facts.
"""
import json

COMMENTARY = {
    'analysis': (
        '像素宽度反映分割区域在图像坐标中的尺度，可用于理解本次检测指标，不代表实际物理尺寸。',
        '最小、最大与平均宽度描述不同的统计特征，不能仅凭其中某项判断裂缝发展程度。',
        '裂缝像素数量描述模型标记区域的像素规模，不能据此计算独立裂缝条数或裂缝长度。',
        '系统裂缝类型属于像素宽度分级，不等同于工程危险程度或结构安全评价。',
        '跨图像比较需要保持成像尺度与采集条件可比，否则指标变化可能来自拍摄条件。',
    ),
    'recommendations': (
        '建议人工对照原图与叠加图，核实模型标记区域是否对应真实裂缝，并检查可能的漏检和误检。',
        '如需工程判断，应结合现场检查、结构部位、材料及使用环境，由专业人员综合评估。',
        '需要物理尺寸时，应采用相机标定或现场测量，不能直接将像素宽度换算为毫米。',
        '后续复查宜保留原始图片及采集条件，使用可比的拍摄方式记录变化。',
        '如需保存告警，请使用独立的保存告警确认流程；本次检测不会自动写入告警库。',
    ),
    'limitations': (
        '结果来自单张图片的自动分割，可能受分辨率、光照、模糊、遮挡、输入缩放和训练数据分布影响。',
        '当前文本模型只解释实际检测指标，没有直接观察或理解原图与叠加图的视觉内容。',
        '本次结果不能提供裂缝成因、具体位置、深度、发展趋势或结构承载能力的可靠结论。',
    ),
}
EMPTY_COMMENTARY = {
    'analysis': (
        '未检出表示模型没有在本次输入中标记裂缝像素，不等于现场不存在裂缝，也不能作为结构安全证明。',
    ),
    'recommendations': (
        '建议人工核对原图，关注细微、低对比度或遮挡区域；必要时改善光照与清晰度后重新采集。',
        '如现场仍有疑虑，应开展实地检查或专业检测，不宜仅依据本次未检出结果结束排查。',
    ),
    'limitations': COMMENTARY['limitations'][:2],
}


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result: raise ValueError('duplicate field')
        result[key] = value
    return result


def explanation(content, detected):
    vocabulary = COMMENTARY if detected else EMPTY_COMMENTARY
    try:
        if not isinstance(content, str) or len(content) > 16000: raise ValueError('output limit')
        data = json.loads(content, object_pairs_hook=_pairs)
        if not isinstance(data, dict) or set(data) != set(vocabulary): raise ValueError('fields')
        seen = set()
        for key, options in vocabulary.items():
            lines = data[key]
            if not isinstance(lines, list) or not 1 <= len(lines) <= len(options): raise ValueError('length')
            for line in lines:
                if not isinstance(line, str) or line not in options or line in seen: raise ValueError('unsafe statement')
                seen.add(line)
        return data
    except (ValueError, TypeError, RecursionError):
        return {key: list(options[:2]) for key, options in vocabulary.items()}


def render_report(metrics, content):
    # Caller has independently validated this request's successful tool evidence.
    detected = metrics['detected']
    data = explanation(content, detected)
    conclusion = ('检测到裂缝分割区域。系统像素宽度分级：' + metrics['type'] + '。'
                  if detected else '本次输入未检测出裂缝分割区域。')
    values = ('最小宽度：{:.2f} px\n最大宽度：{:.2f} px\n平均宽度：{:.2f} px'.format(
        metrics['min_width_px'], metrics['max_width_px'], metrics['avg_width_px']) if detected
        else '宽度统计：不适用（未检出裂缝）')
    return '\n\n'.join([
        '**检测结论**\n' + conclusion,
        '**检测指标**\n' + values + '\n裂缝像素数量：' + str(metrics['crack_pixels']),
        '**结果分析**\n' + ''.join(data['analysis']),
        '**进一步检查建议**\n' + ''.join(data['recommendations']),
        '**模型与测量局限**\n' + ''.join(data['limitations']),
        '模型：SegMAN-S。原图与结果叠加图可在附件中对照预览。本次检测未写入告警库。',
    ])


def explanation_prompt():
    return '''\n成功获取工具结果后，只返回严格 JSON 对象，键为 analysis、recommendations、limitations，值为非空字符串数组。
服务端会独立生成检测结论、检测指标及两位小数的 px 数值，你只组织结果分析、进一步检查建议、模型与测量局限。
为避免文本模型编造事实，每个数组元素必须逐字选自对应语句库，可以选择和调整顺序，不得增加或改写语句。
通常选取合计约二百至四百字的实用解读；用户明确要求详细报告时可以多选语句。不得输出 Markdown、额外字段或数值。
检测到裂缝时使用语句库：\n''' + json.dumps(COMMENTARY, ensure_ascii=False) + '''\n未检出裂缝时只能使用以下语句库，不分析不适用的宽度：\n''' + json.dumps(EMPTY_COMMENTARY, ensure_ascii=False)
