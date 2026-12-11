"""W1 evidence binding and model output validation."""
import hashlib
import json
import math
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from app.agent.media.prepare import prepare_resolved_media
from app.agent.registry import ToolRegistry
from app.agent.schemas import Attachment, ChatRequest
from app.agent.service import TrafficAgent
from app.llm.client import LLMClient
from app.llm.errors import AgentError
from .contracts import InvestigationEvent, RuleDirection, VisualReport


FINAL_INSTRUCTION = """
只输出一个 JSON 对象。字段为 verdict、summary、observations、limitations。
verdict 只允许 supports_alert、contradicts_alert、insufficient_evidence。
summary 用中文说明视觉判断及其与配置规则的关系，最多900字。
observations 最多8项，每项只含 detail 和 frames。detail 是中文可见事实，最多600字，
frames 是1至4个已提供的附件1帧编号整数。不得引用不存在的帧。无需自行填写秒数。
limitations 是最多6条中文限制或疑点，每条最多400字。
逆行判断应引用至少两个时刻；目标无法对应、测量和画面冲突或必要规则缺失时，给出证据不足及原因。
使用原告警的目标定位；缺框时依据连续画面尝试识别原目标，不指定另一辆车。
只比较提供的车道配置。视觉观察和检测器轨迹均不能证明道路实际合法方向。
"""
VERDICT_LABELS = {
    "supports_alert": "支持原告警",
    "contradicts_alert": "反驳原告警",
    "insufficient_evidence": "证据不足",
}
MAX_VISUAL_BATCHES = 4


def enabled():
    return os.getenv("TRAFFIC_INVESTIGATIONS_ENABLED", "1").strip().lower() in {"1", "true"}


def policy(config):
    return {"workflowVersion": 1, "model": config.model, "maxTokens": config.max_tokens,
            "thinkingTokens": config.thinking_token_budget, "maxImages": config.max_images_per_request,
            "batchFrames": config.review_frames_per_batch, "stride": config.video_frame_stride,
            "timeoutSeconds": config.review_timeout_seconds}


def enqueue_investigation(owner, request, config, *, store, repository):
    existing = repository.existing(owner, request)
    if existing is not None:
        return existing
    if not enabled():
        raise AgentError("investigations_disabled", "事件复核暂未启用。", 503)
    config.require_enabled()
    source = bind_evidence(store, owner, request.eventId, time.monotonic() + 15)
    return repository.enqueue(owner, request, source, policy(config))


def _file_stamp(path):
    info = path.stat()
    return info.st_size, info.st_mtime_ns, info.st_ino


def _video_digest(path, deadline):
    stamp = _file_stamp(path)
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            if time.monotonic() >= deadline:
                raise AgentError("timeout", "读取事件录像超时，请重试。", 504)
            digest.update(chunk)
    if _file_stamp(path) != stamp:
        raise AgentError("evidence_changed", "事件录像正在变化，请重新提交复核。", 409)
    return digest.hexdigest(), stamp


@dataclass(frozen=True)
class BoundEvidence:
    attachment: Attachment
    path: Path
    context: dict
    digest: str
    video_digest: str
    stamp: tuple
    event: InvestigationEvent


