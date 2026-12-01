"""Lay out Scrawler pen strokes on consecutive ruled rows."""

from dataclasses import dataclass
from itertools import accumulate, groupby
from math import ceil, isclose
from pathlib import Path
import re


WIDTH, HEIGHT = 1240, 1754  # A4 at 150 dpi
DPI = 150
ROW_PITCH, FIRST_BASELINE, ROW_COUNT = 36, 103, 44
MARGIN = 76
DEFAULT_WRAP = 64
DEFAULT_LETTER_HEIGHT = 2.2
DEFAULT_LETTER_WIDTH = 85
DEFAULT_DIAGRAM_WIDTH = 100  # mm, fits the default 110 mm sheet with 5 mm margins
PAGE_PEN = 0.68  # points
TEXT_FRAGMENT_GAP = 0.6  # in x-heights
INLINE_FORMULA_GAP = 0.9
IGNORED_POINT = 2.0
FORMULA_SPAN = re.compile(r"(\$[^$]*\$)")
WORDS = re.compile(r"\$[^$]*\$|[^\s$]+")
PAGE_WORDS = re.compile(r"\$[^$]*\$[.,:;!?]*|[^\s$]+")
LABELED_FORMULA = re.compile(r"[a-zа-яё]\)\s*\$[^$]+\$[.,:;!?]*", re.IGNORECASE)
FORMULA_PUNCTUATION = re.compile(r"[.,:;!?]+")
POSITIONING = re.compile(r"\\(?:rlap|llap|mathrlap|mathllap|kern|raise|lower|rule)(?![a-zA-Z])")
LEADING_RAIL = re.compile(r"^\$\s*\\rlap\s*\{\s*(?:\\kern\s*-?(?:\d+(?:\.\d*)?|\.\d+)\s*em\s*)?\\vert\s*\}")


@dataclass(frozen=True)
class Row:
    text: str
    centered: bool = False
    standalone_diagram: bool = False
    image: Path | None = None

    @property
    def graph(self):
        return bool(self.image or self.standalone_diagram or
                    (self.positioned and r"\rule" in self.text and
                     (LEADING_RAIL.match(self.text) or self.text.count(r"\rlap") >= 2 or r"\def\gp" in self.text)))

    @property
    def kind(self):
        if FORMULA_SPAN.fullmatch(self.text):
            return "formula"
        return "mixed" if "$" in self.text else "prose"

    @property
    def positioned(self):
        return bool(FORMULA_SPAN.fullmatch(self.text) and POSITIONING.search(self.text))


def wrap_page_line(line, limit):
    """Keep a lettered item and its opening formula together when wrapping."""
    opening = LABELED_FORMULA.match(line)
    start, end = 0, opening.end() if opening else 0
    for word in PAGE_WORDS.finditer(line, end):
        if end > start and word.end() - start > limit:
            yield line[start:end]
            start = word.start()
        end = word.end()
    if end > start:
        yield line[start:end]


def fragments(row):
    """Render math and prose independently within the same physical row."""
    parts = FORMULA_SPAN.split(row.text)
    for i, part in enumerate(parts):
        if i % 2:
            marks = FORMULA_PUNCTUATION.match(parts[i + 1])
            if marks:
                part = part[:-1] + marks[0] + "$"
                parts[i + 1] = parts[i + 1][marks.end():]
        if part.strip():
            yield Row(part.strip(), row.centered, row.standalone_diagram)


def split_row(row, costs, limit):
    """Split before GPU sampling can truncate the end of a planned row."""
    ranges = list(WORDS.finditer(row.text))
    prefix = [0, *accumulate(costs)]
    cuts = [word.end() for word in ranges[:-1] if prefix[word.end()] <= limit]
    if cuts:
        cut = cuts[-1]
    else:
        first = ranges[0]
        if first[0].startswith("$") and len(ranges) > 1:
            cut = first.end()
        else:
            cut = max((i for i in range(1, first.end()) if prefix[i] <= limit), default=0)
    if not 0 < cut < len(row.text):
        raise ValueError("Первая буква требует слишком много точек. Попробуйте другой образец или seed.")
    return Row(row.text[:cut].rstrip(), row.centered), Row(row.text[cut:].lstrip(), row.centered)


def stroke_ranges(pen):
    start = 0
    for i, flag in enumerate(pen):
        if flag > 0.5:
            yield start, i + 1
            start = i + 1
    if start < len(pen):
        yield start, len(pen)


