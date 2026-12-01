"""Plotter profiles and G-code for Scrawler Desktop."""

from math import isfinite
import re

# Adapted from the HandWrite plotter and capture modules.


PROFILE = {'areaWidth': 220, 'areaHeight': 220, 'maxZ': 20, 'offsetX': 0, 'offsetY': 0,
           'penUp': 5, 'penDown': 1, 'drawFeed': 1200, 'travelFeed': 3000, 'zFeed': 300,
           'calibrated': False, 'referenceConfirmed': False, 'mode': 'generic', 'homeZ': 20}


def _number(value, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high or not isfinite(value):
        raise ValueError('Недопустимое числовое значение')
    return value


def profile_checked(data):
    if not isinstance(data, dict) or set(data) - set(PROFILE):
        raise ValueError('Неверные параметры профиля')
    p = {**PROFILE, **data}
    if 'homeZ' not in data:
        p['homeZ'] = min(p['maxZ'], max(p['penUp'], PROFILE['homeZ']))
    if p['mode'] not in ('generic', 'kobra-x-toolbox'):
        raise ValueError('Неверный режим G-code')
    for key, lo, hi in [('areaWidth', 10, 2000), ('areaHeight', 10, 2000), ('maxZ', .1, 1000),
                        ('offsetX', -1000, 1000), ('offsetY', -1000, 1000), ('penUp', 0, 1000),
                        ('penDown', 0, 1000), ('drawFeed', 1, 10000), ('travelFeed', 1, 20000), ('zFeed', 1, 3000)]:
        _number(p[key], lo, hi)
    if not 0 <= p['penDown'] < p['penUp'] <= p['maxZ']:
        raise ValueError('Требуется 0 ≤ pen-down < pen-up ≤ предел Z')
    _number(p['homeZ'], p['penUp'], p['maxZ'])
    for key in ('calibrated', 'referenceConfirmed'):
        if type(p[key]) is not bool:
            raise ValueError('Подтверждение профиля должно быть логическим')
    # A confirmation is meaningful only with an explicitly supplied full profile.
    if (p['calibrated'] or p['referenceConfirmed']) and not (set(PROFILE) - {'mode', 'homeZ'}).issubset(data):
        raise ValueError('Перед подтверждением заполните все параметры профиля')
    return p


def start_lines(p):
    z_feed = p['zFeed']
    lines = ['; Scrawler Desktop: mm, absolute, origin bottom-left', 'G21', 'G90']
    if p['mode'] == 'kobra-x-toolbox':
        lines += ['; Kobra X initialization based on ToolboxCraft AnyKobraX.cfg', 'M104 S0', 'M140 S0', 'M107',
                  'G28', 'M400', 'G90', f'G1 Z{p["homeZ"]:.5f} F{z_feed:.1f}', 'M400']
    else:
        lines.extend(['; pre-homed machine required', f'G0 Z{p["homeZ"]:.5f} F{z_feed:.1f}'])
    return lines


def stroke_lines(paths, p):
    kobra = p['mode'] == 'kobra-x-toolbox'
    lift = f'G0 Z{p["penUp"]:.5f} F{p["zFeed"]:.1f}'
    lower = f'G1 Z{p["penDown"]:.5f} F{p["zFeed"]:.1f}'
    for points in paths:
        x, y = points[0]
        yield f'G0 X{x:.5f} Y{y:.5f} F{p["travelFeed"]:.1f}'
        if kobra:
            yield 'M400'
        yield lower
        if kobra:
            yield 'M400'
        for x, y in points[1:]:
            yield f'G1 X{x:.5f} Y{y:.5f} F{p["drawFeed"]:.1f}'
        yield lift
        if kobra:
            yield 'M400'


def finish_lines(p):
    lift = f'G0 Z{p["homeZ"]:.5f} F{p["zFeed"]:.1f}'
    if p['mode'] == 'kobra-x-toolbox':
        return [lift, 'M400', 'M18 X Y Z']
    return [lift]


def encode_gcode(paths, profile):
    """Encode validated machine paths and a validated profile."""
    lines = [*start_lines(profile), *stroke_lines(paths, profile), *finish_lines(profile)]
    return checked_gcode(('\n'.join(lines) + '\n').encode('ascii'))


_DECIMAL = r"(?:\d+(?:\.\d+)?|-0(?:\.0+)?)"
_PLOTTER_COMMAND = re.compile(
    rf"(?:G[01] (?:Z{_DECIMAL}|X{_DECIMAL} Y{_DECIMAL}) F{_DECIMAL}"
    r"|G21|G28|G90|M104 S0|M140 S0|M107|M400|M18 X Y Z)", re.ASCII
)


def checked_gcode(data):
    """Accept only the exact plotting instructions emitted by the encoder."""
    for number, raw in enumerate(data.decode("ascii").splitlines(), 1):
        command = raw.partition(";")[0].strip()
        if command and not _PLOTTER_COMMAND.fullmatch(command):
            raise ValueError(f"G-code, строка {number}: команда запрещена в режиме плоттера ({command}).")
    return data
