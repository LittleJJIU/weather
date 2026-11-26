"""Capability/dependency resolution, not another natural-language classifier."""
import re
from .intent_schemas import IntentType
from .task_context import visual_cancelled


class CollaborationResolver:
    def __init__(self, registry, tools=None):
        from .tool_registry import TOOLS
        self.registry, self.tools = registry, TOOLS if tools is None else tools

    def resolve(self, intent, message, resolution, attachments=()):
        if 'technical_agent' in self.registry.profiles:
            from .execution_planner import ExecutionPlanner
            planner = ExecutionPlanner(self.registry, self.tools)
            return planner.routing_projection(planner.plan(intent, message, resolution, attachments), intent)
        from .routing import RoutingDecision, FILE_REFERENCE, INSPECTION, KNOWLEDGE, PERCEPTION
        metadata = tuple({'id': item['id'], 'kind': item['kind'], 'mime': item['mime'], 'size': item['size'],
                          'metadata': item.get('metadata', {})} for item in attachments)
        def empty(mode, reason, **kwargs):
            return RoutingDecision(None, mode=mode, reason=reason, attachment_metadata=metadata, **kwargs)
        if intent.recognition_source == 'input_guard': return empty('unsupported', '输入守卫拒绝不支持的请求。')
        if resolution.clarification: return empty('clarify', '服务端查询条件需要澄清。')
        tasks = [intent.primary_intent.value, *(item.value for item in intent.secondary_intents)]
        origins = {task: (('llm_primary' if index == 0 else 'llm_secondary')
                         if intent.recognition_source == 'llm' else 'context_inheritance'
                         if intent.recognition_source == 'context' else 'rule_fastpath'
                         if intent.recognition_source == 'rule_fastpath' else 'rule_fallback')
                   for index, task in enumerate(tasks)}
        live = resolution.is_query
        if live and 'alarm_query' not in tasks:
            # Existing independent realtime guard; no invented second knowledge task.
            if not intent.secondary_intents: tasks = []
            tasks.insert(0, 'alarm_query'); origins['alarm_query'] = 'server_realtime_guard'
        documents = any(item.get('kind') == 'text' and item.get('available') is not False for item in attachments)
        if documents and not live and intent.primary_intent != IntentType.UNKNOWN and re.search(FILE_REFERENCE, message, re.I):
            tasks = ['document_analysis' if item == 'alarm_query' else item for item in tasks]
            origins.setdefault('document_analysis', 'server_private_document_scope')
        tasks = list(dict.fromkeys(tasks))
        if 'unknown' in tasks and len(tasks) == 1: return empty('clarify', '意图不明确，需要补充需求。')
        if visual_cancelled(message) and 'perception_query' in tasks:
            return empty('clarify', '本轮明确取消图像操作，未执行分割。')
        if re.search(r'(?:不要|不用|别|不需要)(?:查询|查|统计).{0,6}(?:告警|报警)', message):
            tasks = [item for item in tasks if item != 'alarm_query']; live = False
        if 'patrol_command' in tasks and 'perception_query' in tasks:
            return empty('clarify', '图像任务与未授权巡检控制存在冲突。')

        # Only declarative required prerequisites may add tasks omitted by the
        # classifier. Optional handoffs never manufacture an independent intent.
        visiting = set()
        def prerequisites(task):
            if task in visiting: raise ValueError('cyclic agent prerequisite')
            name = self.registry.intents.get(task)
            if name is None: return
            visiting.add(task)
            for required in self.registry.profiles[name].input_contract.prerequisites:
                if required not in tasks:
                    tasks.append(required); origins[required] = 'contract_prerequisite'
                prerequisites(required)
            visiting.remove(task)
        try:
            for task in tuple(tasks): prerequisites(task)
        except ValueError:
            return empty('unsupported', '服务端任务依赖定义存在循环。')

        selected, assigned, unsupported = [], {}, []
        for task in tasks:
            name = self.registry.intents.get(task)
            if name is None:
                if task != 'unknown': unsupported.append(task)
                continue
            profile = self.registry.profiles[name]
            if any(tool not in self.tools for tool in profile.tool_scope):
                unsupported.append(task); continue
            for required_task, kind, maximum in profile.input_contract.attachment_tasks:
                if required_task != task: continue
                files = [item for item in attachments if item.get('kind') == kind and item.get('available') is not False
                         and not item.get('metadata', {}).get('derived')]
                if not files or len(files) > maximum:
                    return empty('clarify', '需要上传单张图片；当前视频仅支持安全存储。' if kind == 'image'
                                 else '需要当前已授权的文档附件。')
            if name not in selected: selected.append(name)
            assigned[name] = task
        if not selected: return empty('unsupported', '当前业务 Agent 尚未接入所需工具。', unsupported_intents=tuple(unsupported))
        if any(self.registry.intents.get(required) not in selected for name in selected
               for required in self.registry.profiles[name].input_contract.prerequisites):
            return empty('unsupported', '必需的前置业务能力不可用，未执行依赖任务。', unsupported_intents=tuple(unsupported))
        if live and INSPECTION in selected: selected.remove(INSPECTION); selected.insert(0, INSPECTION)
        edges = []
        for name in selected:
            for required in self.registry.profiles[name].input_contract.prerequisites:
                predecessor = self.registry.intents.get(required)
                if predecessor in selected and predecessor != name: edges.append((predecessor, name))
        if KNOWLEDGE in selected:
            explicit_dependency = bool(re.search(r'根据.{0,28}(?:结果|这些告警|实际告警)|依据.{0,20}(?:结果|告警)|'
                                                 r'先.{0,50}(?:再|然后)|逐条|对应的处置|检测.{0,12}后', message))
            independent = bool(re.search(r'原理|定义|一般|通用|独立|不依赖', message)) and not explicit_dependency
            for predecessor in selected:
                if predecessor == KNOWLEDGE: continue
                handoff = next((item for item in self.registry.profiles[predecessor].handoff_conditions
                                if item.target == KNOWLEDGE and item.intent == 'knowledge_query'), None)
                if handoff and (explicit_dependency or (not independent and (
                        handoff.requires_result or bool(re.search(r'SOP|处置|处理', message, re.I))))):
                    edges.append((predecessor, KNOWLEDGE))
        edges = tuple(dict.fromkeys(edges))
        # Stable topological order; use actual predecessors rather than the last result.
        ordered, remaining = [], list(selected)
        while remaining:
            ready = [name for name in remaining if all(before in ordered for before, after in edges if after == name)]
            if not ready: return empty('unsupported', '服务端任务依赖存在循环。')
            ordered.extend(ready)
            remaining = [name for name in remaining if name not in ready]
        primary = selected[0]
        supporting = tuple(name for name in selected if name != primary)
        reason = ('知识任务依赖本轮真实业务结果。' if edges else
                  '独立只读任务允许受限并行。' if supporting else '单一业务任务。')
        return RoutingDecision(primary, supporting, 'sequential' if edges else 'parallel' if supporting else 'single',
            requires_alarm=INSPECTION in selected, requires_perception=PERCEPTION in selected, dependencies=edges,
            unsupported_intents=tuple(unsupported), reason=reason, confidence=intent.confidence,
            attachment_metadata=metadata, task_intents=tuple((name, assigned[name]) for name in selected),
            supporting_origins=tuple((name, origins.get(assigned[name], 'llm_secondary')) for name in supporting),
            task_origins=tuple((name, origins.get(assigned[name], 'contract_prerequisite')) for name in selected),
            collaboration_reason='knowledge_requires_verified_result' if edges else 'independent_read_tasks' if supporting else 'single_task')
