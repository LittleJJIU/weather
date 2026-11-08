"""Fixed-origin client for the existing SegMAN Flask service. No model code."""
import base64
import io
import json
import math
import os
from urllib.parse import urlsplit

import requests
from PIL import Image

from .tools.alarms import AlarmToolError


class SegmentationError(AlarmToolError):
    pass


def segman_origin():
    base = os.getenv('INSPECTION_SEGMAN_BASE_URL', 'http://127.0.0.1:5001').strip().rstrip('/')
    try:
        url = urlsplit(base)
        if (url.scheme not in {'http', 'https'} or not url.hostname or url.port == 0 or url.path
                or url.username or url.password or url.query or url.fragment):
            raise ValueError()
    except ValueError:
        raise SegmentationError('segmentation_unavailable', '视觉服务配置无效，请联系管理员。') from None
    return base


class SegmentationClient:
    def segment(self, path, expected_size):
        from .request_control import bounded_timeout
        try:
            with requests.Session() as session, path.open('rb') as stream:
                session.trust_env = False
                with session.post(segman_origin() + '/upload_image',
                        files={'file': ('input.png', stream, 'application/octet-stream')},
                        timeout=bounded_timeout((3, 35)), allow_redirects=False, stream=True) as response:
                    if response.status_code != 200:
                        raise SegmentationError('segmentation_unavailable', 'SegMAN 当前不可用，未取得分割结果。')
                    data = bytearray()
                    for part in response.iter_content(128 * 1024):
                        data.extend(part)
                        if len(data) > 32 * 1024 * 1024: raise ValueError('response limit')
                    result = json.loads(data)
            return self.validate(result, expected_size)
        except SegmentationError:
            raise
        except requests.RequestException:
            raise SegmentationError('segmentation_unavailable', 'SegMAN 无法连接或响应超时，不能判断裂缝。') from None
        except (ValueError, TypeError, KeyError, OSError, Image.DecompressionBombError):
            raise SegmentationError('segmentation_invalid_response', 'SegMAN 返回无效结果，不能报告检测结论。') from None

    @staticmethod
    def validate(result, expected_size):
        if not isinstance(result, dict) or result.get('width_unit') != 'px': raise ValueError('unit')
        widths = [result[key] for key in ('min_width', 'average_width', 'max_width')]
        if any(type(value) not in (int, float) or not math.isfinite(value) or value < 0 for value in widths):
            raise ValueError('width')
        minimum, average, maximum = widths
        pixels, kind = result['crack_pixels'], result['type']
        if (type(pixels) is not int or not 0 <= pixels <= expected_size[0] * expected_size[1]
                or kind not in {'无裂缝', '普通裂缝', '危险裂缝'}
                or minimum > average + .011 or average > maximum + .011
                or maximum > 2 * max(expected_size)
                or (kind == '无裂缝') != (pixels == 0)
                or (pixels == 0 and any(widths)) or (pixels > 0 and (minimum <= 0 or maximum <= 0))):
            raise ValueError('inconsistent metrics')
        encoded = result['segmented_image']
        prefix = 'data:image/png;base64,'
        if not isinstance(encoded, str) or not encoded.startswith(prefix): raise ValueError('overlay')
        overlay = base64.b64decode(encoded[len(prefix):], validate=True)
        if not 0 < len(overlay) <= 20 * 1024 * 1024: raise ValueError('overlay limit')
        with Image.open(io.BytesIO(overlay)) as image:
            if image.format != 'PNG' or image.size != tuple(expected_size): raise ValueError('overlay shape')
            image.verify()
        metrics = {'detected': pixels > 0, 'type': kind, 'min_width_px': minimum,
                   'max_width_px': maximum, 'avg_width_px': average, 'width_unit': 'px',
                   'crack_pixels': pixels, 'image_width': expected_size[0], 'image_height': expected_size[1],
                   'limitations': 'SegMAN-S 单图像素分割结果，不代表独立裂缝条数或结构安全结论；未标定不能换算毫米。'}
        return metrics, overlay
