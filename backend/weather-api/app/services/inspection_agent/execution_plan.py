"""Server-owned immutable task plans. These are never parsed from HTTP/model JSON."""
from collections.abc import Mapping
from dataclasses import dataclass, field
import re
import math
import json
from uuid import uuid4

TECHNICAL_TOOL_MAP = {'alarm_query': 'get_recent_alarms', 'perception_query': 'segment_crack_image'}
TOOL_FACT_TYPES = {'get_recent_alarms': 'alarm_result', 'segment_crack_image': 'segmentation_result',
                   'search_inspection_knowledge': 'knowledge_sources'}


class FrozenMapping(Mapping):
    __slots__ = ('_items',)
    def __init__(self, value=()):
        if any(not isinstance(key,str) for key in dict(value)): raise ValueError('invalid task argument key')
        object.__setattr__(self, '_items', tuple((key, freeze(item)) for key, item in dict(value).items()))
    def __getitem__(self, key):
        for name, value in self._items:
            if name == key: return value
        raise KeyError(key)
    def __iter__(self): return (key for key, _ in self._items)
    def __len__(self): return len(self._items)
    def __setattr__(self, name, value): raise TypeError('immutable task data')
    def __deepcopy__(self, memo): return self


def freeze(value):
    if isinstance(value, Mapping): return FrozenMapping(value)
    if isinstance(value, (tuple, list)): return tuple(freeze(item) for item in value)
    if type(value) is float and not math.isfinite(value): raise ValueError('nonfinite task value')
    if value is None or type(value) in (str, bool, int, float): return value
    raise ValueError('unsupported task data')


def thaw(value):
    if isinstance(value, Mapping): return {key: thaw(item) for key, item in value.items()}
    if isinstance(value, tuple): return [thaw(item) for item in value]
    return value


@dataclass(frozen=True)
class ExecutionTask:
    agent_name: str
    task_type: str
    tool_name: str = None
    arguments: Mapping = field(default_factory=FrozenMapping)
    depends_on: tuple = ()
    required_fact_types: tuple = ()
    condition: str = 'always'
    task_id: str = field(default_factory=lambda: 'task_' + uuid4().hex)
    origin: str = 'contract_prerequisite'

    def __post_init__(self):
        if not isinstance(self.task_id,str) or not re.fullmatch(r'task_[a-zA-Z0-9_]{1,60}', self.task_id): raise ValueError('invalid task identity')
        if not isinstance(self.arguments, Mapping): raise ValueError('task arguments must be a mapping')
        if self.agent_name=='technical_agent' and (self.task_type not in TECHNICAL_TOOL_MAP or self.tool_name != TECHNICAL_TOOL_MAP[self.task_type]):
            raise ValueError('unregistered technical task')
        if any(not isinstance(value,str) or not re.fullmatch(r'[a-z][a-z0-9_]{1,63}',value) for value in (self.agent_name,self.task_type)):
            raise ValueError('invalid task capability')
        if self.tool_name and self.task_type in TECHNICAL_TOOL_MAP and self.tool_name != TECHNICAL_TOOL_MAP[self.task_type]:
            raise ValueError('task tool mismatch')
        if self.condition not in {'always', 'alarm_nonempty'}: raise ValueError('unregistered task condition')
        object.__setattr__(self, 'arguments', freeze(self.arguments))
        object.__setattr__(self, 'depends_on', tuple(self.depends_on))
        object.__setattr__(self, 'required_fact_types', tuple(self.required_fact_types))

    def argument_dict(self): return thaw(self.arguments)


@dataclass(frozen=True)
class ExecutionPlan:
    tasks: tuple = ()
    primary_task_id: str = None
    unsupported_intents: tuple = ()
    composition_mode: str = 'deterministic'
    clarification: str = ''
    requested_facts: tuple = ()
    requested_comparisons: tuple = ()
    knowledge_requirement: str = 'none'
    attachment_metadata: tuple = ()

    def __post_init__(self):
        object.__setattr__(self, 'tasks', tuple(self.tasks))
        object.__setattr__(self, 'attachment_metadata', tuple(freeze(item) for item in self.attachment_metadata))
        object.__setattr__(self, 'unsupported_intents', tuple(self.unsupported_intents))
        object.__setattr__(self, 'requested_facts', tuple(self.requested_facts))
        object.__setattr__(self, 'requested_comparisons', tuple(freeze(item) for item in self.requested_comparisons))
        if len(self.tasks) > 8 or any(not isinstance(task, ExecutionTask) for task in self.tasks):
            raise ValueError('invalid task count')
        if self.knowledge_requirement not in {'none','general','project_sop'}: raise ValueError('invalid knowledge requirement')
        if self.composition_mode not in {'deterministic', 'synthesis'}: raise ValueError('invalid composition mode')
        by_id = {task.task_id: task for task in self.tasks}
        if len(by_id) != len(self.tasks): raise ValueError('duplicate task identity')
        if self.primary_task_id is not None and self.primary_task_id not in by_id: raise ValueError('missing primary task')
        business = [task.task_type for task in self.tasks if task.task_type in TECHNICAL_TOOL_MAP]
        if len(business) != len(set(business)): raise ValueError('multiple business fact instances require clarification')
        signatures = set()
        for task in self.tasks:
            signature = (task.agent_name, task.task_type, json.dumps(task.argument_dict(),sort_keys=True,allow_nan=False), task.depends_on)
            if signature in signatures: raise ValueError('duplicate task assignment')
            signatures.add(signature)
            if any(not isinstance(ref,str) for ref in task.depends_on) or len(set(task.depends_on)) != len(task.depends_on) or any(ref not in by_id or ref == task.task_id for ref in task.depends_on):
                raise ValueError('invalid dependency')
            available = {TOOL_FACT_TYPES.get(by_id[ref].tool_name) for ref in task.depends_on}
            if not set(task.required_fact_types) <= available: raise ValueError('missing required fact producer')
            if task.condition == 'alarm_nonempty' and 'alarm_result' not in available: raise ValueError('condition requires alarm task')
        done = set()
        while len(done) < len(by_id):
            ready = [task.task_id for task in self.tasks if task.task_id not in done and set(task.depends_on) <= done]
            if not ready: raise ValueError('cyclic task dependency')
            done.update(ready)
        if len(self.requested_facts) > 12 or len(self.requested_comparisons) > 6: raise ValueError('fact request limit')

    def summary(self):
        return {'primary_task_id': self.primary_task_id, 'composition_mode': self.composition_mode,
                'unsupported_intents': list(self.unsupported_intents),
                'tasks': [{'task_id': task.task_id, 'agent_name': task.agent_name, 'task_type': task.task_type,
                           'tool_name': task.tool_name, 'depends_on': list(task.depends_on),
                           'required_fact_types': list(task.required_fact_types), 'condition': task.condition, 'origin': task.origin}
                          for task in self.tasks]}
