"""Strict Shanghai time ranges, bound to the current user's explicit words."""
import re
import calendar
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

SHANGHAI = ZoneInfo('Asia/Shanghai')
FORMAT = '%Y-%m-%d %H:%M:%S'
DATE_TOKEN = r'\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}:\d{2})?'


class ToolInputError(ValueError):
    pass


def now_shanghai():
    return datetime.now(SHANGHAI).replace(microsecond=0)


def parse_boundary(value, end=False):
    if not isinstance(value, str) or not re.fullmatch(DATE_TOKEN, value):
        raise ToolInputError('时间格式须为 YYYY-MM-DD 或 YYYY-MM-DD HH:mm:ss（上海时区）。')
    try:
        result = datetime.strptime(value.replace('T', ' '), FORMAT if len(value) > 10 else '%Y-%m-%d')
    except ValueError:
        raise ToolInputError('日期或时间无效。')
    if len(value) == 10 and end:
        result = result.replace(hour=23, minute=59, second=59)
    return result.replace(tzinfo=SHANGHAI)


def chinese_integer(text):
    if text.isascii() and text.isdigit():
        return int(text)
    digits = dict(zip('零一二三四五六七八九', range(10)))
    if text == '两':
        return 2
    if '十' in text:
        left, right = text.split('十')
        return (digits.get(left, 1) if left else 1) * 10 + digits.get(right, 0)
    return digits.get(text, 0)


