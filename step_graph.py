"""Convert the three-line HandWrite step graphs to one positioned formula."""

import re
from math import isclose

from page_layout import LEADING_RAIL


NUMBER = r"-?(?:[0-9]{1,6}(?:\.[0-9]{1,6})?|\.[0-9]{1,6})"
TAIL = re.compile(rf"\\kern\s*{NUMBER}\s*em\s*\$$")
ITEM = re.compile(
    rf"\s*\\rlap\s*\{{\s*\\kern\s*({NUMBER})\s*em\s*"
    rf"(?:\\rule\s*\[\s*({NUMBER})\s*em\s*\]\s*\{{\s*({NUMBER})\s*em\s*\}}\s*\{{\s*\.03\s*em\s*\}}"
    rf"|\\raise\s*({NUMBER})\s*em\s*\{{\s*(?:\\scriptstyle\s+(k\s*=\s*[0-9]{{1,6}}|-?[0-9]{{1,6}}(?:/2)?)|(\\cdot))\s*\}})\s*\}}"
)


def legacy_items(line):
    beginning = LEADING_RAIL.match(line)
    end = TAIL.search(line)
    if not beginning or not end:
        return None
    body = line[beginning.end():end.start()].strip()
    rules, labels, dots = [], [], []
    cursor = 0
    for item in ITEM.finditer(body):
        if item.start() != cursor:
            return None
        cursor = item.end()
        x, rule_y, width, raise_y, label, dot = item.groups()
        if rule_y is not None:
            rules.append((float(x), float(rule_y), float(width)))
        elif dot:
            dots.append((float(x), float(raise_y)))
        else:
            labels.append((float(x), float(raise_y), label))
    if cursor != len(body):
        return None
    return rules, labels, dots


def place(x, y, tex):
    return rf"\rlap{{\kern{x:.4f}em\raise{y:.4f}em{{{tex}}}}}"


def rule(x, y, width, height=0.04):
    return place(x, y, rf"\rule{{{width:.4f}em}}{{{height:.4f}em}}")


def label(x, y, tex, align="clap"):
    return place(x, y, rf"\math{align}{{\scriptstyle {tex}}}")


def convert_legacy_graph(lines):
    if len(lines) != 3:
        return None
    parsed = [legacy_items(line.strip()) for line in lines]
    if any(row is None for row in parsed):
        return None
    (upper, header, top_dots), (lower, levels, low_dots), (axes, ticks, axis_dots) = parsed
    if ([text for _, _, text in header[1:]] != ["1", "1/2"] or not header[0][2].startswith("k")
            or [text for _, _, text in levels] != ["0", "-1/2"]
            or len(axes) != 1 or axes[0][1] != 0.7 or axes[0][2] <= 0 or axis_dots or len(ticks) < 2):
        return None

    origin = ticks[0][0]
    step = ticks[1][0] - origin
    first = int(ticks[0][2]) if re.fullmatch(r"-?[0-9]+", ticks[0][2]) else None
    if first is None or step <= 0 or any(
        text != str(first + i) or y != 0 or not isclose(x, origin + i * step, abs_tol=0.01)
        for i, (x, y, text) in enumerate(ticks)
    ):
        return None

    # The old template placed the labels slightly left of their coordinate, and left
    # a gap around jumps. Rejoin the horizontal extents at a shared x, without a vertical stroke.
    x_origin = origin + 0.21
    y_levels = {(0, 0.0): 2.4, (0, 1.03): 3.6, (1, 0.0): 0.0, (1, 1.03): 1.2}
    segments = []
    for row, rules in enumerate((upper, lower)):
        for x, y, width in rules:
            if (row, y) not in y_levels or width <= 0:
                return None
            segments.append((x, x + width, y_levels[row, y]))
    if not segments or any(y != 0.67 for _, y in top_dots + low_dots):
        return None
    segments.sort()
    joints = []
    for (_, end, _), (start, _, _) in zip(segments, segments[1:]):
        if start < end or start - end > 0.23 * step:
            return None
        midpoint = ((end + start) / 2 - x_origin) / step
        nearest_half = round(2 * midpoint) / 2
        joints.append(x_origin + (nearest_half if abs(midpoint - nearest_half) < 0.04 else midpoint) * step)

    def plot_x(position):
        return 5 + (position - x_origin) / step * 2.8

    endpoints = [segments[0][0], *joints, segments[-1][1]]
    if abs(endpoints[0] - x_origin) < 0.15 * step:
        endpoints[0] = x_origin
    if any(left >= right for left, right in zip(endpoints, endpoints[1:])):
        return None
    x_end = max(plot_x(endpoints[-1]), 5 + (len(ticks) - 1) * 2.8 + 0.8)
    x_axis_y = -0.6 if any(y == 0 for _, _, y in segments) else 0
    tex = [label(3.24, 4.45, "u/h"), label((x_end + 3.24) / 2, 4.45, "".join(header[0][2].split())),
           rule(3.22, x_axis_y - 0.02, 0.04, 4.17 - x_axis_y), rule(3.24, x_axis_y, x_end - 3.24),
           place(x_end + 0.25, x_axis_y - 0.82, r"\scriptstyle x/c")]
    for text, y in (("-1/2", 0), ("0", 1.2), ("1/2", 2.4), ("1", 3.6)):
        tex.extend((rule(3, y, 0.24), label(2.8, y - 0.22, text, "llap")))
    for i, (_, _, text) in enumerate(ticks):
        x = 5 + i * 2.8
        tex.extend((rule(x - 0.02, x_axis_y - 0.22, 0.04, 0.4), label(x, x_axis_y - 0.82, text)))
    for left, right, (_, _, y) in zip(endpoints, endpoints[1:], segments):
        tex.append(rule(plot_x(left), y, plot_x(right) - plot_x(left)))
    for y, dots in ((3.6, top_dots), (1.2, low_dots)):
        for x, _ in dots:
            tex.append(label(plot_x(x + 0.239), y - 0.156, r"\bullet"))
    return "$" + " ".join(tex) + "$"


def page_inputs(text):
    """Yield the original source line number, formula or text, and graph status."""
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        raw = lines[index]
        graph = convert_legacy_graph(lines[index:index + 3]) if LEADING_RAIL.match(raw.strip()) else None
        yield index + 1, graph or raw, graph is not None
        index += 3 if graph else 1
