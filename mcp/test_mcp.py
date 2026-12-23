#!/usr/bin/env python3
"""Tests for the MCP server. The slicing tests need the slicer here or MAKERBOT_SLICER_HOST set, and are skipped otherwise."""

import asyncio
import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path
from random import Random
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True  # keep __pycache__ out of the repository
sys.path.insert(0, str(HERE))
import slicing
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

FACES = ((0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4),
         (2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5))
PARAMETERS = StdioServerParameters(command=sys.executable, args=[str(HERE / "server.py")], env=dict(os.environ))
SLICER = os.environ.get("MAKERBOT_SLICER_HOST") or \
    (slicing.tool.slicer_dir() / "root/.packages").is_file()


def box(size, origin=(0, 0, 0), lean=0.0, inside_out=False):
    """A box whose top is moved by lean in X."""
    points = [[origin[i] + size[i] * (n >> i & 1) for i in range(3)] for n in range(8)]
    for point in points[4:]:
        point[0] += lean
    return [value for face in FACES for corner in (face[::-1] if inside_out else face) for value in points[corner]]


def cylinder(radius, depth, origin, inside_out=False, sides=48):
    """A cylinder along Y."""
    ring = [(origin[0] + radius * math.cos(2 * math.pi * i / sides), origin[2] + radius * math.sin(2 * math.pi * i / sides))
            for i in range(sides)]
    result = []
    for (x0, z0), (x1, z1) in zip(ring, ring[1:] + ring[:1]):
        y0, y1 = origin[1], origin[1] + depth
        for face in (((x0, y0, z0), (x1, y1, z1), (x1, y0, z1)), ((x0, y0, z0), (x0, y1, z0), (x1, y1, z1)),
                     ((origin[0], y0, origin[2]), (x0, y0, z0), (x1, y0, z1)), ((origin[0], y1, origin[2]), (x1, y1, z1), (x0, y1, z0))):
            result += [value for corner in (face[::-1] if inside_out else face) for value in corner]
    return result


def rod(radius, height, segment):
    """An upright cylinder at X0 Y0, with sides of about the given length."""
    sides = round(2 * math.pi * radius / segment)
    ring = [(radius * math.cos(2 * math.pi * i / sides), radius * math.sin(2 * math.pi * i / sides)) for i in range(sides)]
    result = []
    for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1]):
        for face in (((x0, y0, 0), (x1, y1, 0), (x1, y1, height)), ((x0, y0, 0), (x1, y1, height), (x0, y0, height)),
                     ((0, 0, 0), (x1, y1, 0), (x0, y0, 0)), ((0, 0, height), (x0, y0, height), (x1, y1, height))):
            result += [value for corner in face for value in corner]
    return result


def nudge(triangles, size):
    """Move every corner of every triangle by its own small amount, so that no two triangles share a corner exactly."""
    random = Random(4)
    return [value + random.uniform(-size, size) for value in triangles]


CUBE = box((20, 20, 20))
MODELS = {
    # name: (triangles, the checks that must report something)
    "cube": (CUBE, []),
    "lean 45": (box((20, 20, 20), lean=20), []),
    "lean 60": (box((20, 20, 20), lean=20 * math.tan(math.radians(60))), ["steep_overhang"]),
    "shelf": (CUBE + box((40, 20, 5), (0, 0, 15)), ["steep_overhang"]),
    "island": (CUBE + box((10, 10, 5), (30, 0, 8)), ["unsupported_island"]),
    "too large": (box((260, 20, 20)), ["outside_build_volume"]),
    "too high": (box((60, 60, 149)), ["outside_build_volume"]),
    "small contact": (box((4, 4, 3), (8, 8, 0)) + box((20, 20, 2), (0, 0, 3)), ["small_first_layer_contact", "steep_overhang"]),
    "slender": (box((6, 6, 70)), ["small_first_layer_contact"]),
    "thin wall": (box((20, 20, 2)) + box((20, 0.3, 10), (0, 10, 1)), ["thin_wall"]),
    "good wall": (box((20, 20, 2)) + box((20, 0.4, 10), (0, 10, 1)), []),
    "pin": (box((20, 20, 2)) + box((0.3, 0.3, 5), (10, 10, 1)), ["thin_wall"]),
    "cavity": (CUBE + box((10, 10, 10), (5, 5, 5), inside_out=True), ["steep_overhang"]),
    "in cavity": (CUBE + box((10, 10, 10), (5, 5, 5), inside_out=True) + box((4, 4, 3), (8, 8, 8)), ["steep_overhang", "unsupported_island"]),
}


