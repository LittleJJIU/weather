"""Inspection wire codes and labels, shared by schema validation and adaptation."""
TYPE_NAMES = {'NONE': '无裂缝', 'NORMAL': '普通裂缝', 'DANGER': '危险裂缝'}
ALARM_TYPES = ('NORMAL', 'DANGER')


def type_code(value):
    if isinstance(value, str):
        if value in TYPE_NAMES:
            return value
        for code, name in TYPE_NAMES.items():
            if value == name:
                return code
    raise ValueError('未知裂缝类型')
