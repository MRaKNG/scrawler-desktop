"""Read the Markdown constructs used in handwritten notes."""

import re
from pathlib import Path
from urllib.parse import unquote

from page_layout import FORMULA_SPAN


IMAGE = re.compile(r'!\[[^\]]*\]\((?:<([^>]+)>|(.+?))(?:\s+"[^"]*")?\)')


def image_path(line, directory):
    match = IMAGE.fullmatch(line.strip())
    if not match:
        return None
    name = unquote(match[1] or match[2])
    if directory is None or re.match(r"^[a-zA-Z][\w+.-]*:", name) or name.startswith(("/", "\\")):
        raise ValueError("Для рисунка укажите путь относительно файла Markdown.")
    path = directory / name
    if path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
        raise ValueError(f"Рисунок {path.name}: используйте PNG, JPEG, WebP или BMP.")
    return path


def plain_span(span):
    span = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", span)
    for marker in ("**", "__", "*", "_", "`"):
        token = re.escape(marker)
        span = re.sub(r"(?<!\w)" + token + r"(\S(?:.*?\S)?)" + token + r"(?!\w)", r"\1", span)
    return span


def read_markdown(path: Path):
    rows = []
    math = None
    fence = ""
    fenced_math = False
    for number, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = raw.strip()
        if fence:
            if line == fence:
                if fenced_math:
                    rows.append("$" + " ".join(math).strip().strip("$") + "$")
                    math = None
                fence = ""
            elif fenced_math:
                math.append(line)
            else:
                rows.append(raw)
            continue
        delimiter = re.fullmatch(r"(`{3,}|~{3,})\s*([\w+-]*)", line)
        if math is None and delimiter:
            fence, language = delimiter.groups()
            if language.lower() in {"mermaid", "plantuml", "tikz", "graphviz", "dot"}:
                raise ValueError(f"Строка {number}. Экспортируйте схему {language} в PNG и вставьте её в Markdown.")
            fenced_math = language.lower() in {"math", "tex", "latex"}
            if fenced_math:
                math = []
            continue
        if math is not None or line.startswith("$$"):
            if math is None:
                math = []
                line = line[2:]
            if line.endswith("$$"):
                math.append(line[:-2])
                rows.append("$" + " ".join(math).strip() + "$")
                math = None
            else:
                math.append(line)
            continue
        if "![" in line:
            if not IMAGE.fullmatch(line):
                raise ValueError(f"Строка {number}. Поместите изображение на отдельную строку.")
            rows.append(line)
            continue
        line = re.sub(r"^#{1,6}\s+", "# ", line)
        line = re.sub(r"^[-*+]\s+", "- ", line)
        line = re.sub(r"^>\s?", "", line)
        spans = FORMULA_SPAN.split(line)
        spans[::2] = [plain_span(span) for span in spans[::2]]
        rows.append("".join(spans))
    if fence:
        raise ValueError("В конце файла не закрыт блок Markdown.")
    if math is not None:
        raise ValueError("В конце файла не закрыта формула $$.")
    return "\n".join(rows)
