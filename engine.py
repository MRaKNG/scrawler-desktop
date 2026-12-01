"""Local Scrawler inference and output shared by the desktop UI and the smoke test."""

import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from collections import defaultdict, deque
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from math import floor

from image_graph import trace_graph
from markdown_input import image_path

from page_layout import (DEFAULT_DIAGRAM_WIDTH, DEFAULT_LETTER_HEIGHT, DEFAULT_LETTER_WIDTH, DEFAULT_WRAP, FORMULA_SPAN, HEIGHT,
                         PAGE_PEN, ROW_COUNT, WIDTH, Row, fragments, join_fragments, lay_out, mark_stray_points,
                         split_row, to_strokes, wrap_page_line)
from positioned_math import compose_positioned
from reference_catalog import CATALOG_FOLDER, load_catalog
from step_graph import page_inputs
from page_layout import DPI, FIRST_BASELINE, MARGIN, ROW_PITCH


REVISION = "ed97ff135c8aee81236265cba5a3ec783ee60fab"
RUNTIME = Path(__file__).resolve().parent / ".local" / "scrawler-desktop"
SOURCE = RUNTIME / f"Scrawler-open-{REVISION}"
PRESET_DIR = RUNTIME / CATALOG_FOLDER
MODES = {"Site · русский": "site", "Bilingual · русский и английский": "bilingual", "Pages · страницы и LaTeX": "pages"}
DEFAULT_REF_TEXT = "незаменима, как средство развития"
COPY_FORMATTING = str.maketrans("", "", "\u00ad\u200b\u200e\u200f\u2060\ufeff")
TYPOGRAPHIC_EQUIVALENTS = {
    "‐": ("-",), "‑": ("-",), "–": ("—", "-"), "−": ("-",),
    "‘": ("'",), "’": ("'",), "‚": ("'",), "”": ('"',),
    "…": ("...",), "◦": ("•", "-"), "▪": ("•", "-"), "‣": ("•", "-"),
}


@dataclass(frozen=True)
class Job:
    model: str
    text: str
    seed: int = 0
    attempts: int = 2
    wrap: int = DEFAULT_WRAP
    reference: Path | None = None
    reference_text: str = ""
    lines_per_page: int = ROW_COUNT
    letter_height: float = DEFAULT_LETTER_HEIGHT
    letter_width: int = DEFAULT_LETTER_WIDTH
    clean_specks: bool = True
    preset: int | None = None
    diagram_width: float = DEFAULT_DIAGRAM_WIDTH
    digit_project: Path | None = None
    document: Path | None = None
    paper_mm: tuple[float, float, float] | None = None


@dataclass
class Sheet:
    width: float
    height: float
    strokes: list
    ruling: list = field(default_factory=list)
    caption: str = ""
    pencil: set[int] = field(default_factory=set)
    margin_px: float | None = None


@dataclass
class Result:
    model: str
    sheets: list[Sheet]
    seconds: float
    notes: str = ""


class Cancelled(Exception):
    pass


def normalize_prose(text, allowed):
    characters = unicodedata.normalize("NFC", text).translate(COPY_FORMATTING)
    normalized = []
    for char in characters:
        if char.isspace():
            char = " "
        if char not in allowed and char in TYPOGRAPHIC_EQUIVALENTS:
            char = next((replacement for replacement in TYPOGRAPHIC_EQUIVALENTS[char]
                         if all(part in allowed for part in replacement)), char)
        normalized.append(char)
    return "".join(normalized)


def check_characters(text, allowed, line=None):
    unknown = sorted(set(text) - set(allowed))
    if unknown:
        where = f"Строка {line}. " if line is not None else ""
        symbols = " ".join(repr(c) for c in unknown[:16])
        raise ValueError(f"{where}Модель не поддерживает символы {symbols}.")


