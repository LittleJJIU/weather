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


def run_agent(messages, request_id, user, token, trace=None):
    # Trace is opt-in for local tests/reporting, never returned by the API or logged.
    trace = trace if trace is not None else []
    messages = list(messages)
    context = ToolContext(user, token, messages[-1]['content'], now_shanghai())
    tools = [spec.openai_schema() for spec in TOOLS.values()]
    # Give the model actual request time without changing the public chat history.
    tools[0]['function']['description'] += f' 当前请求时间：{context.now.isoformat()}。'
    has_tool_results = False
    used_ids = set()
    wants_alarms = bool(re.search(r'查|多少|几条|列出|统计|有无|有没有', context.user_message)
                       and re.search(r'告警|报警', context.user_message))
    for round_number in range(1, MAX_MODEL_CALLS + 1):
        try:
            reply, model = complete_turn(messages, request_id, tools=tools)
        except HTTPException as error:
            # A server without tool parsing can still serve ordinary chat. The
            # retry consumes one of the same three rounds; alarm queries fail.
            if (not wants_alarms and not has_tool_results and tools
                    and round_number < MAX_MODEL_CALLS and isinstance(error.detail, dict)
                    and error.detail.get('code') == 'model_tools_unavailable'):
                tools = None
                trace.append({'event': 'tools_unavailable', 'round': round_number})
                continue
            raise
        trace.append({'event': 'model', 'round': round_number, 'message': reply})
        calls = reply.get('tool_calls')
        if not calls:
            if not has_tool_results and wants_alarms and round_number < MAX_MODEL_CALLS:
                messages.extend([reply, {'role': 'system', 'content':
                    '此请求需要真实告警数据。请调用 get_recent_alarms；未指定时间时省略时间参数，先执行查询。'}])
                continue
            answer = reply['content']
            trace.append({'event': 'final', 'model_final_answer': reply['content'], 'final_answer': answer})
            return answer, model
        if any(call['id'] in used_ids for call in calls):
            fail(502, 'model_invalid_response', '模型重复使用工具调用标识，请重试。', request_id)
        messages.append(reply)
        # Third model call may answer, but cannot launch more backend work.
        for call in calls:
            used_ids.add(call['id'])
            name, raw = call['function']['name'], call['function']['arguments']
            validated = None
            try:
                if round_number == MAX_MODEL_CALLS:
                    raise AlarmToolError('tool_round_limit', '工具调用超过最大轮数，未执行此次查询。')
                spec = TOOLS.get(name)
                if spec is None:
                    raise AlarmToolError('unknown_tool', '工具不在允许调用的白名单中。')
                validated = validate_arguments(spec, raw, context.user_message, context.now)
                result = spec.handler(context, validated)
            except ToolInputError as error:
                result = {'success': False, 'code': 'invalid_tool_arguments', 'error': str(error)}
            except AlarmToolError as error:
                result = {'success': False, 'code': error.code, 'error': error.message}
            except Exception:
                # Neither exception strings nor upstream bodies may reach the LLM.
                result = {'success': False, 'code': 'alarm_tool_error', 'error': '告警查询异常，无法取得实时告警数据。'}
            # One result per tool_call_id, including validation and permission failures.
            messages.append({'role': 'tool', 'tool_call_id': call['id'],
                             'content': json.dumps(result, ensure_ascii=False, allow_nan=False)})
            trace.append({'event': 'tool', 'tool_call_id': call['id'], 'name': name,
                          'raw_arguments': raw, 'validated_arguments': validated, 'result': result})
            has_tool_results = True
    fail(502, 'agent_round_limit', '工具调用超过最大轮数，无法完成回答，请重试。', request_id)
