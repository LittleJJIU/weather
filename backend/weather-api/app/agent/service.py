import json
import time
import uuid
from dataclasses import replace
from datetime import datetime
from functools import lru_cache

from app.llm.client import final_answer_text
from app.llm.errors import AgentError
from .media.processing import image_part
from .inference import Inference
from .memory.task import MEMORY_TOOL, RECALL_TOOL, RECALL_DEFINITION, TASK_DEFINITION, decode_memory_envelope
from .navigation import PAGE_TOOL, navigation_arguments, resolve_page
from .presentation import MENU_INSTRUCTION, has_internal_details
from .prompts import MEMORY_PROMPT, REVIEW_PROMPT, SYSTEM_PROMPT
from .review.video import _evidence_warning, review_video
from .schemas import ChatResponse
from .tool_plan import ToolPlan, compact_schema
from .workflows.diagnostic_media import diagnostic_frames
from .workflows.diagnostic_contracts import DiagnosticReport
from .workflows.diagnostic_answer import (
    confirmed_overlay_answer, current_overlay_camera, diagnostic_answer_instruction, fallback_diagnostic,
    format_diagnostic_answer,
)
from .workflows.diagnostics import DIAGNOSTIC_TOOL
from .workflows.situation import SHANGHAI, SITUATION_TOOL, situation_explanation, summarize_situation
from .workflows.situation_contracts import SituationResult
from .workflows.tool_answers import REPORTABLE_TOOLS, summarize_tool


