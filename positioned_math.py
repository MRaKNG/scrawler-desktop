"""Compose explicitly positioned LaTeX as pen paths in MathJax coordinates."""
import json
from functools import cache
from itertools import cycle
from math import cos, radians, sin, tau
from pathlib import Path


def fixed_marks(glyph):
    x0, y0, x1, y1 = glyph["bbox"]
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
    horizontal = [(x0, my), (x1, my)]
    vertical = [(mx, y0), (mx, y1)]
    match glyph["c"]:
        case "BAR":
            if x0 == x1 or y0 == y1:
                return []
            return [horizontal if x1 - x0 >= y1 - y0 else vertical]
        case "7C" | "2223":
            return [vertical]
        case "2212" | "2D":
            return [horizontal]
        case "2B":
            return [horizontal, vertical]
        case "3D":
            delta = (y1 - y0) / 5
            return [[(x0, y), (x1, y)] for y in (y0 + delta, y1 - delta)]
        case "2F":
            return [[(x0, y1), (x1, y0)]]
        case "2218" | "2219":  # MathJax emits these for \circ and \bullet.
            filled = glyph["c"] == "2219"
            turns = 2 if filled else 1
            steps = 24 * turns
            rx, ry = (x1 - x0) / 2, (y1 - y0) / 2
            path = []
            for step in range(steps + 1):
                fraction = step / steps
                angle = fraction * tau * turns
                radius = 0.72 * (1 - fraction) if filled else 1
                path.append((mx + rx * radius * cos(angle), my + ry * radius * sin(angle)))
            return [path]
        case _:
            return None


@cache
def plotter_digits():
    return json.loads(Path(__file__).with_name("hershey-digits.json").read_text(encoding="utf-8"))["digits"]


def choose_labels(writer, drawings, char, aspect):
    """Keep several recognisable shapes for the same scale label."""
    import numpy as np

    candidates = list(drawings)
    if char in "0123456789":
        candidates = []
        for drawing in drawings:
            width, height = np.ptp(np.concatenate(drawing["strokes"])[:, :2], axis=0)
            if height > 0 and width <= aspect * height / 0.8:
                candidates.append(drawing)

    shapes = []
    while candidates and len(shapes) < 4:
        selected = writer.picker.pick(candidates, char, 1.0)
        if selected is None:
            break
        shapes.append(candidates.pop(selected)["strokes"])
    if shapes:
        return shapes
    if char in "0123456789":
        writer.stats["plotter_digit_" + char] += 1
        return [plotter_digits()[char]]
    if not drawings:
        raise ValueError(f"нет рукописного символа «{char}»")
    selected = writer.picker.pick(drawings, char, 1.0, force=True)
    return [drawings[selected or 0]["strokes"]]


def place_label(strokes, bbox, rng, *, digit=False):
    """Vary the movement of a whole glyph and fit it inside its layout box."""
    import numpy as np

    x0, y0, x1, y1 = bbox
    box = np.array([x1 - x0, y1 - y0])
    paths = [np.asarray(path, dtype=float)[:, :2] for path in strokes]
    minimum_height = box[1] * 0.8 if digit else 0
    for angle in (radians(rng.uniform(-5, 5)), 0):
        turn = np.array([[cos(angle), sin(angle)], [-sin(angle), cos(angle)]])
        rotated = [path @ turn for path in paths]
        points = np.concatenate(rotated)
        low, high = points.min(0), points.max(0)
        span = high - low
        fit_limit = min(box[span > 0] / span[span > 0], default=1.0)
        if span[1] * fit_limit >= minimum_height:
            break
    fit = fit_limit * rng.uniform(0.94, 1)
    if span[1] > 0:
        fit = min(fit_limit, max(fit, minimum_height / span[1]))
    room = np.maximum(box - span * fit, 0) / 2
    shift = rng.uniform(-1, 1, size=2) * np.minimum(room, box * 0.045)
    center = np.array([(x0 + x1) / 2, (y0 + y1) / 2]) + shift
    return [(path - (low + high) / 2) * fit + center for path in rotated]


def label_shapes(writer, glyphs, rng, cache, personal_digits):
    from scrawler.formula import DONORS, VARIANTS, class_of

    boxes = {}
    for glyph in glyphs:
        code = glyph["c"]
        if code in cache:
            continue
        char = class_of(code)
        if char in personal_digits:
            cache[code] = cycle([personal_digits[char]])
            writer.stats["personal_digit_" + char] += 1
        else:
            boxes[code] = glyph["bbox"]
    new = list(boxes)
    classes = [DONORS.get(char, char) for char in map(class_of, new)]
    batch_size = 8
    for start in range(0, len(classes), batch_size):
        batch = classes[start:start + batch_size]
        variants = writer._variants(batch * (3 * VARIANTS), rng, VARIANTS)
        for index, char in enumerate(batch):
            drawings = [variant for variant in variants[index::len(batch)] if variant["strokes"]]
            code = new[start + index]
            x0, y0, x1, y1 = boxes[code]
            chosen = choose_labels(writer, drawings, char, (x1 - x0) / max(y1 - y0, 1e-6))
            cache[code] = cycle(chosen)


def compose_positioned(writer, tex, rng, cache, personal_digits):
    import numpy as np
    from scrawler.formula import LAYOUT_SCALE, X_HEIGHT_EM, class_of, layout

    parsed, = layout([tex])
    if not parsed or not parsed.get("ok"):
        raise ValueError((parsed or {}).get("err") or "MathJax не вернул штрихи")
    scale = 1000 * X_HEIGHT_EM
    strokes = []
    glyphs = [(glyph, fixed_marks(glyph)) for glyph in parsed["glyphs"]]
    labels = (glyph for glyph, marks in glyphs if marks is None and glyph["c"] != "TEXT")
    label_shapes(writer, labels, rng, cache, personal_digits)
    for glyph, marks in glyphs:
        if marks is not None:
            strokes.extend(np.asarray(path) / scale for path in marks)
        elif glyph["c"] == "TEXT":
            strokes.extend(np.asarray(path)[:, :2] / (LAYOUT_SCALE * scale) for path in writer._compose_text([glyph]))
        else:
            paths = next(cache[glyph["c"]])
            digit = class_of(glyph["c"]) in "0123456789"
            strokes.extend(path / scale for path in place_label(paths, glyph["bbox"], rng, digit=digit))
    if not strokes:
        raise ValueError("в схеме нет видимых элементов")
    boxes = np.array([glyph["bbox"] for glyph, marks in glyphs if marks is None or marks]) / scale
    bounds = (*boxes[:, :2].min(0), *boxes[:, 2:].max(0))
    return strokes, bounds
