"""Bounded action/object equivalence, NOT general semantic entailment.

Only complete low-risk predicates are normalized. Unknown claim predicates fail
closed; source conditions/negation disable this route. Policy and business hard
constraints are enforced by the caller before this helper can grant support.
"""
import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class AdviceAtom:
    action: str
    object: str
    priority: bool = False


_CHECK = r'核对|核查|核实|复核|检查|查验|核验|校核'
_KEEP = r'保存|保留|留存|记录|登记|存档|归档|留档'
_HUMAN = r'人工(?:核查|复核|检查|核验)'
_IMAGE = r'(?:原始图像|原始影像|原始照片|原始画面|原图|源画面)'
_IMAGE_CONTEXT = r'(?:(?:(?:危险|普通)?裂缝告警|告警)(?:对应)?的)?'
_OBJECTS = (
    ('image', _IMAGE_CONTEXT + _IMAGE),
    ('review_record', r'(?:人工)?(?:复核|核查|检查)(?:记录|结果)'),
    ('alarm_position', r'告警(?:对应)?(?:位置|点位)'),
    ('segmentation_boundary', r'(?:分割(?:区域)?|标记区域)边界'),
)
# Conditions, negation, scope, examples, numeric requirements and chronology
# are not synonym problems. They require literal support (or audited claim IDs).
_GUARD = re.compile(
    r'不|未|无|非|仅|只|除|但|否则|如果|若|时|前|后|先|再|才|经|条件|情况|情形|范围|'
    r'授权|许可|审批|批准|禁止|限于|适用|例外|示例|例如|错误|假设|'
    r'温度|湿度|荷载|受力|所有|全部|任何|每|保证|确保|结构安全|'
    r'必须|强制|应当|立即|至少|至多|超过|低于|阈值|时限|小时|分钟|\d')
_SPLIT = re.compile(r'[，,。；;\n]+|并且|并|以及|同时|(?:和|与|及)(?=(?:' + _CHECK + '|' + _KEEP + r'|安排|开展|进行|组织))')


def _normal(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', text))


def _object(text, seen_human):
    for name, pattern in _OBJECTS:
        if re.fullmatch(pattern, text):
            return name
    if text == '记录' and seen_human:
        return 'review_record'
    return None


def _clause(text, seen_human):
    """Parse the whole clause: no unknown trailing actions can be discarded."""
    text = re.sub(r'^(?:建议|一般建议|可以|可|应|需|请)', '', text)
    priority = text.startswith('优先')
    if priority:
        text = text[2:]
    # Image-assisted human review supports checking that image AND human review,
    # not collecting new imagery, measuring physical dimensions or repairs.
    assisted = re.fullmatch(r'(?:结合|对照|依据)(' + _IMAGE_CONTEXT + _IMAGE + r')(?:进行|开展)?' + _HUMAN, text)
    if assisted:
        return {AdviceAtom('check','image',priority), AdviceAtom('check','human_review',priority)}
    if re.fullmatch(r'(?:安排|开展|进行|组织)?' + _HUMAN, text):
        return {AdviceAtom('check','human_review',priority)}
    match = re.fullmatch(r'(?P<human>人工)?(?P<verb>' + _CHECK + '|' + _KEEP + r')(?P<objects>.+)', text)
    if not match:
        return None
    action = 'check' if re.fullmatch(_CHECK, match['verb']) else 'keep'
    objects = [_object(o, seen_human) for o in re.split(r'和|与|及|、', match['objects'])]
    if not objects or any(o is None for o in objects):
        return None
    atoms = {AdviceAtom(action, o, priority) for o in objects}
    if match['human']:
        if action != 'check':
            return None
        atoms.add(AdviceAtom('check','human_review',priority))
    return atoms


def _atoms(text):
    atoms = set()
    for part in _SPLIT.split(text):
        part = part.strip('：:。；;“”"')
        if not part:
            continue
        # A category is context, not an action license. Explicit conflicting
        # categories are checked separately by draft_supports().
        if re.fullmatch(r'对(?:危险|普通)?裂缝告警', part):
            continue
        found = _clause(part, any(a.object == 'human_review' for a in atoms))
        if found is None:
            # Unknown source clauses might carry an unrecognized qualifier.
            # Do not detach a recognized predicate from that context.
            return None
        atoms.update(found)
    return atoms or None


def draft_supports(payload, content):
    """True only for fully parsed low-risk claims covered by source action pairs.

    This deliberately cannot prove arbitrary paraphrases or conditional scope.
    A guard anywhere in the source disables equivalence rather than guessing
    which later sentence it qualifies. Literal validation remains independent.
    """
    claim, source = _normal(payload), _normal(content)
    # Priority is represented on each atom, not silently deleted as a filler.
    if _GUARD.search(claim.replace('优先','')) or _GUARD.search(source.replace('优先','')):
        return False
    source_categories = set(re.findall(r'危险裂缝|普通裂缝|无裂缝', source))
    claim_categories = set(re.findall(r'危险裂缝|普通裂缝|无裂缝', claim))
    if source_categories and claim_categories - source_categories:
        return False
    wanted, available = _atoms(claim), _atoms(source)
    if not wanted or not available:
        return False
    return all(any(a.action == w.action and a.object == w.object
                   and (not w.priority or a.priority) for a in available) for w in wanted)