def _shift_months(value, months):
    """Subtract calendar months, clamping the day to the target month."""
    absolute = value.year * 12 + value.month - 1 - months
    year, month0 = divmod(absolute, 12)
    month = month0 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def _calendar_start(now, unit, offset):
    if unit == 'day':
        return (now + timedelta(days=offset)).replace(hour=0, minute=0, second=0)
    if unit == 'week':
        return (now - timedelta(days=now.weekday()) + timedelta(weeks=offset)).replace(
            hour=0, minute=0, second=0)
    if unit == 'month':
        return _shift_months(now.replace(day=1, hour=0, minute=0, second=0), -offset)
    if unit == 'quarter':
        current = now.replace(month=((now.month - 1) // 3) * 3 + 1, day=1, hour=0, minute=0, second=0)
        return _shift_months(current, -offset * 3)
    if unit == 'year':
        return now.replace(year=now.year + offset, month=1, day=1, hour=0, minute=0, second=0)
    raise ToolInputError('时间周期不受支持。')


def _next_calendar_start(start, unit):
    if unit == 'day': return start + timedelta(days=1)
    if unit == 'week': return start + timedelta(weeks=1)
    if unit == 'month': return _shift_months(start, -1)
    if unit == 'quarter': return _shift_months(start, -3)
    if unit == 'year': return start.replace(year=start.year + 1)
    raise ToolInputError('时间周期不受支持。')


def normalize_time_semantic(value, now, *, max_days=90):
    """Convert a validated semantic object into one server-owned SQL interval."""
    data = value.dict() if hasattr(value, 'dict') else dict(value or {})
    kind = data.get('kind', 'unspecified')
    if kind == 'unspecified':
        raise ToolInputError('未指定时间范围。')
    if kind == 'ambiguous':
        raise ToolInputError('时间表达无法准确理解，请说明要查询的时间范围。')
    if kind == 'calendar':
        start = _calendar_start(now, data['unit'], data['offset'])
        end = now if data['offset'] == 0 else _next_calendar_start(start, data['unit']) - timedelta(seconds=1)
    elif kind == 'rolling':
        unit, amount = data['unit'], data['amount']
        if unit == 'day': start = now - timedelta(days=amount)
        elif unit == 'week': start = now - timedelta(weeks=amount)
        elif unit == 'month': start = _shift_months(now, amount)
        else: raise ToolInputError('滚动时间单位不受支持。')
        end = now
    elif kind == 'absolute':
        start = parse_boundary(data['start'])
        end = parse_boundary(data['end'], end=True)
        # A date-only boundary naming today means "through now", not the future
        # remainder of the current day. Other future boundaries are rejected.
        if len(data['end']) == 10 and end.date() == now.date(): end = now
        if start > now or end > now:
            raise ToolInputError('查询结束时间不能晚于本轮请求时间。')
    else:
        raise ToolInputError('时间语义类型不受支持。')
    if start > end:
        raise ToolInputError('查询开始时间不能晚于结束时间。')
    if end - start > timedelta(days=max_days):
        raise ToolInputError(f'单次最多查询 {max_days} 天，请缩小时间范围。')
    return {'start_time': start.strftime(FORMAT), 'end_time': end.strftime(FORMAT)}


def explicit_time(text, now):
    """Conservative phase-one grammar; unknown time expressions need clarification."""
    matches = list(re.finditer(DATE_TOKEN, text))
    for match in matches:
        if re.match(r'(?:[ T]\d|T|Z|[+-]\d{2}:)', text[match.end():]):
            raise ToolInputError('请使用完整的上海本地时间 YYYY-MM-DD HH:mm:ss，不带偏移或小数秒。')
    dates = [match.group() for match in matches]
    relative = re.findall(r'(?:最近|近|过去)\s*([0-9]+|[一二两三四五六七八九十]+)\s*(天|周|星期)', text)
    rolling_months = re.findall(
        r'(?:最近|近|过去)\s*([0-9]+|[一二两三四五六七八九十]+)\s*个?月', text)
    calendar_terms = [
        (raw, unit, offset) for raw, unit, offset in (
            ('今天', 'day', 0), ('昨天', 'day', -1), ('前天', 'day', -2),
            ('本周', 'week', 0), ('这周', 'week', 0), ('上周', 'week', -1),
            ('本月', 'month', 0), ('这个月', 'month', 0), ('上个月', 'month', -1), ('上月', 'month', -1),
            ('本季度', 'quarter', 0), ('上季度', 'quarter', -1), ('今年', 'year', 0), ('去年', 'year', -1),
        ) if raw in text]
    if sum((bool(dates), bool(relative), bool(rolling_months), bool(calendar_terms))) > 1:
        raise ToolInputError('时间范围冲突，请只指定一个范围。')
    if dates:
        if relative or len(dates) > 2:
            raise ToolInputError('时间范围冲突，请给出一个明确的起止区间。')
        # A single date denotes the whole date; a single timestamp is incomplete.
        if len(dates) == 1 and (len(dates[0]) > 10 or re.search(r'以来|之后|之前|起|截至|截止|从', text)):
            raise ToolInputError('请同时提供查询起止时间。')
        return {'start_time': dates[0], 'end_time': dates[-1]}
    if relative:
        if len(relative) != 1:
            raise ToolInputError('请只指定一个时间范围。')
        number, unit = relative[0]
        return {'days': chinese_integer(number) * (7 if unit in {'周', '星期'} else 1)}
    if rolling_months:
        if len(rolling_months) != 1:
            raise ToolInputError('请只指定一个时间范围。')
        months = chinese_integer(rolling_months[0])
        if not 1 <= months <= 3:
            raise ToolInputError('滚动月份范围须为最近 1 至 3 个月。')
        start = _shift_months(now, months)
        return {'start_time': start.strftime(FORMAT), 'end_time': now.strftime(FORMAT)}
    if calendar_terms:
        # Prefer the longest alias so "上个月" is not also treated as "上月".
        unique = {(unit, offset) for _, unit, offset in calendar_terms}
        if len(unique) != 1: raise ToolInputError('时间范围冲突，请只指定一个范围。')
        raw, unit, offset = max(calendar_terms, key=lambda item: len(item[0]))
        return normalize_time_semantic({'kind':'calendar','unit':unit,'offset':offset,'raw_text':raw}, now)
    if re.search(r'上周|本周|这周|月|年|前天|明天|\d+\s*天|\d{1,2}[/号日]|\d{4}[-/]', text):
        raise ToolInputError('请将时间范围写为最近 N 天、最近一周或 YYYY-MM-DD 起止日期。')
    return None


def normalize_range(args, user_message, now):
    if 'days' in args and ('start_time' in args or 'end_time' in args):
        raise ToolInputError('days 不能与 start_time/end_time 同时使用。')
    if ('start_time' in args) != ('end_time' in args):
        raise ToolInputError('start_time 与 end_time 必须同时提供。')
    expected = explicit_time(user_message, now)
    supplied = {k: v for k, v in args.items() if k in {'days', 'start_time', 'end_time'}}
    if expected is None and supplied:
        raise ToolInputError('用户未指定时间，必须省略时间参数，不能猜测日期或天数。')
    chosen = expected if expected is not None else {'days': 7}
    if 'days' in chosen:
        days = chosen['days']
        if not 1 <= days <= 90:
            raise ToolInputError('days 必须在 1 到 90 之间。')
        start, end = now - timedelta(days=days), now
    else:
        start = parse_boundary(chosen['start_time'])
        end = parse_boundary(chosen['end_time'], end=True)
    if supplied:
        if 'days' in supplied:
            matches = 'days' in chosen and supplied['days'] == chosen['days']
        else:
            matches = ('days' not in chosen and parse_boundary(supplied['start_time']) == start
                       and parse_boundary(supplied['end_time'], end=True) == end)
        if not matches:
            raise ToolInputError('工具时间参数与用户明确指定的范围不一致。')
    if start > end or end - start > timedelta(days=90):
        raise ToolInputError('单次最多查询 90 天，请缩小时间范围。')
    return {
        **chosen, 'start_time': start.strftime(FORMAT), 'end_time': end.strftime(FORMAT),
        'timezone': 'Asia/Shanghai', 'limit': args.get('limit', 5),
        'default_time_range_applied': expected is None,
    }
