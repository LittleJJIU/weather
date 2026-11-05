"""User-visible, editable review questions; no model requests or hidden verdicts."""


def build_review_draft(attachment, context, event_id):
    mode = context.get("_tracking", {}).get("mode", "unavailable")
    if mode == "tracked":
        focus = "请聚焦黄色框提示的车辆。框仅辅助定位；缺框时可根据外观、位置及连续运动继续辨认，确实无法区分车辆时再说明身份不确定。"
    elif mode == "trigger_only":
        focus = "此录像仅有触发时刻的黄色框单帧定位。请以该车辆为起点，结合外观、位置及连续运动辨认前后帧中的同一车辆。"
    elif mode == "scene":
        focus = "请聚焦相关车道的整体交通状态，结合可见排队、车辆运动及车道占用核验拥堵告警，不指定单辆目标车辆。"
    else:
        focus = "此录像缺少可靠的目标框定位。请依据可见画面核验；无法识别原告警对象时明确说明证据不足，不自行指定某辆车。"
    if context["kind"] == "逆行":
        focus += ("先引用至少两个目标可辨认的时刻说明车辆实际运动方向，再与其所在车道的配置方向比较。"
                  "逆行不要求变道或跨实线；绿色箭头S是方向起点，不是实线起点。")
    if mode == "tracked" and attachment.kind == "video":
        focus += ("\n每个采样帧附黄色框底边中心坐标，并提供连续测量段及相对配置箭头的净位移夹角"
                  "（0度同向、180度相反）。这些数值来自原检测跟踪，非独立复核证据，请与画面核对；"
                  "不要把箭头S/E坐标当成车辆轨迹，也不要虚构缺框帧的坐标。"
                  "区分相对配置方向的判断与实际道路合法方向是否配置正确，画面与测量冲突时说明冲突。")
    rules = context.get("_rules") or {}
    directions = rules.get("legal_directions", [])
    if directions:
        origin = "事发时配置" if rules.get("source") == "event_snapshot" else "当前配置，非事发快照"
        arrows = "；".join(f"{d['label']}（{d['lane']}）：S({d['start']['x']:.3f},{d['start']['y']:.3f})→E({d['end']['x']:.3f},{d['end']['y']:.3f})，指向{d['image_direction']}" for d in directions)
        focus += f"\n合法方向参考（{origin}）：绿色箭头从S起点指向E终点；坐标原点在左上角，x向右增大、y向下增大。{arrows}。"
    prompt = (f"请复核事件 #{event_id}（系统记录类型：{context['kind']}；记录时间：{context['recordedAt'] or '未知'}）。\n"
              f"{focus}\n"
              "请综合整段录像给出一份分析总结：1.复核结论（支持原告警/反驳原告警/证据不足），证据不足不等于反驳原告警；"
              "2.按时间顺序列出可见事实，并引用证据帧编号和视频内时间点；"
              "3.疑点与缺失证据；4.人工核对建议。")
    return {"attachment": attachment, "prompt": prompt,
            "event": {key: value for key, value in context.items() if not key.startswith("_")}}
