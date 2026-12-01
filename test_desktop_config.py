"""Portable profile validation and local settings migration."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from desktop_config import (BUILTIN_MACHINE, PAPER_FORMATS, checked_machine, checked_paper_size, load_settings,
                            read_machine, write_json)
from plotter import KOBRA_PROFILE, MOTION_FIELDS


class ConfigTest(unittest.TestCase):
    def test_legacy_and_named_settings_round_trip(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "plotter-settings.json"
            write_json(path, {"width": "150", "height": "110", "rotation": 90, "penDown": "2,7",
                              "bridge": "http://example.test/"})
            settings = load_settings(path)
            self.assertEqual(settings["motionByMachine"][BUILTIN_MACHINE]["penDown"], 2.7)
            self.assertEqual(settings["rotation"], 90)
            machine = read_machine(Path(__file__).parent / "examples" / "plotter-profile.json")
            name = machine["name"]
            settings.update(activeMachine=name, machines={name: machine}, paperFormat="Карточка",
                            paperSizes={"Карточка": (112.5, 151, 4)}, paperLayout=(112.5, 151, 3))
            settings["motionByMachine"][name] = {key: machine[key] for key in MOTION_FIELDS}
            settings["motionByMachine"][name]["tipX"] = 1.5
            write_json(path, settings)
            self.assertEqual(load_settings(path), settings)

    def test_invalid_profiles_are_rejected(self):
        for bad in ({"areaWidth": True}, {"areaHeight": "200"}, {"mode": "unknown"}, {"tipX": float("nan")},
                    {"maxZ": 10**400}, {"penUp": 3}, {"pencilDown": 6}, {"startGcode": "M600"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                checked_machine({**KOBRA_PROFILE, **bad})

    def test_paper_sizes_are_independent_from_bed_size(self):
        self.assertEqual(checked_paper_size(*PAPER_FORMATS["A3"]), (297, 420, 12.7))
        self.assertEqual(checked_paper_size(110, 150, 0), (110, 150, 0))
        for invalid in ((0, 150, 0), (110, 150, 55), (110, float("inf"), 5), (110, 150, -1)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                checked_paper_size(*invalid)
