"""Deterministic task executor using the existing ToolRuntime boundary only."""
import json
from .execution_plan import TECHNICAL_TOOL_MAP
from .execution import default_dependencies, ToolContext
from .agent_schemas import TaskResult
from .agent_profile import ContractViolation
from .tool_registry import ToolRegistry, validate_arguments
from .time_ranges import ToolInputError
from .request_control import check_request, RequestLimitError
from .task_audit import runtime_receipt, audit_technical


def execute_technical_task(messages, request_id, user, token, profile, task, trace=None, receipts=None, dependencies=None):
    trace = trace if trace is not None else []
    receipts = receipts if receipts is not None else []
    deps = dependencies or default_dependencies()
    try:
        check_request()
        profile.input_contract.validate(messages, user, task)
        expected = TECHNICAL_TOOL_MAP.get(task.task_type)
        if task.agent_name != profile.name or expected is None or task.tool_name != expected or expected not in profile.tool_scope:
            raise ContractViolation('agent_tool_scope_invalid')
        registry = ToolRegistry.from_mapping(deps.tools)
        spec = registry.get(expected)
        if spec is None: raise ContractViolation('agent_tool_unavailable')
        arguments = task.argument_dict()
        if task.task_type == 'perception_query':
            files = [item for item in getattr(messages, 'attachments', ()) if item.get('kind') == 'image'
                     and item.get('available') is not False and not item.get('metadata', {}).get('derived')]
            if len(files) != 1 or arguments.get('attachment_id') != files[0]['id']:
                raise ContractViolation('agent_attachment_invalid')
        resolution = getattr(messages, 'query_resolution', None)
        now = deps.clock()
        context = ToolContext(user, token, resolution.effective_query if task.task_type == 'alarm_query' and resolution else messages[-1]['content'],
                              now, getattr(messages, 'attachment_access', None))
        arguments = validate_arguments(spec, json.dumps(arguments, ensure_ascii=False, allow_nan=False),
                                       context.user_message, now, query_context=resolution if task.task_type == 'alarm_query' else None)
        check_request()
        execution = deps.runtime_provider().execute(spec, context, arguments)
        check_request()
        receipt = runtime_receipt(task, arguments, execution)
        receipts.append(receipt)
        trace.append({'event': 'tool', 'name': expected, 'tool_call_id': task.task_id,
                      'validated_arguments': arguments, 'result': execution.result,
                      'handler_executed': execution.handler_executed, 'cached': execution.cached,
                      'latency_ms': execution.latency_ms, 'breaker_backend': execution.breaker_backend,
                      'alarm_query_succeeded': expected == 'get_recent_alarms' and execution.result.get('success') is True and execution.handler_executed})
        result = audit_technical(task, receipts)
        profile.output_contract.validate(result, profile.name, task)
        return result
    except RequestLimitError:
        raise
    except (ContractViolation, ToolInputError) as error:
        code = getattr(error, 'code', 'invalid_tool_arguments')
    except Exception:
        code = 'technical_evidence_invalid'
    return TaskResult(profile.name, 'failed', '', error_code=code, task_id=task.task_id, task_type=task.task_type)
