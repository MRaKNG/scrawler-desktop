"""Local paper formats and portable plotter profiles."""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from plotter import DEFAULTS, KOBRA_PROFILE, MOTION_FIELDS, checked_motion, paper_checked


PAPER_PLOTTER = "Текущий лист плоттера"
PAPER_CUSTOM = "Свой размер"
PAPER_FORMATS = {
    "A3": (297, 420, 12.7), "A4": (210, 297, 12.7), "A5": (148, 210, 5),
    "A6": (105, 148, 5), "B5 (ISO)": (176, 250, 5), "Letter": (215.9, 279.4, 12.7),
    "110 × 150 мм": (110, 150, 5), "210 × 260 мм": (210, 260, 5),
}
MACHINE_FIELDS = ("areaWidth", "areaHeight", "maxZ", "mode")
OPTIONAL_MOTION = ("tipX", "tipY", "pencilX", "pencilY", "pencilDown")
BUILTIN_MACHINE = KOBRA_PROFILE["name"]


def checked_name(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 60 or not value.strip().isprintable():
        raise ValueError("Введите название длиной от 1 до 60 печатных символов.")
    return value.strip()


def checked_paper_size(width, height, margin):
    if any(type(value) not in (int, float) for value in (width, height, margin)):
        raise ValueError("Ширина, высота и поля должны быть числами.")
    paper_checked(width, height, 0, 0)
    if not 0 <= margin < min(width, height) / 2:
        raise ValueError("Поля должны оставлять место для письма.")
    return width, height, margin


def checked_machine(data):
    required = {"name", *MACHINE_FIELDS, *(set(MOTION_FIELDS) - set(OPTIONAL_MOTION))}
    if not isinstance(data, dict):
        raise ValueError("Профиль должен быть объектом JSON.")
    missing = required - data.keys()
    unknown = data.keys() - required - set(OPTIONAL_MOTION)
    if missing:
        raise ValueError("Отсутствуют поля профиля: " + ", ".join(sorted(missing)))
    if unknown:
        raise ValueError("Неизвестные поля профиля: " + ", ".join(sorted(unknown)))
    machine = {**dict.fromkeys(OPTIONAL_MOTION, 0), "pencilDown": data["penDown"], **data}
    machine["name"] = checked_name(machine["name"])
    for key in (*MACHINE_FIELDS[:3], *MOTION_FIELDS):
        if type(machine[key]) not in (int, float):
            raise ValueError(f"Поле «{key}» должно быть числом JSON.")
    checked_motion(machine, machine)
    return machine


def read_machine(path):
    with path.open(encoding="utf-8-sig") as file:
        raw = file.read(32769)
    if len(raw) > 32768:
        raise ValueError("Файл профиля слишком большой.")
    return checked_machine(json.loads(raw))


def load_settings(path):
    settings = {**DEFAULTS, "machines": {}, "activeMachine": BUILTIN_MACHINE, "motionByMachine": {},
                "paperSizes": {}, "paperFormat": PAPER_PLOTTER, "paperLayout": None}
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return settings
    if not isinstance(saved, dict):
        return settings
    for key in (*DEFAULTS, "bridge"):
        value = saved.get(key)
        if type(value) in (str, int, float):
            settings[key] = str(value)
    try:
        checked_paper_size(*(float(str(settings[key]).replace(",", ".")) for key in ("width", "height", "margin")))
    except (ValueError, OverflowError):
        settings.update({key: DEFAULTS[key] for key in ("width", "height", "margin")})
    rotation = saved.get("rotation")
    settings["rotation"] = int(rotation) if rotation in (0, 90, 180, 270) else 0
    settings["fit"] = saved.get("fit") is True
    machines = saved.get("machines")
    if isinstance(machines, dict):
        for data in machines.values():
            try:
                machine = checked_machine(data)
            except ValueError:
                continue
            if machine["name"] != BUILTIN_MACHINE:
                settings["machines"][machine["name"]] = machine
    available = {BUILTIN_MACHINE: KOBRA_PROFILE, **settings["machines"]}
    name = saved.get("activeMachine")
    if isinstance(name, str) and name in available:
        settings["activeMachine"] = name
    motion = saved.get("motionByMachine")
    if not isinstance(motion, dict):
        motion = {BUILTIN_MACHINE: {key: settings[key] for key in MOTION_FIELDS}}
    for name, overrides in motion.items():
        if name in available and isinstance(overrides, dict):
            try:
                values = {key: float(str(overrides[key]).replace(",", ".")) for key in MOTION_FIELDS}
                checked_motion(values, available[name])
            except (KeyError, ValueError, OverflowError):
                continue
            settings["motionByMachine"][name] = values
    sizes = saved.get("paperSizes")
    if isinstance(sizes, dict):
        for name, dimensions in sizes.items():
            try:
                name = checked_name(name)
                if name not in (PAPER_PLOTTER, PAPER_CUSTOM, *PAPER_FORMATS):
                    settings["paperSizes"][name] = checked_paper_size(*dimensions)
            except (TypeError, ValueError):
                continue
    name = saved.get("paperFormat")
    if name in (PAPER_CUSTOM, *PAPER_FORMATS, *settings["paperSizes"]):
        try:
            settings["paperLayout"] = checked_paper_size(*saved["paperLayout"])
            settings["paperFormat"] = name
        except (KeyError, TypeError, ValueError):
            pass
    return settings


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as file:
            temporary = Path(file.name)
            json.dump(data, file, ensure_ascii=False, indent=2, allow_nan=False)
            file.write("\n")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
