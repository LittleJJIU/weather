"""Small server-only execution state stored atomically in the existing SQL receipt.

No transcript claims, historical attachment identifiers, tool payloads or model
reasoning become execution state. A new task must still use current capabilities.
"""
from copy import deepcopy

PRIVATE_TASK_STATE = '_inspection_task_state'
AGENT_TOOLS = {
    'perception_agent': {'segment_crack_image'},
    'inspection_agent': {'get_recent_alarms'},
    'knowledge_agent': {'search_inspection_knowledge'},
}
TASKS = {'perception_query', 'alarm_query', 'knowledge_query', 'document_analysis'}
STATUSES = {'success', 'degraded', 'failed', 'clarification', 'unsupported'}


def public_receipt(response):
    return {key: value for key, value in response.items() if key != PRIVATE_TASK_STATE}


def validated_state(value):
    if not isinstance(value, dict) or set(value) != {'version', 'status', 'tasks'}:
        return None
    if (type(value['version']) is not int or value['version'] != 1
            or not isinstance(value['status'], str) or value['status'] not in STATUSES):
        return None
    if not isinstance(value['tasks'], list) or len(value['tasks']) > 2:
        return None
    for task in value['tasks']:
        if (not isinstance(task, dict) or set(task) != {'agent_name', 'task_type', 'status', 'tools'}
                or not isinstance(task['agent_name'], str) or task['agent_name'] not in AGENT_TOOLS
                or not isinstance(task['task_type'], str) or task['task_type'] not in TASKS
                or not isinstance(task['status'], str) or task['status'] not in STATUSES
                or not isinstance(task['tools'], list) or len(task['tools']) > 1
                or any(not isinstance(tool, str) or tool not in AGENT_TOOLS[task['agent_name']] for tool in task['tools'])):
            return None
    return deepcopy(value)


def execution_state(outcome, intent):
    tasks = []
    for result in outcome.agent_results:
        name = result.agent_name
        if name not in AGENT_TOOLS:
            continue
        task_type = {'perception_agent': 'perception_query', 'inspection_agent': 'alarm_query',
                     'knowledge_agent': 'knowledge_query'}[name]
        if (name == 'knowledge_agent' and intent is not None and 'document_analysis' in
                {intent.primary_intent.value, *(item.value for item in intent.secondary_intents)}):
            task_type = 'document_analysis'
        tools = sorted({item['name'] for item in result.evidence.get('tool_executions', [])
                        if item.get('name') in AGENT_TOOLS[name] and item.get('result', {}).get('success') is True
                        and (item.get('handler_executed') or item.get('cached'))})
        tasks.append({'agent_name': name, 'task_type': task_type, 'status': result.status, 'tools': tools})
    return validated_state({'version': 1, 'status': outcome.status, 'tasks': tasks})


def continuation_intent(state, attachments):
    """Narrow UNKNOWN recovery only after the LLM explicitly declares continuation."""
    state = validated_state(state)
    if not state or state['status'] not in {'success', 'degraded'} or len(state['tasks']) != 1:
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
