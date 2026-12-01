"""Regressions for inline labels and tall math on ruled pages."""

import unittest

import numpy as np

from page_layout import DPI, Row, fragments, lay_out, wrap_page_line


class PageLayoutTest(unittest.TestCase):
    def test_lettered_item_keeps_its_formula_and_punctuation_when_wrapping(self):
        tex = r"$u_{\xi\eta}+\beta_1u_\xi+\beta_2u_\eta+\gamma u=f$."
        for label in ("а)", "б)", "в)", "A)", "B)", "V)"):
            with self.subTest(label=label):
                opening = f"{label} {tex}"
                rows = list(wrap_page_line(opening + " Дальше", 16))
                self.assertEqual(rows, [opening, "Дальше"])
                self.assertEqual([part.text for part in fragments(Row(rows[0]))], [label, tex[:-2] + ".$"])

    def test_tall_formula_keeps_size_and_moves_to_a_page_with_room(self):
        rows = [Row("текст"), Row("$\\frac{1}{x}$"), Row("после")]
        text = np.array([[0, -1], [1, 0]])
        fraction = np.array([[0, -2], [1, 2]])
        drawings = {0: [text], 1: [fraction], 2: [text]}
        pages, _, _ = lay_out(rows, drawings, 4, 85, 2, row_pitch=60)

        self.assertEqual([len(page) for page in pages], [1, 1, 1])
        first, last = pages[1][0]
        self.assertAlmostEqual(last[1] - first[1], 4 * DPI / 25.4 * 4)

    def test_for_a_single_slot_formula_scaling_remains_proportional(self):
        drawing = np.array([[0, -2], [1, 2]])
        pages, _, _ = lay_out([Row("$x$")], {0: [drawing]}, 4, 85, 1, row_pitch=60)

        first, last = pages[0][0]
        self.assertAlmostEqual(last[1] - first[1], 0.92 * 60)
        self.assertAlmostEqual((last[0] - first[0]) / (last[1] - first[1]), 0.85 / 4)
