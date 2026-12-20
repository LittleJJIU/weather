"""Small server-only execution state stored atomically in the existing SQL receipt.

No transcript claims, historical attachment identifiers, tool payloads or model
reasoning become execution state. A new task must still use current capabilities.
"""
from copy import deepcopy
import re

PRIVATE_TASK_STATE = '_inspection_task_state'
PRIVATE_ALARM_QUERY = '_inspection_alarm_query'

def _agent_tools():
    # Lazy import: routing/intent import this module during agent bootstrap.
    # Receipt validation reuses trusted Profiles, not a second permission table.
    from .business_agents import get_agent_registry
    from .business_agents import get_legacy_agent_registry
    return {name: profile.tool_scope for registry in (get_legacy_agent_registry(), get_agent_registry()) for name, profile in registry.profiles.items()}


TASKS = {'general_chat', 'perception_query', 'alarm_query', 'knowledge_query', 'document_analysis'}
STATUSES = {'success', 'degraded', 'failed', 'clarification', 'unsupported'}


def public_receipt(response):
    return {key: value for key, value in response.items() if key not in (PRIVATE_TASK_STATE, PRIVATE_ALARM_QUERY)}


def validated_state(value):
    agent_tools = _agent_tools()
    if not isinstance(value, dict) or set(value) not in ({'version', 'status', 'tasks'}, {'version', 'status', 'tasks', 'continuation_blocked'}):
        return None
    if (type(value['version']) is not int or value['version'] != 1
            or not isinstance(value['status'], str) or value['status'] not in STATUSES):
        return None
    if 'continuation_blocked' in value and type(value['continuation_blocked']) is not bool:
        return None
    if not isinstance(value['tasks'], list) or len(value['tasks']) > 8:
        return None
    for task in value['tasks']:
        if (not isinstance(task, dict) or set(task) != {'agent_name', 'task_type', 'status', 'tools'}
                or not isinstance(task['agent_name'], str) or task['agent_name'] not in agent_tools
                or not isinstance(task['task_type'], str) or task['task_type'] not in TASKS
                or not isinstance(task['status'], str) or task['status'] not in STATUSES | {'skipped'}
                or not isinstance(task['tools'], list) or len(task['tools']) > 1
                or any(not isinstance(tool, str) or tool not in agent_tools[task['agent_name']] for tool in task['tools'])):
            return None
        if task['agent_name']=='technical_agent':
            from .execution_plan import TECHNICAL_TOOL_MAP
            tool = TECHNICAL_TOOL_MAP.get(task['task_type'])
            if tool is None or any(item != tool for item in task['tools']): return None
    return deepcopy(value)


def execution_state(outcome, intent, message=''):
    agent_tools = _agent_tools()
    tasks = []
    for result in outcome.agent_results:
        name = result.agent_name
        if name not in agent_tools:
            continue
        task_type = getattr(result, 'task_type', '') or {'perception_agent': 'perception_query', 'inspection_agent': 'alarm_query',
                     'knowledge_agent': 'knowledge_query', 'general_agent': 'general_chat'}.get(name)
        if (name == 'knowledge_agent' and intent is not None and 'document_analysis' in
                {intent.primary_intent.value, *(item.value for item in intent.secondary_intents)}):
            task_type = 'document_analysis'
        tools = sorted({item['name'] for item in result.evidence.get('tool_executions', [])
                        if item.get('name') in agent_tools[name] and item.get('result', {}).get('success') is True
                        and (item.get('handler_executed') or item.get('cached'))})
        tasks.append({'agent_name': name, 'task_type': task_type, 'status': result.status, 'tools': tools})
    state = {'version': 1, 'status': outcome.status, 'tasks': tasks}
    if (visual_cancelled(message) or (not tasks and intent is not None
            and intent.primary_intent.value in {'patrol_command', 'device_query', 'report_query', 'document_analysis'})):
        state['continuation_blocked'] = True
    return validated_state(state)


def continuation_intent(state, attachments):
    """Current-file preconditions for bounded, server-backed task continuation."""
    state = validated_state(state)
    if not state or state.get('continuation_blocked') or state['status'] not in {'success', 'degraded'} or len(state['tasks']) != 1:
        return None
    task = state['tasks'][0]
    if task['status'] != 'success': return None
    kind = {'perception_query': 'image', 'document_analysis': 'text'}.get(task['task_type'])
    current = [item for item in attachments if item.get('available') is not False
               and not item.get('metadata', {}).get('derived')]
    if kind and len(current) == 1 and current[0]['kind'] == kind:
        if kind == 'image' and task['tools'] != ['segment_crack_image']: return None
        return task['task_type']
    return None


def visual_cancelled(message):
    # Explicit negative control, not positive intent classification.
    return bool(re.search(r'(?:不要|不需要|不用|别|禁止|不做).{0,8}(?:检测|分割|识别|分析图片)', message))


def brief_continuation(message):
    # A small fallback for deictic-only turns. Full-match prevents new questions
    # or instructions from being overwritten by a historical task.
    compact = re.sub(r'[\s，,。.!！?？]', '', message)
    return bool(re.fullmatch(r'(?:还有)?(?:这|那)(?:张|个|份)(?:呢|也一样|也来一下|也处理一下)?', compact))
