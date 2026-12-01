"""Trace the centre of dark lines in a Markdown illustration on a light page."""


def skeleton(mask):
    import numpy as np

    padded = np.pad(mask, 1)
    core = padded[1:-1, 1:-1]
    ring = [padded[:-2, 1:-1], padded[:-2, 2:], padded[1:-1, 2:], padded[2:, 2:],
            padded[2:, 1:-1], padded[2:, :-2], padded[1:-1, :-2], padded[:-2, :-2]]
    n, _, e, _, s, _, w, _ = ring
    while True:
        changed = False
        for second in (False, True):
            count = np.sum(ring, axis=0)
            entries = np.sum([~a & b for a, b in zip(ring, ring[1:] + ring[:1])], axis=0)
            keep = (n & e & w) | (n & s & w) if second else (n & e & s) | (e & s & w)
            remove = core & (count >= 2) & (count <= 6) & (entries == 1) & ~keep
            if remove.any():
                core[remove] = False
                changed = True
        if not changed:
            return core


def trace_graph(path, width_in_xheights):
    import numpy as np
    from PIL import Image, ImageOps

    with Image.open(path) as source:
        source.thumbnail((900, 900), Image.Resampling.LANCZOS)
        rgba = ImageOps.exif_transpose(source).convert("RGBA")
    white = Image.new("RGB", rgba.size, "white")
    white.paste(rgba, mask=rgba.getchannel("A"))
    rgb = np.asarray(white)
    # Include saturated coloured curves as well as black axes.
    mask = rgb.min(axis=2) < 176
    points = {(int(x), int(y)) for y, x in zip(*np.nonzero(skeleton(mask)))}
    if not points:
        raise ValueError(f"На рисунке {path.name} нет видимых линий.")
    edges = {}
    for x, y in sorted(points):
        neighbors = []
        for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1), (1, 1), (-1, 1), (-1, -1), (1, -1)):
            end = (x + dx, y + dy)
            if end in points and not (dx and dy and ((x + dx, y) in points or (x, y + dy) in points)):
                neighbors.append(end)
        edges[x, y] = neighbors
    paths = []
    visited = set()
    # Start with branches and endpoints. Remaining edges belong to closed loops.
    for start in sorted(edges, key=lambda p: len(edges[p]) == 2):
        if not edges[start]:
            paths.append([start])
        for neighbor in edges[start]:
            prev, pos = start, neighbor
            if (prev, pos) in visited:
                continue
            path_points = [start]
            while (prev, pos) not in visited:
                visited.update(((prev, pos), (pos, prev)))
                path_points.append(pos)
                if len(edges[pos]) != 2:
                    break
                a, b = edges[pos]
                prev, pos = pos, b if a == prev else a
            paths.append(path_points)
    factor = width_in_xheights / max(white.width - 1, 1)
    return [np.asarray(points, dtype=float) * factor for points in paths]