def data(result):
    return json.loads(result.content[0].text)


class Checks(unittest.TestCase):
    def check(self, triangles, layer_height=0.2, raft=True, x=0, y=0):
        corners = slicing.tool.array("f", triangles)
        slicing.tool.place(corners, x, y)
        return slicing.checks.check(corners, layer_height, raft)

    def test_models(self):
        for name, (triangles, expected) in MODELS.items():
            for layer_height in (0.1, 0.2, 0.3):
                with self.subTest(name, layer_height=layer_height):
                    findings, notes = self.check(triangles, layer_height)
                    self.assertEqual(sorted({item["check"] for item in findings}), sorted(expected), findings)
                    self.assertEqual(notes, [])

    def test_places(self):
        shelf = self.check(MODELS["shelf"][0], x=50, y=-10)[0]
        self.assertEqual(len(shelf), 1)
        self.assertEqual((shelf[0]["height_mm"][0], shelf[0]["area_x_mm"][1], shelf[0]["area_y_mm"]), (15.0, 70.0, [-20.0, 0.0]))
        self.assertAlmostEqual(shelf[0]["reach_mm"], 20, delta=0.1)
        island = self.check(MODELS["island"][0])[0]
        self.assertEqual((island[0]["height_mm"][0], island[0]["area_x_mm"]), (8.0, [10.0, 20.0]))
        wall = self.check(MODELS["thin wall"][0])[0]
        self.assertAlmostEqual(wall[0]["width_mm"], 0.3, delta=0.02)
        self.assertEqual(wall[0]["height_mm"], [2.0, 11.0])

    def test_plate_edge_counts_the_raft(self):
        self.assertEqual(self.check(CUBE, x=114, raft=False)[0], [])
        self.assertEqual([item["x_mm"] for item in self.check(CUBE, x=114)[0]], [126.0])

    def test_hole_top(self):
        findings = self.check(box((30, 20, 30)) + cylinder(10, 20, (15, 0, 15), inside_out=True))[0]
        # The hole's ends are closed by surfaces without thickness, which is reported as well.
        self.assertEqual({item["check"] for item in findings}, {"could_not_check", "steep_overhang"})
        self.assertGreater(findings[-1]["height_mm"][0], 20)

    def test_small_gaps_are_closed(self):
        """Corners that are nudged apart give the same findings."""
        for size in (1e-5, 1e-3):
            for name, (triangles, expected) in MODELS.items():
                with self.subTest(name, size=size):
                    findings = self.check(nudge(triangles, size))[0]
                    self.assertEqual(sorted({item["check"] for item in findings}), sorted(expected), findings)

    def test_mushroom(self):
        """A stem with a cap that has a 10 mm flat underside."""
        mushroom = box((10, 10, 15)) + box((30, 30, 4), (-10, -10, 15))
        for triangles in (mushroom, nudge(mushroom, 1e-5)):
            findings = self.check(triangles)[0]
            self.assertEqual([item["check"] for item in findings], ["steep_overhang"])
            self.assertEqual(findings[0]["height_mm"][0], 15.0)

    def test_fine_body_next_to_another(self):
        """Closing gaps must not swallow a body whose outline has short segments."""
        sound = box((20, 20, 5), (40, 0, 0))
        gap = sound[:]
        gap[36] += 0.02  # one corner of one side triangle
        for radius, segment, other, expected in ((5, 0.031, gap, ["steep_overhang"]), (1.5, 0.0047, sound, ["small_first_layer_contact", "steep_overhang"])):
            with self.subTest(radius=radius):
                triangles = rod(radius, 10, segment) + box((30, 30, 3), (-15, -15, 10)) + other
                area, fault = slicing.checks.Mesh(triangles).section(4.9)
                self.assertIsNone(fault)
                self.assertAlmostEqual(area.area, 400 + math.pi * radius ** 2, delta=0.1)
                findings = self.check(triangles)[0]
                self.assertEqual([item["check"] for item in findings], expected, findings)
                self.assertEqual(findings[-1]["height_mm"][0], 10.0)

    def test_lost_body_is_reported(self):
        """A body that has no area is reported, also when another body is fine."""
        sheet = box((20, 0, 10), (0, 40, 0))
        findings = self.check(CUBE + sheet)[0]
        self.assertEqual((findings[0]["check"], findings[0]["height_mm"]), ("could_not_check", [0.0, 10.0]))

    def test_layer_after_a_broken_one_is_reported(self):
        """The mesh is broken only just under the cap, so the cap's underside can't be judged."""
        band = box((10, 10, 0.2), (0, 0, 14.8))
        triangles = box((10, 10, 14.8)) + band[:36] + band[45:] + box((30, 30, 4), (-10, -10, 15))
        findings = self.check(triangles)[0]
        self.assertEqual([(item["check"], item["height_mm"]) for item in findings], [("could_not_check", [14.8, 15.2])])

    def test_broken_mesh_is_reported(self):
        # The cube without one triangle of a side, and with one side triangle facing the wrong way.
        side = CUBE[36:45]
        for name, triangles in (("hole", CUBE[:36] + CUBE[45:]), ("flipped", CUBE[:36] + side[6:] + side[3:6] + side[:3] + CUBE[45:])):
            with self.subTest(name):
                findings = self.check(triangles)[0]
                self.assertEqual((findings[0]["check"], findings[0]["height_mm"]), ("could_not_check", [0.0, 20.0]))
        # Nothing but a wall without thickness between two solid blocks.
        sheet = [value for corner in ((0, 0, 5), (20, 0, 5), (20, 0, 10), (0, 0, 5), (20, 0, 10), (0, 0, 10)) for value in corner]
        findings = self.check(box((20, 20, 5)) + box((20, 20, 5), (0, 0, 10)) + sheet)[0]
        self.assertEqual((findings[0]["check"], findings[0]["height_mm"]), ("could_not_check", [5.0, 10.2]))

    def test_gap_is_reported(self):
        findings = self.check(box((20, 20, 5)) + box((20, 20, 5), (0, 0, 10)))[0]
        self.assertEqual([item["check"] for item in findings], ["could_not_check", "unsupported_island"])

    def test_long_list_is_counted(self):
        pins = [value for i in range(60) for value in box((1, 1, 1), (2 * i - 60, 0, 0))]
        findings, notes = self.check(pins)
        self.assertEqual(len(findings), 50)
        self.assertIn("60 small_first_layer_contact", notes[0])

    def test_existing_output_is_kept(self):
        """The output appears while slicing: with and without hard links on the disk."""
        with tempfile.TemporaryDirectory() as name:
            made, target = Path(name, "made"), Path(name, "target")
            for link in (os.link, mock.Mock(side_effect=PermissionError)):
                with mock.patch("os.link", link):
                    target.unlink(missing_ok=True)  # it may be the same file as made
                    made.write_text("new")
                    target.write_text("old")
                    with self.assertRaises(slicing.ToolProblem):
                        slicing.move_into_place(made, target, False)
                    self.assertEqual(target.read_text(), "old")
                    target.unlink()
                    slicing.move_into_place(made, target, False)
                    self.assertEqual(target.read_text(), "new")


