"""Render W3 answers from validated finding references and single-frame observations."""
import re
from typing import List, Literal
from unicodedata import normalize

from pydantic import BaseModel, Field, ValidationError, constr

from .diagnostics import summarize_diagnostic


_CURRENT_OVERLAY_QUESTION = re.compile(
    r"(?:请问)?(?:为什么|为何|怎么)?"
    r"(?P<camera>摄像[头机][0-9]{1,8}号?|[0-9]{1,8}号?摄像[头机])"
    r"(?:的)?(?:(?:实时)?画面(?:上|中|里)?)?"
    r"(?:为什么|为何|怎么)?(?:没有(?:显示)?|没(?:有)?画|看不到|不显示|没显示)"
    r"(?:AI)?(?:检测|识别|目标|叠加)?框(?:了|呢)?[?！!。]*",
    re.IGNORECASE,
)


def current_overlay_camera(question):
    """Recognize a single current overlay question with an explicit numbered camera."""
    match = _CURRENT_OVERLAY_QUESTION.fullmatch("".join(normalize("NFKC", question).split()))
    return match["camera"] if match else None


def confirmed_overlay_answer(report):
    if len(report.cameras) != 1:
        return None
    camera = report.cameras[0]
    codes = {finding.code for finding in camera.findings}
    inference_status = camera.stages.get("inference", {}).get("status")
    if "capture_fresh" not in codes:
        return None
    if "ai_disabled" in codes and not camera.ai_enabled and inference_status == "ai_disabled":
        return f"**摄像头 {camera.name} 的 AI 推理已关闭。** 当前画面仍在更新。需要显示检测框时，可以在设备管理中开启这路摄像头的 AI 开关。"
    if "no_classes" in codes and inference_status == "no_classes":
        return f"**摄像头 {camera.name} 没有启用推理类别。** 当前画面仍在更新。需要显示检测框时，可以在检测设置中启用所需的类别。"
    return None


class DiagnosticAnswer(BaseModel):
    findings: List[constr(strict=True, regex=r"^R[1-4]C[1-4]F[1-9][0-9]?$")] = Field(default_factory=list, max_items=8)
    visual: Literal["target_visible", "target_not_visible", "unclear", "not_reviewed"] = "not_reviewed"

    class Config:
        extra = "forbid"


NEXT_CHECKS = {
    "configured_inactive": "先核对设备在线配置和接入状态，再查看取流进程是否收到新帧。",
    "source_missing": "在设备设置核对该摄像头的视频源配置。",
    "open_failed": "在设备端核对该时段的视频源可用性和接入参数。",
    "waiting_source": "核对源端是否在线并且能独立输出有效帧。",
    "reconnecting": "结合状态变化查看断流和恢复时间，并核对源端在同一时段的连通性。",
    "reconnect_failed": "核对视频源本身的可用性，以及流重连发生时的设备和网络状态。",
    "no_runtime": "核对该设备是否已被当前取流进程加载。",
    "configuration_drift": "核对设备配置更新时间与当前运行的流代次。",
    "ai_disabled": "核对该设备是否需要启用 AI。",
    "class_disabled": "核对检测配置中是否启用了目标类别。",
    "class_not_configured": "核对当前检测模型支持的类别和对应的类别名称。",
    "candidate_filtered": "检查该类别的应用筛选配置，并用同一推理原帧重复核对候选。",
    "capacity_degraded": "核对同时活跃的摄像头数量与所需的最低推理帧率。",
    "timeout": "核对同一时间的推理服务响应、调度延迟和过期帧。",
    "unavailable": "核对推理服务运行状态，以及取流进程到该服务的连接。",
    "inference_stale": "查看当前调度分配、响应延迟及最近有效推理帧。",
    "track_filtered": "用同一时段相邻推理帧核对目标是否形成连续轨迹。",
    "tracking_only": "查看相邻帧候选与轨迹状态，核对是否曾建立该目标轨迹。",
    "overlay_hidden": "核对监控画面的可见类别设置。",
    "all_boxes_hidden": "核对显示类别设置与阈值，并检查该框的跟踪确认状态。",
    "no_overlay_boxes": "对照引用的推理帧和预览帧核对叠加生成状态。",
    "local_overlay_disabled": "在对应监控页面检查本地画框开关。",
    "local_overlay_difference": "在同一浏览器重新查看该路，核对画框开关及画布是否完成绘制。",
    "websocket_handoff_failed": "检查监控实时推送进程和当前连接。",
    "websocket_send_failed": "核对监控页实时连接的断开、重连和新帧接收情况。",
    "no_lane": "如需车道统计或规则告警，在规则设置核对启用的车道区域。",
    "waiting_pre_roll": "待前置缓存建立后，再核对目标时段的规则结果。",
    "alerts_disabled": "如需生成告警，在规则设置核对总开关和相应规则。",
    "write_failed": "按该阶段的写入时间核对数据服务和对应业务表。",
    "no_recent_runtime_write": "核对有效推理是否持续，再检查近两个统计周期的写入记录。",
    "no_fresh_observation": "核对车道指标是否持续取得满足时效的观测。",
}


