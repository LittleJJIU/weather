"""Request-local Qwen Chat Template accounting and loss-aware context trimming."""
import copy
import json
import logging
import os
import re
from dataclasses import dataclass
from functools import lru_cache

from .memory.config import TokenBudgetSettings

logger = logging.getLogger('uvicorn.error.inspection_budget')


class TokenBudgetError(Exception):
    pass


class TokenizerUnavailable(Exception):
    pass


class MemoryMessage(dict):
    """Internal labels never serialized into an OpenAI request."""
    def __init__(self, role, content, kind, score=0.0):
        super().__init__(role=role, content=content)
        self.kind, self.score = kind, score


class BudgetedMessages(list):
    def __init__(self, messages, output_tokens, report):
        super().__init__(messages)
        self.output_tokens, self.report = output_tokens, report


@dataclass
class BudgetReport:
    window: int
    input_tokens: int
    output_tokens: int
    system_tools_tokens: int
    recent_tokens: int
    summary_tokens: int
    history_tokens: int
    profile_tokens: int
    trimmed_items: int
    overflow: bool = False


@lru_cache(maxsize=1)
def get_tokenizer():
    try:
        from transformers import AutoTokenizer
        path = (os.getenv('INSPECTION_TOKENIZER_PATH') or os.getenv('INSPECTION_VLLM_MODEL_PATH')
                or '/DATACENTER2/zhengying.xian/models/Qwen3-8B')
        tokenizer = AutoTokenizer.from_pretrained(
            path, local_files_only=True, trust_remote_code=False)
        if not tokenizer.chat_template:
            raise ValueError()
        return tokenizer
    except Exception:
        raise TokenizerUnavailable() from None


class TokenBudgetManager:
    def __init__(self, tokenizer=None, settings=None):
        self.tokenizer = tokenizer or get_tokenizer()
        self.settings = settings or TokenBudgetSettings.from_env()

    def count(self, messages, tools=None):
        try:
            return len(self.tokenizer.apply_chat_template(
                [dict(item) for item in messages], tools=tools or None,
                tokenize=True, add_generation_prompt=True))
        except Exception:
            raise TokenizerUnavailable() from None

    def text_tokens(self, text):
        return len(self.tokenizer.encode(text, add_special_tokens=False))

    @staticmethod
    def validate_tool_links(messages):
        pending, used = set(), set()
        for message in messages:
            calls = message.get('tool_calls') or []
            if pending and message['role'] != 'tool':
                raise TokenBudgetError('unmatched_tool_messages')
            for call in calls:
                ident = call['id']
                if ident in used:
                    raise TokenBudgetError('duplicate_tool_id')
                pending.add(ident)
                used.add(ident)
            if message['role'] == 'tool':
                ident = message.get('tool_call_id')
                if ident not in pending:
                    raise TokenBudgetError('unmatched_tool_messages')
                pending.remove(ident)
        if pending:
            raise TokenBudgetError('unmatched_tool_messages')

    @staticmethod
    def kind(message):
        return getattr(message, 'kind', '')

    def fit(self, messages, system_prompt, tools=None, output_tokens=None):
        work = copy.deepcopy(list(messages))
        self.validate_tool_links(work)
        initial = not any(item['role'] == 'tool' for item in work)
        # Once actual tool messages exist, their tokens are counted directly.
        # Only template mismatch allowance remains; do not reserve them twice.
        margin = self.settings.safety_margin if initial else self.settings.template_margin
        output = output_tokens or self.settings.output_reserve
        fixed = {'role': 'system', 'content': system_prompt}

        def count():
            return self.count([fixed, *work], tools)

        def over():
            return count() + output + margin > self.settings.model_window

        trimmed = 0
        # Every profile item and history hit is an independent memory message.
        for category in ('profile', 'history'):
            candidates = sorted(
                [item for item in work if self.kind(item) == category],
                key=lambda item: getattr(item, 'score', 0), reverse=True)
            for item in candidates:
                if not over():
                    break
                work.remove(item)
                trimmed += 1
        # Keep a literal prefix consisting of complete sentences. No new facts
        # are generated and no persistent summary is touched.
        for item in work:
            if self.kind(item) != 'summary':
                continue
            while over() and self.text_tokens(item['content']) > self.settings.summary_floor:
                text = item['content'].removesuffix('\n[摘要已精简]')
                ids = self.tokenizer.encode(text, add_special_tokens=False)
                target = max(self.settings.summary_floor // 2, len(ids) // 2)
                prefix = self.tokenizer.decode(ids[:target], skip_special_tokens=True)
                boundaries = list(re.finditer(r'[。！？\n]', prefix))
                if boundaries and boundaries[-1].end() > len(prefix) // 3:
                    prefix = prefix[:boundaries[-1].end()]
                item['content'] = prefix.rstrip() + '\n[摘要已精简]'
                trimmed += 1
        # Old chat pairs are before the final current user message. The current
        # user, resolution hint, loop feedback and all tool links are protected.
        current = max((i for i, item in enumerate(work) if item['role'] == 'user'), default=-1)
        pairs = []
        for index in range(max(0, current - 1)):
            if (work[index]['role'] == 'user' and work[index + 1]['role'] == 'assistant'
                    and not work[index + 1].get('tool_calls')):
                pairs.append((work[index], work[index + 1]))
        for question, answer in pairs:
            if not over():
                break
            work.remove(question)
            work.remove(answer)
            trimmed += 2
        # Business adapters have already validated these JSON fields. Remove
        # complete low-priority rows only; totals, scopes, stable source IDs,
        # success/error and each assistant/tool_call_id pair stay intact.
        for item in work:
            if item['role'] != 'tool':
                continue
            try:
                payload = json.loads(item['content'])
            except (TypeError, ValueError):
                continue
            if not isinstance(payload, dict):
                continue
            collections = (
                ('records', 'record'),
                ('chunks', 'chunk'),
            )
            for field, label in collections:
                values = payload.get(field)
                if not isinstance(values, list):
                    continue
                original = len(values) + payload.get(f'omitted_{label}_count', 0)
                minimum = 1 if field == 'chunks' else 0
                while over() and len(values) > minimum:
                    values.pop()  # Retrieval order is best-first; remove lowest relevance.
                    payload[f'included_{label}_count'] = len(values)
                    payload[f'omitted_{label}_count'] = original - len(values)
                    payload[f'{field}_compacted_for_context'] = True
                    item['content'] = json.dumps(payload, ensure_ascii=False, allow_nan=False)
                    trimmed += 1
        actual = count()
        available = self.settings.model_window - actual - margin
        if available < output and available >= self.settings.minimum_output:
            output = available
        overflow = actual + output + margin > self.settings.model_window
        components = {key: sum(self.text_tokens(item.get('content') or '') for item in work
                               if self.kind(item) == key)
                      for key in ('recent', 'summary', 'history', 'profile')}
        report = BudgetReport(
            self.settings.model_window, actual, output,
            self.count([fixed, {'role': 'user', 'content': ''}], tools),
            components['recent'], components['summary'], components['history'], components['profile'],
            trimmed, overflow)
        logger.info('Inspection token budget window=%d input=%d output=%d system_tools=%d '
                    'recent=%d summary=%d history=%d profile=%d trimmed=%d overflow=%s',
                    report.window, actual, output, report.system_tools_tokens, report.recent_tokens,
                    report.summary_tokens, report.history_tokens, report.profile_tokens, trimmed, overflow)
        if overflow:
            raise TokenBudgetError('context_limit_exceeded')
        self.validate_tool_links(work)
        return BudgetedMessages(work, output, report)