class Server(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        for name, (triangles, _) in MODELS.items():
            slicing.tool.write_stl(self.dir / f"{name}.stl", triangles)

    def session(self, *calls):
        """Start the server, make the calls, and return (tool names, results)."""
        async def go():
            async with Client(stdio_client(PARAMETERS)) as client:
                names = [item.name for item in (await client.list_tools()).tools]
                return names, [await client.call_tool(name, arguments) for name, arguments in calls]
        return asyncio.run(go())

    def test_lists_tools_and_checks(self):
        cube = {"model": str(self.dir / "cube.stl"), "output": str(self.dir / "cube.makerbot")}
        names, (good, bad, missing, relative, *refused) = self.session(
            ("check_model", {"model": str(self.dir / "cube.stl")}), ("check_model", {"model": str(self.dir / "island.stl")}),
            ("report", {"file": str(self.dir / "none.makerbot")}), ("check_model", {"model": "cube.stl"}),
            ("slice_model", {**cube, "support_angle": 50}), ("slice_model", {**cube, "support_bridges": True}),
            ("slice_model", {**cube, "supports": True, "support_angle": 9}))
        self.assertTrue(all(result.is_error for result in refused))
        self.assertIn("need supports", refused[0].content[0].text)
        self.assertEqual(sorted(names), ["check_model", "report", "slice_model"])
        self.assertEqual(data(good)["findings"], [])
        self.assertEqual(data(bad)["findings"][0]["check"], "unsupported_island")
        self.assertTrue(missing.is_error and relative.is_error)

    @unittest.skipUnless(SLICER, "no slicer: set MAKERBOT_SLICER_HOST or set up the slicer here")
    def test_slices(self):
        out = str(self.dir / "cube.makerbot")
        cube = {"model": str(self.dir / "cube.stl"), "output": out, "x": 30, "y": -20}
        _, (made, again, report, large) = self.session(
            ("slice_model", cube), ("slice_model", cube), ("report", {"file": out}),
            ("slice_model", {"model": str(self.dir / "too large.stl"), "output": str(self.dir / "large.makerbot")}))
        self.assertFalse(made.is_error, made.content)
        self.assertEqual((data(made)["layers"], data(made)["findings"]), (105, []))
        self.assertRegex(data(made)["sliced_on"], "^this computer$|^the Linux machine")
        self.assertEqual(data(report)["print_bounds_mm"]["x"], [14.76, 45.24])
        self.assertTrue(again.is_error and large.is_error)
        self.assertIn("off the plate", large.content[0].text)
        self.assertEqual(sorted(path.name for path in self.dir.iterdir() if path.suffix != ".stl"), ["cube.makerbot"])

    @unittest.skipUnless(SLICER, "no slicer: set MAKERBOT_SLICER_HOST or set up the slicer here")
    def test_supports_clear_findings(self):
        for name in ("shelf", "island"):
            calls = [("slice_model", {"model": str(self.dir / f"{name}.stl"), "output": str(self.dir / f"{name}{on}.makerbot"),
                                      "supports": on}) for on in (False, True)]
            _, (without, with_supports) = self.session(*calls)
            self.assertTrue(data(without)["findings"], name)
            self.assertEqual(data(with_supports)["findings"], [], name)

    @unittest.skipUnless(SLICER, "no slicer: set MAKERBOT_SLICER_HOST or set up the slicer here")
    def test_two_slices_to_one_file(self):
        call = ("slice_model", {"model": str(self.dir / "cube.stl"), "output": str(self.dir / "same.makerbot")})
        async def go():
            async with Client(stdio_client(PARAMETERS)) as client:
                return await asyncio.gather(*(client.call_tool(*call) for _ in range(2)))
        self.assertEqual(sorted(result.is_error for result in asyncio.run(go())), [False, True])

    @unittest.skipUnless(SLICER, "no slicer: set MAKERBOT_SLICER_HOST or set up the slicer here")
    def test_raft_is_not_support(self):
        """The slicer gives a 60 degree lean no support, so the finding starts at the bottom."""
        _, (result,) = self.session(("slice_model", {"model": str(self.dir / "lean 60.stl"), "supports": True,
                                                     "output": str(self.dir / "lean.makerbot")}))
        findings = data(result)["findings"]
        self.assertEqual([(item["check"], item["height_mm"]) for item in findings], [("steep_overhang", [0.2, 20.0])])

    @unittest.skipUnless(SLICER, "no slicer: set MAKERBOT_SLICER_HOST or set up the slicer here")
    def test_support_angle_and_slow_fill(self):
        """A 55 degree lean gets support at 50 and not at the default. Only slower fill changes the fill speed."""
        slicing.tool.write_stl(self.dir / "lean 55.stl", box((20, 20, 20), lean=20 * math.tan(math.radians(55))))
        options = ({}, {"supports": True}, {"supports": True, "support_angle": 50}, {"slow_fill": True})
        _, results = self.session(*(("slice_model", {"model": str(self.dir / "lean 55.stl"), "raft": False,
                                                     "output": str(self.dir / f"{i}.makerbot"), **extra}) for i, extra in enumerate(options)))
        plain, default, low, slow = map(data, results)
        lines = [len(slicing.support_lines(self.dir / f"{i}.makerbot")(5)) for i in range(4)]
        self.assertEqual((lines[0], lines[1], lines[3]), (0, 0, 0))
        self.assertGreater(lines[2], 0)
        self.assertEqual(default["filament_mm"], plain["filament_mm"])
        self.assertTrue(default["findings"])
        self.assertEqual(low["findings"], [])
        self.assertEqual([made["fill_speed_mm_s"] for made in (plain, default, low, slow)], [90, 90, 90, 30])

    @unittest.skipUnless(SLICER, "no slicer: set MAKERBOT_SLICER_HOST or set up the slicer here")
    def test_support_bridges(self):
        bridge = box((5, 20, 10)) + box((5, 20, 10), (25, 0, 0)) + box((30, 20, 3), (0, 0, 10))
        slicing.tool.write_stl(self.dir / "bridge.stl", bridge)
        _, results = self.session(*(("slice_model", {"model": str(self.dir / "bridge.stl"), "supports": True, "support_bridges": on,
                                                     "output": str(self.dir / f"bridge{on}.makerbot")}) for on in (False, True)))
        without, bridged = map(data, results)
        self.assertGreater(bridged["filament_mm"], without["filament_mm"])


if __name__ == "__main__":
    unittest.main()
