"""Prepare the centerlines of a Scrawler sheet for a plotter bed."""

from dataclasses import dataclass, field
from math import hypot, isfinite

from page_layout import DPI

from plotter_gcode import checked_gcode as checked_gcode, encode_gcode, profile_checked


MAX_PAPER_OFFSET = 1000  # Same limit as the shared machine profile.
MAX_PAPER_SIDE = 2000
DEFAULTS = {
    "width": "150", "height": "110", "offsetX": "55", "offsetY": "75",
    "margin": "5",
    "penDown": "3", "penUp": "6", "homeZ": "25",
    "drawFeed": "500", "travelFeed": "1875", "zFeed": "600",
    "tipX": "0", "tipY": "0", "pencilX": "0", "pencilY": "0", "pencilDown": "3",
    "scalePercent": "100",
}
MOTION_FIELDS = ("penDown", "penUp", "homeZ", "drawFeed", "travelFeed", "zFeed",
                 "tipX", "tipY", "pencilX", "pencilY", "pencilDown")
KOBRA_PROFILE = {"name": "Kobra X · ToolboxCraft", "mode": "kobra-x-toolbox",
                 "areaWidth": 260, "areaHeight": 260, "maxZ": 50,
                 **{key: float(DEFAULTS[key]) for key in MOTION_FIELDS}}


def checked_motion(settings, machine):
    max_z = machine["maxZ"]
    if not 0 <= settings["penDown"] < settings["penUp"] <= settings["homeZ"] <= max_z:
        raise ValueError(f"Высоты Z должны идти по порядку: письмо < подъём ≤ старт/финиш ≤ {max_z:g} мм.")
    if not 0 <= settings.get("pencilDown", settings["penDown"]) < settings["penUp"]:
        raise ValueError("Высота письма карандашом должна быть ниже высоты подъёма.")
    for key in ("tipX", "tipY", "pencilX", "pencilY"):
        if not -MAX_PAPER_OFFSET <= settings.get(key, 0) <= MAX_PAPER_OFFSET:
            raise ValueError(f"Смещение наконечника должно быть от −{MAX_PAPER_OFFSET} до {MAX_PAPER_OFFSET} мм.")
    keys = ("areaWidth", "areaHeight", "maxZ", "mode")
    motion = ("penDown", "penUp", "homeZ", "drawFeed", "travelFeed", "zFeed")
    return profile_checked({**{key: machine[key] for key in keys}, **{key: settings[key] for key in motion}})


@dataclass(frozen=True)
class Paper:
    width: float
    height: float
    x: float
    y: float


@dataclass(frozen=True)
class Ink:
    paths: list
    left: float
    top: float
    width: float
    height: float
    pencil: set = field(default_factory=set)
    inset: tuple = (0, 0)

    @classmethod
    def from_paths(cls, paths, pencil=None, margin_px=None):
        if not paths:
            raise ValueError("На выбранном листе или строке нет штрихов для печати.")
        xs, ys = zip(*(point for path in paths for point in path))
        left, top = float(min(xs)), float(min(ys))
        native = 25.4 / DPI
        inset = (0, 0) if margin_px is None else (max(0, left - margin_px)*native, max(0, top - margin_px)*native)
        return cls(paths, left, top, (float(max(xs)) - left) * native, (float(max(ys)) - top) * native,
                   pencil or set(), inset)


@dataclass(frozen=True)
class Plot:
    width: float
    height: float
    scale: float
    paths: list
    profile: dict
    pencil: set
    nozzle_paths: list
    pencil_down: float


class PlotOutsideBed(ValueError):
    def __init__(self, message, plot):
        super().__init__(message)
        self.plot = plot


def document_gcode(plots):
    """Yield one independently runnable file per sheet and tool, in job order."""
    step = 0
    for tool in ("pen", "pencil"):
        for page, plot in plots:
            paths = [p for i, p in enumerate(plot.nozzle_paths) if (i in plot.pencil) == (tool == "pencil")]
            if paths:
                step += 1
                profile = dict(plot.profile, penDown=plot.pencil_down) if tool == "pencil" else plot.profile
                label = f"{step:02d}-sheet-{page:02d}-{tool}"
                header = f"; {label} scale={plot.scale:.6f}\n".encode("ascii")
                yield label, header + encode_gcode(paths, profile)


