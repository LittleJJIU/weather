"""Shared whole-video review for chat attachments and bound event evidence."""
import re
import time
import uuid

from app.llm.client import final_answer_text
from app.llm.capacity import resolve_capacity
from app.llm.errors import AgentError
from ..memory.budget import ContextBudget
from ..memory.task import encode
from ..presentation import has_internal_details
from ..prompts import REVIEW_PROMPT, SYSTEM_PROMPT
from ..schemas import ChatResponse


def _evidence_warning(content, evidence):
    allowed = {(source, frame.index) for source, item in enumerate(evidence, 1) for frame in item.frames}
    if not allowed:
        return None
    references = re.findall(r"附件\s*(\d+)\s*[-－—]\s*帧\s*(\d+)", content)
    references += re.findall(r"A(\d+)-F(\d+)", content)
    if not references:
        return "本次回答未引用具体证据帧，请结合下方实际抽帧清单核对。"
    if any((int(source), int(frame)) not in allowed for source, frame in references):
        return "回答包含未提供的证据帧编号，请以实际抽帧清单为准并人工复核。"
    return None


def _review_scope(evidence, refs=None):
    """Use decoded timestamps for authoritative whole and processed ranges."""
    lines = []
    for source, item in enumerate(evidence, 1):
        if not item.frames:
            continue
        selected = [f for f in item.frames if refs is None or (source, f.index) in refs]
        if refs is None:
            start = item.windowStartSeconds if item.windowStartSeconds is not None else item.frames[0].timestampSeconds
            end = item.windowEndSeconds if item.windowEndSeconds is not None else item.frames[-1].timestampSeconds
            text = f"附件{source}整段范围{start:.6f}～{end:.6f}秒，共{len(item.frames)}个采样点"
        else:
            text = f"附件{source}已处理{len(selected)}/{len(item.frames)}个采样点"
        if selected:
            text += f"，采样时间{selected[0].timestampSeconds:.6f}～{selected[-1].timestampSeconds:.6f}秒"
        lines.append(text + "。")
    return "\n".join(lines)


def review_video(client, request, prepared, started, deadline, *, final_instruction="", format_answer=None,
                 checkpoint=None, task_context=None):
    """One whole-video result; longer inputs use private factual observations."""
    config = resolve_capacity(client.config)
    reports, truncated = [], False
    completed_refs = set()
    full_scope = _review_scope(prepared.evidence)
    multiple = len(prepared.batches) > 1
    context = [{"role": item.role, "content": item.content[:600]} for item in request.history[-2:]]
    if request._memory or task_context:
        fields = request._memory.state.get("fields", {}) if request._memory else task_context
        context = ([{"role": "user", "content": "同一证据的历史任务条件，仅供理解本轮指代：\n" + encode(fields)}]
                   if fields else [])
    try:
        for number, batch in enumerate(prepared.batches, 1):
            if checkpoint:
                checkpoint("observing")
            batch_scope = _review_scope(prepared.evidence, set(batch.frame_refs))
            stage = (f"内部观察{number}/{len(prepared.batches)}：仅记录与用户问题有关的可见事实、目标运动和帧号时间，"
                     "不在本阶段生成最终复核结论。\n" if multiple else "请依据全部时序采样生成一份整段视频分析总结。\n")
            question = (stage + "整段范围（程序记录）：\n" + full_scope +
                        "\n本次画面范围（程序记录）：\n" + batch_scope + "\n用户问题：" + request.message)
            message = client.complete([
                {"role": "system", "content": SYSTEM_PROMPT + "\n" + REVIEW_PROMPT +
                 ("\n当前阶段仅提取片段事实，最终结论由整段汇总阶段形成。" if multiple else final_instruction)},
                *context,
                {"role": "user", "content": [{"type": "text", "text": question}] + prepared.common + batch.content},
            ], deadline=deadline, media_options=batch.options)
            text = final_answer_text(message)
            if message.get("tool_calls") or not text:
                raise AgentError("invalid_response", "模型没有返回有效的视频观察。")
            completed_refs.update(batch.frame_refs)
            if message.get("_truncated"):
                truncated = True
                raise AgentError("output_limit", "视频分析输出被截断，尚未形成完整总结。")
            reports.append((batch_scope, text))
        for source, item in enumerate(prepared.evidence, 1):
            item.analyzedFrameCount = sum((source, frame.index) in completed_refs for frame in item.frames)
        if not multiple:
            final = reports[0][1]
        else:
            if checkpoint:
                checkpoint("summarizing")
            summaries = "\n\n".join(f"观察{index + 1}，{scope}\n{text}" for index, (scope, text) in enumerate(reports))
            summary_prompt = [
                {"role": "system", "content": SYSTEM_PROMPT + "\n" + REVIEW_PROMPT +
                 "\n现在仅输出一份整段视频总结，综合全部观察，不逐段重复下结论；"
                 "单个片段看不到前后画面，不代表其他片段未提供。范围以程序记录为准，不添加未观察的事实。" + final_instruction},
                *context,
                {"role": "user", "content": request.message + "\n\n整段范围（程序记录）：\n" + full_scope +
                 "\n处理覆盖（程序记录）：\n" + _review_scope(prepared.evidence, completed_refs) +
                 "\n\n全部时序观察（模型生成，需核对）：\n" + summaries},
            ]
            budget = ContextBudget(config)
            if budget.count(summary_prompt, None) > budget.available:
                raise AgentError("review_too_large", "整段观察超出汇总容量，未截取局部结果充当完整总结。", 422)
            message = client.complete(summary_prompt, deadline=deadline)
            final = final_answer_text(message)
            if not final or message.get("tool_calls"):
                raise AgentError("invalid_response", "模型没有返回有效的复核汇总。")
            if message.get("_truncated"):
                truncated = True
                raise AgentError("output_limit", "整段视频总结输出被截断，尚未完成。")
        if format_answer:
            final = format_answer(final, prepared.evidence)
        if has_internal_details(final):
            raise AgentError("invalid_response", "复核说明包含内部操作信息，未展示该说明。")
        warning = _evidence_warning(final, prepared.evidence)
        final = full_scope + "\n\n" + final
    except AgentError as exc:
        if not completed_refs:
            raise
        for source, item in enumerate(prepared.evidence, 1):
            item.analyzedFrameCount = sum((source, frame.index) in completed_refs for frame in item.frames)
        final = ("本次整段视频复核未完成，尚未生成完整分析总结。\n" + full_scope +
                 "\n" + _review_scope(prepared.evidence, completed_refs))
        warning = "复核未完成：" + exc.message
    return ChatResponse(conversationId=request.conversationId or str(uuid.uuid4()),
                        requestId=request.clientRequestId, message=final, model=config.model,
                        toolsUsed=[], latencyMs=int((time.monotonic() - started) * 1000),
                        truncated=truncated, warning=warning, evidence=prepared.evidence)
