"""Strict Shanghai time ranges, bound to the current user's explicit words."""
import re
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


def explicit_time(text, now):
    """Conservative phase-one grammar; unknown time expressions need clarification."""
    matches = list(re.finditer(DATE_TOKEN, text))
    for match in matches:
        if re.match(r'(?:[ T]\d|T|Z|[+-]\d{2}:)', text[match.end():]):
            raise ToolInputError('请使用完整的上海本地时间 YYYY-MM-DD HH:mm:ss，不带偏移或小数秒。')
    dates = [match.group() for match in matches]
    relative = re.findall(r'(?:最近|近|过去)\s*([0-9]+|[一二两三四五六七八九十]+)\s*(天|周|星期)', text)
    if sum((bool(dates), bool(relative), '今天' in text or '昨天' in text)) > 1:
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
    if '今天' in text or '昨天' in text:
        if '今天' in text and '昨天' in text:
            raise ToolInputError('请使用明确的日期起止区间。')
        date = (now - timedelta(days=1 if '昨天' in text else 0)).strftime('%Y-%m-%d')
        return {'start_time': date, 'end_time': date}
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
        raise ToolInputError('起止时间顺序无效或范围超过 90 天。')
    return {
        **chosen, 'start_time': start.strftime(FORMAT), 'end_time': end.strftime(FORMAT),
        'timezone': 'Asia/Shanghai', 'limit': args.get('limit', 5),
        'default_time_range_applied': expected is None,
    }