def mark_stray_points(points, pen, characters, durations, x_height):
    """Flag isolated specks while the handwriting still has its character plan."""
    glyphs = [char for char, duration in zip(characters, durations) for _ in range(int(duration))]
    if len(glyphs) != len(points):
        raise RuntimeError("План строки и траектория имеют разную длину.")
    clean = pen.copy()
    ranges = list(stroke_ranges(pen))
    threshold = max(0.14 * x_height, 0.002)
    for i, (start, end) in enumerate(ranges):
        if end - start > 3 or max(points[start:end].max(0) - points[start:end].min(0)) > threshold:
            continue
        if all(char.isspace() for char in glyphs[start:end]):
            clean[start:end] = IGNORED_POINT
        elif start == 0 and len(ranges) > 1 and glyphs[0].isalpha() and glyphs[0] not in "ЁёЙйIiJjІіЇїİ":
            after, stop = ranges[i + 1]
            if stop - after >= 4 and points[start:end, 0].max() + threshold < points[after:stop, 0].min():
                clean[start:end] = IGNORED_POINT
    return clean


def to_strokes(points, pen):
    return [points[start:end] for start, end in stroke_ranges(pen) if pen[start] != IGNORED_POINT]


def join_fragments(parts):
    if len(parts) == 1:
        return parts[0][1]
    joined = []
    cursor = 0.0
    previous_is_formula = None
    for is_formula, strokes in parts:
        if not strokes:
            continue
        if previous_is_formula is not None:
            cursor += INLINE_FORMULA_GAP if is_formula != previous_is_formula else TEXT_FRAGMENT_GAP
        left = min(float(stroke[:, 0].min()) for stroke in strokes)
        right = max(float(stroke[:, 0].max()) for stroke in strokes)
        joined.extend(stroke + [cursor - left, 0] for stroke in strokes)
        cursor += right - left
        previous_is_formula = is_formula
    return joined


def place_diagram(indices, rows, drawings, bounds, height, width_mm, lines_per_page, cursor,
                  page_width, margin, first_baseline, row_pitch):
    """Pack an aligned block into ruled slots without squeezing every row into a text band."""
    left = min(0, *(bounds[i][0] for i in indices))
    right = max(bounds[i][2] for i in indices)
    span = max(right - left, 0.001)
    inset = 0 if rows[indices[0]].centered else 24
    width = min(width_mm * DPI / 25.4, page_width - 2 * margin - inset)
    max_height = max(bounds[i][3] - bounds[i][1] for i in indices)
    padding = 0.1 * row_pitch
    gap = 0.16 * row_pitch
    scale = min(height, width / span, (lines_per_page * row_pitch - 2 * padding) / max(max_height, 0.001))
    x = ((page_width - span * scale) / 2 if not inset else margin + inset) - left * scale
    pitch = max([row_pitch] + [(bounds[i][3] - bounds[k][1]) * scale + gap
                               for i, k in zip(indices, indices[1:])])

    def slots(first, last):
        ink_height = (last - first) * pitch + (bounds[indices[last]][3] - bounds[indices[first]][1]) * scale
        return max(1, ceil((ink_height + 2 * padding) / row_pitch - 1e-9))

    required = slots(0, len(indices) - 1)
    if required <= lines_per_page and cursor % lines_per_page + required > lines_per_page:
        cursor += -cursor % lines_per_page
    start = 0
    while start < len(indices):
        page, slot = divmod(cursor, lines_per_page)
        if slot + slots(start, start) > lines_per_page:
            cursor += lines_per_page - slot
            continue
        end = start
        while end + 1 < len(indices) and slot + slots(start, end + 1) <= lines_per_page:
            end += 1
        top = first_baseline + (slot - 0.67) * row_pitch + padding
        baseline = top - bounds[indices[start]][1] * scale
        paths = []
        rail = None
        for j in range(start, end + 1):
            i = indices[j]
            origin_y = baseline + (j - start) * pitch
            placed = [[[float(px) * scale + x, float(py) * scale + origin_y] for px, py in stroke]
                      for stroke in drawings[i]]
            # A leading overlaid \vert repeated alongside \rule is a diagram rail.
            # Join only this column; data segments and ordinary absolute-value bars stay separate.
            first = placed[0]
            if (LEADING_RAIL.match(rows[i].text) and r"\rule" in rows[i].text
                    and len(first) == 2 and first[0][0] == first[1][0]):
                if rail is not None and isclose(rail[0][0], first[0][0], abs_tol=1e-6):
                    rail[1] = first[1]
                    placed = placed[1:]
                else:
                    rail = first
            else:
                rail = None
            paths.extend(placed)
        cursor += slots(start, end)
        yield page, paths, cursor
        start = end + 1


