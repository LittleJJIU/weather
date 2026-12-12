"""Extractive rolling summaries with immutable transcript source spans."""
import hashlib
import re
from datetime import timezone

from .task import encode, saved_record


VERSION = 2
KEEP_RECENT = 6
MAX_EXCERPTS = 48
MAX_EXCERPT_CHARS = 240


def source_messages(row):
    origin = row.origin
    yield ("user" if origin != "imported" else row.role), row.content, origin
    answer = (row.result or {}).get("message")
    if answer and origin != "imported":
        yield "assistant", answer, origin


# This only affects excerpt ranking. Never infer a live instruction from a match.
CONSTRAINT = re.compile(r"仅|只[看查能允许保]|不得|禁止|不要|不可|不能|不再|不[做改查动修]|务必|必须|除外|保留|取消|纠正|改为|暂缓|暂不|\b(?:never|only|must|without)\b", re.I)
BOUNDARY = re.compile(r"[。！？；.!?;\n]")


def _ranges(text):
    start = 0
    while start < len(text):
        end = min(len(text), start + MAX_EXCERPT_CHARS)
        if end < len(text):
            boundaries = list(BOUNDARY.finditer(text, start + MAX_EXCERPT_CHARS // 2, end))
            if boundaries:
                end = boundaries[-1].end()
        yield start, end
        start = end


def source_spans(row, role, text, origin, *, full_text=False):
    digest = _text_digest(text)
    record = saved_record(row.result) or {}
    task = record.get("task", {})
    fields = task.get("fields", {}) if role == "user" and not full_text else {}
    receipts = [item["id"] for item in record.get("receipts", [])]
    base = {"turn_id": row.id, "message_id": row.message_id, "role": role, "origin": origin,
            "created_at": row.created_at.replace(tzinfo=timezone.utc).isoformat(),
            "chars": len(text), "source_sha256": digest}
    if task.get("domain"):
        base.update(domain=task["domain"], revision=task.get("revision"), opened_from=task.get("opened_from"))
    if receipts:
        base["receipt_ids"] = receipts
    ranges = dict.fromkeys(_ranges(text), "context")
    for slot, values in fields.items():
        for item in values:
            if item["message_id"] == row.message_id and text[item["start"]:item["end"]] == item["quote"]:
                ranges[item["start"], item["end"]] = slot
    if not full_text and role == "user":
        covered = 0
        for match in CONSTRAINT.finditer(text):
            # Keep the entire surrounding clause even at a chunk boundary.
            start = max(0, match.start() - 72)
            end = min(start + MAX_EXCERPT_CHARS, len(text))
            if covered < min(match.end() + 48, len(text)):
                ranges.setdefault((start, end), "constraint_hint")
                covered = end
    return [{**base, "start": start, "end": end, "text": text[start:end], "kind": kind}
            for (start, end), kind in ranges.items()]


def _priority(item):
    if item["origin"] == "imported" or item["role"] != "user":
        return 0
    kind = item.get("kind", "context")
    if kind == "context":
        return int(bool(CONSTRAINT.search(item["text"])))
    return 3 if kind in {"constraints", "open_questions"} else 2 if kind != "constraint_hint" else 1


def _text_digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _compress(excerpts):
    # Keep exact user wording first, then preserve some assistant context for
    # references to prior options. Identical quotations need only one pointer.
    unique = {}
    for item in reversed(excerpts):
        unique.setdefault((item["origin"], item["role"], item["text"].strip()), item)
    users, other = [], []
    for item in unique.values():
        group = users if item["role"] == "user" and item["origin"] != "imported" else other
        group.append(item)
    users.sort(key=_priority, reverse=True)
    primary = users[:MAX_EXCERPTS * 3 // 4]
    secondary = other[:MAX_EXCERPTS - len(primary)]
    return sorted([*primary, *secondary, *users[len(primary):MAX_EXCERPTS - len(secondary)]],
                  key=lambda entry: (entry["turn_id"], entry["role"] != "user"))


def advance_summary(previous, rows):
    """Summarize only committed source rows. Never summarize paraphrased text."""
    previous = previous if previous.get("version") == VERSION else {}
    digest = previous.get("source_chain_sha256", "")
    excerpts = list(previous.get("excerpts", []))
    for row in rows:
        fingerprints = []
        for role, text, origin in source_messages(row):
            fingerprint = _text_digest(text)
            fingerprints.append([role, origin, fingerprint])
            if text.strip():
                excerpts.extend(source_spans(row, role, text, origin))
        digest = _text_digest(encode([digest, row.id, row.message_id, fingerprints]))
    return {"version": VERSION, "policy": "task-and-verbatim-spans-v2", "first_turn_id": previous.get("first_turn_id", rows[0].id),
            "through_turn_id": rows[-1].id, "covered_turns": previous.get("covered_turns", 0) + len(rows),
            "source_chain_sha256": digest, "excerpts": _compress(excerpts)}


def terms(text):
    words = set(re.findall(r"[A-Za-z0-9_-]+", text.lower()))
    for chunk in re.findall(r"[\u3400-\u9fff]+", text):
        words.update(chunk[index:index + 2] for index in range(len(chunk) - 1))
    return words


def ranked_excerpts(summary, question, task):
    if summary.get("version") != VERSION:
        return []
    subjects = terms(question)
    for values in task.get("fields", {}).values():
        for value in values:
            subjects.update(terms(value["quote"]))

    def score(item):
        overlap = len(terms(item["text"]) & subjects)
        active = task.get("opened_from")
        same = bool(active and item.get("opened_from") == active)
        return (same, _priority(item), overlap, item["origin"] != "imported",
                item["role"] == "user", item["turn_id"])

    candidates = []
    for item in summary["excerpts"]:
        kind = item.get("kind")
        if kind and kind not in {"context", "constraint_hint"} and item.get("opened_from") == task.get("opened_from"):
            # A retained field is already in the mandatory prompt. Other
            # revisions of that field must not re-enter as current evidence.
            continue
        relevant = terms(item["text"]) & subjects
        if item.get("opened_from") and item["opened_from"] != task.get("opened_from") and not relevant:
            continue
        if (item.get("opened_from") and item["opened_from"] == task.get("opened_from")
                and item.get("revision", 0) != task.get("revision") and not relevant):
            continue
        if not relevant and not _priority(item):
            continue
        candidates.append(item)
    return sorted(candidates, reverse=True, key=score)


def source_excerpt(row, query, keywords=(), limit=500):
    """Return actual matching text, including matches beyond a message prefix."""
    matches = []
    for role, text, origin in source_messages(row):
        match = next((found for token in (query, *keywords) if (found := re.search(re.escape(token), text, re.IGNORECASE))), None)
        if match is None and query.lower() != row.message_id.lower():
            continue
        start = max(0, match.start() - limit // 3) if match else 0
        end = min(len(text), start + limit)
        matches.append({"message_id": row.message_id, "role": role, "origin": origin, "start": start,
                        "created_at": row.created_at.replace(tzinfo=timezone.utc).isoformat(),
                        "end": end, "chars": len(text), "text": text[start:end], "source_sha256": _text_digest(text)})
    return matches
