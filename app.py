"""Native Windows window for Scrawler Open."""

import argparse
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from compute import BACKENDS, PREFERENCE, backend_arguments
from desktop_config import (PAPER_CUSTOM, PAPER_FORMATS, PAPER_PLOTTER, checked_name, checked_paper_size,
                            load_settings, write_json)
from engine import Cancelled, Engine, Job, MODES, PRESET_DIR, RUNTIME, Result, save
from launcher import installed_backends, preferred_backend
from markdown_input import read_markdown
from page_layout import DEFAULT_LETTER_WIDTH, DEFAULT_WRAP, PAGE_PEN, ROW_COUNT
from plotter import KOBRA_PROFILE
from plotter_window import PENCIL_COLOR, PlotterWindow
from preset_gallery import open_gallery
from reference_catalog import load_catalog


BG = "#f4f0e9"
PAPER = "#fffdf8"
INK = "#292722"
MUTED = "#69645c"
RULE = "#ddd5c9"
ACCENT = "#78442e"
EXAMPLES = {
    "site": "Мороз и солнце, день чудесный!\nЕщё ты дремлешь, друг прелестный.",
    "bilingual": "A quiet morning by the river.\nТихое утро у реки.",
    "pages": "# Колебания маятника\nПри малых отклонениях маятник совершает гармонические колебания.\n\nПериод можно найти по формуле $T = 2\\pi\\sqrt{l/g}$.\n$\\omega = \\sqrt{g/l}$",
}
MODEL_HINTS = {
    "site": "Одна строка исходного текста — один результат. Для целой страницы выберите Pages.",
    "bilingual": "Русские и английские строки. Веса для некоммерческих исследований.",
    "pages": "Строка с # выравнивается по центру. Формулы записываются в $…$.",
}


