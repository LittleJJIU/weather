"""Typed, task-scoped audit of real tool receipts. No model final event is needed."""
from copy import deepcopy
from dataclasses import replace
from .execution_plan import TECHNICAL_TOOL_MAP, TOOL_FACT_TYPES, thaw
from .agent_schemas import AgentResult, TaskResult
from .tool_results import validate_result, _collect_knowledge_sources
from .tool_runtime import ToolExecution

_RUNTIME_SEAL = object()


class TechnicalReceipt:
    __slots__ = ('task_id', 'tool_name', 'arguments', 'execution', '_seal')
    def __init__(self, task_id, tool_name, arguments, execution, *, _seal=None):
        self.task_id, self.tool_name = task_id, tool_name
        self.arguments, self.execution, self._seal = deepcopy(arguments), replace(execution, result=deepcopy(execution.result)), _seal


def runtime_receipt(task, arguments, execution):
    if not isinstance(execution, ToolExecution): raise ValueError('invalid runtime receipt')
    return TechnicalReceipt(task.task_id, task.tool_name, arguments, execution, _seal=_RUNTIME_SEAL)


def audit_technical(task, receipts):
    name = TECHNICAL_TOOL_MAP.get(task.task_type)
    if name != task.tool_name: raise ValueError('task tool mismatch')
    selected = [receipt for receipt in receipts if isinstance(receipt, TechnicalReceipt)
                and receipt._seal is _RUNTIME_SEAL and receipt.task_id == task.task_id and receipt.tool_name == name]
    if len(selected) != 1: raise ValueError('missing current task receipt')
    receipt = selected[0]
    execution = receipt.execution
    value = deepcopy(execution.result)
    validate_result(name, value)
    event = {'name': name, 'validated_arguments': receipt.arguments, 'result': value,
             'handler_executed': execution.handler_executed, 'cached': execution.cached,
             'alarm_query_succeeded': name == 'get_recent_alarms' and value.get('success') is True and execution.handler_executed}
    if value.get('success') is not True:
        return TaskResult(task.agent_name, 'failed', '', evidence={'tool_executions': [event]},
                          error_code=value.get('code', 'tool_failed'), task_id=task.task_id, task_type=task.task_type)
    if not execution.handler_executed or execution.cached: raise ValueError('live tool evidence required')
    if name == 'get_recent_alarms':
        args = receipt.arguments
        if (type(value.get('total')) is not int or value['total'] < 0 or not isinstance(value.get('records'), list)
                or type(value.get('returned_count')) is not int or value['returned_count'] != len(value['records'])
                or value['total'] < value['returned_count'] or (value['total'] > 0 and not value['records'])
                or value['returned_count'] > args.get('limit', 5)
                or any(value.get(key) != args.get(key) for key in ('type', 'start_time', 'end_time'))):
            raise ValueError('invalid live alarm evidence')
        fact = {'fact_type': 'alarm_result', 'producer': task.agent_name, 'task_id': task.task_id,
                'tool_name': name, 'data': {key: deepcopy(value.get(key)) for key in
                    ('total', 'start_time', 'end_time', 'type', 'returned_count', 'records', 'default_time_range_applied')}}
    else:
        if value['attachment_id'] != receipt.arguments.get('attachment_id'): raise ValueError('wrong current image')
        fact = {'fact_type': 'segmentation_result', 'producer': task.agent_name, 'task_id': task.task_id,
                'tool_name': name, 'metrics': deepcopy(value['metrics']), 'result_id': value['result_id'],
                'overlay_id': value['overlay_attachment_id']}
    evidence = {'tool_executions': [event], 'verified_facts': [fact],
                'alarm_query_succeeded': name == 'get_recent_alarms',
                'perception_succeeded': name == 'segment_crack_image'}
    return TaskResult(task.agent_name, 'success', '', evidence=evidence, task_id=task.task_id, task_type=task.task_type)


def extract_tool_facts(result, *, task_id='', task_type=''):
    """Compatibility handoffs still derive identity from audited tools, not names."""
    if result.status not in {'success', 'degraded'}: return []
    facts = []
    for event in result.evidence.get('tool_executions', ()):
        name, value = event.get('name'), thaw(event.get('result', {}))
        if name not in TECHNICAL_TOOL_MAP.values() or not event.get('handler_executed') or event.get('cached') or value.get('success') is not True:
            continue
        if task_type and TECHNICAL_TOOL_MAP.get(task_type) != name: continue
        validate_result(name, value)
        common = {'fact_type': TOOL_FACT_TYPES[name], 'producer': result.agent_name,
                  'task_id': task_id or result.agent_name, 'tool_name': name, 'agent': result.agent_name}
        if name == 'get_recent_alarms':
            common['data'] = {key: deepcopy(value.get(key)) for key in
                              ('total', 'start_time', 'end_time', 'type', 'returned_count', 'records', 'default_time_range_applied')}
        else:
            common.update(metrics=deepcopy(value['metrics']), result_id=value.get('result_id'), overlay_id=value.get('overlay_attachment_id'))
        facts.append(common)
    return facts
