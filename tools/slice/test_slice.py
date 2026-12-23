#!/usr/bin/env python3
"""Tests for slice.py. The slicing tests need setup.sh (Linux) or setup-mac.sh (Mac), and are skipped without it."""

import contextlib
import io
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import slice as tool

SLICER_DIR = tool.slicer_dir()
SETUP = Path(tool.__file__).with_name("setup-mac.sh" if sys.platform == "darwin" else "setup.sh")
FACES = ((0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4),
         (2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5))


def box(size, origin=(0, 0, 0)):
    points = [[origin[i] + size[i] * (n >> i & 1) for i in range(3)] for n in range(8)]
    return array("f", (value for face in FACES for corner in face for value in points[corner]))


def leaning(angle, height=12):
    """A block with one side leaning out over the plate, angle degrees from vertical."""
    reach = height * math.tan(math.radians(angle))
    points = [((n & 1) * (10 + (n >> 2) * reach), 20 * (n >> 1 & 1), height * (n >> 2)) for n in range(8)]
    return array("f", (value for face in FACES for corner in face for value in points[corner]))


def move(x, y, z, a, relative=False):
    return {"command": {"function": "move", "parameters": {"x": x, "y": y, "z": z, "a": a},
                        "metadata": {"relative": dict.fromkeys("xyza", relative)}}}


class Pure(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)

    def read(self, data):
        (self.dir / "m.stl").write_bytes(data)
        return tool.read_stl(self.dir / "m.stl")

    def test_stl_round_trip(self):
        cube = box((20, 20, 20))
        tool.write_stl(self.dir / "cube.stl", cube)
        self.assertEqual(tool.read_stl(self.dir / "cube.stl"), cube)

    def test_ascii_stl(self):
        text = "solid a\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1e1 0 0\nvertex 0 1 0\nendloop\nendfacet\nendsolid a\n"
        self.assertEqual(list(self.read(text.encode())), [0, 0, 0, 10, 0, 0, 0, 1, 0])
        for bad in (text[:60], text.replace("1e1", "x"), text.replace("vertex 0 1 0\n", ""), text.replace("1e1", "nan")):
            with self.assertRaises(tool.SliceError):
                self.read(bad.encode())

    def test_bad_binary_stl(self):
        tool.write_stl(self.dir / "cube.stl", box((1, 1, 1)))
        data = (self.dir / "cube.stl").read_bytes()
        for bad in (b"", b"hello", data[:-1], data[:80] + struct.pack("<I", 0)):
            with self.assertRaises(tool.SliceError):
                self.read(bad)

    def test_place(self):
        corners = box((20, 10, 5), origin=(100, 7, -3))
        self.assertEqual(tool.place(corners, 30, -40), [20, 10, 5])
        self.assertEqual([(min(corners[i::3]), max(corners[i::3])) for i in range(3)], [(20, 40), (-45, -35), (0, 5)])

    def test_bounds_count_only_printed_lines(self):
        commands = [move(-125, -99, 0.3, 0), move(0, 0, 0.3, 0), move(10, 0, 0.3, 1), move(10, 0, 0.5, 1),
                    move(50, 0, 0.5, 1), move(20, 0, 0.5, 2)]
        (low, high), layers = tool.print_bounds(commands, 2.5, 0.3)
        self.assertEqual((low, high, layers), ([-1.25, -1.25, 0.3], [50.2, 1.25, 0.5], 2))

    def test_bounds_refuse(self):
        for commands in ([], [move(0, 0, 1, 0), move(127, 0, 1, 0)], [move(0, 0, 1, 0), move(0, 0, 149, 0)],
                         [move(0, 0, 1, 0), move(5, 0, 1, 1, relative=True)], [move(0, 0, 1, 0), move(9, 0, 1, 0)]):
            with self.assertRaises(tool.SliceError):
                tool.print_bounds(commands)

    def test_plate_edges(self):
        tool.check_on_plate((-126, -99.5), (126, 99.5, 148), "it")
        for low, high in (((-126.1, 0), (0, 0, 1)), ((0, 0), (0, 99.6, 1)), ((0, 0), (0, 0, 148.1))):
            with self.assertRaises(tool.SliceError):
                tool.check_on_plate(low, high, "it")

    def test_support_options(self):
        def parse(*options):
            return tool.parse_args(["m.stl", "m.makerbot", *options])
        for options, wanted in (((), (68, False)), (("--supports",), (68, False)),
                                (("--supports", "--support-angle", "10"), (10, False)),
                                (("--supports", "--support-angle", "80", "--support-bridges"), (80, True))):
            args = parse(*options)
            self.assertEqual((args.support_angle, args.support_bridges), wanted)
        for options in (("--supports", "--support-angle", "9.9"), ("--supports", "--support-angle", "80.1"),
                        ("--supports", "--support-angle", "-50"), ("--supports", "--support-angle", "nan"),
                        ("--supports", "--support-angle", "steep"), ("--support-angle", "50"), ("--support-bridges",)):
            with self.subTest(options), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
                parse(*options)
            self.assertEqual(stop.exception.code, 2)


