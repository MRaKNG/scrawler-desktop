"""Browse the published trajectories as offline thumbnails in the desktop window."""

import tkinter as tk
from tkinter import ttk


def thumbnail(strokes, master, active):
    from PIL import Image, ImageDraw, ImageTk

    oversample = 3
    width, height = 212, 52
    image = Image.new("RGB", (width * oversample, height * oversample), "#fffdf8")
    draw = ImageDraw.Draw(image)
    xs, ys = zip(*(point for stroke in strokes for point in stroke))
    low_x, low_y = min(xs), min(ys)
    sx, sy = max(xs) - low_x, max(ys) - low_y
    scale = min((width - 16) / max(sx, .001), (height - 10) / max(sy, .001))
    dx, dy = (width - sx * scale) / 2, (height - sy * scale) / 2
    color = "#78442e" if active else "#292722"
    for stroke in strokes:
        points = [(((x - low_x) * scale + dx) * oversample, ((y - low_y) * scale + dy) * oversample) for x, y in stroke]
        if len(points) > 1:
            draw.line(points, fill=color, width=4, joint="curve")
        elif points:
            x, y = points[0]
            draw.ellipse((x - 2, y - 2, x + 2, y + 2), fill=color)
    return ImageTk.PhotoImage(image.resize((width, height), Image.Resampling.LANCZOS), master=master)


def open_gallery(parent, presets, selected, choose):
    window = tk.Toplevel(parent)
    window.title("Почерки Synthink")
    window.transient(parent)
    window.resizable(False, False)
    body = ttk.Frame(window, padding=(18, 14, 18, 12))
    body.pack()
    ttk.Label(body, text="Почерки Synthink", style="Section.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")
    ttk.Label(body, text="Выберите строку-образец для генерации.", style="Muted.TLabel").grid(
        row=1, column=0, columnspan=3, sticky="w", pady=(4, 9))

    def select(number):
        choose(number)
        window.destroy()

    buttons = []
    for index, preset in enumerate(presets):
        active = preset.number == selected
        photo = thumbnail(preset.strokes, window, active)
        card = ttk.Button(body, text=f"{preset.title} · {preset.kind}\n{preset.source}", image=photo, compound="top",
                          style="ActivePreset.TButton" if active else "Preset.TButton",
                          command=lambda number=preset.number: select(number))
        card.image = photo
        card.grid(row=2 + index // 3, column=index % 3, sticky="nsew", padx=4, pady=4)
        buttons.append(card)

    footer = 2 + (len(presets) + 2) // 3
    ttk.Button(body, text="Закрыть", command=window.destroy).grid(row=footer, column=2, sticky="e", pady=(8, 0))
    window.bind("<Escape>", lambda _: window.destroy())
    window.update_idletasks()
    x = max(0, parent.winfo_rootx() + (parent.winfo_width() - window.winfo_reqwidth()) // 2)
    y = max(0, parent.winfo_rooty() + (parent.winfo_height() - window.winfo_reqheight()) // 2)
    window.geometry(f"+{x}+{y}")
    window.grab_set()
    buttons[next((i for i, preset in enumerate(presets) if preset.number == selected), 0)].focus_set()
