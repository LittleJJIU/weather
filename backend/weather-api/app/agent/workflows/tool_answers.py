"""Small, factual fallbacks for the ordinary Traffic read-only tools."""
import json


REPORTABLE_TOOLS = frozenset({
    "list_traffic_devices", "get_traffic_events", "get_traffic_summary", "list_traffic_simulations",
})
MAX_LISTED = 10


def summarize_tool(name, data):
    values = json.loads(data)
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
        title = "仿真记录查询"
        entries = [f"- {row['id']} · {row['status']} · {row['created_at']}" for row in rows[:MAX_LISTED]]
    if not entries:
        return f"{title}暂无符合条件的记录。"
    return f"{title}返回 {len(rows)} 条，下面列出 {len(entries)} 条。\n\n" + "\n".join(entries)
