"""Small, factual fallbacks for the ordinary Traffic read-only tools."""
import json

from ..presentation import RECONSTRUCTION_PAGE, SCENE_PAGE


REPORTABLE_TOOLS = frozenset({
    "show_traffic_page", "list_traffic_reconstructions", "list_traffic_devices",
    "get_traffic_events", "get_traffic_summary", "list_traffic_simulations",
})
MAX_LISTED = 10


STATUS_LABELS = {
    "completed": "已完成", "queued": "排队中", "running": "重建中", "cancelled": "已取消",
    "failed": "失败", "needs_evidence": "证据不足", "deleting": "清理中", "all": "全部状态",
}


def reconstruction_answer(data):
    status = STATUS_LABELS[data["status"]]
    target = f"事件 #{data['event_id']}" if data["event_id"] else "告警"
    total, start = data["total"], data["offset"]
    scope = f"当前账号下有 {total} 条告警的 3D 仿真已完成" if status == "已完成" else (
        f"当前账号下有 {total} 条告警符合重建筛选条件（{status}）"
    )
    if not total:
        intro = f"当前账号下未查到{target}的 3D 重建记录（{status}）。"
    elif not data["items"]:
        intro = f"{scope}，已超出最后一页。"
    else:
        intro = f"{scope}。" if not data["event_id"] else f"{target}的 3D 仿真查询结果如下。"
        if start or len(data["items"]) < total:
            intro += f"本页列出第 {start + 1} 至 {start + len(data['items'])} 条。"
    entries = []
    for row in data["items"]:
        when = row["event_time"] or row["created_at"]
        label = "告警时间" if row["event_time"] else "重建创建时间"
        entries.append(f"- #{row['event_id']} · {row['kind']} · {label} {when.replace('T', ' ')[:19]}"
                       f" · {STATUS_LABELS[row['status']]}")
    guide = f"在“{RECONSTRUCTION_PAGE}”选择“{status}”，可输入事件编号并点击“查询”，再点击记录查看详情。"
    return "\n\n".join(filter(None, (intro, "\n".join(entries), guide)))


def summarize_tool(name, data):
    values = json.loads(data)
    if name == "show_traffic_page":
        return values["guide"]
    if name == "list_traffic_reconstructions":
        return reconstruction_answer(values)
    if name == "get_traffic_summary":
        count = values["sample_count"]
        if not count:
            return f"从 {values['since']} 起，查询范围内暂无交通统计采样。"
        return (
            f"从 {values['since']} 起，共查询到 {count} 条交通统计采样。"
            f"每条采样平均车辆数为 {values['average_vehicle_count_per_sample']}，"
            f"采样平均速度为 {values['average_speed']}，"
            f"平均拥堵指标为 {values['average_congestion_level']}。"
        )
    rows = values["items"]
    if name == "list_traffic_devices":
        title = "设备查询"
        entries = [f"- {row['name']}（{row['id']}） · {row['status']}" for row in rows[:MAX_LISTED]]
    elif name == "get_traffic_events":
        title = f"从 {values['since']} 起的事件查询" if values.get("since") else f"事件 #{values['event_id']} 查询"
        entries = [f"- #{row['id']} · {row['kind']} · {row['timestamp']}" for row in rows[:MAX_LISTED]]
    else:
        title = f"“{SCENE_PAGE}”的独立场景查询"
        entries = [f"- {row['created_at'].replace('T', ' ')[:19]} · 时长 {row['duration_seconds']} 秒"
                   if row.get('duration_seconds') is not None else f"- {row['created_at'].replace('T', ' ')[:19]}"
                   for row in rows[:MAX_LISTED]]
    if not entries:
        return f"{title}暂无符合条件的记录。"
    return f"{title}返回 {len(rows)} 条，下面列出 {len(entries)} 条。\n\n" + "\n".join(entries)
