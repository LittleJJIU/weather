"""Read-only Spring Boot adapter. Identity/token come exclusively from FastAPI."""
import math
import os
from urllib.parse import urlsplit

import requests
from ..time_ranges import parse_boundary


class AlarmToolError(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message
        super().__init__(message)


def allowed_roles():
    return {role.strip() for role in os.getenv('INSPECTION_ALARM_ALLOWED_ROLES', 'admin').split(',') if role.strip()}


def get_recent_alarms(context, args):
    if context.user.role not in allowed_roles():
        raise AlarmToolError('alarm_forbidden', '当前用户没有查询裂缝告警的权限。')
    if not context.token or '\r' in context.token or '\n' in context.token:
        raise AlarmToolError('alarm_auth_error', '告警查询缺少有效的用户凭证。')
    base = os.getenv('INSPECTION_ALARM_BASE_URL', 'http://127.0.0.1:8081').strip().rstrip('/')
    try:
        url = urlsplit(base)
        if (url.scheme not in {'http', 'https'} or not url.hostname or url.port == 0
                or url.username or url.password or url.query or url.fragment or url.path):
            raise ValueError()
    except ValueError:
        raise AlarmToolError('alarm_config_error', '告警服务配置无效，请联系管理员。')
    try:
        with requests.Session() as session:
            session.trust_env = False
            response = session.get(
                base + '/api/getAlarms',
                params={'startTime': args['start_time'], 'endTime': args['end_time'],
                        'page': 1, 'size': args['limit'], 'cracksOnly': 'true'},
                headers={'Authorization': 'Bearer ' + context.token},
                timeout=(2, 8), allow_redirects=False,
            )
    except requests.Timeout:
        raise AlarmToolError('alarm_timeout', '告警服务查询超时，无法取得实时告警数据。')
    except requests.RequestException:
        raise AlarmToolError('alarm_unavailable', '告警服务暂不可用，无法取得实时告警数据。')
    if response.status_code in {401, 403}:
        raise AlarmToolError('alarm_forbidden', '告警服务认证失败或当前用户没有查询权限。')
    if response.status_code != 200:
        raise AlarmToolError('alarm_service_error', '告警服务查询失败，无法取得实时告警数据。')
    try:
        payload = response.json()
        if type(payload['code']) is not int or payload['code'] != 200:
            raise ValueError()
        page = payload['data']
        total, records = page['total'], page['records']
        if (type(total) is not int or total < 0 or not isinstance(records, list)
                or len(records) > args['limit'] or total < len(records)
                or (total > 0 and not records)):
            raise ValueError()
        safe_records = []
        for record in records:
            # Do not pass image paths, video URLs, arbitrary extra data or errors to LLM.
            if (type(record['id']) is not int or record['type'] not in {'普通裂缝', '危险裂缝'}
                    or not isinstance(record['createTime'], str)
                    or len(record['createTime']) != 19
                    or not args['start_time'] <= record['createTime'] <= args['end_time']):
                raise ValueError()
            parse_boundary(record['createTime'])
            safe = {k: record[k] for k in ('id', 'type', 'createTime')}
            position = record.get('position')
            if position is not None:
                if not isinstance(position, str) or len(position) > 80:
                    raise ValueError()
                safe['position'] = position
            width = record.get('size')
            if width is not None:
                if type(width) not in {int, float} or not math.isfinite(width) or width < 0:
                    raise ValueError()
                safe['size'] = width
            handle = record.get('handle')
            if handle is not None:
                if type(handle) is not int or handle not in {0, 1, 2}:
                    raise ValueError()
                safe['handle'] = handle
            safe_records.append(safe)
    except (ValueError, KeyError, TypeError):
        raise AlarmToolError('alarm_invalid_response', '告警服务未返回有效查询结果，无法取得实时告警数据。')
    return {'success': True, 'source': 'inspection-api /api/getAlarms',
            **args, 'total': total, 'returned_count': len(safe_records), 'records': safe_records}