class App:
    def __init__(self, root, *, backend="auto", gpu_index=None, startup_notice=""):
        self.root = root
        self.backend = backend
        self.gpu_index = gpu_index
        self.startup_notice = startup_notice
        self.next_backend = tk.StringVar(value=preferred_backend())
        self.events = queue.Queue()
        self.jobs = queue.Queue()
        self.cancel_event = threading.Event()
        self.engine = None
        self.busy = True
        self.saving = False
        self.result = None
        self.index = 0
        self.profile_file = RUNTIME / "plotter-settings.json"
        self.plotter_settings = load_settings(self.profile_file)
        self.document = None
        self.reference = None
        self.preset = None
        self.digit_project = None
        self.model = tk.StringVar(value=next(name for name, mode in MODES.items() if mode == "pages"))
        self.adapter = tk.StringVar(value="Проверка устройства…")
        self.status = tk.StringVar(value="Инициализация PyTorch…")
        self.hint = tk.StringVar()
        self.reference_name = tk.StringVar(value="Демонстрационный образец Scrawler")
        self.ref_text = tk.StringVar()
        self.attempts = tk.StringVar(value="2")
        self.seed = tk.StringVar(value="0")
        self.wrap = tk.StringVar(value=str(DEFAULT_WRAP))
        self.per_page = tk.StringVar(value=str(ROW_COUNT))
        self.letter_height = tk.StringVar(value="4.0")
        self.letter_width = tk.StringVar(value=str(DEFAULT_LETTER_WIDTH))
        self.diagram_width = tk.StringVar(value="135")
        self.clean_specks = tk.BooleanVar(value=True)
        self.counter = tk.StringVar(value="—")
        self.details = tk.StringVar(value="Результат появится здесь после генерации.")

        root.title("Scrawler Desktop")
        root.configure(background=BG)
        root.geometry("1180x800")
        root.minsize(950, 660)
        self.style()
        self.build()
        self.mode_changed()
        self.text.focus_set()
        self.update_controls()
        self.root.after(75, self.poll)
        threading.Thread(target=self.worker, daemon=True).start()

    @property
    def mode(self):
        return MODES[self.model.get()]

    def style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background=BG, foreground=INK, font=("Segoe UI", 10))
        style.configure("Title.TLabel", font=("Georgia", 31), foreground=INK)
        style.configure("Section.TLabel", font=("Georgia", 17))
        style.configure("Muted.TLabel", foreground=MUTED)
        style.configure("Hardware.TLabel", foreground=ACCENT, font=("Segoe UI", 10, "bold"))
        style.configure("TButton", padding=(12, 7), background=PAPER, foreground=INK, bordercolor=RULE, lightcolor=PAPER, darkcolor=PAPER)
        style.map("TButton", background=[("active", "#eae0d4")])
        style.configure("Compact.TButton", padding=(5, 5))
        style.configure("Preset.TButton", padding=(6, 7))
        style.configure("ActivePreset.TButton", padding=(6, 7), background="#f3e5d8", bordercolor=ACCENT, foreground=ACCENT)
        style.configure("Run.TButton", padding=(15, 9), background=ACCENT, foreground="white", bordercolor=ACCENT, lightcolor=ACCENT, darkcolor=ACCENT)
        style.map("Run.TButton", background=[("disabled", "#d7c8bb"), ("active", "#633522")], foreground=[("disabled", INK)])
        style.configure("TCombobox", padding=6, fieldbackground=PAPER, background=PAPER, bordercolor=RULE)
        style.map("TCombobox", fieldbackground=[("readonly", PAPER)], selectbackground=[("readonly", PAPER)], selectforeground=[("readonly", INK)])
        style.configure("TSpinbox", padding=4, fieldbackground=PAPER, bordercolor=RULE)
        style.configure("TEntry", padding=5, fieldbackground=PAPER, bordercolor=RULE)
        style.configure("Horizontal.TProgressbar", troughcolor="#e6ddd2", background=ACCENT, bordercolor=RULE, lightcolor=ACCENT, darkcolor=ACCENT)

    def build(self):
        window = ttk.Frame(self.root, padding=(24, 14, 24, 12))
        window.pack(fill="both", expand=True)
        head = ttk.Frame(window)
        head.pack(fill="x", pady=(0, 15))
        ttk.Label(head, text="Scrawler Desktop", style="Title.TLabel").pack(side="left")
        self.paper_button = ttk.Button(head, command=self.paper_dialog)
        self.paper_button.pack(side="left", padx=(18, 0))
        self.paper_label()
        hardware = ttk.Frame(head)
        hardware.pack(side="right")
        device_menu = ttk.Menubutton(hardware, text="Устройство")
        menu = tk.Menu(device_menu, tearoff=False)
        device_menu.configure(menu=menu)
        available = installed_backends()
        for backend, label in BACKENDS.items():
            menu.add_radiobutton(label=label, variable=self.next_backend, value=backend,
                                 state="normal" if backend in ("auto", "cpu") or backend in available else "disabled",
                                 command=self.save_backend)
        device_menu.pack(side="right", padx=(8, 0))
        ttk.Label(hardware, textvariable=self.adapter, style="Hardware.TLabel", wraplength=225,
                  justify="right").pack(side="right")
        ttk.Separator(window).pack(fill="x")

        foot = ttk.Frame(window)
        foot.pack(side="bottom", fill="x", pady=(11, 0))
        self.progress = ttk.Progressbar(foot, length=112, maximum=1)
        self.progress.pack(side="right")
        ttk.Label(foot, textvariable=self.status).pack(side="left", fill="x", expand=True)

        body = ttk.Frame(window)
        body.pack(fill="both", expand=True, pady=(14, 0))
        body.columnconfigure(0, weight=2, minsize=360, uniform="workspace")
        body.columnconfigure(1, weight=3, minsize=475, uniform="workspace")
        body.rowconfigure(0, weight=1)
        controls = ttk.Frame(body, padding=(0, 0, 17, 0))
        controls.grid(row=0, column=0, sticky="nsew")
        view = ttk.Frame(body)
        view.grid(row=0, column=1, sticky="nsew")

        ttk.Label(controls, text="Модель", style="Section.TLabel").pack(anchor="w")
        model = ttk.Combobox(controls, textvariable=self.model, values=list(MODES), state="readonly")
        model.pack(fill="x", pady=(6, 0))
        model.bind("<<ComboboxSelected>>", self.mode_changed)
        ttk.Label(controls, textvariable=self.hint, style="Muted.TLabel", wraplength=345).pack(anchor="w", pady=(4, 9))

        edit_head = ttk.Frame(controls)
        edit_head.pack(fill="x", pady=(0, 5))
        self.open_file = ttk.Button(edit_head, text="Открыть MD…", command=self.open_document)
        self.open_file.pack(side="left")
        self.example = ttk.Button(edit_head, text="Пример", command=self.insert_example)
        self.example.pack(side="right")
        self.page_examples = tk.Menu(edit_head, tearoff=False)
        self.page_examples.add_command(label="Текст и формулы", command=lambda: self.replace_text("1.0", "end-1c", EXAMPLES["pages"]))
        self.page_examples.add_command(label="Ступенчатый график", command=self.graph_example)
        ttk.Button(edit_head, text="Вставить текст", command=self.paste_text).pack(side="right", padx=(0, 6))
        editing = ttk.Frame(controls)
        editing.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(editing)
        scroll.pack(side="right", fill="y")
        self.text = tk.Text(editing, wrap="word", bd=0, height=2, padx=10, pady=8, undo=True, background=PAPER,
                            foreground=INK, insertbackground=INK, font=("Segoe UI", 11), highlightthickness=1,
                            highlightbackground=RULE, highlightcolor=ACCENT, yscrollcommand=scroll.set)
        self.text.pack(side="left", fill="both", expand=True)
        scroll.configure(command=self.text.yview)
        self.text.bind("<<Paste>>", self.paste_text)
        self.text.bind("<Control-KeyPress>", self.editor_shortcut)
        self.editor_menu = tk.Menu(self.text, tearoff=False)
        self.editor_menu.add_command(label="Вырезать", command=lambda: self.text.event_generate("<<Cut>>"))
        self.editor_menu.add_command(label="Копировать", command=lambda: self.text.event_generate("<<Copy>>"))
        self.editor_menu.add_command(label="Вставить", command=self.paste_text)
        self.editor_menu.add_separator()
        self.editor_menu.add_command(label="Выделить всё", command=self.select_text)
        self.text.bind("<Button-3>", self.show_editor_menu)

        ref_head = ttk.Frame(controls)
        ref_head.pack(fill="x", pady=(10, 4))
        ttk.Label(ref_head, text="Почерк", style="Section.TLabel").pack(side="left")
        self.digits_button = ttk.Menubutton(ref_head, text="Цифры шкалы")
        digit_menu = tk.Menu(self.digits_button, tearoff=False)
        digit_menu.add_command(label="Из проекта HandWrite…", command=self.choose_digit_project)
        digit_menu.add_command(label="Из модели", command=lambda: self.set_digit_project(None))
        self.digits_button.configure(menu=digit_menu)
        ttk.Label(controls, textvariable=self.reference_name, style="Muted.TLabel", wraplength=345).pack(anchor="w")
        reference = ttk.Frame(controls)
        reference.pack(fill="x", pady=(4, 3))
        ttk.Button(reference, text="Каталог…", width=9, command=self.choose_preset).pack(side="left")
        ttk.Button(reference, text="Открыть образец…", command=self.choose_ref).pack(side="left", padx=(6, 0))
        ttk.Button(reference, text="Демо", width=5, command=self.reset_ref).pack(side="left", padx=(6, 0))
        self.ref_label = ttk.Label(controls, text="Текст образца (необязательно)", style="Muted.TLabel")
        self.ref_entry = ttk.Entry(controls, textvariable=self.ref_text, state="disabled")

        options = ttk.Frame(controls)
        options.pack(fill="x", pady=(8, 0))
        self.options = options
        self.spin(options, "Seed", self.seed, 0, 4294967295).pack(side="left", padx=(0, 9))
        self.line_options = self.spin(options, "Варианты", self.attempts, 1, 6)
        self.page_options = ttk.Frame(options)
        self.spin(self.page_options, "Перенос", self.wrap, 16, 100, width=5).pack(side="left", padx=(0, 8))
        self.spin(self.page_options, "Строк/лист", self.per_page, 1, ROW_COUNT, width=5).pack(side="left")
        self.spin(self.page_options, "Схема ≤ мм", self.diagram_width, 10, 250, width=6).pack(side="left", padx=(8, 0))
        self.page_format = ttk.Frame(controls)
        self.spin(self.page_format, "Высота, мм", self.letter_height, 0.8, 12, increment=0.2, width=5).pack(side="left", padx=(0, 5))
        self.spin(self.page_format, "Ширина, %", self.letter_width, 35, 200, increment=5, width=5).pack(side="left", padx=(0, 5))
        ttk.Button(self.page_format, text="По центру", width=10, style="Compact.TButton", command=self.center_text).pack(side="left", anchor="s", padx=(0, 5))
        ttk.Checkbutton(self.page_format, text="Фильтр точек", variable=self.clean_specks).pack(side="left", anchor="s", pady=(0, 6))
        actions = ttk.Frame(controls)
        actions.pack(fill="x", pady=(9, 0))
        self.actions = actions
        self.run = ttk.Button(actions, text="Сгенерировать  ·  Ctrl+Enter", style="Run.TButton", command=self.generate)
        self.run.pack(side="left", fill="x", expand=True)
        self.stop = ttk.Button(actions, text="Отменить", command=self.cancel)
        self.stop.pack(side="left", padx=(8, 0))

        bar = ttk.Frame(view)
        bar.pack(fill="x", pady=(0, 8))
        ttk.Label(bar, text="Предпросмотр", style="Section.TLabel").pack(side="left")
        self.export = ttk.Button(bar, text="Сохранить…", command=self.export_preview)
        self.export.pack(side="right")
        self.plotter = ttk.Button(bar, text="Плоттер…", command=self.open_plotter)
        self.plotter.pack(side="right", padx=(0, 8))
        self.preview = tk.Canvas(view, bg="#e6dfd4", highlightthickness=1, highlightbackground=RULE)
        self.preview.pack(fill="both", expand=True)
        self.preview.bind("<Configure>", self.draw)
        nav = ttk.Frame(view)
        nav.pack(fill="x", pady=(7, 0))
        self.prev = ttk.Button(nav, text="←", width=3, command=lambda: self.navigate(-1))
        self.prev.pack(side="left")
        ttk.Label(nav, textvariable=self.counter, width=16, anchor="center").pack(side="left")
        self.next = ttk.Button(nav, text="→", width=3, command=lambda: self.navigate(1))
        self.next.pack(side="left")
        ttk.Label(view, textvariable=self.details, style="Muted.TLabel", wraplength=460).pack(anchor="w", pady=(4, 0))
        self.root.bind("<Control-Return>", lambda _: self.generate())

    @staticmethod
    def spin(parent, label, variable, low, high, *, increment=1, width=9):
        field = ttk.Frame(parent)
        ttk.Label(field, text=label).pack(anchor="w")
        ttk.Spinbox(field, textvariable=variable, from_=low, to=high, width=width, increment=increment).pack(anchor="w")
        return field

    def mode_changed(self, _event=None):
        self.hint.set(MODEL_HINTS[self.mode])
        self.line_options.pack_forget()
        self.page_options.pack_forget()
        self.page_format.pack_forget()
        self.digits_button.pack_forget()
        self.ref_label.pack_forget()
        self.ref_entry.pack_forget()
        (self.page_options if self.mode == "pages" else self.line_options).pack(side="left")
        if self.mode == "pages":
            self.page_format.pack(fill="x", pady=(6, 0), before=self.actions)
            self.digits_button.pack(side="right")
        else:
            self.ref_label.pack(anchor="w", pady=(3, 0), before=self.options)
            self.ref_entry.pack(fill="x", before=self.options)
        self.update_reference()

    def update_reference(self):
        self.ref_entry.configure(state="normal" if self.reference and self.mode != "pages" else "disabled")

    def paper_label(self):
        width, height, _ = self.layout_paper()
        label = f"Лист {width:g} × {height:g} мм…"
        self.paper_button.configure(text=label)

    def paper_dialog(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("Формат страницы")
        dialog.transient(self.root)
        box = ttk.Frame(dialog, padding=14)
        box.pack()
        p = self.plotter_settings
        sizes = dict(p["paperSizes"])
        selected = tk.StringVar(dialog, value=p["paperFormat"])
        format_choice = ttk.Combobox(box, textvariable=selected, state="readonly", width=30)
        format_choice.configure(values=(PAPER_PLOTTER, *PAPER_FORMATS, *sizes, PAPER_CUSTOM))
        format_choice.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        values = {}
        entries = []
        for i, (key, title) in enumerate((("width", "Ширина, мм"), ("height", "Высота, мм"), ("margin", "Поля, мм")), 1):
            ttk.Label(box, text=title).grid(row=i, column=0, sticky="w")
            values[key] = tk.StringVar(dialog)
            entry = ttk.Entry(box, width=9, textvariable=values[key])
            entry.grid(row=i, column=1)
            entries.append(entry)
        ttk.Label(box, text="В Pages размер и поля применяются при следующей генерации.", wraplength=275,
                  style="Muted.TLabel").grid(row=4, column=0, columnspan=2, sticky="w", pady=(8, 0))

        def set_format(_event=None):
            choice = selected.get()
            dimensions = {**PAPER_FORMATS, **sizes, PAPER_PLOTTER: self.plotter_paper()}.get(choice, self.layout_paper())
            if choice == p["paperFormat"]:
                dimensions = self.layout_paper()
            for key, entry, dimension in zip(values, entries, dimensions):
                values[key].set(f"{dimension:g}")
                fixed = choice not in (PAPER_PLOTTER, PAPER_CUSTOM) and key != "margin"
                entry.state(["readonly" if fixed else "!readonly"])

        def dimensions_from_entries():
            try:
                dimensions = tuple(float(value.get().replace(",", ".")) for value in values.values())
            except ValueError as exc:
                raise ValueError("Укажите ширину, высоту и поля в миллиметрах.") from exc
            return checked_paper_size(*dimensions)

        def save_size():
            try:
                dimensions = dimensions_from_entries()
                name = simpledialog.askstring("Сохранить размер", "Название формата", parent=dialog)
                if name is None:
                    return
                name = checked_name(name)
                if name in (PAPER_PLOTTER, PAPER_CUSTOM, *PAPER_FORMATS, *sizes):
                    raise ValueError("Формат с таким названием уже есть.")
                sizes[name] = dimensions
                format_choice.configure(values=(PAPER_PLOTTER, *PAPER_FORMATS, *sizes, PAPER_CUSTOM))
                selected.set(name)
                set_format()
            except ValueError as exc:
                messagebox.showerror("Бумага", str(exc), parent=dialog)

        def apply():
            try:
                choice = selected.get()
                w, h, m = dimensions_from_entries()
                layout = None if choice == PAPER_PLOTTER else (w, h, m)
                updated = dict(p, paperFormat=choice, paperLayout=layout, paperSizes=sizes, margin=f"{m:g}")
                if (w, h) != self.plotter_paper()[:2]:
                    machine = p["machines"].get(p["activeMachine"], KOBRA_PROFILE)
                    x = max(0, (machine["areaWidth"] - w) / 2)
                    y = max(0, (machine["areaHeight"] - h) / 2)
                    updated.update(width=f"{w:g}", height=f"{h:g}", offsetX=f"{x:g}", offsetY=f"{y:g}", rotation=0)
                write_json(self.profile_file, updated)
                p.update(updated)
                self.paper_label()
                dialog.destroy()
                self.status.set("Формат страницы выбран. Нажмите «Сгенерировать» для новой вёрстки.")
            except (OSError, ValueError) as exc:
                messagebox.showerror("Бумага", str(exc), parent=dialog)

        set_format()
        format_choice.bind("<<ComboboxSelected>>", set_format)
        ttk.Button(box, text="Сохранить размер…", command=save_size).grid(row=5, column=0, padx=(0, 8), pady=(9, 0))
        ttk.Button(box, text="Применить", command=apply).grid(row=5, column=1, pady=(9, 0))
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        dialog.grab_set()

    def layout_paper(self):
        return self.plotter_settings["paperLayout"] or self.plotter_paper()

    def plotter_paper(self):
        p = self.plotter_settings
        margin = float(str(p["margin"]).replace(",", "."))
        width, height = (float(str(p[k]).replace(",", ".")) for k in ("width", "height"))
        if int(p.get("rotation", 0)) in (90, 270):
            width, height = height, width
        return width, height, margin

    def insert_example(self):
        if self.mode == "pages":
            self.page_examples.tk_popup(self.example.winfo_rootx(), self.example.winfo_rooty() + self.example.winfo_height())
            return
        self.replace_text("1.0", "end-1c", EXAMPLES[self.mode])

    def graph_example(self):
        path = Path(__file__).with_name("examples") / "step-graph.txt"
        self.replace_text("1.0", "end-1c", path.read_text(encoding="utf-8").strip())

    def editor_shortcut(self, event):
        # Windows keycodes are independent of the active Latin or Cyrillic layout.
        if event.state & 0x20008:
            return None
        if event.keycode == 86:
            return self.paste_text()
        if event.keycode == 65:
            self.select_text()
            return "break"
        if event.keycode in (67, 88):
            self.text.event_generate("<<Copy>>" if event.keycode == 67 else "<<Cut>>")
            return "break"
        return None

    def select_text(self):
        self.text.focus_set()
        self.text.tag_add("sel", "1.0", "end-1c")

    def center_text(self):
        selection = self.text.tag_ranges("sel")
        first = selection[0] if selection else "insert"
        last = f"{selection[1]} -1c" if selection else "insert"
        start, end = self.text.index(f"{first} linestart"), self.text.index(f"{last} lineend")
        lines = self.text.get(start, end).split("\n")
        nonempty = [line.strip() for line in lines if line.strip()]
        if not nonempty:
            self.text.focus_set()
            return
        remove = all(line.startswith("# ") for line in nonempty)
        for i, line in enumerate(lines):
            content = line.lstrip()
            if content:
                indent = line[:len(line) - len(content)]
                lines[i] = indent + ("" if remove else "# ") + content.removeprefix("# ")
        self.replace_text(start, end, "\n".join(lines))
        if selection:
            self.text.tag_add("sel", start, "insert")

    def show_editor_menu(self, event):
        try:
            self.editor_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.editor_menu.grab_release()

    def paste_text(self, _event=None):
        try:
            pasted = self.text.clipboard_get()
        except tk.TclError:
            messagebox.showinfo("Вставка текста", "В буфере обмена нет текста.", parent=self.root)
            return "break"
        pasted = pasted.replace("\r\n", "\n").replace("\r", "\n").replace("\u2028", "\n").replace("\u2029", "\n\n")
        if pasted:
            cursor = self.text.index("insert")
            start, end = self.text.tag_ranges("sel") or (cursor, cursor)
            self.replace_text(start, end, pasted)
        return "break"

    def replace_text(self, start, end, text):
        self.text.focus_set()
        self.text.edit_separator()
        self.text.mark_set("insert", start)
        self.text.replace(start, end, text)
        self.text.tag_remove("sel", "1.0", "end")
        self.text.edit_separator()
        self.text.see("insert")

    def open_document(self):
        name = filedialog.askopenfilename(parent=self.root, title="Открыть рукопись",
                                          filetypes=[("Markdown и текст", "*.md *.markdown *.txt")])
        if not name:
            return
        path = Path(name)
        try:
            raw = path.read_text(encoding="utf-8-sig") if path.suffix.lower() == ".txt" else read_markdown(path)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Открыть рукопись", str(exc), parent=self.root)
            return
        self.document = path
        self.model.set(next(label for label, value in MODES.items() if value == "pages"))
        self.mode_changed()
        self.replace_text("1.0", "end-1c", raw)
        self.root.title(f"{path.name} · Scrawler Desktop")
        self.result, self.index = None, 0
        self.refresh()
        self.status.set("Файл открыт. Выберите размер письма и нажмите «Сгенерировать».")

    def choose_ref(self):
        filename = filedialog.askopenfilename(parent=self.root, title="Строка-образец", filetypes=[("Штрихи Scrawler", "*.npy *.json")])
        if filename:
            self.reference = Path(filename)
            self.preset = None
            self.reference_name.set(self.reference.name)
            self.ref_text.set("")
            self.update_reference()

    def choose_digit_project(self):
        filename = filedialog.askopenfilename(parent=self.root, title="Цифры шкалы из проекта HandWrite",
                                              filetypes=[("Экспорт проекта HandWrite", "*.json")])
        if filename:
            self.set_digit_project(Path(filename))

    def set_digit_project(self, path):
        self.digit_project = path
        self.digits_button.configure(text="Цифры из HandWrite" if path else "Цифры шкалы")

    def reset_ref(self):
        self.reference = None
        self.preset = None
        self.reference_name.set("Демонстрационный образец Scrawler")
        self.ref_text.set("")
        self.update_reference()

    def choose_preset(self):
        try:
            catalog = load_catalog(PRESET_DIR)
        except (OSError, ValueError) as exc:
            messagebox.showinfo("Почерки Synthink", f"Каталог недоступен. Восстановите его командой "
                                f"python setup.py --catalog-only.\n\n{exc}", parent=self.root)
            return

        def select(number):
            preset = catalog.get(number)
            self.reference = None
            self.preset = number
            self.ref_text.set("")
            self.reference_name.set(f"Synthink · {preset.title} · {preset.kind}")
            self.update_reference()

        open_gallery(self.root, catalog.presets, self.preset, select)

    def save_backend(self):
        backend = self.next_backend.get()
        try:
            write_json(PREFERENCE, backend)
        except OSError as exc:
            self.next_backend.set(preferred_backend())
            messagebox.showerror("Устройство", str(exc), parent=self.root)
            return
        messagebox.showinfo("Устройство", f"При следующем запуске: {BACKENDS[backend]}.", parent=self.root)

    def worker(self):
        try:
            self.engine = Engine(backend=self.backend, gpu_index=self.gpu_index)
            self.events.put(("ready", self.engine.adapter))
        except (Exception, SystemExit) as exc:
            self.events.put(("startup_error", str(exc)))
            return
        while True:
            self.run_job(self.jobs.get())

    def generate(self):
        if self.busy or self.saving or self.engine is None:
            return
        try:
            pages = self.mode == "pages"
            options = (dict(wrap=int(self.wrap.get()), lines_per_page=int(self.per_page.get()),
                            document=self.document, paper_mm=self.layout_paper(),
                            letter_height=float(self.letter_height.get().replace(",", ".")),
                            letter_width=int(self.letter_width.get()), clean_specks=self.clean_specks.get(),
                            diagram_width=float(self.diagram_width.get().replace(",", ".")), digit_project=self.digit_project)
                       if pages else dict(attempts=int(self.attempts.get())))
            job = Job(self.mode, self.text.get("1.0", "end-1c"), seed=int(self.seed.get()),
                      reference=self.reference, reference_text=self.ref_text.get(), preset=self.preset, **options)
        except ValueError:
            messagebox.showerror("Настройки", "Проверьте числовые поля генерации.", parent=self.root)
            return
        self.previous_result, self.previous_index = self.result, self.index
        self.result, self.index = None, 0
        self.busy = True
        self.cancel_event.clear()
        self.status.set("Запуск генерации…")
        self.refresh()
        self.jobs.put(job)

    def run_job(self, job):
        try:
            result = self.engine.generate(job, lambda *event: self.events.put(("progress", event)), self.cancel_event.is_set,
                                          lambda sheet, mode: self.events.put(("preview", (sheet, mode))))
            self.events.put(("result", result))
        except Cancelled:
            self.events.put(("cancelled", None))
        except (Exception, SystemExit) as exc:
            self.events.put(("error", str(exc)))

    def cancel(self):
        if self.busy and self.engine:
            self.cancel_event.set()
            self.status.set("Отменяю генерацию…")
            self.update_controls()

    def poll(self):
        try:
            while True:
                event, data = self.events.get_nowait()
                self.handle(event, data)
        except queue.Empty:
            pass
        self.root.after(75, self.poll)

    def handle(self, event, data):
        if event == "progress":
            if not self.cancel_event.is_set():
                status, done, total = data
                self.status.set(status)
                self.progress.configure(maximum=max(total, 1), value=done)
            return
        if event == "preview":
            sheet, mode = data
            if self.result is None:
                self.result = Result(mode, [], 0)
            self.result.sheets.append(sheet)
            self.refresh()
            return
        if event in {"saved", "save_error"}:
            self.saving = False
        else:
            self.busy = False
        if event == "ready":
            self.adapter.set(data)
            self.status.set(self.startup_notice or "Можно генерировать")
        elif event == "startup_error":
            self.adapter.set("Устройство недоступно")
            self.status.set("Ошибка запуска PyTorch")
            messagebox.showerror("Scrawler Desktop", data, parent=self.root)
        elif event == "result":
            self.result = data
            self.progress.configure(maximum=1, value=1)
            self.status.set(f"Готово за {data.seconds:.2f} с")
        elif event in {"error", "cancelled"}:
            self.result, self.index = self.previous_result, self.previous_index
            self.progress.configure(maximum=1, value=0)
            self.status.set("Генерация отменена" if event == "cancelled" else "Ошибка генерации")
            if data:
                messagebox.showerror("Scrawler Desktop", data, parent=self.root)
        elif event == "saved":
            self.status.set(f"Сохранено · {data}")
        elif event == "save_error":
            self.status.set("Ошибка сохранения")
            messagebox.showerror("Scrawler Desktop", data, parent=self.root)
        self.refresh()

    def update_controls(self):
        enabled = self.engine is not None and not self.busy and not self.saving
        self.run.state(["!disabled" if enabled else "disabled"])
        self.open_file.state(["disabled" if self.saving or (self.busy and self.engine) else "!disabled"])
        cancellable = self.busy and self.engine and hasattr(self, "previous_result") and not self.cancel_event.is_set()
        self.stop.state(["!disabled" if cancellable else "disabled"])
        count = len(self.result.sheets) if self.result else 0
        self.prev.state(["!disabled" if self.index > 0 else "disabled"])
        self.next.state(["!disabled" if self.index + 1 < count else "disabled"])
        export_state = "!disabled" if count and not self.busy and not self.saving else "disabled"
        self.export.state([export_state])
        self.plotter.state([export_state])

    def navigate(self, delta):
        if self.result and 0 <= self.index + delta < len(self.result.sheets):
            self.index += delta
            self.refresh()

    def refresh(self):
        self.update_controls()
        if self.result and self.result.sheets:
            kind = "Лист" if self.result.model == "pages" else "Строка"
            self.counter.set(f"{kind} {self.index + 1} / {len(self.result.sheets)}")
            self.details.set("  ".join(filter(None, (self.result.sheets[self.index].caption, self.result.notes))))
        else:
            self.counter.set("—")
            self.details.set("Результат появится здесь после генерации.")
        self.draw()

    def draw(self, _event=None):
        canvas = self.preview
        canvas.delete("all")
        w, h = canvas.winfo_width(), canvas.winfo_height()
        if not self.result or not self.result.sheets:
            canvas.create_rectangle(w / 2 - 33, h / 2 - 75, w / 2 + 33, h / 2 + 13, fill=PAPER, outline="#cbbdaf", width=1)
            for dy in (-48, -36, -24, -12):
                canvas.create_line(w / 2 - 21, h / 2 + dy, w / 2 + 21, h / 2 + dy, fill=RULE)
            canvas.create_text(w / 2, h / 2 + 44, text="Здесь появится рукопись", fill=MUTED, font=("Georgia", 14))
            return
        sheet = self.result.sheets[self.index]
        scale = max(0.01, min((w - 35) / sheet.width, (h - 35) / sheet.height))
        x0, y0 = (w - sheet.width * scale) / 2, (h - sheet.height * scale) / 2
        x1, y1 = w - x0, h - y0
        canvas.create_rectangle(x0 + 3, y0 + 4, x1 + 3, y1 + 4, fill="#cfc4b7", width=0)
        canvas.create_rectangle(x0, y0, x1, y1, fill=PAPER, outline=RULE)
        for y in sheet.ruling:
            row = y0 + y * scale
            canvas.create_line(x0 + 1, row, x1 - 1, row, fill="#e6ded2")
        pen = max(0.65, scale * PAGE_PEN * 150 / 72) if self.result.model == "pages" else max(1.1, scale * 2.2)
        for index, stroke in enumerate(sheet.strokes):
            color = PENCIL_COLOR if index in sheet.pencil else INK
            coords = [point for x, y in stroke for point in (x0 + x * scale, y0 + y * scale)]
            if len(coords) == 2:
                x, y = coords
                canvas.create_oval(x - pen / 2, y - pen / 2, x + pen / 2, y + pen / 2, fill=color, width=0)
            elif coords:
                canvas.create_line(*coords, width=pen, fill=color, capstyle="round", joinstyle="round")

    def export_preview(self):
        if not self.result or self.busy or self.saving:
            return
        filename = filedialog.asksaveasfilename(parent=self.root, title="Сохранить рукопись", defaultextension=".svg",
                                                filetypes=[("SVG", "*.svg"), ("PDF", "*.pdf"), ("PNG", "*.png")])
        if filename:
            self.status.set("Сохранение…")
            self.saving = True
            self.update_controls()
            threading.Thread(target=self.save_job, args=(self.result, self.index, Path(filename)), daemon=True).start()

    def open_plotter(self):
        if self.result and self.result.sheets and not self.busy and not self.saving:
            dialog = PlotterWindow(self.root, self.result, self.index, self.plotter_settings,
                                   profile_file=self.profile_file, document=self.document)
            self.root.wait_window(dialog)
            self.paper_label()

    def save_job(self, result, index, path):
        try:
            save(result, index, path)
            self.events.put(("saved", path.name))
        except Exception as exc:
            self.events.put(("save_error", str(exc)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    backend_arguments(parser)
    parser.add_argument("--startup-notice", default="", help=argparse.SUPPRESS)
    args = parser.parse_args()
    root = tk.Tk()
    app = App(root, backend=args.backend or "auto", gpu_index=args.gpu_index, startup_notice=args.startup_notice)
    root.mainloop()
