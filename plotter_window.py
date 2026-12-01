"""Preview the Scrawler trajectory on the selected plotter bed and save G-code."""

from contextlib import suppress
import http.client
from math import isfinite
from pathlib import Path
import queue
import threading
from tempfile import NamedTemporaryFile, mkdtemp
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from bridge_upload import upload
from desktop_config import BUILTIN_MACHINE, checked_machine, read_machine, write_json
from plotter import (DEFAULTS, KOBRA_PROFILE, MAX_PAPER_OFFSET, MAX_PAPER_SIDE, MOTION_FIELDS, Ink,
                     PlotOutsideBed, checked_motion, document_gcode, paper_checked, prepare_plot, svg_centerlines)


GROUPS = (
    ("Лист и смещение, мм", (
        ("width", "Ширина листа"), ("height", "Высота листа"),
        ("offsetX", "X от левого края"), ("offsetY", "Y от переднего края"),
        ("margin", "Поля рукописи"),
    )),
    ("Высоты пера, мм", (
        ("penDown", "Письмо (Pen Down)"), ("penUp", "Подъём (Pen Up)"),
        ("homeZ", "Старт и финиш"), ("pencilDown", "Письмо карандашом"),
    )),
    ("Скорости, мм/мин", (
        ("drawFeed", "Письмо XY"), ("travelFeed", "Перемещение XY"), ("zFeed", "Подъём и опускание Z"),
    )),
    ("Наконечник от сопла, мм", (
        ("tipX", "Ручка ΔX"), ("tipY", "Ручка ΔY"),
        ("pencilX", "Карандаш ΔX"), ("pencilY", "Карандаш ΔY"),
    )),
)
HANDLE_RADIUS = 4
PENCIL_COLOR = "#536980"


def clamp(value, low, high):
    return max(low, min(high, value))