def _references(reports):
    return {
        f"R{report_no}C{camera_no}F{finding_no}": (report_no, camera, finding)
        for report_no, report in enumerate(reports, 1)
        for camera_no, camera in enumerate(report.cameras, 1)
        for finding_no, finding in enumerate(camera.findings, 1)
    }


def diagnostic_answer_instruction(reports):
    references = "\n".join(
        f"{key} {camera.name} {finding.stage}/{finding.code} {finding.message}"
        for key, (_, camera, finding) in _references(reports).items()
    )
    return (
        '如果还缺证据，可在剩余预算继续调用工具。证据足够时仅返回 JSON，例如 '
        '{"findings":["R1C1F1"],"visual":"not_reviewed"}。'
        '按用户问题从下面的编号选最有解释力的发现，最多8项；按呈现顺序填写。'
        '画面未提供或目标类别未指定时 visual 用 not_reviewed。否则按对应原帧填写 '
        'target_visible、target_not_visible 或 unclear。只判断目标在该帧是否可见。'
        '系统将根据核验过的发现生成结论和下一步。\n可选发现编号\n'
        f"{references}"
    )


def fallback_diagnostic(reports):
    summary = "\n\n".join(summarize_diagnostic(report) for report in reports)
    checks = dict.fromkeys(NEXT_CHECKS[f.code] for _, _, f in _references(reports).values()
                           if f.code in NEXT_CHECKS and f.severity in {"problem", "warning"})
    if checks:
        summary += "\n\n建议核查\n" + "\n".join(f"- {check}" for check in list(checks)[:3])
    return summary


def format_diagnostic_answer(text, reports):
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text.strip(), flags=re.DOTALL)
    try:
        plan = DiagnosticAnswer.parse_raw(fenced[1] if fenced else text)
    except (ValidationError, ValueError):
        return fallback_diagnostic(reports), False

    references = _references(reports)
    selected = [references[key] for key in dict.fromkeys(plan.findings) if key in references]
    lines = []
    camera_lines = {}
    for report_no, camera, finding in selected:
        key = (report_no, camera.id, camera.name)
        messages = camera_lines.setdefault(key, [])
        if finding.message not in messages:
            messages.append(finding.message)
    for report_no, report in enumerate(reports, 1):
        for camera in report.cameras:
            key = (report_no, camera.id, camera.name)
            if key not in camera_lines:
                camera_lines[key] = [finding.message for finding in camera.findings[:2]]
    for (report_no, _, name), findings in camera_lines.items():
        if findings:
            report = reports[report_no - 1]
            scope = f"（{report.start:%m-%d %H:%M} 至 {report.end:%m-%d %H:%M}）" if report.historical else ""
            lines.append(f"**{name}{scope}**　" + " ".join(findings))
    if not lines:
        lines.append("排障查询没有可呈现的设备发现，请核对设备编号或时间范围。")

    suspected_miss = False
    visual_report = next((report for report in reports if report.visual_status == "attached" and report.visual
                          and report.target_class), None)
    if visual_report and plan.visual != "not_reviewed":
        frame = visual_report.visual
        observations = {
            "target_visible": f"模型在该帧观察到疑似 {visual_report.target_class} 目标。",
            "target_not_visible": f"模型在该帧没有辨认出 {visual_report.target_class} 目标。",
            "unclear": f"仅凭该帧无法确认画面是否包含 {visual_report.target_class} 目标。",
        }
        text = f"画面核对（#{frame.frame_id}，{frame.captured_at:%m-%d %H:%M:%S}）{observations[plan.visual]}"
        camera = next((camera for camera in visual_report.cameras if camera.id == frame.device_id), None)
        if (camera and frame.kind == "matched" and plan.visual == "target_visible"
                and camera.stages.get("inference", {}).get("frame_id") == frame.frame_id
                and any(finding.code == "successful_empty" for finding in camera.findings)):
            suspected_miss = True
            text += "同一帧推理输出为零，存在疑似漏检，现有证据无法确定具体原因。"
        lines.append(text)
    checks = list(dict.fromkeys(NEXT_CHECKS[finding.code] for _, _, finding in selected if finding.code in NEXT_CHECKS))
    if suspected_miss:
        checks.insert(0, "用同一时段相邻原始帧核对是否持续漏检，并记录当时的模型类别及画面质量。")
    if checks:
        lines.append("建议核查\n\n" + "\n".join(f"- {check}" for check in checks[:3]))
    return "\n\n".join(lines), bool(selected) or not references
