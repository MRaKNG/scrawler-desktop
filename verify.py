"""Run a repeatable hardware smoke test with the bundled public reference."""

import argparse
import json
from math import dist, isclose
from pathlib import Path

from compute import backend_arguments
from engine import Engine, Job, save
from plotter import DEFAULTS, Ink, document_gcode, paper_checked, prepare_plot, svg_centerlines
from step_graph import page_inputs


def check_legacy_input():
    rail = r"$\rlap{\kern0em\vert}"
    end = r"\kern13em$"
    old_graph = [
        rail + r"\rlap{\kern.38em\raise.5em{\scriptstyle k=0}}"
        r"\rlap{\kern2.35em\raise.85em{\scriptstyle 1}}\rlap{\kern2.35em\raise-.18em{\scriptstyle 1/2}}"
        r"\rlap{\kern7.31em\rule[1.03em]{2.69em}{.03em}}" + end,
        rail + r"\rlap{\kern2.35em\raise.85em{\scriptstyle 0}}\rlap{\kern2.35em\raise-.18em{\scriptstyle -1/2}}"
        r"\rlap{\kern4.2em\rule[1.03em]{2.69em}{.03em}}" + end,
        rail + r"\rlap{\kern4.6em\rule[.7em]{6.1em}{.03em}}\rlap{\kern4em\raise0em{\scriptstyle 0}}"
        r"\rlap{\kern6.9em\raise0em{\scriptstyle 1}}\rlap{\kern9.8em\raise0em{\scriptstyle 2}}" + end,
    ]
    text = ["Задание", *old_graph, "$x+1$", *old_graph[:2]]
    inputs = list(page_inputs("\n".join(text)))
    if [number for number, _, found in inputs if found] != [2]:
        raise RuntimeError("The input detector did not find exactly the complete legacy graph.")
    if [line for _, line, found in inputs if not found] != [text[0], *text[4:]]:
        raise RuntimeError("The input detector consumed an ordinary formula or incomplete graph.")


def check_graph(engine, output, digit_project):
    check_legacy_input()
    source = (Path(__file__).parent / "examples" / "step-graph.txt").read_text(encoding="utf-8").strip()
    settings = {key: float(DEFAULTS[key]) for key in ("penDown", "penUp", "homeZ", "drawFeed", "travelFeed", "zFeed")}
    previous = None
    for seed in (0, 17):
        result = engine.generate(Job("pages", source, seed=seed, digit_project=digit_project))
        sheet, = result.sheets
        # The four long horizontal lines are the bottom axis and the three steps.
        geometry = [stroke for stroke in sheet.strokes if len(stroke) == 2 and dist(*stroke) > 60]
        horizontal = [(a, b) for a, b in geometry if a[1] == b[1]]
        vertical = [(a, b) for a, b in geometry if a[0] == b[0]]
        if len(horizontal) != 4 or len(vertical) != 1 or len(geometry) != 5:
            raise RuntimeError("The graph lost a step or an axis.")
        axis, left, top, right = horizontal
        x_ticks = sorted(stroke[0][0] for stroke in sheet.strokes if len(stroke) == 2
                         and stroke[0][0] == stroke[1][0]
                         and dist(*stroke) <= 60
                         and min(stroke[0][1], stroke[1][1]) < axis[0][1] < max(stroke[0][1], stroke[1][1]))
        if len(x_ticks) != 7 or not all(isclose(x, tick, abs_tol=0.01)
                                       for x, tick in zip((top[0][0], top[1][0]), x_ticks[2:5:2])):
            raise RuntimeError("The jumps do not align with the x=1 and x=3 ticks.")
        scale_ticks = sorted(stroke[0][1] for stroke in sheet.strokes if len(stroke) == 2
                             and stroke[0][1] == stroke[1][1] and stroke[1][0] == vertical[0][0][0]
                             and stroke[0][0] < stroke[1][0])
        if len(scale_ticks) != 4 or [top[0][1], left[0][1], right[0][1], axis[0][1]] != [
            scale_ticks[0], scale_ticks[2], scale_ticks[2], scale_ticks[3],
        ]:
            raise RuntimeError("The steps do not align with the y=0 and y=1 ticks.")
        if previous is not None and not engine.np.allclose(previous, geometry, rtol=0, atol=1e-8):
            raise RuntimeError("Changing the seed moved the diagram geometry.")
        previous = geometry
        ink = Ink.from_paths(svg_centerlines(sheet.strokes), sheet.pencil)
        plot = prepare_plot(ink, paper_checked(110, 150, 70, 60), settings)
        if plot.scale != 1 or len(plot.paths) != len(sheet.strokes):
            raise RuntimeError("The native-size plot changed its scale or pen lifts.")
        if seed == 0 and output:
            output.mkdir(parents=True, exist_ok=True)
            for ext in ("svg", "png", "pdf"):
                save(result, 0, output / f"step-k0.{ext}")
            (_, data), = document_gcode([(1, plot)])
            (output / "step-k0.gcode").write_bytes(data)
        print(f"seed {seed}: {ink.width:.2f} x {ink.height:.2f} mm, {len(plot.paths)} strokes. {result.notes}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    backend_arguments(parser)
    parser.add_argument("--cpu", action="store_true", help="Alias for --backend cpu (defaults to the Site test)")
    parser.add_argument("--mode", choices=["site", "bilingual", "pages", "graph"])
    parser.add_argument("--out", type=Path, help="Optional folder for sample SVG, PNG and PDF")
    parser.add_argument("--digit-project", type=Path, help="Use selected handwritten digits from a HandWrite export in the graph")
    args = parser.parse_args()
    if args.cpu and args.backend not in (None, "cpu"):
        parser.error("--cpu cannot be combined with a different --backend")
    engine = Engine(backend="cpu" if args.cpu else args.backend or "auto", gpu_index=args.gpu_index)
    print(engine.adapter, flush=True)
    if args.mode == "graph":
        check_graph(engine, args.out, args.digit_project)
        return
    cases = {
        "site": Job("site", "Мороз и солнце.", attempts=1),
        "bilingual": Job("bilingual", "A quiet morning.\nТихое утро.", attempts=1),
        "pages": Job("pages", "Тихое утро.\n$x = 2$", lines_per_page=1),
    }
    cases_to_run = [args.mode] if args.mode else ["site"] if args.cpu else list(cases)
    for mode in cases_to_run:
        times = []
        for _ in range(2):
            result = engine.generate(cases[mode], lambda label, *_: print(label, flush=True))
            times.append(round(result.seconds, 3))
            if not all(sheet.strokes for sheet in result.sheets):
                raise RuntimeError("Empty generation result")
            if mode == "pages" and (len(result.sheets) != 2 or result.notes):
                raise RuntimeError(f"A page or formula was lost: {result.notes}")
        if args.out:
            args.out.mkdir(parents=True, exist_ok=True)
            for index, _ in enumerate(result.sheets):
                for ext in ("svg", "png", "pdf"):
                    if index and ext == "pdf" and mode == "pages":
                        continue
                    save(result, index, args.out / f"{mode}-{index + 1}.{ext}")
        print(json.dumps({"model": mode, "first_s": times[0], "second_s": times[1], "results": len(result.sheets)}), flush=True)


if __name__ == "__main__":
    main()