def reference_paths(raw):
    """Convert a pen capture to the XY input of make_ref, before it resamples by arc length."""
    import numpy as np

    strokes = raw.get("strokes") if isinstance(raw, dict) else raw
    if not isinstance(strokes, list) or not strokes:
        raise ValueError("В JSON ожидается одна строка рукописи со списком штрихов.")
    paths = []
    for stroke in strokes:
        if isinstance(stroke, dict):
            if stroke.get("ended") != "up":
                raise ValueError("Образец содержит незаконченный штрих.")
            try:
                stroke = [[p["x"], p["y"]] for p in stroke["points"]]
            except (KeyError, TypeError) as exc:
                raise ValueError("В каждой точке HandWrite нужны координаты x и y.") from exc
        try:
            points = np.asarray(stroke, dtype=np.float64)
        except (TypeError, ValueError) as exc:
            raise ValueError("Некорректные координаты штриха.") from exc
        if points.ndim != 2 or not len(points) or points.shape[1] < 2 or not np.isfinite(points[:, :2]).all():
            raise ValueError("Штрих должен состоять из конечных координат [x, y].")
        paths.append(points[:, :2])
    height = float(np.ptp(np.concatenate(paths)[:, 1]))
    if not height > 0:
        raise ValueError("У строки-образца должна быть ненулевая высота.")
    # make_ref creates one sample every STEP line heights, with a separate endpoint per stroke.
    from make_ref import STEP

    length = sum(np.hypot(*np.diff(path, axis=0).T).sum() for path in paths)
    if not np.isfinite(length / height) or length / height / STEP + len(paths) > 20_000:
        raise ValueError("Траектория образца слишком длинная. Оставьте одну строку.")
    return paths


def read_project_digits(path):
    with path.open(encoding="utf-8-sig") as stream:
        project = json.load(stream)
    if not isinstance(project, dict) or project.get("format") != "handwrite-project-v1":
        raise ValueError("Для цифр выберите файл из HandWrite → Экспорт проекта JSON.")
    try:
        digits_allowed = set("0123456789")
        selected = {g["sample_id"]: g["target"] for g in project["glyphs"] if g["target"] in digits_allowed}
        digits = {}
        for sample in project["samples"]:
            char = selected.get(sample["id"])
            if char is None:
                continue
            raw = sample["raw"]
            if raw["format"] != "handwriting-sample-v2" or raw["targetText"] != char:
                raise ValueError(f"Запись для цифры {char} не совпадает с разметкой проекта.")
            digits[char] = reference_paths(raw)
    except (KeyError, TypeError) as exc:
        raise ValueError("В экспорте HandWrite повреждены данные символов или записей пера.") from exc
    if not digits:
        raise ValueError("В этом проекте нет записанных цифр. Запишите нужные цифры в HandWrite.")
    if digits.keys() != set(selected.values()):
        raise ValueError("В экспорте HandWrite отсутствует запись выбранной цифры.")
    return digits