class PlotterWindow(tk.Toplevel):
    def __init__(self, parent, result, index, settings, *, profile_file=None, document=None):
        super().__init__(parent)
        self.result = result
        self.index = index
        self.settings = settings
        self.profile_file = profile_file
        self.machines = settings["machines"]
        self.machine = self.machines.get(settings["activeMachine"], KOBRA_PROFILE)
        self.machine_name = tk.StringVar(self, value=self.machine["name"])
        self.machine_info = tk.StringVar(self)
        self.document = document
        self.inks = {}
        self.sending = False
        self.responses = queue.SimpleQueue()
        self.all_pages = tk.BooleanVar(self, value=True)
        self.detail = tk.BooleanVar(self)
        self.bridge = tk.StringVar(self, value=settings.get("bridge", ""))
        self.key = tk.StringVar(self)
        self.variables = {}
        self.pending = None
        self.plot = None
        self.preview_plot = None
        self.paper = None
        self.drag = None
        self.rotation = int(settings.get("rotation", 0))
        self.fit = tk.BooleanVar(self, value=settings.get("fit", False))
        self.title("Плоттер · Scrawler Desktop")
        self.transient(parent)
        self.minsize(840, 560)
        self.geometry("1010x650")
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _: self.close())
        self.build()
        self.load_machine()
        self.select_sheet(index)
        self.grab_set()

    def build(self):
        body = ttk.Frame(self, padding=16)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(1, weight=1)

        self.machine_picker = ttk.Combobox(body, state="readonly", textvariable=self.machine_name,
                                           values=(BUILTIN_MACHINE, *self.machines), width=26)
        self.machine_picker.grid(row=0, column=0, sticky="ew", padx=(0, 18), pady=(0, 8))
        self.machine_picker.bind("<<ComboboxSelected>>", self.select_machine)
        nav = ttk.Frame(body)
        nav.grid(row=0, column=1, sticky="e", pady=(0, 8))
        self.prev = ttk.Button(nav, text="←", width=3, command=lambda: self.select_sheet(self.index - 1))
        self.prev.pack(side="left")
        self.position = tk.StringVar(self)
        ttk.Label(nav, textvariable=self.position, width=17, anchor="center").pack(side="left")
        self.next = ttk.Button(nav, text="→", width=3, command=lambda: self.select_sheet(self.index + 1))
        self.next.pack(side="left")

        controls = ttk.Frame(body)
        controls.grid(row=1, column=0, sticky="new", padx=(0, 18))
        tabs = ttk.Notebook(controls)
        tabs.pack(fill="both", expand=True)
        paper_tab, tool_tab, profile_tab, self.bridge_tab = (ttk.Frame(tabs, padding=6) for _ in range(4))
        self.tabs = tabs
        for tab, title in ((paper_tab, "Лист"), (tool_tab, "Инструменты"), (profile_tab, "Профиль"),
                           (self.bridge_tab, "KX Bridge")):
            tabs.add(tab, text=title)
        for group_index, (title, fields) in enumerate(GROUPS):
            tab = paper_tab if group_index in (0, 2) else tool_tab
            group = ttk.LabelFrame(tab, text=title, padding=(8, 4))
            group.pack(fill="x", pady=(0, 8))
            for row, (key, label) in enumerate(fields):
                value = tk.StringVar(self, value=self.settings.get(key, DEFAULTS[key]))
                self.variables[key] = value
                ttk.Label(group, text=label).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=2)
                ttk.Entry(group, textvariable=value, width=9).grid(row=row, column=1, sticky="e", pady=2)
                value.trace_add("write", self.schedule_preview)
        ttk.Label(tool_tab, text="Наконечник правее сопла: +X, дальше от переднего края: +Y.",
                  wraplength=235).pack(anchor="w")
        zoom = ttk.Frame(paper_tab)
        zoom.pack(fill="x")
        ttk.Label(zoom, text="Масштаб штрихов, %").pack(side="left")
        percent = tk.StringVar(self, value=self.settings.get("scalePercent", "100"))
        self.variables["scalePercent"] = percent
        ttk.Spinbox(zoom, textvariable=percent, from_=5, to=1000, increment=5, width=8).pack(side="right")
        percent.trace_add("write", self.schedule_preview)
        ttk.Checkbutton(paper_tab, text="Уменьшать до полей при нехватке места",
                        variable=self.fit, command=self.refresh).pack(anchor="w", pady=(4, 0))
        ttk.Label(profile_tab, textvariable=self.machine_info, wraplength=245).pack(anchor="w", pady=(0, 8))
        ttk.Button(profile_tab, text="Импорт JSON…", command=self.import_machine).pack(fill="x", pady=(0, 6))
        ttk.Button(profile_tab, text="Экспорт JSON…", command=self.export_machine).pack(fill="x")
        for label, var in (("Адрес KX Bridge", self.bridge), ("API-ключ (если требуется)", self.key)):
            ttk.Label(self.bridge_tab, text=label).pack(anchor="w")
            ttk.Entry(self.bridge_tab, textvariable=var, show="*" if var is self.key else "").pack(fill="x", pady=(3, 12))
        ttk.Label(self.bridge_tab, text="Проходы загружаются отдельными файлами. Запускайте их в KX Bridge по номерам.",
                  wraplength=225).pack(anchor="w")

        view = ttk.Frame(body)
        view.grid(row=1, column=1, sticky="nsew")
        toolbar = ttk.Frame(view)
        toolbar.pack(fill="x", pady=(0, 6))
        ttk.Checkbutton(toolbar, text="Лист крупно", variable=self.detail, command=self.draw).pack(side="left")
        self.rotate = ttk.Button(toolbar, text="Повернуть на 90°", command=self.rotate_paper)
        self.rotate.pack(side="right")
        self.canvas = tk.Canvas(view, bg="#e6dfd4", highlightthickness=1, highlightbackground="#ddd5c9")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self.draw)
        self.canvas.bind("<Motion>", self.hover_paper)
        self.canvas.bind("<ButtonPress-1>", self.grab_paper)
        self.canvas.bind("<B1-Motion>", self.drag_paper)
        self.canvas.bind("<ButtonRelease-1>", self.release_paper)
        self.summary = tk.StringVar(self)
        ttk.Label(view, textvariable=self.summary, style="Muted.TLabel", wraplength=475).pack(anchor="w", pady=(6, 0))

        ttk.Separator(body).grid(row=2, column=0, columnspan=2, sticky="ew", pady=(10, 8))
        ttk.Checkbutton(body, text="Весь документ", variable=self.all_pages, command=self.refresh).grid(row=3, column=0, sticky="w")
        actions = ttk.Frame(body)
        actions.grid(row=3, column=1, sticky="e")
        ttk.Button(actions, text="Порядок проходов", command=self.show_order).pack(side="left", padx=(0, 6))
        self.export = ttk.Button(actions, text="Сохранить G-код…", style="Run.TButton", command=self.save)
        self.export.pack(side="left")
        self.send = ttk.Button(actions, text="В KX Bridge", command=self.send_document)
        self.send.pack(side="left", padx=(6, 0))

    def load_machine(self):
        self.machine = self.machines.get(self.machine_name.get(), KOBRA_PROFILE)
        name = self.machine["name"]
        motion = self.settings["motionByMachine"].get(name, self.machine)
        for key in MOTION_FIELDS:
            self.variables[key].set(f"{motion[key]:.5f}".rstrip("0").rstrip("."))
        self.settings["activeMachine"] = name
        message = ("Инициализация Kobra X через G28." if self.bridge_supported
                   else "Универсальный G-code. Выполните привязку координат на плоттере перед запуском.")
        self.machine_info.set(f'Стол {self.machine["areaWidth"]:g} × {self.machine["areaHeight"]:g} мм\n'
                              f'Предел Z {self.machine["maxZ"]:g} мм\n\n{message}')
        self.tabs.tab(self.bridge_tab, state="normal" if self.bridge_supported else "disabled")

    @property
    def bridge_supported(self):
        return self.machine["mode"] == "kobra-x-toolbox"

    def select_machine(self, _event=None):
        self.refresh()
        self.load_machine()
        self.refresh()

    def import_machine(self):
        filename = filedialog.askopenfilename(parent=self, title="Импорт профиля плоттера",
                                              filetypes=[("Профиль JSON", "*.json")])
        if not filename:
            return
        try:
            machine = read_machine(Path(filename))
            name = machine["name"]
            if name == BUILTIN_MACHINE:
                raise ValueError("Укажите другое название в поле name. Это название встроенного профиля.")
            if name in self.machines:
                raise ValueError("Профиль с таким названием уже есть. Измените поле name в файле JSON.")
            self.machines[name] = machine
            self.machine_picker.configure(values=(BUILTIN_MACHINE, *self.machines))
            self.machine_name.set(name)
            self.select_machine()
        except (OSError, ValueError, RecursionError) as exc:
            messagebox.showerror("Импорт профиля", str(exc), parent=self)

    def export_machine(self):
        try:
            machine = checked_machine({**self.machine, **self.read_motion()})
        except ValueError as exc:
            messagebox.showerror("Экспорт профиля", str(exc), parent=self)
            return
        if machine["name"] == BUILTIN_MACHINE:
            machine["name"] = "Kobra X · пользовательский"
        filename = filedialog.asksaveasfilename(parent=self, title="Экспорт профиля плоттера",
                                                defaultextension=".json", filetypes=[("Профиль JSON", "*.json")])
        if filename:
            try:
                write_json(Path(filename), machine)
            except OSError as exc:
                messagebox.showerror("Экспорт профиля", str(exc), parent=self)

    def read_motion(self):
        return {key: self.read_number(key, label) for _, fields in GROUPS[1:] for key, label in fields}

    def select_sheet(self, index):
        self.index = index
        count = len(self.result.sheets)
        kind = "Лист" if self.result.model == "pages" else "Строка"
        self.position.set(f"{kind} {index + 1} / {count}")
        self.prev.state(["!disabled" if index else "disabled"])
        self.next.state(["!disabled" if index + 1 < count else "disabled"])
        self.refresh()

    def ink_for(self, index):
        if index not in self.inks:
            sheet = self.result.sheets[index]
            paths = svg_centerlines(sheet.strokes)
            self.inks[index] = Ink.from_paths(paths, sheet.pencil, sheet.margin_px)
        return self.inks[index]

    def schedule_preview(self, *_):
        self.export.state(["disabled"])
        self.send.state(["disabled"])
        if self.drag is None:
            self.cancel_preview()
        if self.pending is None:
            self.pending = self.after(20 if self.drag else 150, self.refresh)

    def cancel_preview(self):
        if self.pending is not None:
            self.after_cancel(self.pending)
            self.pending = None

    def refresh(self):
        self.cancel_preview()
        self.plot = None
        self.preview_plot = None
        self.paper = None
        try:
            _, paper_fields = GROUPS[0]
            settings = self.read_motion()
            checked_motion(settings, self.machine)
            self.settings["motionByMachine"][self.machine["name"]] = settings
            self.paper = paper_checked(*(self.read_number(key, label) for key, label in paper_fields[:4]))
            margin = self.read_number(*paper_fields[-1])
            percent = self.read_number("scalePercent", "Масштаб штрихов")
            self.options = dict(machine=self.machine, margin=margin, fit=self.fit.get(), rotation=self.rotation,
                                scale_percent=percent)
            self.motion = settings
            self.plot = prepare_plot(self.ink_for(self.index), self.paper, settings, **self.options)
        except PlotOutsideBed as exc:
            self.preview_plot = exc.plot
            self.summary.set(str(exc))
        except ValueError as exc:
            self.summary.set(str(exc))
        else:
            self.preview_plot = self.plot
            ink = self.ink_for(self.index)
            w, h = ink.width * self.plot.scale, ink.height * self.plot.scale
            if self.rotation in (90, 270):
                w, h = h, w
            self.summary.set(f"Штрихи на бумаге {w:.2f} × {h:.2f} мм · фактический масштаб {self.plot.scale:.1%}.\n"
                             f"Ручка (чёрный) — {len(ink.paths)-len(ink.pencil)}, карандаш (серо-синий) — {len(ink.pencil)}.")
        if self.preview_plot is not None:
            self.settings.update({key: self.variables[key].get() for key in (*dict(GROUPS[0][1]), "scalePercent")})
            self.settings.update(rotation=self.rotation, fit=self.fit.get())
        state = "!disabled" if self.plot and not self.sending else "disabled"
        self.export.state([state])
        self.send.state([state if self.bridge_supported else "disabled"])
        self.rotate.state(["!disabled" if self.paper else "disabled"])
        self.draw()

    def read_number(self, key, label):
        try:
            value = float(self.variables[key].get().replace(",", "."))
            if isfinite(value):
                return round(value, 5)
        except ValueError:
            pass
        raise ValueError(f"Введите число в поле «{label}».")

    def draw(self, _event=None):
        canvas = self.canvas
        canvas.delete("all")
        self.paper_rect = None
        w, h = canvas.winfo_width(), canvas.winfo_height()
        if min(w, h) <= 50:
            return
        paper = self.paper
        bed_width, bed_height = self.machine["areaWidth"], self.machine["areaHeight"]
        if self.drag:
            scale, left, bottom = self.drag[3]
        else:
            x0, y0, x1, y1 = 0, 0, bed_width, bed_height
            if paper is not None:
                if self.detail.get():
                    x0, y0, x1, y1 = paper.x, paper.y, paper.x + paper.width, paper.y + paper.height
                else:
                    x0, y0 = min(0, paper.x), min(0, paper.y)
                    x1, y1 = max(bed_width, paper.x + paper.width), max(bed_height, paper.y + paper.height)
            scale = min((w - 36) / (x1 - x0), (h - 50) / (y1 - y0))
            left = (w - (x0 + x1) * scale) / 2
            bottom = (h + (y0 + y1) * scale) / 2
        self.viewport = scale, left, bottom
        bed_right, bed_top = left + bed_width * scale, bottom - bed_height * scale
        bed_rect = (left, bed_top, bed_right, bottom)
        canvas.create_rectangle(*bed_rect, fill="#f4f0e9", outline="#aa9b8c")
        canvas.create_text(left, bottom + 3, anchor="nw", text="0, 0", fill="#69645c")
        canvas.create_text(bed_right, bottom + 3, anchor="ne", text=f"X={bed_width:g}", fill="#69645c")
        canvas.create_text((left + bed_right) / 2, bottom + 3, anchor="n", text="Передний край · Y=0", fill="#69645c")
        canvas.create_text((left + bed_right) / 2, bed_top - 2, anchor="s",
                           text=f"Задний край · Y={bed_height:g}", fill="#69645c")
        if paper is None:
            return
        self.paper_rect = (left + paper.x * scale, bottom - (paper.y + paper.height) * scale,
                           left + (paper.x + paper.width) * scale, bottom - paper.y * scale)
        canvas.create_rectangle(*self.paper_rect, fill="#fffdf8", outline="#b19982")
        if paper.x < 0 or paper.y < 0 or paper.x + paper.width > bed_width or paper.y + paper.height > bed_height:
            canvas.create_rectangle(*bed_rect, outline="#887868", dash=(4, 3))
        plot = self.preview_plot
        if plot is not None:
            for i, stroke in enumerate(plot.paths):
                color = PENCIL_COLOR if i in plot.pencil else "#292722"
                coords = [coordinate for x, y in stroke for coordinate in (left + x * scale, bottom - y * scale)]
                if len(stroke) == 1:
                    x, y = coords
                    canvas.create_oval(x - 1, y - 1, x + 1, y + 1, fill=color, width=0)
                else:
                    canvas.create_line(*coords, fill=color, width=1.2, capstyle="round", joinstyle="round")
            first = next((i for i in range(len(plot.paths)) if i not in plot.pencil), 0)
            first_x, first_y = plot.paths[first][0]
            x, y = left + first_x * scale, bottom - first_y * scale
            canvas.create_oval(x - 4, y - 4, x + 4, y + 4, fill="#a64425", outline="#fffdf8")
        for x, y in self.corners().values():
            r = HANDLE_RADIUS
            canvas.create_rectangle(x - r, y - r, x + r, y + r, fill="#fffdf8", outline="#78442e")
        canvas.create_line(12, h - 12, 12 + 10*scale, h - 12, width=2)
        canvas.create_text(12, h - 14, anchor="sw", text="10 мм")

    def corners(self):
        left, top, right, bottom = self.paper_rect
        return {"nw": (left, top), "ne": (right, top), "sw": (left, bottom), "se": (right, bottom)}

    def hit_paper(self, x, y):
        if self.paper_rect is None:
            return None
        for corner, (cx, cy) in self.corners().items():
            if max(abs(x - cx), abs(y - cy)) <= HANDLE_RADIUS + 2:
                return corner
        left, top, right, bottom = self.paper_rect
        return "move" if left <= x <= right and top <= y <= bottom else None

    def hover_paper(self, event):
        hit = self.hit_paper(event.x, event.y)
        self.canvas.configure(cursor="fleur" if hit == "move" else "crosshair" if hit else "")

    def grab_paper(self, event):
        if self.pending is not None:
            self.refresh()
        hit = self.hit_paper(event.x, event.y)
        if hit:
            paper = self.paper
            bounds = (paper.x, paper.y, paper.x + paper.width, paper.y + paper.height)
            self.drag = (hit, event.x, event.y, self.viewport, bounds)

    def drag_paper(self, event):
        if not self.drag:
            return
        hit, start_x, start_y, (scale, _, _), bounds = self.drag
        dx, dy = round((event.x - start_x) / scale, 1), round((start_y - event.y) / scale, 1)
        x0, y0, x1, y1 = bounds
        width, height = x1 - x0, y1 - y0
        if hit == "move":
            self.set_paper(x0 + dx, y0 + dy, width, height)
            return
        min_width, min_height = min(width, 5), min(height, 5)
        if hit.endswith("e"):
            x1 = clamp(x1 + dx, x0 + min_width, x0 + MAX_PAPER_SIDE)
        else:
            x0 = clamp(x0 + dx, max(-MAX_PAPER_OFFSET, x1 - MAX_PAPER_SIDE), min(MAX_PAPER_OFFSET, x1 - min_width))
        if hit.startswith("n"):
            y1 = clamp(y1 + dy, y0 + min_height, y0 + MAX_PAPER_SIDE)
        else:
            y0 = clamp(y0 + dy, max(-MAX_PAPER_OFFSET, y1 - MAX_PAPER_SIDE), min(MAX_PAPER_OFFSET, y1 - min_height))
        self.set_paper(x0, y0, x1 - x0, y1 - y0)

    def release_paper(self, event):
        if self.drag:
            self.drag_paper(event)
            self.drag = None
            self.refresh()
        self.hover_paper(event)

    def rotate_paper(self):
        if self.pending is not None:
            self.refresh()
        if self.paper is None:
            return
        width, height = self.paper.height, self.paper.width
        ox, oy = self.paper.x, self.paper.y
        self.rotation = (self.rotation + 90) % 360
        self.set_paper(ox + (height - width) / 2, oy + (width - height) / 2, width, height)
        self.refresh()

    def set_paper(self, ox, oy, width, height):
        ox, oy = (clamp(offset, -MAX_PAPER_OFFSET, MAX_PAPER_OFFSET) for offset in (ox, oy))
        for key, value in zip(("offsetX", "offsetY", "width", "height"), (ox, oy, width, height)):
            variable = self.variables[key]
            text = f"{value:.5f}".rstrip("0").rstrip(".")
            if variable.get() != text:
                variable.set(text)

    def selected_indices(self):
        return range(len(self.result.sheets)) if self.all_pages.get() else [self.index]

    def show_order(self):
        descriptions = []
        for tool in ("Ручка", "Карандаш"):
            pages = []
            for i in self.selected_indices():
                sheet = self.result.sheets[i]
                count = len(sheet.pencil) if tool == "Карандаш" else len(sheet.strokes) - len(sheet.pencil)
                if count:
                    pages.append(str(i + 1))
            if pages:
                descriptions.append(tool + " · листы " + ", ".join(pages))
        messagebox.showinfo("Порядок проходов", "\n".join(descriptions) +
                            "\n\nКаждый проход сохраняется отдельным файлом. "
                            "Запускайте файлы по номерам. Между проходами меняйте лист или инструмент.", parent=self)

    def build_gcode(self):
        plots = []
        for i in self.selected_indices():
            try:
                plot = self.plot if i == self.index else prepare_plot(self.ink_for(i), self.paper,
                                                                      self.motion, **self.options)
            except ValueError as exc:
                raise ValueError(f"Лист {i + 1}. {exc}") from exc
            plots.append((i + 1, plot))
        return list(document_gcode(plots))

    def send_document(self):
        if not self.bridge_supported or self.plot is None or self.pending is not None or self.sending:
            return
        try:
            files = self.build_gcode()
        except ValueError as exc:
            messagebox.showerror("Подготовка G-кода", str(exc), parent=self)
            return
        self.sending = True
        self.send.state(["disabled"])
        self.export.state(["disabled"])
        self.summary.set("Отправка в KX Bridge…")
        url, key = self.bridge.get(), self.key.get()

        def worker():
            uploaded = []
            for label, data in files:
                try:
                    uploaded.append(upload(url, data, key, label=label))
                except (OSError, ValueError, http.client.HTTPException) as exc:
                    self.responses.put((False, f"Загружено {len(uploaded)} из {len(files)}.\n{label}\n{exc}"))
                    return
            self.responses.put((True, uploaded))

        threading.Thread(target=worker, daemon=True).start()
        self.after(100, self.upload_status)

    def upload_status(self):
        try:
            ok, info = self.responses.get_nowait()
        except queue.Empty:
            self.after(100, self.upload_status)
            return
        self.sending = False
        self.refresh()
        if ok:
            self.summary.set(f"В KX Bridge загружено файлов: {len(info)}. Начните с {info[0]}.")
        else:
            messagebox.showerror("Отправка в KX Bridge", info, parent=self)

    def save(self):
        if self.plot is None or self.pending is not None:
            return
        name = self.document.stem if self.document else f"scrawler-{self.result.model}"
        try:
            files = self.build_gcode()
        except ValueError as exc:
            messagebox.showerror("Подготовка G-кода", str(exc), parent=self)
            return
        if len(files) > 1:
            folder = filedialog.askdirectory(parent=self, title="Куда сохранить файлы проходов")
            if folder:
                target = Path(folder)
                try:
                    target = Path(mkdtemp(prefix="scrawler-", dir=target))
                    for label, data in files:
                        (target / f"{label}.gcode").write_bytes(data)
                except OSError as exc:
                    messagebox.showerror("Сохранение проходов", f"{target}\n{exc}", parent=self)
                    return
                self.summary.set(f"Сохранено файлов: {len(files)} · {target}")
            return
        label, data = files[0]
        filename = filedialog.asksaveasfilename(parent=self, title="Сохранить G-код плоттера",
                                                defaultextension=".gcode", filetypes=[("G-code", "*.gcode")],
                                                initialfile=f"{name}-{label}.gcode")
        if not filename:
            return
        path = Path(filename)
        if path.suffix.lower() != ".gcode":
            messagebox.showerror("Сохранение", "Укажите расширение .gcode.", parent=self)
            return
        temporary = None
        try:
            with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(data)
            temporary.replace(path)
        except OSError as exc:
            messagebox.showerror("Сохранение G-кода", str(exc), parent=self)
        else:
            self.summary.set(f"Сохранено · {path.name}")
        finally:
            if temporary is not None:
                with suppress(OSError):
                    temporary.unlink(missing_ok=True)

    def close(self):
        if self.sending:
            self.summary.set("Ожидаю ответ KX Bridge…")
            return
        if self.pending:
            self.refresh()
        self.settings["bridge"] = self.bridge.get().strip()
        if self.profile_file:
            try:
                write_json(self.profile_file, self.settings)
            except (OSError, ValueError) as exc:
                messagebox.showerror("Сохранение настроек", str(exc), parent=self)
                return
        self.cancel_preview()
        self.destroy()
