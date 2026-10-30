"""Small request-local OpenAI tool loop, with a hard limit of three model calls."""
import json
import re
from dataclasses import dataclass
from fastapi import HTTPException

from app.services.inspection_llm import complete_turn, fail
from .time_ranges import ToolInputError, now_shanghai
from .tool_registry import TOOLS, validate_arguments
from .tools.alarms import AlarmToolError

MAX_MODEL_CALLS = 3


@dataclass(frozen=True)
class ToolContext:
    user: object
    token: str
    user_message: str
    now: object


def requires_alarm_query(message):
    """Recognize record/count requests, including cracks without the word 告警."""
    if not re.search(r'告警|报警|裂缝', message):
        return False
    # Questions about definitions/methods do not need live records. A concrete
    # count/existence question can still accompany a knowledge question.
    if (re.search(r'是什么|什么是|为什么|怎么|如何|原理|定义', message)
            and not re.search(r'多少(?:条|处|个)|几条|几处|几个|有无|有没有|有哪些', message)):
        return False
    return bool(re.search(
        r'查|多少|几条|几处|几个|列出|统计|数量|总数|有无|有没有|有哪些|检测到|发现了', message))


def run_agent(messages, request_id, user, token, trace=None):
    # Trace is opt-in for local tests/reporting, never returned by the API or logged.
    trace = trace if trace is not None else []
    messages = list(messages)
    context = ToolContext(user, token, messages[-1]['content'], now_shanghai())
    tools = [spec.openai_schema() for spec in TOOLS.values()]
    # Give the model actual request time without changing the public chat history.
    tools[0]['function']['description'] += f' 当前请求时间：{context.now.isoformat()}。'
    has_requested_tools = False
    has_executed_tool = False
    has_successful_alarm_query = False
    used_ids = set()
    wants_alarms = requires_alarm_query(context.user_message)
    for round_number in range(1, MAX_MODEL_CALLS + 1):
        try:
            reply, model = complete_turn(messages, request_id, tools=tools)
        except HTTPException as error:
            # A server without tool parsing can still serve ordinary chat. The
            # retry consumes one of the same three rounds; alarm queries fail.
            if (not wants_alarms and not has_requested_tools and tools
                    and round_number < MAX_MODEL_CALLS and isinstance(error.detail, dict)
                    and error.detail.get('code') == 'model_tools_unavailable'):
                tools = None
                trace.append({'event': 'tools_unavailable', 'round': round_number})
                continue
            raise
        trace.append({'event': 'model', 'round': round_number, 'message': reply})
        calls = reply.get('tool_calls')
        if not calls:
            # A tool request also signals a need for data, even if the intent
            # heuristic missed the wording. A failed invocation is not evidence.
            if (wants_alarms or has_requested_tools) and not has_successful_alarm_query:
                if round_number == MAX_MODEL_CALLS:
                    break
                messages.extend([reply, {'role': 'system', 'content':
                    '尚未成功取得实时告警数据，不能报告告警数量或明细。'
                    '请根据工具错误修正参数并调用 get_recent_alarms；未指定时间时省略时间参数。'}])
                continue
            answer = reply['content']
            trace.append({'event': 'final', 'model_final_answer': reply['content'], 'final_answer': answer})
            return answer, model
        has_requested_tools = True
        if any(call['id'] in used_ids for call in calls):
            fail(502, 'model_invalid_response', '模型重复使用工具调用标识，请重试。', request_id)
        messages.append(reply)
        # Third model call may answer, but cannot launch more backend work.
        for call in calls:
            used_ids.add(call['id'])
            name, raw = call['function']['name'], call['function']['arguments']
            validated = None
            handler_executed = False
            try:
                if round_number == MAX_MODEL_CALLS:
                    raise AlarmToolError('tool_round_limit', '工具调用超过最大轮数，未执行此次查询。')
                spec = TOOLS.get(name)
                if spec is None:
                    raise AlarmToolError('unknown_tool', '工具不在允许调用的白名单中。')
                validated = validate_arguments(spec, raw, context.user_message, context.now)
                handler_executed = True
                has_executed_tool = True
                result = spec.handler(context, validated)
            except ToolInputError as error:
                result = {'success': False, 'code': 'invalid_tool_arguments', 'error': str(error)}
            except AlarmToolError as error:
                result = {'success': False, 'code': error.code, 'error': error.message}
            except Exception:
                # Neither exception strings nor upstream bodies may reach the LLM.
                result = {'success': False, 'code': 'alarm_tool_error', 'error': '告警查询异常，无法取得实时告警数据。'}
            alarm_query_succeeded = (handler_executed and name == 'get_recent_alarms'
                                     and isinstance(result, dict) and result.get('success') is True)
            has_successful_alarm_query = has_successful_alarm_query or alarm_query_succeeded
            # One result per tool_call_id, including validation and permission failures.
            messages.append({'role': 'tool', 'tool_call_id': call['id'],
                             'content': json.dumps(result, ensure_ascii=False, allow_nan=False)})
            trace.append({'event': 'tool', 'tool_call_id': call['id'], 'name': name,
                          'raw_arguments': raw, 'validated_arguments': validated, 'result': result,
                          'handler_executed': handler_executed, 'alarm_query_succeeded': alarm_query_succeeded})
    if (wants_alarms or has_requested_tools) and not has_successful_alarm_query:
        trace.append({'event': 'alarm_query_incomplete', 'has_requested_tools': has_requested_tools,
                      'has_executed_tool': has_executed_tool, 'has_successful_alarm_query': False})
        fail(502, 'alarm_query_incomplete', '实时裂缝告警查询未完成，无法取得有效业务数据，请重试。', request_id)
    fail(502, 'agent_round_limit', '工具调用超过最大轮数，无法完成回答，请重试。', request_id)
