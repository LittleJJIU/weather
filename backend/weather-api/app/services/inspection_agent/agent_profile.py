"""Immutable server-owned agent contracts and a sealed, extensible registry."""
from dataclasses import dataclass
from collections.abc import Mapping
from types import MappingProxyType


class ContractViolation(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class InputContract:
    task_types: tuple
    attachment_tasks: tuple = ()  # (task_type, kind, maximum)
    prerequisites: tuple = ()    # Required intent types, declared by server code.

    def __post_init__(self):
        if any(not isinstance(value, tuple) for value in (self.task_types, self.attachment_tasks, self.prerequisites)):
            raise ValueError('contracts must be immutable tuples')

    def validate(self, messages, user, task):
        kind = getattr(task, 'task_type', '')
        if kind and kind not in self.task_types:
            raise ContractViolation('agent_task_not_supported')
        if not messages or messages[-1].get('role') != 'user':
            raise ContractViolation('agent_context_invalid')
        if (type(getattr(user, 'id', None)) is not int or user.id <= 0):
            raise ContractViolation('agent_identity_invalid')
        for task_type, required_kind, maximum in self.attachment_tasks:
            if kind != task_type: continue
            files = [item for item in getattr(messages, 'attachments', ())
                     if item.get('kind') == required_kind and item.get('available') is not False
                     and not item.get('metadata', {}).get('derived')]
            if not files or len(files) > maximum:
                raise ContractViolation('agent_attachment_invalid')
        for required in getattr(task, 'required_evidence', ()):
            key = {'alarm_query': 'alarm_queries', 'perception_query': 'perception_results'}.get(required)
            dependency = getattr(task, 'dependency_evidence', {})
            generic = any(item.get('task_type') == required and item.get('tool_results')
                          for item in dependency.get('verified_results', ()))
            if not (key and dependency.get(key)) and not generic:
                raise ContractViolation('agent_dependency_missing')


@dataclass(frozen=True)
class OutputContract:
    result_type: str = 'AgentResult'
    requires_live_tool: str = ''
    knowledge_states: tuple = ('FOUND', 'EMPTY', 'FAILED', 'NOT_SEARCHED')
    required_tools_by_task: tuple = ()

    def validate(self, result, name, task=None):
        from .agent_schemas import AgentResult
        if (not isinstance(result, AgentResult) or result.agent_name != name
                or result.status not in {'success', 'degraded', 'failed', 'clarification', 'unsupported', 'skipped'}
                or not isinstance(result.content, str) or not isinstance(result.sources, (list, tuple))
                or not isinstance(result.evidence, Mapping)):
            raise ContractViolation('agent_output_invalid')
        if result.status not in {'success', 'degraded'}: return result
        kind = getattr(task, 'task_type', '') or getattr(result, 'task_type', '')
        required_by_task = dict(self.required_tools_by_task).get(kind, ())
        if not result.content.strip() and not required_by_task: raise ContractViolation('agent_output_empty')
        executions = result.evidence.get('tool_executions', [])
        # The standalone compatibility API may offer general consultation;
        # production task assignments always carry an explicit task_type.
        required = self.requires_live_tool if getattr(task, 'task_type', '') else ''
        for tool in required_by_task:
            if not any(item.get('name') == tool and item.get('handler_executed') and not item.get('cached')
                       and item.get('result', {}).get('success') is True for item in executions):
                raise ContractViolation('agent_live_evidence_missing')
        if required and not any(item.get('name') == required and item.get('handler_executed')
                                and not item.get('cached') and item.get('result', {}).get('success') is True
                                for item in executions):
            raise ContractViolation('agent_live_evidence_missing')
        if name == 'general_agent':
            if result.sources or any(item.get('handler_executed') or item.get('cached') for item in executions):
                raise ContractViolation('general_execution_not_allowed')
            from .answer_evidence import EvidenceLedger, InconsistentAnswer
            try:
                EvidenceLedger().render_prose(result.content, speaker=name)
            except InconsistentAnswer as error:
                raise ContractViolation('general_unverified_claim') from error
        if name == 'knowledge_agent':
            state = result.evidence.get('knowledge_execution', {}).get('state', 'NOT_SEARCHED')
            if state not in self.knowledge_states: raise ContractViolation('knowledge_state_invalid')
            if state != 'FOUND' and result.sources: raise ContractViolation('knowledge_sources_invalid')
        return result


@dataclass(frozen=True)
class HandoffCondition:
    intent: str
    target: str
    reason: str
    requires_result: bool = False


@dataclass(frozen=True)
class AgentProfile:
    name: str
    role: str
    mission: str
    workflow: tuple
    input_contract: InputContract
    output_contract: OutputContract
    handoff_conditions: tuple
    tool_scope: tuple
    system_prompt: str

    def __post_init__(self):
        if (not self.name or not self.role or not self.mission or not self.workflow or not self.system_prompt
                or not isinstance(self.workflow, tuple) or not isinstance(self.tool_scope, tuple)
                or not isinstance(self.handoff_conditions, tuple) or not isinstance(self.input_contract, InputContract)
                or not isinstance(self.output_contract, OutputContract)
                or any(not isinstance(item, HandoffCondition) for item in self.handoff_conditions)
                or any(not isinstance(name, str) or not name for name in self.tool_scope)
                or len(set(self.tool_scope)) != len(self.tool_scope)
                or any(not isinstance(step, str) for step in self.workflow)):
            raise ValueError('incomplete agent profile')

    def enforce_policy(self, policy, tools):
        if policy.agent_name != self.name or tuple(policy.allowed_tools) != self.tool_scope:
            raise ContractViolation('agent_tool_scope_invalid')
        from .tool_registry import ToolRegistry
        try:
            ToolRegistry.from_mapping(tools).for_profile(self)
        except (KeyError, ValueError):
            raise ContractViolation('agent_tool_unavailable') from None


@dataclass(frozen=True)
class AgentRegistry:
    """Create once from trusted code. Extensions return a new sealed registry."""
    profiles: object
    factories: object
    intents: object

    def __init__(self, entries):
        profiles, factories, intents = {}, {}, {}
        for profile, factory in entries:
            if profile.name in profiles: raise ValueError('duplicate agent')
            profiles[profile.name], factories[profile.name] = profile, factory
            for task_type in profile.input_contract.task_types:
                if task_type in intents: raise ValueError('ambiguous capability registration')
                intents[task_type] = profile.name
        object.__setattr__(self, 'profiles', MappingProxyType(profiles))
        object.__setattr__(self, 'factories', MappingProxyType(factories))
        object.__setattr__(self, 'intents', MappingProxyType(intents))

    def create_agents(self):
        return {name: factory() for name, factory in self.factories.items()}

    def with_agent(self, profile, factory):
        return AgentRegistry([*( (p, self.factories[name]) for name, p in self.profiles.items()), (profile, factory)])


def attach_profile(agent_class, *, name, role, mission, workflow, tool_scope, system_prompt,
                   tasks, attachments=(), live_tool='', handoffs=()):
    """Declare the trusted Profile first, then derive its execution Policy.

    Local imports avoid a module initialization cycle; no previous class policy
    is read, and neither user messages nor request parameters enter this path.
    """
    from .execution import AgentPolicy
    from .tool_registry import TOOLS
    profile = AgentProfile(name, role, mission, tuple(workflow),
        InputContract(tuple(tasks), tuple(attachments)), OutputContract(requires_live_tool=live_tool),
        tuple(handoffs), tool_scope, system_prompt)
    policy = AgentPolicy.from_profile(profile)
    profile.enforce_policy(policy, TOOLS)
    agent_class.profile = profile
    agent_class.policy = policy
    return profile
