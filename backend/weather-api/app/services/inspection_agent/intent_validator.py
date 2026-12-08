"""Grounding checks for parsed model intents; never performs classification."""
from dataclasses import dataclass
import re

from .intent_schemas import IntentType
from .query_context import resolve_query_context


@dataclass(frozen=True)
class ValidationOutcome:
    status: str  # valid, untrusted, needs_clarification
    reason: str = ''

    @property
    def accepted(self):
        return self.status != 'untrusted'


def validate_model_intent(intent, message, *, trusted_context=None, attachments=(), now=None):
    """Reject deterministic contradictions while leaving language understanding to the model."""
    entities = intent.entities
    evidence = entities.evidence
    for value in evidence.dict(exclude_none=True).values():
        if value not in message:
            return ValidationOutcome('untrusted', 'evidence_not_in_current_message')
    for name in ('device_id', 'report_id', 'document_id', 'location'):
        value = getattr(entities, name)
        if value is not None and value not in message:
            return ValidationOutcome('untrusted', 'entity_not_in_current_message')
    semantic = entities.time_semantic
    if semantic.raw_text is not None and semantic.raw_text not in message:
        return ValidationOutcome('untrusted', 'time_not_in_current_message')
    if semantic.kind != 'unspecified' and evidence.time_text != semantic.raw_text:
        return ValidationOutcome('untrusted', 'time_evidence_mismatch')
    resolution = resolve_query_context([{'role': 'user', 'content': message}], now)
    if entities.alarm_type_mode == 'specific':
        expected = {'NORMAL': r'普通|一般', 'DANGER': r'危险|严重'}[entities.alarm_type]
        if not evidence.alarm_type_text or not re.search(expected, evidence.alarm_type_text):
            return ValidationOutcome('untrusted', 'alarm_type_not_supported_by_evidence')
        if resolution.alarm_type is not None and resolution.alarm_type != entities.alarm_type:
            return ValidationOutcome('untrusted', 'alarm_type_conflicts_with_parser')
    elif evidence.alarm_type_text is not None:
        return ValidationOutcome('untrusted', 'alarm_type_evidence_without_mode')
    if entities.alarm_type_mode == 'all' and not re.search(r'全部|所有', evidence.alarm_type_text or ''):
        return ValidationOutcome('untrusted', 'all_types_not_supported_by_evidence')
    if entities.is_follow_up:
        if evidence.follow_up_text is None or trusted_context is None:
            return ValidationOutcome('untrusted', 'follow_up_without_trusted_context')
    elif evidence.follow_up_text is not None:
        return ValidationOutcome('untrusted', 'follow_up_evidence_without_follow_up')
    intents = {intent.primary_intent, *intent.secondary_intents}
    if IntentType.ALARM_QUERY in intents and evidence.alarm_text is None and not entities.is_follow_up:
        return ValidationOutcome('untrusted', 'alarm_request_evidence_missing')
    if re.search(r'不要|不需要|不用|取消|停止', message) and intent.primary_intent in {
            IntentType.ALARM_QUERY, IntentType.PERCEPTION_QUERY, IntentType.PATROL_COMMAND}:
        positive_parts = [part for part in re.split(r'[，,。；;！？?!\n]', message)
                          if part and not re.search(r'不要|不需要|不用|取消|停止', part)]
        if not positive_parts:
            return ValidationOutcome('untrusted', 'negated_operation')
    if IntentType.PERCEPTION_QUERY in intents:
        images = [item for item in attachments if item.get('kind') == 'image'
                  and item.get('available') is not False and not item.get('metadata', {}).get('derived')]
        if len(images) != 1:
            return ValidationOutcome('needs_clarification', 'single_authorized_image_required')
    if IntentType.DOCUMENT_ANALYSIS in intents:
        documents = [item for item in attachments if item.get('kind') == 'text'
                     and item.get('available') is not False and not item.get('metadata', {}).get('derived')]
        if not documents:
            return ValidationOutcome('needs_clarification', 'authorized_document_required')
    if IntentType.PATROL_QUERY in intents and not entities.device_id:
        return ValidationOutcome('needs_clarification', 'authorized_device_required')
    dependencies = set(intent.knowledge_dependencies)
    if 'alarm_result' in dependencies and IntentType.ALARM_QUERY not in intents:
        return ValidationOutcome('untrusted', 'missing_alarm_dependency_task')
    if 'segmentation_result' in dependencies and IntentType.PERCEPTION_QUERY not in intents:
        return ValidationOutcome('untrusted', 'missing_segmentation_dependency_task')
    return ValidationOutcome('valid')
