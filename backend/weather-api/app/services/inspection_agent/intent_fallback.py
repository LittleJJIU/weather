"""Pattern/example fallback policy. Similarity is diagnostic, never confidence."""
from .intent_schemas import IntentEntities, IntentType


LOW_RISK = {IntentType.GENERAL_CHAT, IntentType.KNOWLEDGE_QUERY,
            IntentType.DOCUMENT_ANALYSIS, IntentType.PERCEPTION_QUERY, IntentType.ALARM_QUERY}


def _category_scores(retrieved):
    scores = {}
    for item in retrieved:
        scores[item.primary_intent] = max(scores.get(item.primary_intent, 0.0), item.similarity)
    return sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))


def resolve_fallback(message, pattern_match, pattern_candidates, retrieved, config, result_factory,
                     *, reason='model_failure', entities=None):
    """Resolve safe fallbacks without expanding missing business parameters."""
    if pattern_match is not None and not pattern_match.conflict:
        return result_factory(pattern_match.primary_intent, pattern_match.secondary_intents, 0.65,
            pattern_match.entities, '模型路径不可用；完整请求由高确定性服务端规则识别。', 'rule_fallback')
    pattern_intents = list(dict.fromkeys(item.intent for item in pattern_candidates))
    ranked = _category_scores(retrieved)
    if not ranked:
        return result_factory(entities=entities or IntentEntities())
    top_intent, top_score = ranked[0]
    second_score = next((score for intent, score in ranked[1:] if intent != top_intent), 0.0)
    margin = top_score - second_score
    backend = retrieved[0].backend
    joint_threshold = (config.embedding_joint_threshold if backend == 'bge-m3'
                       else config.ngram_joint_threshold)
    if (top_intent in pattern_intents and len(pattern_intents) == 1
            and top_score >= joint_threshold and margin >= config.category_margin
            and top_intent in LOW_RISK):
        return result_factory(IntentType(top_intent), confidence=0.65, entities=entities or IntentEntities(),
            reason='模型路径不可用；规则召回与意图示例检索一致。', source='hybrid_fallback')
    if (not pattern_intents and backend == 'bge-m3'
            and top_score >= config.embedding_independent_threshold
            and margin >= config.category_margin and IntentType(top_intent) in {
                IntentType.GENERAL_CHAT, IntentType.KNOWLEDGE_QUERY}):
        return result_factory(IntentType(top_intent), confidence=0.60, entities=entities or IntentEntities(),
            reason='模型路径不可用；高区分度示例仅恢复低风险意图。', source='embedding_fallback')
    return result_factory(entities=entities or IntentEntities(),
                          reason='识别路径存在冲突或依据不足，请明确具体需求。')
