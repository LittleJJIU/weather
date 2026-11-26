"""Typed SegMAN facts, structured selection, arithmetic and server rendering.

Precision matches the existing report: Python's finite float ``:.2f`` display.
A literal must equal the original value or that display value; 'about' adds no
extra tolerance. All arithmetic and units are selected here, never by the model.
The legacy finite prose grammar remains a guard for protocol violations.
"""
import math
import re
from dataclasses import dataclass

NUMBER = r'\d+(?:\.\d+)?'
UNIT = r'(?:px|像素|mm|毫米|cm|厘米|%|％)'
QUALIFIER = r'\s*(?:(?:大约|约)(?:为)?|为|是|等于|[:：])?\s*'
FIELD = r'(最小|最大|平均)(?:宽度|值)?'
COMPARISON = FIELD + r'\s*(比|与|和)\s*' + FIELD + r'\s*(高|大|多|低|小|少|相差|的差值为|的差为)'
SCALAR = r'(最小宽度|最大宽度|平均宽度|平均)'
# The named alias is the same pixel-count/image-pixel ratio, verified below.
RATIO = r'(裂缝像素占比|(?:裂缝像素|标记区域像素)(?:数量)?\s*占(?:输入)?(?:图像|图片)(?:总)?像素(?:总数)?(?:的)?)'
WIDTHS = {'最小': 'min_width_px', '最大': 'max_width_px', '平均': 'avg_width_px'}
# Public request IDs reuse EvidenceLedger's existing fact-value slots.
WIDTH_REFS = {'segmentation_result.' + name + '_width': label
              for name, label in (('min', '最小'), ('max', '最大'), ('avg', '平均'))}
FACT_LABELS = {
    **{ref: label + '宽度' for ref, label in WIDTH_REFS.items()},
    'segmentation_result.width_range_px': '宽度范围',
    'segmentation_result.width_difference_px': '最大与最小宽度差值',
    'segmentation_result.max_avg_difference_px': '最大与平均宽度差值',
    'segmentation_result.crack_pixel_ratio': '裂缝像素占比',
}


class InvalidMeasurement(ValueError):
    pass


def unit_name(unit):
    return {'像素': 'px', '％': '%'}.get(unit.lower(), unit.lower())


