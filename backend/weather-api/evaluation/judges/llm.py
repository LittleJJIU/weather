"""Independent, no-tool LLM judge. Gold is reviewed before the run."""
import json
import uuid


SYSTEM = """你是独立评测裁判。只评价给定回答，不补充答案。输出严格 JSON。
四个维度各给 1-5 整数分及简短理由：correctness、completeness、relevance、helpfulness。
Correctness 必须以实际工具证据、批准知识来源和人工参考答案为准；存在客观业务矛盾时给 1 分，
不能因表达流畅或其他维度较高而提高。Completeness 检查明确需求是否全部完成；Relevance 检查
是否直接回答问题；Helpfulness 同时考虑自然、简洁、用户可理解、可行动性、避免无必要技术术语，
并检查是否暴露内部 Agent、工具、重试、熔断、降级或校验细节，以及是否出现重复警告。"""


def attach_judgment(case, trace, config):
    if ("response" not in case.capabilities or "judge" in trace.stages
            or not trace.final_response):
        return trace
    if config["mode"] == "mock":
        trace.stage("judge", state="not_reached")
        return trace
    from app.services.inspection_llm import complete_summary
    payload = {"question": case.message, "reviewed_reference": case.expected.get("reference_answer"),
               "required_facts": case.expected.get("response_facts", []),
               "tool_evidence": trace.stages.get("tool_results").value if trace.stages.get("tool_results") else None,
               "answer": (trace.final_response or {}).get("content") or (trace.final_response or {}).get("message")}
    try:
        content, model = complete_summary([{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
                                          "evaluation-judge-" + uuid.uuid4().hex, SYSTEM)
        value = json.loads(content)
        if not isinstance(value, dict):
            raise ValueError("judge response is not an object")
        trace.stage("judge", value=value)
        trace.model_calls.append({"stage": "judge", "model": model, "input_tokens": None,
                                  "output_tokens": None, "cache_hit": None,
                                  "thinking_enabled": config.get("thinking_enabled")})
    except Exception as error:
        trace.stage("judge", state="failed", error=type(error).__name__)
    return trace
