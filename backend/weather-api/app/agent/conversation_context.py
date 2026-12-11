"""Build a bounded model context from committed Traffic conversation rows."""
from .schemas import ChatRequest


def build_chat_context(payload, recent):
    history, situations, devices = [], [], []
    budget = 16000
    for previous in recent:
        answer = previous.result or {}
        if not situations:
            for card in answer.get("situations", [])[:4]:
                scope = {}
                for key in ("primary", "comparison"):
                    if card.get(key):
                        window = card[key]
                        scope[key] = dict(deviceId=window["device"]["id"], start=window["start"], end=window["end"])
                if "primary" in scope:
                    situations.append(scope)
        if not devices:
            devices = list(dict.fromkeys(camera["id"] for report in answer.get("trafficDiagnostics", [])
                                         for camera in report.get("cameras", [])))[:4]
        if len(history) >= 12 or budget <= 0:
            continue
        if previous.origin == "imported":
            messages = [{"role": "user", "content": f"用户导入的历史资料（原角色 {previous.role}）：{previous.content}"[:4000]}]
        else:
            messages = [{"role": "user", "content": previous.content[:4000]}]
            if answer.get("message"):
                messages.append({"role": "assistant", "content": answer["message"][:4000]})
        size = sum(len(item["content"]) for item in messages)
        if len(history) + len(messages) <= 12 and size <= budget:
            history[0:0] = messages
            budget -= size
        else:
            budget = 0
    return ChatRequest.parse_obj(dict(payload, history=history, situationScopes=situations, diagnosticDevices=devices))
