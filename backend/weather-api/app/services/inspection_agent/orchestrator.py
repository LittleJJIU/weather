"""Small request-local OpenAI tool loop, with a hard limit of three model calls."""
import json
import re
from dataclasses import dataclass
from fastapi import HTTPException

from app.services.inspection_llm import complete_turn, fail, SYSTEM_PROMPT
from .token_budget import TokenBudgetManager, TokenBudgetError, TokenizerUnavailable
from .time_ranges import ToolInputError, now_shanghai
from .query_context import ALARM_TIME_SCOPE, ALARM_SUBJECT, requires_alarm_query, resolve_query_context
from .tool_registry import TOOLS, validate_arguments
from .tools.alarms import AlarmToolError

MAX_MODEL_CALLS = 3


@dataclass(frozen=True)
class ToolContext:
    user: object
    token: str
    user_message: str
    now: object


def is_query_progress(content):
    """A promise to fetch data is neither a function call nor a final result."""
    if not isinstance(content, str):
        return False
    text = content.strip().rstrip('.。…!！').strip()
    return bool(re.fullmatch(
        r'(?:好的[，,]?\s*)?(?:我(?:将|会|来|正在)?|正在|即将|准备|现在|马上)?'
        r'(?:调用(?:工具|get_recent_alarms)(?:来)?)?(?:查询|获取|检索|读取|统计)(?:一下)?'
        rf'(?:(?:{ALARM_TIME_SCOPE}|当前|实时)\s*的?\s*)?{ALARM_SUBJECT}(?:数据|记录|列表|明细|信息|情况)?'
        r'(?:[，,]?请稍(?:等|候))?', text))


def run_agent(messages, request_id, user, token, trace=None):
    # Trace is opt-in for local tests/reporting, never returned by the API or logged.
    trace = trace if trace is not None else []
    now = now_shanghai()
    # Server-only state can outlive the eight model-visible messages. It is
    # computed by Python from SQL/validated Redis, never accepted in /chat JSON.
    resolution = getattr(messages, 'query_resolution', None)
    messages = list(messages)
    original_question = messages[-1]['content']
    resolution = resolution or resolve_query_context(messages, now)
    if resolution.clarification:
        # A normal, durable assistant clarification, not an LLM-generated guess
        # or a failed query. No model or business tool is called in this branch.
        trace.append({'event': 'query_clarification'})
        return resolution.clarification, 'inspection-context-resolver'
    effective_question = resolution.effective_query
    context = ToolContext(user, token, effective_question, now)
    if effective_question != original_question:
        messages.insert(-1, {'role': 'system', 'content':
            '本轮是同一会话巡检查询的追问。根据此前用户问题，已解析的有效查询为：'
            + effective_question + '。本轮明确指定的条件优先；只补齐本轮没有指定的条件。'
            '类型改变但未指定时间时继承上一轮用户的时间表达；'
            '相对时间以本轮请求时间计算。工具参数必须与此有效查询一致，'
            '请重新调用 get_recent_alarms 取得实时过滤总数，不能从上轮有限明细推算。'})
        trace.append({'event': 'resolved_follow_up', 'effective_query': effective_question,
                      'inherited_time': resolution.inherited_time, 'inherited_type': resolution.inherited_type})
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
            messages = TokenBudgetManager().fit(messages, SYSTEM_PROMPT, tools)
            reply, model = complete_turn(messages, request_id, tools=tools)
        except TokenizerUnavailable:
            fail(503, 'inspection_tokenizer_unavailable', '巡检模型分词器暂不可用，请联系管理员。', request_id)
        except TokenBudgetError:
            fail(422, 'inspection_context_limit', '本次上下文超过模型容量，请缩短问题或新建会话。', request_id)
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
            progress_only = is_query_progress(reply.get('content'))
            wants_alarms = wants_alarms or progress_only
            # A tool request also signals a need for data, even if the intent
            # heuristic missed the wording. A failed invocation is not evidence.
            if (wants_alarms or has_requested_tools) and not has_successful_alarm_query:
                if round_number == MAX_MODEL_CALLS:
                    break
                messages.extend([reply, {'role': 'system', 'content':
                    '尚未成功取得实时告警数据，不能报告告警数量或明细。'
                    '“调用工具获取……”等说明文字不是工具调用。必须使用标准 tool_calls 调用 get_recent_alarms；'
                    '如有工具错误请修正参数，未指定时间时省略时间参数。'}])
                continue
            if progress_only:
                if round_number == MAX_MODEL_CALLS:
                    fail(502, 'alarm_answer_incomplete', '告警查询已完成，但模型未生成结果回答，请重新发送问题。', request_id)
                messages.extend([reply, {'role': 'system', 'content':
                    '告警工具已经返回成功结果。请根据已有 tool 消息回答实际查询结果，'
                    '不要只说准备调用工具或正在查询，也不要重复查询。'}])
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
                validated = validate_arguments(spec, raw, context.user_message, context.now, query_context=resolution)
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