class Engine:
    def __init__(self, *, benchmark_cpu=False):
        if not (SOURCE / "scrawler/common.py").is_file():
            raise RuntimeError("Файлы Scrawler не установлены. Запустите setup.py.")
        import numpy as np
        import torch

        self.np, self.torch = np, torch
        self.device = "cpu"
        self.device_index = None
        if benchmark_cpu:
            torch.set_num_threads(min(os.cpu_count() or 1, 8))
            self.adapter = f"CPU, {torch.get_num_threads()} потоков"
        else:
            if not torch.version.hip or not torch.cuda.is_available():
                raise RuntimeError("PyTorch ROCm не видит видеокарту AMD. Проверьте установку и драйвер Adrenalin.")
            index = next((i for i in range(torch.cuda.device_count())
                          if "7800 XT" in torch.cuda.get_device_name(i).upper()), None)
            if index is None:
                raise RuntimeError("В PyTorch ROCm не обнаружена Radeon RX 7800 XT.")
            torch.cuda.set_device(index)
            probe = torch.eye(8, device="cuda")
            if (probe @ probe).sum().item() != 8:
                raise RuntimeError("Проверка вычислений на Radeon завершилась ошибкой.")
            self.device = "cuda"
            self.device_index = index
            # Avoid MIOpen convolution search stalls on Windows ROCm. ATen still runs on Radeon.
            torch.backends.cudnn.enabled = False
            torch.backends.cuda.enable_flash_sdp(False)
            torch.backends.cuda.enable_mem_efficient_sdp(False)
            release = torch.__version__.partition("+rocm")[2]
            self.adapter = f"{torch.cuda.get_device_name(index)} · ROCm {release or torch.version.hip}"

        os.environ["SCRAWLER_DEVICE"] = self.device
        sys.path.insert(0, str(SOURCE))
        from scrawler import common

        if common.DEVICE != self.device:
            raise RuntimeError("Scrawler уже загружен для другого устройства. Перезапустите процесс.")

        self.models = {}
        self.reference_cache = {}
        self.style_net = None
        self.glyph_net = None
        self.glyph_picker = None
        self.check_cancel = lambda: None

    def monitor(self, model):
        def before_step(_module, _args):
            self.check_cancel()

        model.net.register_forward_pre_hook(before_step)
        if next(model.net.parameters()).device.type != self.device:
            raise RuntimeError("Модель размещена на другом устройстве.")
        return model

    def reference(self, job):
        from scrawler.common import DEFAULT_REF

        if job.preset is not None:
            from make_ref import to_ref

            return to_ref(load_catalog(PRESET_DIR).get(job.preset).strokes)
        path = job.reference or Path(DEFAULT_REF)
        if path.stat().st_size > 5_000_000:
            raise ValueError("Файл строки-образца должен быть меньше 5 МБ.")
        if path.suffix.lower() == ".npy":
            ref = self.np.load(path, allow_pickle=False)
        else:
            from make_ref import to_ref

            raw = json.loads(path.read_text(encoding="utf-8-sig"))
            ref = to_ref(reference_paths(raw))

        if ref.ndim != 2 or ref.shape[1] != 3 or not 2 <= len(ref) <= 20_000:
            raise ValueError("Образец должен содержать одну строку, от 2 до 20 000 точек в формате Scrawler.")
        ref = ref.astype(self.np.float32)
        if not self.np.isfinite(ref).all():
            raise ValueError("Образец содержит некорректные координаты.")
        return ref

    def cached_style(self, name, ref, text, make_style):
        key = (ref.tobytes(), text)
        cached = self.reference_cache.get(name)
        if cached is None or cached[0] != key:
            cached = (key, make_style())
            self.reference_cache[name] = cached
        return cached[1]

    def generate(self, job, progress=lambda *_: None, cancel=lambda: False, preview=lambda *_: None):
        def check_cancel():
            if cancel():
                raise Cancelled()

        self.check_cancel = check_cancel
        started = perf_counter()
        try:
            if not job.text.strip():
                raise ValueError("Введите текст для генерации.")
            if not 0 <= job.seed < 2**32:
                raise ValueError("Seed должен быть целым числом от 0 до 4 294 967 295.")
            check_cancel()
            if self.device_index is not None:
                self.torch.cuda.set_device(self.device_index)
            progress("Подготовка модели и образца…", 0, 0)
            ref = self.reference(job)
            with self.torch.no_grad():
                if job.model == "pages":
                    sheets, notes = self.pages(job, ref, progress)
                else:
                    sheets, notes = self.lines(job, ref, progress, preview)
            check_cancel()
            if not sheets:
                raise ValueError("Scrawler не создал ни одной страницы или строки.")
            return Result(job.model, sheets, perf_counter() - started, notes)
        finally:
            self.check_cancel = lambda: None

    def lines(self, job, ref, progress, preview):
        from scrawler.site_model import SiteModel
        from write_line import page_size, place

        if not 1 <= job.attempts <= 6:
            raise ValueError("Укажите от 1 до 6 вариантов на строку.")
        if job.model not in self.models:
            self.models[job.model] = self.monitor(SiteModel(job.model))
        model = self.models[job.model]
        rows = []
        for number, raw in enumerate(job.text.splitlines(), start=1):
            row = normalize_prose(raw, model.stoi).strip()
            if not row:
                continue
            check_characters(row, model.stoi, number)
            if len(row) > model.planner.MAX_TOKENS - 16:
                raise ValueError(f"Строка {number} слишком длинная. Добавьте переносы или выберите Pages для вёрстки страницы.")
            rows.append(row)
        if not rows:
            raise ValueError("Введите текст для генерации.")
        style = self.line_style(job, ref, model)
        sheets = []
        for i, row in enumerate(rows):
            self.check_cancel()
            progress(f"Генерация строки {i + 1} из {len(rows)}…", i, len(rows))
            result = model.write(row, style, attempts=job.attempts, seed=(job.seed + i) % 2**32)
            pick = result["pick"]
            strokes = place(result["lines"][pick], 0)
            if not all(self.np.isfinite(stroke).all() for stroke in strokes):
                raise RuntimeError("Модель вернула некорректные координаты.")
            width, height = page_size([strokes])
            sheet = Sheet(width, height, strokes, caption=f"Ошибка символов {result['cer'][pick]:.0%} · сходство {result['cos'][pick]:.2f}")
            sheets.append(sheet)
            preview(sheet, job.model)
        return sheets, ""

    def line_style(self, job, ref, model):
        if job.preset is not None:
            catalog = load_catalog(PRESET_DIR)

            def from_preset():
                if job.model == "site":
                    return catalog.site_style(job.preset, self.torch, self.device)
                return {**model.reference(ref, ""), "spread": catalog.get(job.preset).spread}

            return self.cached_style(job.model, ref, ("Synthink", job.preset), from_preset)

        ref_text = job.reference_text.strip() if job.reference else DEFAULT_REF_TEXT
        if len(ref_text) > model.planner.MAX_TOKENS:
            raise ValueError("Укажите текст одной строки-образца.")
        if ref_text:
            check_characters(ref_text, model.stoi)
        return self.cached_style(job.model, ref, ref_text, lambda: model.reference(ref, ref_text or model.read(ref)))

    def pages(self, job, ref, progress):
        import write_pages as pages
        from formula_writer import DesktopFormulaWriter
        from scrawler.text_model import MAX_POINTS

        if not 16 <= job.wrap <= 100 or not 1 <= job.lines_per_page <= ROW_COUNT:
            raise ValueError(f"Укажите перенос от 16 до 100 символов и число строк на листе от 1 до {ROW_COUNT}.")
        if not 0.8 <= job.letter_height <= 12 or not 35 <= job.letter_width <= 200:
            raise ValueError("Укажите высоту письма от 0,8 до 12 мм и ширину от 35 до 200 процентов.")
        if not 10 <= job.diagram_width <= 250:
            raise ValueError("Укажите максимальную ширину схемы от 10 до 250 мм.")
        width, height, margin, first = WIDTH, HEIGHT, MARGIN, FIRST_BASELINE
        lines, wrap, pitch = job.lines_per_page, job.wrap, ROW_PITCH
        if job.paper_mm:
            w, h, m = job.paper_mm
            width, height = w * DPI / 25.4, h * DPI / 25.4
            margin = m * DPI / 25.4
            pitch = ROW_PITCH * max(1, job.letter_height / DEFAULT_LETTER_HEIGHT)
            lines = min(lines, floor((height - 2 * margin) / pitch))
            if lines < 1 or width - 2 * margin <= 25:
                raise ValueError("Размеры листа и поля не оставляют места для строки.")
            first = margin + 0.67 * pitch
            chars = DEFAULT_WRAP * (w - 2*m) / 180 * DEFAULT_LETTER_HEIGHT / job.letter_height
            wrap = min(wrap, max(1, int(chars * DEFAULT_LETTER_WIDTH / job.letter_width)))
        if "pages" not in self.models:
            from scrawler import formula

            # Keep the MathJax subprocess in the background when launched by pythonw.
            if os.name == "nt":
                formula.subprocess = SimpleNamespace(run=partial(subprocess.run, creationflags=subprocess.CREATE_NO_WINDOW, encoding="utf-8"))
            model = self.monitor(pages.TextModel())
            self.style_net = pages.load_style_net()
            self.models["pages"] = model
        model = self.models["pages"]
        source_rows, graph_count = [], 0
        images = {}
        for number, raw, graph in page_inputs(job.text):
            picture = image_path(raw, job.document.parent if job.document else None)
            if picture:
                images[len(source_rows)] = trace_graph(picture, job.diagram_width / job.letter_height)
                source_rows.append(Row(raw, centered=True, image=picture))
                graph_count += 1
                continue
            if raw.count("$") % 2:
                raise ValueError(f"Строка {number}. Закройте формулу знаком $ в той же строке.")
            parts = FORMULA_SPAN.split(raw)
            parts[::2] = [normalize_prose(part, model.stoi) for part in parts[::2]]
            line = "".join(parts).strip()
            if not line:
                source_rows.append(None)
                continue
            centered = line.startswith("# ")
            if centered:
                line = line[2:].strip()
            check_characters("".join(FORMULA_SPAN.split(line)[::2]), model.stoi, number)
            for part in wrap_page_line(line, wrap):
                match = re.fullmatch(r"\s*\$([^$]+)\$\s*([.,:;!?]*)\s*", part)
                source_rows.append(Row(f"${match[1]}{match[2]}$" if match else part, centered, graph))
            graph_count += bool(source_rows[-1] and source_rows[-1].graph)
        if not any(source_rows):
            raise ValueError("Введите текст или формулу для страницы.")
        if any(row and row.kind != "prose" for row in source_rows):
            if not shutil.which("node") or not (Path(pages.MATHJAX_DIR) / "node_modules").is_dir():
                raise RuntimeError("Для формул нужны Node.js и MathJax из установщика Scrawler.")
        semb, style = self.cached_style("pages", ref, "", lambda: self.page_style(pages, model, ref))
        writer = DesktopFormulaWriter(model, ref, semb)
        writer._glyphs, writer._picker = self.glyph_net, self.glyph_picker
        for cached in (writer._glyphs, writer._picker):
            if cached is not None:
                cached.stats = writer.stats
        rng = self.np.random.default_rng(job.seed)
        diagram_rng = self.np.random.default_rng([job.seed, 1])
        self.torch.manual_seed(job.seed)
        parts, owners, tokens, durations = self.plan_page_fragments(source_rows, model, semb, min(MAX_POINTS, 900))
        personal_digits = {}
        if job.digit_project and any(part.positioned for part in parts):
            personal_digits = read_project_digits(job.digit_project)
        prose = list(durations)
        sampled = {}
        batch = 4
        for start in range(0, len(prose), batch):
            self.check_cancel()
            keys = prose[start:start + batch]
            progress(f"Генерация текста · фрагменты {start + 1}–{start + len(keys)} из {len(prose)}…", start, len(parts))
            generated = model.sample([tokens[k] for k in keys], [durations[k] for k in keys], style.expand(len(keys), -1))
            sampled.update(zip(keys, generated))

        written, formula_issues = defaultdict(list), 0
        diagram_labels = {}
        diagram_bounds = {}
        for k, part in enumerate(parts):
            self.check_cancel()
            if part.positioned:
                line = owners[k] + 1
                progress(f"Геометрия LaTeX · строка {line}…", k, len(parts))
                try:
                    ink, box = compose_positioned(writer, part.text[1:-1], diagram_rng, diagram_labels, personal_digits)
                except ValueError as exc:
                    raise ValueError(f"Схема LaTeX, строка {line}: {exc}") from exc
                written[owners[k]].append((True, ink))
                if source_rows[owners[k]].positioned:
                    diagram_bounds[owners[k]] = box
                continue
            if part.kind == "formula":
                progress(f"Формулы и вёрстка · строка {owners[k] + 1}…", k, len(parts))
                strokes, missing = writer.compose(part.text, rng)
                if strokes:
                    points = pages.to_points(strokes, 1 / pages.X_HEIGHT_EM)
                    ink = to_strokes(points[:, :2], points[:, 2])
                else:
                    chars = [char for char in part.text if char in model.stoi]
                    message = f"Строка {owners[k] + 1}. Scrawler не смог написать формулу {part.text!r}."
                    if not chars or len(chars) > model.planner.MAX_TOKENS:
                        raise ValueError(message)
                    plan = model.durations([chars], semb)
                    if sum(plan[0]) > MAX_POINTS:
                        raise ValueError(message)
                    fallback = model.sample([chars], plan, style)[0]
                    ink = to_strokes(*pages.in_x_heights(fallback))
                written[owners[k]].append((True, ink))
                formula_issues += bool(missing) or not strokes
                continue
            q = sampled[k]
            xh, baseline = pages.x_height(q)
            points, pen = pages.absolute(q)
            if job.clean_specks:
                pen = mark_stray_points(points, pen, tokens[k], durations[k], xh)
            written[owners[k]].append((False, to_strokes((points - [0, baseline]) / xh, pen)))
        self.glyph_net, self.glyph_picker = writer._glyphs, writer._picker
        progress("Вёрстка страниц…", len(parts), len(parts))
        drawings = {key: join_fragments(value) for key, value in written.items()}
        drawings.update(images)
        page_strokes, ruling, pencil = lay_out(source_rows, drawings, job.letter_height, job.letter_width,
                                             lines, job.diagram_width, diagram_bounds, page_width=width,
                                             margin=margin, first_baseline=first, row_pitch=pitch)
        sheets = [Sheet(width, height, strokes, ruling, pencil=layer, margin_px=margin if job.paper_mm else None)
                  for strokes, layer in zip(page_strokes, pencil) if strokes]
        notes = f"Формул, требующих проверки — {formula_issues}." if formula_issues else ""
        if graph_count:
            notes = (notes + f" Графических блоков — {graph_count}.").strip()
        used_digits = [d for d in sorted(personal_digits) if writer.stats["personal_digit_" + d]]
        if used_digits:
            notes = (notes + " Цифры HandWrite на схеме — " + ", ".join(used_digits) + ".").strip()
        fallback_digits = [d for d in "0123456789" if writer.stats["plotter_digit_" + d]]
        if fallback_digits:
            notes = (notes + " Цифры Hershey на схеме — " + ", ".join(fallback_digits) + ".").strip()
        return sheets, notes

    def plan_page_fragments(self, source_rows, model, semb, max_points):
        parts, owners, tokens, durations = [], [], {}, {}
        pending = deque((index, part) for index, row in enumerate(source_rows) if row and not row.image
                        for part in fragments(row))
        while pending:
            self.check_cancel()
            owner, part = pending.popleft()
            if part.kind == "prose":
                chars = list(part.text)
                if len(chars) > 40:
                    left, right = split_row(part, [1] * len(chars), 40)
                    pending.extendleft(((owner, right), (owner, left)))
                    continue
                plan = model.durations([chars], semb)[0]
                if sum(plan) > max_points:
                    left, right = split_row(part, plan, max_points)
                    pending.extendleft(((owner, right), (owner, left)))
                    continue
                tokens[len(parts)], durations[len(parts)] = chars, plan
            owners.append(owner)
            parts.append(part)
        return parts, owners, tokens, durations

    def page_style(self, pages, model, ref):
        semb = pages.style_vector(self.style_net, ref)
        return semb, model.style(semb)