def svg_centerlines(strokes):
    """Use the SVG renderer's smoothing and sample its curved spans for G1."""
    from scrawler.render import _bezier, _sample, _smooth

    paths = []
    for stroke in strokes:
        if not len(stroke):
            continue
        if len(stroke) <= 2:
            paths.append(list(map(tuple, stroke)))
            continue
        curve = _smooth(stroke, True)
        points = [tuple(curve[0])]
        for start, control1, control2, end in _bezier(curve):
            chord = (end - start) / 3
            deviation = max(hypot(*(control1 - start - chord)), hypot(*(control2 - end + chord)))
            if deviation > 0.3:  # 0.05 mm at the SVG's native size
                points.extend(map(tuple, _sample((start, control1, control2, end), k=4)))
            else:
                points.append(tuple(end))
        paths.append(points)
    return paths


def paper_checked(width, height, offset_x, offset_y):
    if not all(0 < size <= MAX_PAPER_SIDE for size in (width, height)):
        raise ValueError(f"Размеры листа должны быть больше 0 и не превышать {MAX_PAPER_SIDE} мм.")
    if not all(isfinite(offset) and abs(offset) <= MAX_PAPER_OFFSET for offset in (offset_x, offset_y)):
        raise ValueError(f"Координаты листа должны быть от −{MAX_PAPER_OFFSET} до {MAX_PAPER_OFFSET} мм.")
    return Paper(width, height, offset_x, offset_y)


def outside_bed(paths, width, height):
    return any(not (0 <= round(x, 5) <= width and 0 <= round(y, 5) <= height)
               for path in paths for x, y in path)


def prepare_plot(ink, paper, settings, *, machine=KOBRA_PROFILE, margin=5, fit=False, rotation=0, scale_percent=100):
    width, height = paper.width, paper.height
    if rotation not in (0, 90, 180, 270):
        raise ValueError("Допустим поворот на 0°, 90°, 180° или 270°.")
    if not 0 <= margin < min(width, height) / 2:
        raise ValueError("Поля должны оставлять место для рукописи.")
    pencil_down = settings.get("pencilDown", settings["penDown"])
    if not 5 <= scale_percent <= 1000:
        raise ValueError("Масштаб рукописи — от 5 до 1000%.")
    profile = checked_motion(settings, machine)
    profile.update(offsetX=paper.x, offsetY=paper.y)
    bed = profile["areaWidth"], profile["areaHeight"]
    layout_width, layout_height = (height, width) if rotation in (90, 270) else (width, height)
    available_width, available_height = layout_width - 2 * margin, layout_height - 2 * margin
    requested = scale_percent / 100
    max_scale = min(available_width / ink.width if ink.width else requested,
                    available_height / ink.height if ink.height else requested)
    if not fit and max_scale < requested - 1e-9:
        need_w, need_h = ink.width * requested + 2 * margin, ink.height * requested + 2 * margin
        if rotation in (90, 270):
            need_w, need_h = need_h, need_w
        raise ValueError(f"При {scale_percent:g}% нужен лист {need_w:.1f} × {need_h:.1f} мм с полями. "
                         f"На этот лист помещается до {max_scale*100:.1f}%.")
    scale = min(requested, max_scale) if fit else requested
    dx = margin + min(ink.inset[0] * scale, max(0, available_width - ink.width * scale))
    dy = margin + min(ink.inset[1] * scale, max(0, available_height - ink.height * scale))
    factor = scale * 25.4 / DPI
    rotate = {
        0: lambda x, y: (x, y),
        90: lambda x, y: (width - y, x),
        180: lambda x, y: (width - x, height - y),
        270: lambda x, y: (y, height - x),
    }[rotation]
    tips = []
    nozzle = []
    for stroke in ink.paths:
        points = []
        for px, py in stroke:
            x, y = rotate((float(px) - ink.left) * factor + dx, (float(py) - ink.top) * factor + dy)
            if not (-1e-7 <= x <= width + 1e-7 and -1e-7 <= y <= height + 1e-7):
                raise ValueError("Часть траектории выходит за пределы листа.")
            # Avoid floating-point spill at the edge of the fitted paper.
            points.append((paper.x + max(0, min(x, width)), paper.y + height - max(0, min(y, height))))
        prefix = "pencil" if len(tips) in ink.pencil else "tip"
        x_offset, y_offset = (settings.get(prefix + axis, 0) for axis in "XY")
        tips.append(points)
        nozzle.append([(x - x_offset, y - y_offset) for x, y in points])
    plot = Plot(width, height, scale, tips, profile, ink.pencil, nozzle, pencil_down)
    if outside_bed(tips, *bed):
        raise PlotOutsideBed("Часть штрихов выходит за пределы стола. Сдвиньте лист или измените поля.", plot)
    if outside_bed(nozzle, *bed):
        raise PlotOutsideBed("С учётом смещения наконечника сопло выходит за пределы стола.", plot)
    return plot
