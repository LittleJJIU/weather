"""One server-owned domain request; original question and memory stay intact."""
from copy import deepcopy
from dataclasses import asdict, dataclass, field


def dependency_summary(evidence):
    """Only audited business values and source metadata; no raw runtime trace."""
    result = {'alarm_queries': [], 'perception_results': [], 'knowledge_sources': []}
    for value in evidence.get('alarm_queries', ()):
        result['alarm_queries'].append({key: deepcopy(value.get(key)) for key in
            ('success', 'total', 'start_time', 'end_time', 'type', 'returned_count', 'records')})
    for value in evidence.get('perception_results', ()):
        metrics = value.get('metrics', {})
        result['perception_results'].append({'result_id': value.get('result_id'),
            'attachment_id': value.get('attachment_id'), 'overlay_attachment_id': value.get('overlay_attachment_id'),
            'metrics': {key: metrics.get(key) for key in ('detected', 'type', 'min_width_px', 'max_width_px',
                'avg_width_px', 'width_unit', 'crack_pixels', 'image_width', 'image_height')}})
    for value in evidence.get('verified_results', ()):
        for tool in value.get('tool_results', ()):
            if tool.get('source') == 'inspection_knowledge' and tool.get('success'):
                result['knowledge_sources'].extend(deepcopy(tool.get('chunks', [])))
    return result


@dataclass(frozen=True)
class AgentRequestContext:
    original_message: str
    primary_intent: str
    secondary_intents: tuple
    entities: dict
    conversation_context: object
    agent_profile: object
    verified_dependency_results: dict
    scheduled_agents: tuple = ()
    task_id: str = ''
    task_type: str = ''
    fact_catalog: dict = field(default_factory=dict)

    def role_packet(self):
        profile = self.agent_profile
        return {'current_task': {'task_id': self.task_id, 'task_type': self.task_type}, 'presentation_facts': deepcopy(self.fact_catalog), 'original_message': self.original_message, 'primary_intent': self.primary_intent,
            'secondary_intents': self.secondary_intents, 'entities': deepcopy(self.entities),
            'agent_profile': {key: asdict(profile)[key] for key in ('name', 'role', 'mission', 'workflow',
                'input_contract', 'output_contract', 'handoff_conditions', 'tool_scope')},
            'verified_dependency_results': deepcopy(self.verified_dependency_results),
            'scheduled_agents': self.scheduled_agents}
