"""Read-only Spring Boot adapter. Identity/token come exclusively from FastAPI."""
import math
import os
from urllib.parse import urlsplit

import requests
from fastapi import HTTPException
from app.core.refresh_sessions import business_access_token
from ..time_ranges import parse_boundary

from ..alarm_contract import ALARM_TYPES, TYPE_NAMES, type_code


class AlarmToolError(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message
        super().__init__(message)


def allowed_roles():
    configured = {role.strip() for role in os.getenv('INSPECTION_ALARM_ALLOWED_ROLES', 'admin,user').split(',') if role.strip()}
    return configured & {'admin', 'user'}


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
    params = {'startTime': args['start_time'], 'endTime': args['end_time'],
              'page': 1, 'size': args['limit'], 'cracksOnly': 'true'}
    if args.get('type') is not None:
        params['type'] = args['type']
    try:
        bearer = business_access_token(context.token)
    except HTTPException:
        raise AlarmToolError('alarm_auth_error', '当前登录会话已失效，请重新登录。')
    try:
        with requests.Session() as session:
            session.trust_env = False
            response = session.get(
                base + '/api/getAlarms',
                params=params,
                headers={'Authorization': 'Bearer ' + bearer},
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
            canonical = type_code(record.get('typeCode') or record.get('type'))
            if record.get('type') is not None and type_code(record['type']) != canonical:
                raise ValueError()
            if (type(record['id']) is not int or canonical not in ALARM_TYPES
                    or (args.get('type') is not None and canonical != args['type'])
                    or not isinstance(record['createTime'], str)
                    or len(record['createTime']) != 19
                    or not args['start_time'] <= record['createTime'] <= args['end_time']):
                raise ValueError()
            parse_boundary(record['createTime'])
            safe = {'id': record['id'], 'type_code': canonical, 'type': TYPE_NAMES[canonical],
                    'createTime': record['createTime']}
            explicit_widths = {'min_width_px': 'minWidth', 'max_width_px': 'maxWidth',
                               'avg_width_px': 'avgWidthPx'}
            for field, upstream in explicit_widths.items():
                value = record.get(upstream)
                if value is not None and (type(value) not in {int, float} or not math.isfinite(value) or value < 0):
                    raise ValueError()
                safe[field] = value
            # Explicit width fields use px; missing metrics remain unknown.
            unit = record.get('widthUnit')
            if unit not in {None, 'px'}:
                raise ValueError()
            safe['width_unit'] = 'px' if unit == 'px' or any(safe[f] is not None for f in explicit_widths) else None
            location = record.get('locationDesc')
            if location is not None and (not isinstance(location, str) or len(location) > 128):
                raise ValueError()
            distance = record.get('distanceM')
            if distance is not None and (type(distance) not in {int, float} or not math.isfinite(distance) or distance < 0):
                raise ValueError()
            safe.update(location_desc=location, distance_m=distance)
            handle = record.get('handle')
            if handle is not None:
                if type(handle) is not int or handle not in {0, 1, 2}:
                    raise ValueError()
                safe['handle'] = handle
            safe_records.append(safe)
    except (ValueError, KeyError, TypeError):
        raise AlarmToolError('alarm_invalid_response', '告警服务未返回有效查询结果，无法取得实时告警数据。')
    return {'success': True, 'source': 'inspection-api /api/getAlarms',
            **args, 'type': args.get('type'), 'type_name': TYPE_NAMES.get(args.get('type')), 'total': total,
            'returned_count': len(safe_records), 'records': safe_records}