def bind_evidence(store, owner_id, event_id, deadline):
    attachment, path, context = store.resolve(owner_id, f"event-{event_id}")
    if attachment.kind != "video":
        raise AgentError("video_required", "事件复核需要事件录像，现有证据只有图片。", 422)
    try:
        video_digest, stamp = _video_digest(path, deadline)
    except OSError:
        raise AgentError("evidence_unavailable", "事件录像暂不可读取。", 422) from None
    rules = context.get("_rules") or {}
    event = InvestigationEvent(
        kind=context["kind"], deviceId=context.get("deviceId"), recordedAt=context.get("recordedAt"),
        ruleSource=rules.get("source", "unavailable"), ruleSnapshotId=rules.get("snapshot_id"),
        directions=[RuleDirection(label=item["label"], lane=item["lane"],
                                  imageDirection=item["image_direction"],
                                  start=[item["start"]["x"], item["start"]["y"]],
                                  end=[item["end"]["x"], item["end"]["y"]])
                    for item in rules.get("legal_directions", [])],
    )
    inputs = {"event": event.dict(), "video": video_digest, "tracking": context.get("_tracking"),
              "manifest": context.get("_manifest")}
    digest = hashlib.sha256(json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return BoundEvidence(attachment, path, context, digest, video_digest, stamp, event)


def _wrong_way_conflict(verdict, motion, trigger):
    if trigger is None or type(trigger) not in (int, float):
        return False
    angles = []
    for segment in motion.get("segments", []):
        points = segment["points"]
        displacement = segment.get("net_displacement", {})
        if (segment["point_count"] < 5 or not points[0]["seconds"] <= trigger <= points[-1]["seconds"]
                or math.hypot(displacement.get("x", 0), displacement.get("y", 0)) < .015):
            continue
        angles.extend(item["net_angle_degrees"] for item in segment.get("configured_direction_comparisons", []))
    # Use only clear opposition or alignment around the trigger. The detection
    # trajectory is correlated evidence and cannot settle a visual disagreement.
    return bool(angles) and ((verdict == "supports_alert" and max(angles) <= 60)
                             or (verdict == "contradicts_alert" and min(angles) > 120))


def _structured_report(text, evidence, event, motion, tracking):
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text.strip(), re.IGNORECASE | re.DOTALL)
    try:
        report = VisualReport.parse_raw(fenced[1] if fenced else text)
    except (ValidationError, ValueError):
        raise AgentError("invalid_visual_report", "模型未返回可校验的复核结果，可以重新复核。") from None
    frames = {frame.index: frame.timestampSeconds for frame in evidence[0].frames}
    references = {index for observation in report.observations for index in observation.frames}
    if not references.issubset(frames):
        raise AgentError("invalid_evidence_reference", "模型引用了未分析的帧，可以重新复核。")
    if report.verdict != "insufficient_evidence":
        if event.kind == "逆行":
            limitation = None
            if tracking.get("mode") not in {"tracked", "trigger_only"}:
                limitation = "缺少原告警目标定位，无法将录像中的车辆与原目标可靠对应。"
            elif len({frames[index] for index in references}) < 2 or event.ruleSource != "event_snapshot" or not event.directions:
                limitation = "逆行结论需要事发方向快照、可用方向规则和至少两个有效录像时刻。"
            elif _wrong_way_conflict(report.verdict, motion, tracking.get("triggerSeconds")):
                limitation = "触发时段的检测轨迹与模型判断存在方向冲突，请结合录像核对原目标及规则。"
            if limitation:
                report.verdict = "insufficient_evidence"
                report.summary = "现有资料无法支持确定的告警判断。"
                report.limitations = [limitation, *report.limitations[:5]]
        elif not references:
            raise AgentError("missing_evidence_reference", "模型结论缺少可核对的证据帧，可以重新复核。")
    lines = [f"**{VERDICT_LABELS[report.verdict]}**", "", report.summary]
    for observation in report.observations:
        refs = "、".join(f"附件1-帧{index:04d}（{frames[index]:.3f}秒）" for index in observation.frames)
        lines.append(f"\n{observation.detail}（{refs}）")
    if report.limitations:
        lines.extend(["", "**疑点和局限**", *[f"{i}. {item}" for i, item in enumerate(report.limitations, 1)]])
    cited_frames = [frame.index for frame in evidence[0].frames if frame.index in references]
    return report.verdict, "\n".join(lines), cited_frames


def investigate(run, source, config, store, started, deadline, checkpoint, client_factory=LLMClient):
    prepared = prepare_resolved_media(
        store, [(source.attachment, source.path, source.context)], deadline, max_images=config.max_images_per_request,
        frames_per_batch=config.review_frames_per_batch, frame_stride=config.video_frame_stride,
    )
    try:
        if _file_stamp(source.path) != source.stamp:
            raise AgentError("evidence_changed", "事件录像已变化，请重新提交复核。", 409)
    except OSError:
        raise AgentError("evidence_unavailable", "事件录像暂不可读取。", 422) from None
    if not prepared.evidence[0].frames or not any(batch.frame_refs for batch in prepared.batches):
        raise AgentError("no_frames", "录像没有可用于复核的采样帧。", 422)
    if len(prepared.batches) > MAX_VISUAL_BATCHES:
        raise AgentError("investigation_budget", "当前采样配置下需要处理的录像分段过多，超过单次复核上限。", 422)
    verdict, cited_frames = None, []

    def format_answer(text, evidence):
        nonlocal verdict, cited_frames
        checkpoint("validating")
        motion = prepared.target_motion.get(source.attachment.id, {})
        tracking = source.context.get("_tracking", {})
        verdict, answer, cited_frames = _structured_report(text, evidence, source.event, motion, tracking)
        return answer

    request = ChatRequest(clientRequestId=run.request_id, conversationId=run.id, message=run.question)
    review = TrafficAgent(client_factory(config), ToolRegistry()).review_video(
        request, prepared, started, deadline, final_instruction=FINAL_INSTRUCTION,
        format_answer=format_answer, checkpoint=checkpoint,
    )
    return {"status": "completed" if verdict else "partial", "stage": "finished",
            "result": {"review": review.dict(), "verdict": verdict, "citedFrames": cited_frames}}
