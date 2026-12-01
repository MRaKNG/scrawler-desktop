"""Desktop pen strokes for structural marks in ordinary LaTeX formulas."""

from scrawler.formula import FormulaWriter, LAYOUT_SCALE


def radical_stroke(sign, bar, rng):
    """Vary the hook while preserving MathJax's room for the radicand and index."""
    left, top, shoulder, bottom = sign
    _, bar_top, right, bar_bottom = bar
    width, height = shoulder - left, bottom - top
    hook_y = top + rng.uniform(0.52, 0.72) * height
    turn_x = left + rng.uniform(0.13, 0.25) * width
    foot_x = left + rng.uniform(0.41, 0.55) * width
    bar_y = rng.uniform(bar_top, (bar_top + bar_bottom) / 2)
    points = [
        (left, hook_y + rng.uniform(0.04, 0.14) * height),
        (turn_x, hook_y),
        (foot_x, bottom - rng.uniform(0.01, 0.08) * height),
        (shoulder, bar_y),
        (shoulder + rng.uniform(0.35, 0.65) * (right - shoulder), rng.uniform(bar_top, bar_y)),
        (right, rng.uniform(bar_top, (bar_top + bar_bottom) / 2)),
    ]
    return [[x * LAYOUT_SCALE, y * LAYOUT_SCALE, 0.5] for x, y in points]


class DesktopFormulaWriter(FormulaWriter):
    def _own_marks(self, glyphs, rng):
        remaining, marks = super()._own_marks(glyphs, rng)
        keep = []
        indexed = iter(enumerate(remaining))
        for i, glyph in indexed:
            if glyph["c"] == "221A" and i + 1 < len(remaining):
                bar = remaining[i + 1]
                if bar["c"] == "BAR" and bar.get("node") in ("msqrt", "mroot"):
                    marks.append(radical_stroke(glyph["bbox"], bar["bbox"], rng))
                    self.stats["line_mark"] += 1
                    next(indexed)
                    continue
            keep.append(glyph)
        return keep, marks