class Setup(unittest.TestCase):
    def test_keeps_a_root_it_did_not_make(self):
        with tempfile.TemporaryDirectory() as name:
            mine = Path(name) / "root/mine.txt"
            mine.parent.mkdir()
            mine.write_text("mine")
            result = subprocess.run(["bash", str(SETUP), name], capture_output=True, text=True)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(f"not made by {SETUP.name}", result.stderr)
            self.assertEqual(mine.read_text(), "mine")
            self.assertEqual(os.listdir(name), ["root"])


@unittest.skipUnless((SLICER_DIR / "root/.packages").is_file(), f"needs {SETUP.name}")
class Slicing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.dir = Path(directory.name)
        tool.write_stl(cls.dir / "cube.stl", box((20, 20, 20)))
        # A plate on a thin post, so it needs supports.
        tool.write_stl(cls.dir / "table.stl", box((6, 6, 10)) + box((30, 30, 4), origin=(-12, -12, 9.5)))
        tool.write_stl(cls.dir / "leaning.stl", leaning(55))
        tool.write_stl(cls.dir / "bridge.stl", box((5, 20, 10)) + box((5, 20, 10), origin=(25, 0, 0))
                       + box((30, 20, 4), origin=(0, 0, 9.5)))
        tool.write_stl(cls.dir / "tall.stl", box((20, 20, 148)))
        tool.write_stl(cls.dir / "flat.stl", box((20, 20, 0)))

    def slice(self, model, *options, fails=False):
        out = self.dir / "out.makerbot"
        out.unlink(missing_ok=True)
        command = [sys.executable, str(Path(tool.__file__)), str(self.dir / model), str(out), *options]
        result = subprocess.run(command, capture_output=True, text=True)
        if fails:
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertFalse(out.exists())
            return result.stderr
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_cube(self):
        summary = self.slice("cube.stl")
        self.assertEqual((summary["bot_type"], summary["tool_type"], summary["extruder_temperature"]),
                         ("replicator_5", "mk12", 215))
        self.assertTrue(summary["raft"])
        self.assertEqual(summary["layers"], 105)  # 100 for the cube, 5 for the raft
        with zipfile.ZipFile(self.dir / "out.makerbot") as archive:
            self.assertEqual(sorted(archive.namelist()), ["meta.json", "print.jsontoolpath"])

    def test_cube_without_raft(self):
        summary = self.slice("cube.stl", "--no-raft", "-x", "60", "-y", "-40.5")
        self.assertEqual(summary["layers"], 100)
        for axis, wanted in (("x", (50, 70)), ("y", (-50.5, -30.5)), ("z", (0.2, 20))):
            for value, expected in zip(summary["print_bounds_mm"][axis], wanted):
                self.assertAlmostEqual(value, expected, delta=0.05)

    def test_settings(self):
        coarse = self.slice("cube.stl", "--no-raft", "--layer-height", "0.3", "--infill", "50")
        self.assertEqual((coarse["layer_height_mm"], coarse["infill_percent"]), (0.3, 50))
        self.assertGreater(coarse["filament_g"], self.slice("cube.stl", "--no-raft", "--layer-height", "0.3")["filament_g"])
        plain, supported = self.slice("table.stl"), self.slice("table.stl", "--supports")
        self.assertTrue(supported["supports"])
        self.assertGreater(supported["filament_g"], plain["filament_g"])

    def fastest_line(self, *options):
        """Return the summary, and the highest speed of the fill and outlines above the raft and the first layer on it."""
        summary = self.slice("cube.stl", *options)
        with zipfile.ZipFile(self.dir / "out.makerbot") as archive:
            commands = [entry["command"] for entry in json.loads(archive.read("print.jsontoolpath"))]
        fastest, last = 0, None
        for command in commands:
            if command["function"] != "move":
                continue
            now = command["parameters"]
            if last and now["a"] > last["a"] and now["z"] > 3 and {"Infill", "Inset"} & set(command["tags"]):
                fastest = max(fastest, now["feedrate"])
            last = now
        return summary, fastest

    def test_slow_fill(self):
        plain, fastest = self.fastest_line()
        self.assertEqual((plain["fill_speed_mm_s"], fastest), (90, 90))
        slow, fastest = self.fastest_line("--slow-fill")
        self.assertEqual((slow["fill_speed_mm_s"], fastest), (30, 30))
        self.assertGreater(slow["duration_s"], plain["duration_s"])
        self.assertEqual(slow["filament_mm"], plain["filament_mm"])

    def support_length(self, model, *options):
        """Return the mm of support lines printed, without a raft."""
        self.slice(model, "--no-raft", *options)
        with zipfile.ZipFile(self.dir / "out.makerbot") as archive:
            commands = [entry["command"] for entry in json.loads(archive.read("print.jsontoolpath"))]
        length, last = 0, None
        for command in commands:
            if command["function"] != "move":
                continue
            now = command["parameters"]
            if last and now["a"] > last["a"] and any("support" in tag.lower() for tag in command["tags"]):
                length += math.dist((last["x"], last["y"]), (now["x"], now["y"]))
            last = now
        return length

    def test_support_angle(self):
        self.assertEqual(self.support_length("leaning.stl", "--supports"), 0)
        self.assertEqual(self.support_length("leaning.stl", "--supports", "--support-angle", "60"), 0)
        self.assertGreater(self.support_length("leaning.stl", "--supports", "--support-angle", "50"), 1000)
        for angle in ("10", "80"):  # flat undersides keep their support over the whole range
            self.assertGreater(self.support_length("table.stl", "--supports", "--support-angle", angle), 1000)

    def test_support_bridges(self):
        self.assertEqual(self.support_length("bridge.stl", "--supports"), 0)
        self.assertEqual(self.support_length("bridge.stl", "--supports", "--support-angle", "40"), 0)
        self.assertGreater(self.support_length("bridge.stl", "--supports", "--support-bridges"), 1000)

    def test_position(self):
        centred, moved = self.slice("cube.stl"), self.slice("cube.stl", "-x", "-110", "-y", "84")
        for axis, offset in (("x", -110), ("y", 84), ("z", 0)):
            for before, after in zip(centred["print_bounds_mm"][axis], moved["print_bounds_mm"][axis]):
                self.assertAlmostEqual(before + offset, after, delta=0.05)

    def test_refuses(self):
        self.assertIn("raft", self.slice("cube.stl", "-x", "112", fails=True))  # model on the plate, raft off it
        self.assertIn("raft", self.slice("cube.stl", "-y", "-85", fails=True))
        self.assertIn("off the plate", self.slice("cube.stl", "-x", "120", fails=True))
        self.assertIn("148", self.slice("tall.stl", fails=True))  # fits without the raft only
        self.slice("flat.stl", fails=True)


if __name__ == "__main__":
    unittest.main()
