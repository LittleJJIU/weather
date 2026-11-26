"""Deterministic capability planning over bounded semantic intent fields."""
from dataclasses import replace
import re
from .execution_plan import ExecutionTask, ExecutionPlan, TECHNICAL_TOOL_MAP, TOOL_FACT_TYPES, thaw
from .intent_recognizer import _NON_REQUEST
from .query_context import _fragment
from .task_context import visual_cancelled

CALCULATIONS = {'max_avg_difference': 'segmentation_result.max_avg_difference_px',
                'width_difference': 'segmentation_result.width_difference_px',
                'crack_pixel_ratio': 'segmentation_result.crack_pixel_ratio'}


class ExecutionPlanner:
    def __init__(self, registry, tools=None):
        from .tool_registry import TOOLS
        self.registry, self._tools = registry, tools

    @property
    def tools(self):
        if self._tools is not None: return self._tools
        from .execution import default_dependencies
        return default_dependencies().tools

    def plan(self, intent, message, resolution, attachments=()):
        if intent.recognition_source == 'input_guard': return ExecutionPlan(unsupported_intents=('unknown',), clarification='当前请求不支持执行。')
        if resolution.clarification: return ExecutionPlan(clarification=resolution.clarification)
        kinds = list(dict.fromkeys([intent.primary_intent.value, *(item.value for item in intent.secondary_intents)]))
        origins = {kind: ('llm_primary' if index==0 else 'llm_secondary') if intent.recognition_source=='llm' else 'context_inheritance' if intent.recognition_source=='context' else 'rule_fastpath' if intent.recognition_source=='rule_fastpath' else 'rule_fallback' for index,kind in enumerate(kinds)}
        if resolution.is_query and 'alarm_query' not in kinds:
            kinds.insert(0, 'alarm_query');origins['alarm_query']='server_realtime_guard'
        if any(item.get('kind')=='text' and item.get('available') is not False for item in attachments) and not resolution.is_query and re.search(r'附件|文件|文档|CSV|PDF|表格|上传|这份',message,re.I):
            kinds = ['document_analysis' if kind=='alarm_query' else kind for kind in kinds]
        clauses = re.split(r'[，,。；;！？?!\n]|同时|并且', message)
        requested_knowledge = any(not re.search(_NON_REQUEST, clause) and re.search(
            r'建议|解释|原理|定义|区别|SOP|知识库|手册|规范|如何|怎么|为什么|解读|注意|方案|分析报告|处置|讲解', clause, re.I) for clause in clauses)
        # Existing server query grammar recognizes a pure filter/query request;
        # domain nouns alone must never manufacture a knowledge task.
        query_text = re.sub(r'(?:前|返回|显示|最多|列出)\s*[\d一二两三四五六七八九十百]+\s*条', '', message)
        pure_business = resolution.is_query and (_fragment(query_text) or not (requested_knowledge or getattr(intent, 'analysis_required', False)))
        if 'perception_query' in kinds and (getattr(intent,'requested_calculations',()) or re.search(r'最大.*平均.*(?:差|相差)|最大.*(?:差|相差).*平均',message)) and not requested_knowledge:
            kinds = [kind for kind in kinds if kind not in {'knowledge_query','general_chat'}]
        if pure_business: kinds = [kind for kind in kinds if kind not in {'knowledge_query', 'general_chat'}]
        if any(kind in TECHNICAL_TOOL_MAP for kind in kinds) and requested_knowledge and 'knowledge_query' not in kinds:
            kinds.append('knowledge_query')
        if visual_cancelled(message): kinds = [kind for kind in kinds if kind != 'perception_query']
        if re.search(r'(?:不要|不用|别|不需要)(?:查询|查|统计).{0,6}(?:告警|报警)', message):
            kinds = [kind for kind in kinds if kind != 'alarm_query']
        if re.search(r'(?:不要|不用|不需要)[^，,。；;！？?!\n]{0,4}(?:建议|解释|知识|SOP)', message, re.I):
            kinds = [kind for kind in kinds if kind not in {'knowledge_query', 'document_analysis'}]
        if 'unknown' in kinds: kinds.remove('unknown')
        if 'alarm_query' in kinds and not resolution.is_query:
            kinds.remove('alarm_query')
            if not kinds: return ExecutionPlan(clarification='无法确认告警查询条件，请明确时间和类型。')
        if re.search(r'分别|各自', message) and ('alarm_query' in kinds) and (
                len(re.findall(r'(?:最近|过去|近)\s*[\d一二两三四五六七八九十]+\s*天', message)) > 1
                or ('危险' in message and '普通' in message)):
            return ExecutionPlan(clarification='当前每轮只支持一组告警查询条件，请分开查询不同时间或类型。')
        if 'patrol_command' in kinds and 'perception_query' in kinds:
            return ExecutionPlan(clarification='图像任务与未授权巡检控制存在冲突。')
        if not kinds: return ExecutionPlan(clarification='意图不明确，本轮未执行业务操作，请明确需要的任务。')
        # Required capabilities are expanded by trusted profile contracts only.
        visiting = set()
        def expand(kind):
            if kind in visiting: raise ValueError('cyclic prerequisite')
            name = self.registry.intents.get(kind)
            if name is None: return
            visiting.add(kind)
            for required in self.registry.profiles[name].input_contract.prerequisites:
                if required not in kinds: kinds.append(required)
                expand(required)
            visiting.remove(kind)
        try:
            for kind in tuple(kinds): expand(kind)
        except ValueError:
            return ExecutionPlan(unsupported_intents=tuple(kinds), clarification='任务前置能力定义存在循环。')
        tasks, unsupported = [], []
        for kind in kinds:
            name = self.registry.intents.get(kind)
            if name is None: unsupported.append(kind); continue
            profile = self.registry.profiles[name]
            tool = TECHNICAL_TOOL_MAP.get(kind)
            required_tools = (tool,) if tool else profile.tool_scope
            if any(value not in self.tools for value in required_tools): unsupported.append(kind); continue
            args = {}
            for task_type, file_kind, maximum in profile.input_contract.attachment_tasks:
                if task_type != kind: continue
                files = [item for item in attachments if item.get('kind') == file_kind and item.get('available') is not False
                         and not item.get('metadata', {}).get('derived')]
                if not files or len(files) > maximum:
                    return ExecutionPlan(clarification='需要本轮已授权的单张图片。' if file_kind == 'image' else '需要本轮已授权的文档附件。')
                if kind == 'perception_query': args['attachment_id'] = files[0]['id']
            if kind == 'alarm_query':
                args.update(resolution.time_range or {})
                if resolution.alarm_type is not None: args['type'] = resolution.alarm_type
                limit = re.search(r'(?:前|返回|显示|最多|列出)\s*([\d.]+|[一二两三四五六七八九十百]+)\s*条', message)
                if limit:
                    from .answer_evidence import _number
                    try:
                        value = _number(limit[1])
                        rule = self.tools[tool].input_schema['properties']['limit']
                        if not value.is_integer() or not rule['minimum'] <= value <= rule['maximum']: raise ValueError()
                        args['limit'] = int(value)
                    except ValueError:
                        return ExecutionPlan(clarification='请求的告警明细条数无效，请使用允许范围内的整数。')
            tasks.append(ExecutionTask(name, kind, tool, args, origin=origins.get(kind,'contract_prerequisite')))
        by_kind = {task.task_type: task for task in tasks}
        business = {TOOL_FACT_TYPES[task.tool_name]: task for task in tasks if task.tool_name in TECHNICAL_TOOL_MAP.values()}
        explicit_result = bool(re.search(r'根据.{0,30}(?:结果|告警)|依据.{0,24}(?:结果|告警)|两项结果|检测.{0,10}后|复核建议|处置建议', message))
        independent = bool(re.search(r'原理|定义|通用|独立|一般', message)) and not explicit_result
        condition = getattr(intent, 'knowledge_condition', 'always')
        if condition == 'always' and re.search(r'(?:如果|若).{0,12}有.{0,12}(?:再|才)', message): condition = 'alarm_nonempty'
        final = []
        for task in tasks:
            profile = self.registry.profiles[task.agent_name]
            required_kinds = profile.input_contract.prerequisites
            if any(kind not in by_kind for kind in required_kinds):
                return ExecutionPlan(unsupported_intents=tuple(dict.fromkeys([*unsupported,*required_kinds])), clarification='所需的前置业务能力不可用，未执行依赖分析。')
            deps = [by_kind[kind].task_id for kind in required_kinds]
            facts = []
            if task.task_type in {'knowledge_query', 'document_analysis'}:
                requested = tuple(getattr(intent, 'knowledge_dependencies', ()))
                if requested:
                    facts = list(requested)
                elif business and not independent:
                    facts = list(business)
                if any(kind not in business for kind in facts):
                    return ExecutionPlan(clarification='所需业务事实没有对应的本轮任务，无法开展针对性分析。')
                deps.extend(business[kind].task_id for kind in facts)
                if condition == 'alarm_nonempty' and 'alarm_result' not in business:
                    return ExecutionPlan(clarification='条件建议需要先查询本轮告警。')
                if condition == 'alarm_nonempty' and 'alarm_result' not in facts:
                    facts.append('alarm_result'); deps.append(business['alarm_result'].task_id)
            final.append(replace(task, depends_on=tuple(dict.fromkeys(deps)), required_fact_types=tuple(facts),
                                 condition=condition if task.task_type in {'knowledge_query', 'document_analysis'} else 'always'))
        calculations = list(getattr(intent, 'requested_calculations', ()))
        if not calculations and re.search(r'最大.*平均.*(?:差|相差)|最大.*(?:差|相差).*平均', message): calculations.append('max_avg_difference')
        requested_facts = tuple(CALCULATIONS[key] for key in dict.fromkeys(calculations))
        if requested_facts and 'segmentation_result' not in business:
            return ExecutionPlan(clarification='该计算需要本轮图片检测结果，请提供当前图片并执行检测。')
        try:
            return ExecutionPlan(tuple(final), final[0].task_id if final else None, tuple(unsupported),
                'synthesis' if getattr(intent, 'synthesis_required', False) else 'deterministic', requested_facts=requested_facts, attachment_metadata=tuple({'id':item['id'],'kind':item['kind'],'mime':item['mime'],'size':item['size'],'metadata':item.get('metadata',{})} for item in attachments), knowledge_requirement=('project_sop' if re.search(r'SOP', message, re.I) and (business or re.search(r'项目|正式|巡检|根据',message)) else getattr(intent,'knowledge_requirement','none')))
        except ValueError:
            return ExecutionPlan(clarification='任务依赖或业务查询范围不明确，请拆分需求。')

    @staticmethod
    def routing_projection(plan, intent=None):
        from .routing import RoutingDecision
        names = list(dict.fromkeys(task.agent_name for task in plan.tasks))
        primary = names[0] if names else None
        by_id = {task.task_id: task for task in plan.tasks}
        edges = tuple(dict.fromkeys((by_id[ref].agent_name, task.agent_name) for task in plan.tasks for ref in task.depends_on
                                    if by_id[ref].agent_name != task.agent_name))
        return RoutingDecision(primary, tuple(names[1:]),
            'unsupported' if not names and plan.unsupported_intents else 'clarify' if plan.clarification else 'unsupported' if not names else 'sequential' if any(t.depends_on for t in plan.tasks)
            else 'parallel' if len(plan.tasks)>1 else 'single',
            requires_alarm=any(t.task_type=='alarm_query' for t in plan.tasks),
            requires_perception=any(t.task_type=='perception_query' for t in plan.tasks), dependencies=edges,
            unsupported_intents=plan.unsupported_intents, reason=plan.clarification or '按已验证任务计划执行。',
            confidence=intent.confidence if intent else 0, attachment_metadata=tuple(thaw(item) for item in plan.attachment_metadata),
            task_origins=tuple((t.agent_name,t.origin) for t in plan.tasks), supporting_origins=tuple((t.agent_name,t.origin) for t in plan.tasks if t.agent_name!=primary), task_intents=tuple((t.agent_name,t.task_type) for t in plan.tasks),
            collaboration_reason='task_dependencies' if any(t.depends_on for t in plan.tasks) else 'independent_tasks')