def finite(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


@dataclass(frozen=True)
class Quantity:
    value: float
    unit: str

    @property
    def display(self):
        return format(self.value, '.2f') + ('%' if self.unit == '%' else ' ' + self.unit)

    def verify(self, number, unit):
        normalized = unit_name(unit)
        if normalized != self.unit or float(number) not in {self.value, float(format(self.value, '.2f'))}:
            raise InvalidMeasurement('wrong measurement or unit')
        return self.display


class SegmentationFacts:
    def __init__(self, metrics):
        self.metrics = metrics or {}
        self.widths = ({name: Quantity(self.metrics[key], 'px') for name, key in WIDTHS.items()
                        if finite(self.metrics.get(key))}
                       if self.metrics.get('detected') is True and self.metrics.get('width_unit') == 'px' else {})
        # An unknown average does not invalidate measured endpoints. Every
        # available pair must still respect the same measurement ordering.
        for left, right in (('最小', '平均'), ('平均', '最大'), ('最小', '最大')):
            if left in self.widths and right in self.widths and self.widths[left].value > self.widths[right].value:
                self.widths = {}
                break
        width, height, pixels = (self.metrics.get(key) for key in ('image_width', 'image_height', 'crack_pixels'))
        self.ratio = (Quantity(pixels / (width * height) * 100, '%')
                      if type(width) is int and type(height) is int and 0 < width <= 24000000
                      and 0 < height <= 24000000 and width * height <= 24000000
                      and type(pixels) is int and 0 <= pixels <= width * height
                      and type(self.metrics.get('detected')) is bool
                      and self.metrics['detected'] == (pixels > 0) else None)

    def difference(self, left, right):
        if left not in self.widths or right not in self.widths:
            raise InvalidMeasurement('missing width evidence')
        return Quantity(self.widths[left].value - self.widths[right].value, 'px')

    @property
    def derived(self):
        result = {}
        if {'最小', '最大'} <= self.widths.keys():
            result['width_range_px'] = {'min': self.widths['最小'].value, 'max': self.widths['最大'].value, 'unit': 'px', 'precision': 2}
            result['width_difference_px'] = {'value': self.difference('最大', '最小').value, 'unit': 'px', 'precision': 2}
        if {'最大', '平均'} <= self.widths.keys():
            result['max_avg_difference_px'] = {'value': self.difference('最大', '平均').value, 'unit': 'px', 'precision': 2}
        if self.ratio:
            result['crack_pixel_ratio'] = {'value': self.ratio.value, 'unit': '%', 'precision': 2}
        return result

    def slots(self):
        result = {}
        if {'最小', '最大'} <= self.widths.keys():
            result['width_range_px'] = format(self.widths['最小'].value, '.2f') + '～' + self.widths['最大'].display
            result['width_difference_px'] = self.difference('最大', '最小').display
        if {'最大', '平均'} <= self.widths.keys():
            result['max_avg_difference_px'] = self.difference('最大', '平均').display
        if self.ratio: result['crack_pixel_ratio'] = self.ratio.display
        return result

    def render_fact_request(self, ref):
        """Select typed server values; no literal supplied by a model is accepted."""
        if not isinstance(ref, str) or ref not in FACT_LABELS:
            raise InvalidMeasurement('unknown fact field')
        if ref in WIDTH_REFS:
            quantity = self.widths.get(WIDTH_REFS[ref])
            if quantity is None: raise InvalidMeasurement('missing width evidence')
            value = quantity.display
        else:
            key = ref.removeprefix('segmentation_result.')
            value = self.slots().get(key)
            if value is None:
                raise InvalidMeasurement('missing image dimensions' if key == 'crack_pixel_ratio'
                                         else 'missing width evidence')
        return FACT_LABELS[ref] + '：' + value

    def render_comparison(self, request):
        """The request supplies operands only; direction and difference are ours."""
        if (not isinstance(request, dict) or set(request) != {'type', 'left', 'right'}
                or request['type'] != 'width_difference'):
            raise InvalidMeasurement('invalid comparison request')
        left, right = request['left'], request['right']
        if (not isinstance(left, str) or not isinstance(right, str)
                or left not in WIDTH_REFS or right not in WIDTH_REFS or left == right):
            raise InvalidMeasurement('invalid comparison request')
        a, b = WIDTH_REFS[left], WIDTH_REFS[right]
        difference = self.difference(a, b)
        # difference() requires both current measurements with the same px unit.
        if difference.value == 0:
            return a + '宽度与' + b + '宽度相等。'
        return (a + '宽度比' + b + '宽度' + ('高 ' if difference.value > 0 else '低 ')
                + Quantity(abs(difference.value), difference.unit).display + '。')

    @staticmethod
    def request_key(ref):
        pairs = {'segmentation_result.width_difference_px': ('最小', '最大'),
                 'segmentation_result.max_avg_difference_px': ('平均', '最大')}
        return tuple(sorted(pairs[ref])) if ref in pairs else ref

    @staticmethod
    def comparison_key(request):
        return tuple(sorted((WIDTH_REFS[request['left']], WIDTH_REFS[request['right']])))

    def _comparison(self, left, relation, right, operator):
        if relation == '比' and operator in {'高', '大', '多'}:
            value = self.difference(left, right)
        elif relation == '比' and operator in {'低', '小', '少'}:
            value = self.difference(right, left)
        elif relation in {'与', '和'} and operator in {'相差', '的差值为', '的差为'}:
            value = Quantity(abs(self.difference(left, right).value), 'px')
        else: raise InvalidMeasurement('wrong comparison operator')
        if value.value < 0: raise InvalidMeasurement('wrong comparison direction')
        return value

    @staticmethod
    def bind_reference_unit(key, rendered, suffix):
        if not suffix: return rendered
        normalized = unit_name(suffix)
        field = key.removeprefix('segmentation_result.')
        if key.startswith('segmentation_result.'):
            if field in {'min_width', 'max_width', 'avg_width', 'width_range_px', 'width_difference_px', 'max_avg_difference_px'} and normalized == 'px':
                return rendered  # Code-owned measurement already includes its unit.
            if field == 'crack_pixel_ratio' and normalized == '%': return rendered
            if field == 'pixels' and suffix in {'像素', '个', '个像素'}: return rendered + suffix
        if key in {'alarm_result.total', 'alarm_result.returned_count'} and suffix == '条': return rendered + suffix
        raise InvalidMeasurement('wrong referenced unit')

    def verify_reference(self, prefix, rendered):
        # References have the same field/operator/unit obligations as literals.
        comparison = re.search(COMPARISON + QUALIFIER + '$', prefix)
        scalar = re.search(SCALAR + QUALIFIER + '$', prefix)
        ratio = re.search(RATIO + QUALIFIER + '$', prefix)
        expected = None
        if comparison: expected = self._comparison(*comparison.groups())
        elif ratio:
            if self.ratio is None: raise InvalidMeasurement('missing image dimensions')
            expected = self.ratio
        elif scalar:
            expected = self.widths.get(scalar.group(1)[:2])
            if expected is None: raise InvalidMeasurement('missing width evidence')
        if expected:
            literal = re.fullmatch('(' + NUMBER + r')\s*(' + UNIT + ')', rendered, flags=re.I)
            if not literal: raise InvalidMeasurement('wrong referenced measurement type')
            expected.verify(*literal.groups())

    def ground_ranges(self, text, protect, values=None):
        atom = r'(?:' + NUMBER + r'|\{\{[^{}]+\}\})'
        prefix = r'(?P<label>(?:裂缝)?宽度(?:范围)?\s*(?:介于|范围为|为|是|在|[:：])?\s*)?'
        pattern = prefix + '(?P<low>' + atom + r')\s*(?P<first_unit>px|像素|mm|毫米|cm|厘米)?\s*(?:～|~|–|—|-|至|到|和)\s*(?P<high>' + atom + r')\s*(?P<unit>' + UNIT + r')?(?:\s*之间)?'
        def interval(match):
            has_reference = '{{' in match.group(0)
            if not match['label'] and not match['first_unit'] and not match['unit'] and not has_reference:
                return match.group(0)  # Ordinary chat/time ranges are not image measurements.
            # Bare intervals are supported as a whole expression. Within prose
            # they require a width label, rather than borrowing unrelated values.
            if not match['label']:
                remaining = (match.string[:match.start()] + match.string[match.end():]).strip(' \t\n。，；;')
                if remaining: raise InvalidMeasurement('unbound range field')
            elif re.search(r'最小|最大|平均|长度', match.string[max(0, match.start()-4):match.start()]):
                raise InvalidMeasurement('wrong range field')
            if not {'最小', '最大'} <= self.widths.keys(): raise InvalidMeasurement('missing width evidence')
            def endpoint(text, explicit_unit):
                if text.startswith('{{'):
                    key = text[2:-2]
                    if not values or key not in values: raise InvalidMeasurement('unknown range endpoint reference')
                    literal = re.fullmatch('(' + NUMBER + r')\s*(' + UNIT + ')', values[key], flags=re.I)
                    if not literal: raise InvalidMeasurement('wrong range endpoint type')
                    number, unit = literal.groups()
                    if explicit_unit and unit_name(explicit_unit) != unit_name(unit):
                        raise InvalidMeasurement('wrong range endpoint unit')
                    return number, unit
                return text, explicit_unit
            high_number, high_unit = endpoint(match['high'], match['unit'] or match['first_unit'])
            low_number, low_unit = endpoint(match['low'], match['first_unit'] or high_unit)
            if not low_unit or not high_unit: raise InvalidMeasurement('missing range unit')
            low = self.widths['最小'].verify(low_number, low_unit)
            high = self.widths['最大'].verify(high_number, high_unit)
            return '宽度范围为' + protect(low) + '～' + protect(high)
        return re.sub(pattern, interval, text, flags=re.I)

    def ground(self, text, protect):
        # Parse binary expressions before scalars so a true endpoint cannot hide
        # a wrong range, operator, operand or field assignment.
        pattern = COMPARISON + QUALIFIER + '(' + NUMBER + r')\s*(' + UNIT + ')'
        def difference(match):
            left, relation, right, operator, number, unit = match.groups()
            value = self._comparison(left, relation, right, operator)
            return left + '宽度' + relation + right + '宽度' + operator + protect(value.verify(number, unit))
        text = re.sub(pattern, difference, text, flags=re.I)

        text = self.ground_ranges(text, protect)

        # A Composer may put both named widths in parentheses instead of
        # expressing their difference. Ground both operands AND the relation;
        # neither matching endpoint alone licenses the comparison. Restrict this
        # form to a complete clause so negating prefixes/suffixes cannot change it.
        pattern = (r'(^|[。！？；;，,\n])\s*(最小|最大|平均)宽度\s*[（(]\s*(' + NUMBER + r')\s*(' + UNIT + r')\s*[）)]\s*'
                   r'(高于|低于|等于)\s*(最小|最大|平均)(?:宽度|值)\s*[（(]\s*('
                   + NUMBER + r')\s*(' + UNIT + r')\s*[）)](?=\s*(?:[。！？；;，,\n]|$))')
        def parenthesized(match):
            boundary, left, first, first_unit, relation, right, second, second_unit = match.groups()
            if left not in self.widths or right not in self.widths:
                raise InvalidMeasurement('missing width evidence')
            a, b = self.widths[left], self.widths[right]
            first_display, second_display = a.verify(first, first_unit), b.verify(second, second_unit)
            compare = {'高于': lambda x, y: x > y, '低于': lambda x, y: x < y, '等于': lambda x, y: x == y}[relation]
            if not compare(a.value, b.value) or not compare(round(a.value, 2), round(b.value, 2)):
                raise InvalidMeasurement('wrong comparison direction')
            return boundary + left + '宽度（' + protect(first_display) + '）' + relation + right + '宽度（' + protect(second_display) + '）'
        text = re.sub(pattern, parenthesized, text, flags=re.I)

        pattern = SCALAR + QUALIFIER + '(' + NUMBER + r')\s*(' + UNIT + ')'
        def scalar(match):
            label, number, unit = match.groups()
            name = label[:2]
            if name not in self.widths: raise InvalidMeasurement('missing width evidence')
            return name + '宽度为' + protect(self.widths[name].verify(number, unit))
        text = re.sub(pattern, scalar, text, flags=re.I)

        pattern = RATIO + QUALIFIER + '(' + NUMBER + r')\s*(%|％)'
        def ratio(match):
            label, number, unit = match.groups()
            if self.ratio is None: raise InvalidMeasurement('missing image dimensions')
            return label + protect(self.ratio.verify(number, unit))
        return re.sub(pattern, ratio, text, flags=re.I)
