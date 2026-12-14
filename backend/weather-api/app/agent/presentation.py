"""Keep Traffic answers and incremental previews in the language of the interface."""
import re

RECONSTRUCTION_PAGE = "仿真工厂 → 事件重建 → 重建记录"
SCENE_PAGE = "仿真工厂 → 场景生成 → 历史记录"

INTERFACE_GUIDE = f"""面向操作页面的用户。只给业务结论、证据范围和用户能执行的操作。
用户问页面入口、按钮或操作方法时，用 show_traffic_page 提供可点击的界面指引。结合上下文理解用户要完成的操作，明确提到的页面名原样填写。仅问如何操作不查询业务数据。多个目标可分别选择。未收录的功能不编造菜单、企业服务或外部入口。
告警的3D仿真是事件重建，查哪些告警已完成时直接用 list_traffic_reconstructions，禁止用场景生成结果判断告警关联。
查看路径为“{RECONSTRUCTION_PAGE}”，状态选“已完成”，可填事件编号并点“查询”，点击带事件编号的记录查看。手动上传不算告警。
“智能监控”和“仿真工厂”是两个并列的顶层菜单。独立生成的场景在“{SCENE_PAGE}”。
所有工具和收据仅供内部核实，历史回答可能有误。不要教用户调用工具。禁止输出工具名、接口、内部字段、指令、代码、JSON、收据或任务标识。事件编号可展示。"""

# Match machine artifacts in generated text, never keywords in the user's request.
_INTERNAL = re.compile(
    r"(?:[a-z]{1,32}_traffic_|request_deeper_analysis|traffic_[a-z_]+|智能监控\s*(?:→|>|/|下的)\s*仿真工厂|"
    r"(?<![a-z0-9_])(?:event_id|device_id|receipt_id|job_id|source_kind|direct_answer|"
    r"tool_calls?|clientRequestId|sim_\d+)(?![a-z0-9_])|"
    r"/api/|[\x60]{3}|\{\s*[\x22'][^\x22'\n]{1,80}[\x22']\s*:|"
    r"(?:直接调用|调用|使用|执行)(?:以下|内部|查询)?(?:工具|接口|API)|工具调用|调用指令)",
    re.IGNORECASE,
)


# Generated menu instructions must be backed by the navigation catalog.
MENU_INSTRUCTION = re.compile(
    r"(?:点击|单击|进入|打开|选择|前往|切换到|搜索)[^。！？，\n]{0,16}[“「【\"]|"
    r"(?:菜单|导航栏|页面路径)[^。！？，\n]{0,16}(?:点击|选择|进入)|"
    r"(?:路径|入口|菜单|前往|打开|进入)[^。！？\n]{0,30}→"
)


def has_internal_details(text):
    return bool(_INTERNAL.search(text))


def public_preview(text):
    # A function name or JSON key may span multiple SSE chunks.
    if has_internal_details(text) or MENU_INSTRUCTION.search(text):
        return ""
    prefix = re.split(r"[\x60{]", text, maxsplit=1)[0]
    return re.sub(r"(?<![a-zA-Z_0-9])[a-zA-Z_][a-zA-Z_0-9]*\Z", "", prefix)