def lay_out(rows, drawings, letter_height, letter_width, lines_per_page, diagram_width=DEFAULT_DIAGRAM_WIDTH,
            diagram_bounds=None, *, page_width=WIDTH, margin=MARGIN, first_baseline=FIRST_BASELINE, row_pitch=ROW_PITCH):
    import numpy as np

    baseline_grid = [float(first_baseline + i * row_pitch) for i in range(lines_per_page)]
    bounds = {}
    for index, row in enumerate(rows):
        if row is None:
            continue
        strokes = drawings[index]
        if not strokes:
            raise RuntimeError(f"Scrawler не вернул штрихи для строки {row.text!r}.")
        points = np.concatenate(strokes)
        if not np.isfinite(points).all():
            raise RuntimeError("Scrawler вернул некорректные координаты.")
        low, high = points.min(0), points.max(0)
        if diagram_bounds and index in diagram_bounds:
            box = diagram_bounds[index]
            low, high = np.minimum(low, box[:2]), np.maximum(high, box[2:])
        bounds[index] = (*low, *high)

    band_top, band_bottom = -0.67 * row_pitch, 0.25 * row_pitch
    height = letter_height * DPI / 25.4

    def alignment(i):
        row = rows[i]
        if row and (row.positioned or row.image):
            return row.centered, row.graph, i if row.standalone_diagram or row.image else None

    pages, pencil, cursor = [], [], 0
    for diagram, group in groupby(range(len(rows)), key=alignment):
        if diagram is not None:
            chunks = place_diagram(list(group), rows, drawings, bounds, height, diagram_width, lines_per_page, cursor,
                                   page_width, margin, first_baseline, row_pitch)
            for page, paths, cursor in chunks:
                while len(pages) <= page:
                    pages.append([])
                    pencil.append(set())
                if diagram[1]:
                    pencil[page].update(range(len(pages[page]), len(pages[page]) + len(paths)))
                pages[page].extend(paths)
            continue
        for index in group:
            row = rows[index]
            if row is None:
                cursor += 1
                continue
            sx, sy, x, dy, slots = row_transform(row, bounds[index], height, letter_width, band_top, band_bottom,
                                                 page_width, margin, row_pitch, lines_per_page)
            page, slot = divmod(cursor, lines_per_page)
            if slot + slots > lines_per_page:
                cursor += lines_per_page - slot
                page, slot = page + 1, 0
            cursor += slots
            while len(pages) <= page:
                pages.append([])
                pencil.append(set())
            y = baseline_grid[slot] + dy
            for stroke in drawings[index]:
                pages[page].append([[float(px) * sx + x, float(py) * sy + y] for px, py in stroke])
    return pages, baseline_grid, pencil


def row_transform(row, bounds, height, letter_width, band_top, band_bottom, page_width, margin, pitch, lines_per_page):
    left, top, right, bottom = bounds
    inset = 24 if row.kind == "formula" and not row.centered else 0
    span = right - left
    available_width = page_width - 2 * margin - inset
    ink_height = max(bottom - top, 0.001)
    width_ratio = letter_width / 100
    band_height = band_bottom - band_top
    slots = 1
    if row.kind == "prose":
        sx = min(height * width_ratio, available_width / max(span, 0.001))
        sy = min(height, band_height / ink_height)
    else:
        # Give tall math more ruled rows. Scale both axes together at the page limits.
        max_height = band_height + (lines_per_page - 1) * pitch
        sy = min(height, available_width / max(span * width_ratio, 0.001), max_height / ink_height)
        sx = sy * width_ratio
        slots += max(0, ceil((ink_height * sy - band_height) / pitch - 1e-9))
        band_bottom += (slots - 1) * pitch
    x = (page_width - span * sx) / 2 if row.centered else margin + inset
    dy = max(band_top - top * sy, min(0, band_bottom - bottom * sy))
    return sx, sy, x - left * sx, dy, slots
