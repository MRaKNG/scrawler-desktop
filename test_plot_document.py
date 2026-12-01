"""Geometry regressions for the desktop document exporter, in physical millimetres."""

import re
import unittest
from pathlib import Path

from page_layout import DPI
from bridge_upload import upload
from desktop_config import read_machine
from plotter import DEFAULTS, Ink, checked_gcode, document_gcode, paper_checked, prepare_plot


class DocumentTest(unittest.TestCase):
    def setUp(self):
        self.paper = paper_checked(150, 110, 55, 75)
        self.options = {key: float(DEFAULTS[key]) for key in
                        ("penDown", "penUp", "homeZ", "drawFeed", "travelFeed", "zFeed")}
        self.options.update(tipX=7, tipY=-2, pencilX=-4, pencilY=8, pencilDown=2.5)
        px = DPI / 25.4
        self.ink = Ink.from_paths([[(0, 0), (20*px, 0)], [(0, 10*px), (0, 30*px)]], {0})

    def test_saved_scale_and_offsets(self):
        for rotation in (0, 90, 180, 270):
            for percent in (50, 100, 150, 200):
                with self.subTest(rotation=rotation, percent=percent):
                    plot = prepare_plot(self.ink, self.paper, self.options, scale_percent=percent, rotation=rotation)
                    files = list(document_gcode([(1, plot)]))
                    gcode = [line for _, data in files for line in data.decode().splitlines()]
                    moves = [(float(x), float(y)) for line in gcode
                             for x, y in re.findall(r"^G[01] X([\d.]+) Y([\d.]+)", line)]
                    self.assertEqual(len(moves), 4)
                    # The first input path belongs to the pencil, so it must be last on the machine.
                    for i, (lo, dx, dy) in enumerate(((2, -4, 8), (0, 7, -2))):
                        a, b = moves[lo:lo+2]
                        self.assertAlmostEqual(abs(a[0]-b[0]) + abs(a[1]-b[1]), 20*percent/100)
                        for (tx, ty), (nx, ny) in zip(plot.paths[i], (a, b)):
                            self.assertAlmostEqual(tx, nx+dx)
                            self.assertAlmostEqual(ty, ny+dy)
                    self.assertEqual(gcode.count("M600"), 0)
                    self.assertIn("G1 Z2.50000 F600.0", gcode)

    def test_paper_and_nozzle_limits(self):
        with self.assertRaisesRegex(ValueError, "помещается"):
            prepare_plot(self.ink, self.paper, self.options, scale_percent=1000)
        plot = prepare_plot(self.ink, self.paper, self.options, scale_percent=1000, fit=True)
        self.assertAlmostEqual(plot.scale, 100/30)
        with self.assertRaisesRegex(ValueError, "сопло"):
            prepare_plot(self.ink, self.paper, dict(self.options, pencilX=100))

    def test_paper_overhang_does_not_change_scale_or_crop_strokes(self):
        paper = paper_checked(210, 260, 55, -10)
        plot = prepare_plot(self.ink, paper, self.options, margin=0)
        self.assertEqual(plot.scale, 1)
        self.assertEqual(plot.paths[0], [(55, 250), (75, 250)])
        self.assertEqual(plot.paths[1], [(55, 240), (55, 220)])
        self.assertEqual(len(list(document_gcode([(1, plot)]))), 2)

    def test_zero_margin_on_bed_edge_and_unreachable_strokes(self):
        motion = dict(self.options, tipX=0, tipY=0, pencilX=0, pencilY=0)
        paper = paper_checked(210, 260, 0, 0)
        plot = prepare_plot(self.ink, paper, motion, margin=0)
        self.assertEqual(plot.nozzle_paths[0][0], (0, 260))
        for x, y in ((-1, 0), (0, 1)):
            with self.subTest(x=x, y=y):
                with self.assertRaisesRegex(ValueError, "штрихов"):
                    prepare_plot(self.ink, paper_checked(210, 260, x, y), motion, margin=0)
        with self.assertRaisesRegex(ValueError, "сопло"):
            prepare_plot(self.ink, paper, dict(motion, pencilY=-1), margin=0)

    def test_changes_only_between_nonempty_passes(self):
        mixed = prepare_plot(self.ink, self.paper, self.options)
        pen = prepare_plot(Ink.from_paths(self.ink.paths), self.paper, self.options)
        pencil = prepare_plot(Ink.from_paths(self.ink.paths, {0, 1}), self.paper, self.options)
        files = list(document_gcode([(1, pen), (2, pencil), (3, mixed)]))
        self.assertEqual([label for label, _ in files], [
            "01-sheet-01-pen", "02-sheet-03-pen", "03-sheet-02-pencil", "04-sheet-03-pencil"])
        for label, data in files:
            lines = data.decode().splitlines()
            self.assertEqual(lines.count("G28"), 1)
            self.assertEqual(lines[-3:], ["G0 Z25.00000 F600.0", "M400", "M18 X Y Z"])
            self.assertIn(f'G1 Z{2.5 if label.endswith("pencil") else 3:.5f} F600.0', lines)
            self.assertNotIn("M600", lines)

    def test_imported_rectangular_bed_controls_both_tools_and_gcode(self):
        machine = read_machine(Path(__file__).parent / "examples" / "plotter-profile.json")
        paper = paper_checked(210, 297, 0, -117)
        plot = prepare_plot(self.ink, paper, machine, machine=machine, margin=0)
        self.assertEqual(plot.nozzle_paths[0][0], (0, 180))
        for _, data in document_gcode([(1, plot)]):
            lines = data.decode().splitlines()
            self.assertNotIn("G28", lines)
            self.assertNotIn("M104 S0", lines)
            self.assertIn("G1 Z1.00000 F300.0", lines)
            self.assertEqual(lines[-1], "G0 Z15.00000 F300.0")
        with self.assertRaisesRegex(ValueError, "штрихов"):
            prepare_plot(self.ink, paper_checked(210, 297, 0, -116), machine, machine=machine, margin=0)
        with self.assertRaisesRegex(ValueError, "сопло"):
            prepare_plot(self.ink, paper, dict(machine, pencilY=-1), machine=machine, margin=0)

    def test_upload_rejects_commands_that_could_heat_or_extrude(self):
        for command in (b"M600", b"M701", b"M109 S0", b"M104 S205", b"M140 S55", b"G9111",
                        b"G1 E0.3 F300", b"G1 X10 Y20 E.3 F300", b"T0", b"G28 M600"):
            with self.subTest(command=command):
                with self.assertRaisesRegex(ValueError, "команда запрещена"):
                    checked_gcode(b"G90\n" + command + b"\n")
                with self.assertRaisesRegex(ValueError, "команда запрещена"):
                    upload("unused", command)


if __name__ == "__main__":
    unittest.main()
