"""Redacted KnowledgeAgent tool-selection events; never an execution policy.

The existing private trace receives bounded metadata. Optional production logs
contain only these same fields, never prompts, queries, messages or chunks.
"""
import logging
import os
import re
import uuid
from .answer_evidence import approved

_TOOL_NAMES = {'search_inspection_knowledge', 'get_recent_alarms', 'segment_crack_image'}
_CODES = {'model_timeout', 'model_unavailable', 'model_tools_unavailable', 'model_invalid_response',
          'model_request_rejected', 'model_service_error', 'model_busy', 'model_auth_error',
          'inspection_tokenizer_unavailable', 'inspection_context_limit', 'orchestration_model_limit',
          'orchestration_timeout', 'orchestration_cancelled', 'invalid_tool_arguments', 'unknown_tool',
          'tool_round_limit', 'knowledge_invalid_response', 'knowledge_tool_error', 'knowledge_unavailable',
          'knowledge_disabled', 'knowledge_config_error', 'knowledge_updating', 'knowledge_revision_changed',
          'tool_circuit_open', 'tool_runtime_busy', 'tool_timeout', 'knowledge_provenance_invalid',
          'agent_round_limit', 'knowledge_answer_incomplete'}


def disclosed_unverified(text):
    # Diagnostic indicator only, never a decision to retrieve or a proof of truth.
    return bool(re.search(r'(?:未|无法|不能|尚未|没能).{0,12}(?:核实|确认|获取|取得|查阅|检索).{0,12}(?:项目|SOP|资料|规范|知识库)'
                          r'|(?:项目|SOP|资料|规范|知识库).{0,14}(?:尚未核实|未核实|无法确认|未能确认|不可用|未检索)', text, re.I))


class KnowledgeDiagnostics:
    def __init__(self, policy, task, trace):
        self.enabled = policy.agent_name == 'knowledge_agent'
        self.task_type = getattr(task, 'task_type', '')
        self.task_type = self.task_type if self.task_type in {'', 'knowledge_query', 'document_analysis'} else 'other'
        self.trace = trace
        self.task_id = getattr(getattr(task, 'request_context', None), 'task_id', '')
        self.execution_id = uuid.uuid4().hex[:16]
        self._chunks = {}
        self.returned_chunk_count = 0
        self.chunk_count = 0
        self.approved_count = 0
        self.sop_candidates = 0

    def emit(self, stage, *, round_number=0, tools=(), requested_tool='', state='NOT_SEARCHED',
             code='', model_success=None, has_tool_calls=None, arguments_valid=None,
             handler_executed=None, cached=None, trimmed_items=0, unverified_disclosed=None, tool_markup_without_structured_call=None):
        if not self.enabled: return
        names = [item['function']['name'] for item in tools or []]
        event = {'event': 'knowledge_tool_selection', 'stage': stage, 'agent_name': 'knowledge_agent',
                 'execution_id': self.execution_id, 'task_id': self.task_id, 'task_type': self.task_type, 'round': round_number,
                 'visible_tools': [name if name in _TOOL_NAMES else 'unregistered_tool' for name in names],
                 'requested_tool': requested_tool if requested_tool in _TOOL_NAMES else 'unregistered_tool' if requested_tool else '',
                 'knowledge_state': state, 'chunk_count': self.chunk_count,
                 'returned_chunk_count': self.returned_chunk_count,
                 'approved_chunk_count': self.approved_count, 'approved_sop_candidate_count': self.sop_candidates,
                 'source_support': 'not_assessed' if self.chunk_count else 'no_chunks',
                 'error_code': code if code in _CODES else 'other_error' if code else '',
                 'model_success': model_success, 'has_tool_calls': has_tool_calls,
                 'arguments_valid': arguments_valid, 'handler_executed': handler_executed, 'cached': cached,
                 'trimmed_items': int(trimmed_items), 'unverified_disclosure_detected': unverified_disclosed,
                 'tool_markup_without_structured_call': tool_markup_without_structured_call}
        self.trace.append(event)
        if os.getenv('INSPECTION_KNOWLEDGE_DIAGNOSTICS', '').strip().lower() == 'true':
            logging.getLogger(__name__).info('inspection_knowledge_tool_selection %s', event)

    def result(self, result):
        # Latest attempt and retained validated sources are different counters.
        # IDs remain in memory only, never emitted. FOUND remains sticky in the
        # existing execution ledger even if a later attempt is EMPTY/FAILED.
        self.returned_chunk_count = 0
        if result.get('success') is not True: return
        chunks = result.get('chunks', [])
        self.returned_chunk_count = len(chunks)
        for item in chunks:
            key = (item['document_id'], item['document_version'], item['chunk_id'])
            self._chunks[key] = (approved(item), bool(re.search(
                r'SOP|规程', item.get('title', '') + item.get('section', ''), re.I)))
        self.chunk_count = len(self._chunks)
        self.approved_count = sum(value[0] for value in self._chunks.values())
        self.sop_candidates = sum(all(value) for value in self._chunks.values())