def save(result, index, path):
    from scrawler import render
    from write_line import write_svg

    sheet = result.sheets[index]
    ext = path.suffix.lower()
    dpi, pen, smooth = 150, PAGE_PEN if result.model == "pages" else 1.1, True
    if ext == ".svg":
        if result.model == "pages":
            render._write_svg(sheet.strokes, sheet.ruling, sheet.width, sheet.height, dpi, path, pen, smooth)
            if sheet.margin_px is not None:
                # This upstream renderer always declares an A4 viewport.
                import xml.etree.ElementTree as ET
                ET.register_namespace("", "http://www.w3.org/2000/svg")
                svg = ET.parse(path)
                for attr, px in (("width", sheet.width), ("height", sheet.height)):
                    svg.getroot().set(attr, f"{px * 25.4 / dpi:g}mm")
                svg.write(path, encoding="utf-8")
        else:
            write_svg(sheet.strokes, sheet.width, sheet.height, path, pen)
    elif ext == ".pdf":
        if result.model == "pages":
            render._write_pdf([s.strokes for s in result.sheets], sheet.ruling, sheet.width, sheet.height, dpi, path, pen, smooth)
        else:
            render._write_pdf([sheet.strokes], [], sheet.width, sheet.height, dpi, path, pen, smooth)
    elif ext == ".png":
        render._write_png(sheet.strokes, sheet.ruling, sheet.width, sheet.height, dpi, path, pen, 300, smooth)
    else:
        raise ValueError("Выберите расширение SVG, PDF или PNG.")