class TrafficAgent:
    MAX_TOOL_ROUNDS = 2
    MAX_TOOL_CALLS = 4
    INTERACTIVE_CALL_SECONDS = 120

    def __init__(self, client, registry, media_store=None):
        self.client = client
        self.registry = registry
        self.media_store = media_store

    def chat(self, request, context, *, progress=None, deadline=None):
        started = time.monotonic()
        inference = Inference(self.client, request)
        config = inference.config
        memory = request._memory
        configured_deadline = started + (config.review_timeout_seconds if request.attachmentIds else config.timeout_seconds)
        deadline = configured_deadline if deadline is None else min(deadline, configured_deadline)
        business_now = datetime.now(SHANGHAI).isoformat(timespec="minutes")
        if progress:
            progress("preparing")
        messages = [{"role": "system", "content": SYSTEM_PROMPT + f"\n当前业务时间（Asia/Shanghai）为 {business_now}。"}]
        if memory:
            messages[0]["content"] += f"\n本轮消息提交时间：{memory.as_of}。\n{MEMORY_PROMPT}"
        evidence = []
        attachment_content = []
        if request.attachmentIds:
            if "traffic.read" not in context.permissions:
                raise AgentError("permission_denied", "当前账号没有复核交通证据的权限。", 403)
            if self.media_store is None:
                from .media import media_store
            else:
                media_store = self.media_store
            prepared = media_store.prepare(context.user_id, request.attachmentIds, deadline,
                                           max_images=config.max_images_per_request,
                                           frames_per_batch=config.review_frames_per_batch,
                                           frame_stride=config.video_frame_stride)
            evidence = prepared.evidence
            if any(batch.frame_refs for batch in prepared.batches):
                reviewed = self.review_video(request, prepared, started, deadline,
                                             checkpoint=request._live.step if request._live else None)
                if memory:
                    reviewed._memory_record = memory.record()
                return reviewed
            attachment_content = prepared.common + prepared.batches[0].content
            messages.append({"role": "system", "content": REVIEW_PROMPT})
        prefix_size = len(messages)
        if not memory:
            messages.extend(m.dict() for m in request.history)
        question = request.message
        if request.situationScopes and not request.attachmentIds:
            scopes = "、".join(scope.json(exclude_none=True, ensure_ascii=False) for scope in request.situationScopes)
            question = f"此前的态势范围（供指代）：{scopes}\n本轮请求：{question}"
        if request.diagnosticDevices and not request.attachmentIds:
            devices = json.dumps(request.diagnosticDevices, ensure_ascii=False)
            question = f"上一次排障摄像头编号（供本轮明确指代时选用）：{devices}\n{question}"
        messages.append({"role": "user", "content": ([{"type": "text", "text": question}] + attachment_content)
                         if attachment_content else question})
        used = []
        situations = []
        diagnostics = []
        tool_answers = []
        page_links = []
        rejected_read = False
        direct_list = True
        visual_used = bool(evidence) or config.max_images_per_request < 1
        visual_pending = None
        plan = ToolPlan(self.MAX_TOOL_CALLS)
        if memory and "traffic.read" in context.permissions and self.registry.resolve_device:
            memory.resolve_device = lru_cache(maxsize=32)(self.registry.resolve_device)
        definitions = self.registry.definitions(context) if config.tools_enabled else []
        memory_definitions = (MEMORY_TOOL, RECALL_TOOL) if memory and config.tools_enabled and "traffic.read" in context.permissions else ()
        if memory_definitions:
            definitions.append(TASK_DEFINITION)
            if memory.history or memory.summary:
                definitions.append(RECALL_DEFINITION)
        definitions = [compact_schema(definition) for definition in definitions]
        recovered_gateway = False

        def response(content, *, truncated=False, warning=None, model_invoked=True):
            result = ChatResponse(conversationId=request.conversationId or str(uuid.uuid4()),
                                  requestId=request.clientRequestId, message=content, model=inference.model,
                                  modelInvoked=model_invoked,
                                  toolsUsed=used, latencyMs=int((time.monotonic() - started) * 1000),
                                  truncated=truncated, warning=warning, evidence=evidence, situations=situations,
                                  trafficDiagnostics=diagnostics, pageLinks=list(dict.fromkeys(page_links)))
            if memory:
                result._memory_record = memory.record()
            return result

        camera = current_overlay_camera(request.message) if definitions and not request.attachmentIds else None
        if camera and any(definition["function"]["name"] == DIAGNOSTIC_TOOL for definition in definitions):
            arguments = json.dumps({"devices": [camera], "focus": "display", "include_records": False})
            try:
                if memory:
                    memory.validate_scope(DIAGNOSTIC_TOOL, arguments)
                data = self.registry.execute(DIAGNOSTIC_TOOL, arguments, context, deadline=min(deadline, time.monotonic() + 5))
            except AgentError:
                pass  # Continue with ordinary intent selection when the focused evidence is unavailable.
            else:
                report = DiagnosticReport.parse_raw(data)
                content = confirmed_overlay_answer(report)
                if content:
                    diagnostics.append(report)
                    used.append(DIAGNOSTIC_TOOL)
                    if memory:
                        memory.add_receipt(DIAGNOSTIC_TOOL, arguments, data)
                    return response(content, model_invoked=False)


        def observations():
            summaries = [summarize_situation(item) for item in situations]
            if diagnostics:
                summaries.append(fallback_diagnostic(diagnostics))
            return "\n\n".join(summaries + tool_answers)

        def partial_results():
            if plan.unresolved:
                return response(plan.clarification(), warning="冲突的查询没有写入任务记忆。")
            if has_evidence():
                return response(observations(), warning="说明尚未完成，已保留程序查到的结果。")
            message = memory.confirmation() if not memory.receipts else "已记录本轮确认的任务条件。"
            return response(message, warning="模型说明尚未完成，可继续追问。")

        def has_evidence():
            return bool(situations or diagnostics or tool_answers)

        def has_progress():
            return has_evidence() or bool(memory and memory.edited) or plan.unresolved

        def checkpoint(stage):
            partial = partial_results() if has_progress() else None
            if partial and visual_pending:
                partial = partial.copy(deep=True)
                for index, report in enumerate(diagnostics):
                    if report is visual_pending[0]:
                        partial.trafficDiagnostics[index].visual_status = "gateway_unavailable"
            progress(stage, partial)

        def complete(available):
            nonlocal recovered_gateway
            prompt = messages
            if diagnostics:
                prompt = [*messages, {"role": "user", "content": diagnostic_answer_instruction(diagnostics)}]
            elif situations and memory:
                prompt = [*messages, {"role": "user", "content": (
                    "程序将另行列出准确时刻、均分、覆盖率和告警数。只简述趋势或解释，"
                    "不要重写时间区间或推断无采样分钟。若仍缺证据可补查。")}]

            if visual_pending or (inference.mode == "auto" and (
                    (plan.unresolved and turn > 1) or len(diagnostics) + len(situations) > 1)):
                inference.deep = True
            private = bool(used or rejected_read or plan.unresolved or (memory and memory.time_changed and not memory.receipts))
            call_deadline = deadline
            if progress:
                checkpoint("answer" if has_progress() else "model")
                if not request.attachmentIds:
                    call_deadline = min(deadline, time.monotonic() + self.INTERACTIVE_CALL_SECONDS)
            call_started = time.monotonic()
            try:
                return inference.complete(prompt, prefix_size, available, call_deadline, private=private)
            except AgentError as exc:
                now = time.monotonic()
                if (not progress or request.attachmentIds or recovered_gateway
                        or exc.code not in {"connection_failed", "upstream_unavailable"}
                        or now - call_started > 8 or call_deadline - now < 10):
                    raise
                recovered_gateway = True
                return inference.complete(prompt, prefix_size, available, call_deadline, private=private)

        max_rounds = self.MAX_TOOL_ROUNDS + int(bool(memory_definitions))
        for turn in range(max_rounds + 1):
            available = plan.available(definitions, memory) if turn < max_rounds else None
            try:
                message = complete(available)
            except AgentError:
                if visual_pending:
                    report, tool_message = visual_pending
                    report.visual_status = "gateway_unavailable"
                    tool_message["content"] = report.json(ensure_ascii=False, exclude_none=True,
                                                          exclude={"visual": {"preview_id"}})
                    messages.pop()
                    visual_pending = None
                    try:
                        message = complete(available)
                    except AgentError:
                        return partial_results()
                elif has_progress():
                    return partial_results()
                else:
                    raise
            visual_pending = None
            calls = message.get("tool_calls")
            if not calls and memory_definitions:
                envelope = decode_memory_envelope(final_answer_text(message), memory_definitions, f"traffic-memory-{turn}")
                if envelope:
                    if message.get("_truncated"):
                        if has_progress():
                            return partial_results()
                        raise AgentError("output_limit", "本轮任务条件尚未生成完整，请重试。")
                    calls = [envelope]
            if calls:
                try:
                    clean_calls = plan.accept(calls, available)
                except AgentError:
                    if has_progress():
                        return partial_results()
                    raise
                for call in clean_calls:
                    fn = call["function"]
                    if fn["name"] == PAGE_TOOL:
                        fn["arguments"] = navigation_arguments(fn["arguments"], request.message)
                messages.append({"role": "assistant", "content": None, "tool_calls": clean_calls})
                if progress:
                    progress("tools")
                visual_content = None
                semantic_results = plan.apply_memory(clean_calls, memory)
                if request._live and semantic_results:
                    request._live.step("memory")
                if memory and memory.remember_only:
                    return response(memory.confirmation())
                if progress and semantic_results and memory.edited:
                    checkpoint("tools")
                direct = False
                for call in clean_calls:
                    visual_report = None
                    name = call["function"]["name"]
                    arguments = call["function"]["arguments"]
                    if name in memory_definitions:
                        messages.append({"role": "tool", "tool_call_id": call["id"], "content": semantic_results[call["id"]]})
                        continue
                    try:
                        plan.check_read(memory, name, arguments)
                        if request._live:
                            request._live.step(name)
                        if name == DIAGNOSTIC_TOOL:
                            result, jpeg = self.registry.execute_with_media(
                                name, call["function"]["arguments"],
                                replace(context, allow_diagnostic_visual=not visual_used), deadline=deadline)
                        else:
                            result = self.registry.execute(name, call["function"]["arguments"], context, deadline=deadline)
                        tool_content = memory.add_receipt(name, arguments, result) if memory else result
                        plan.resolved(name)
                        if name == "list_traffic_reconstructions":
                            direct_list = direct_list and json.loads(arguments).get("direct_answer", True) is True
                        if name in (SITUATION_TOOL, DIAGNOSTIC_TOOL):
                            options = json.loads(arguments)
                            direct = options.get("direct_answer") is True and options.get("visual", "none") == "none"
                    except AgentError as exc:
                        feedback = exc.message
                        if exc.code == "task_scope_conflict":
                            plan.conflicts[name] = exc.message
                        elif exc.code == "invalid_tool_arguments":
                            # Reject the read, then let the model correct its choice within
                            # the existing call budget. No failed read becomes a receipt.
                            rejected_read = True
                            feedback = ("查询未执行。按原问题重新选择功能并核对条件，问页面入口请使用界面指引。"
                                        "无法确定时询问用户缺少的业务条件，不得推断数据。")
                        elif name not in {SITUATION_TOOL, DIAGNOSTIC_TOOL} or exc.code not in {
                            "invalid_situation_window", "invalid_diagnostic_window",
                            "camera_not_found", "ambiguous_camera",
                        }:
                            if has_progress():
                                return partial_results()
                            raise
                        # Let the model correct a query or ask a question based on the validation result.
                        tool_content = json.dumps({"error": exc.code, "message": feedback}, ensure_ascii=False)
                    else:
                        if name == SITUATION_TOOL:
                            situations.append(SituationResult.parse_raw(result))
                        if name == PAGE_TOOL:
                            page_links.extend(json.loads(result)["pages"])
                        if name in REPORTABLE_TOOLS:
                            tool_answers.append(summarize_tool(name, result))
                        if name == DIAGNOSTIC_TOOL:
                            report = DiagnosticReport.parse_raw(result)
                            diagnostics.append(report)
                            if jpeg is not None and report.visual:
                                visual_report = report
                                report.visual.preview_id = diagnostic_frames.pin(context.user_id, jpeg)
                                reference = report.visual.json(ensure_ascii=False, exclude={"preview_id"})
                                visual_content = [{"type": "text", "text": (
                                    f"以下图片为刚才排障工具选出的单张原始帧 {reference}。"
                                    "图片未绘制框。按原问题核对可见目标，只引用该帧，不推断其他时刻。"
                                )}, image_part(jpeg)]
                                visual_used = True
                        if name not in used:
                            used.append(name)
                    tool_message = {"role": "tool", "tool_call_id": call["id"], "content": tool_content}
                    messages.append(tool_message)
                    if visual_report:
                        visual_pending = (visual_report, tool_message)
                    if progress and has_evidence():
                        checkpoint("tools")
                if (direct_list and used and set(used) <= {PAGE_TOOL, "list_traffic_reconstructions"}
                        and not plan.unresolved and not request.attachmentIds):
                    return response(observations())
                if ((direct or request.reasoningMode == "fast") and not plan.unresolved and not visual_content and not request.attachmentIds
                        and not inference.deep and len(situations) + len(diagnostics) == 1
                        and sum(c["function"]["name"] not in memory_definitions for c in clean_calls) == 1
                        and all(tool in {SITUATION_TOOL, DIAGNOSTIC_TOOL, "list_traffic_devices"} for tool in used)):
                    return response(observations())
                if visual_content:
                    messages.append({"role": "user", "content": visual_content})
                continue
            if plan.unresolved:
                return response(plan.clarification(), warning="冲突的查询没有写入任务记忆。")
            content = final_answer_text(message)
            if not content:
                if has_progress():
                    return partial_results()
                raise AgentError("empty_response", "模型未返回最终回答，请缩小问题范围或调整 Token 预算。")
            truncated = message.get("_truncated") is True
            warnings = []
            if memory and not memory.receipts:
                content = memory.verified_time_reply(content)
            if situations and memory and not diagnostics and set(used) <= {SITUATION_TOOL, "list_traffic_devices"}:
                # Sampling intervals are computed from stored buckets. A generated
                # time range can misrepresent an unsampled minute as an observation.
                measured = observations()
                content = "\n\n".join(filter(None, (measured, situation_explanation(content))))
            if diagnostics:
                content, verified = format_diagnostic_answer(content, diagnostics)
                if situations:
                    content += "\n\n" + "\n\n".join(summarize_situation(item) for item in situations)
                if not verified:
                    warnings.append("说明尚未完成，已展示可核验的链路观测。")
            if has_internal_details(content):
                if has_evidence():
                    return response(observations())
                # A navigation question may have no fresh data. Ask for a public
                # explanation once, without enabling additional reads or previews.
                messages.append({"role": "user", "content": (
                    "请重新回答本轮问题。使用用户界面上的中文名称，只说页面路径、按钮和已核实的业务事实。"
                    "不能输出内部标识、代码或调用方式，未查询的数据不得推断。")})
                try:
                    revised = inference.complete(messages, prefix_size, None, deadline, private=True)
                    content = final_answer_text(revised)
                    truncated = revised.get("_truncated") is True
                except AgentError:
                    content = ""
                if not content or has_internal_details(content):
                    return response("暂时无法核实这项信息。请告诉我你想查看的记录类型或所在页面。")
            if rejected_read and not used and not MENU_INSTRUCTION.search(content):
                return response("未能核实查询条件，本轮没有读取业务数据。你想查哪项记录，还是想找页面入口？")
            if not has_evidence() and not request.attachmentIds and MENU_INSTRUCTION.search(content):
                guide = resolve_page(request.message)
                page_links.extend(guide["pages"])
                return response(guide["guide"])
            if truncated:
                warnings.append("回答达到输出上限，以上内容可能不完整；可发送“继续”补充。")
            evidence_warning = _evidence_warning(content, evidence)
            if evidence_warning:
                warnings.append(evidence_warning)
            return response(content, truncated=truncated, warning=" ".join(warnings) or None)
        raise AgentError("tool_limit", "工具调用达到本次请求上限。")

    def review_video(self, request, prepared, started, deadline, *, final_instruction="", format_answer=None,
                     checkpoint=None, task_context=None):
        return review_video(self.client, request, prepared, started, deadline,
                            final_instruction=final_instruction, format_answer=format_answer,
                            checkpoint=checkpoint, task_context=task_context)
