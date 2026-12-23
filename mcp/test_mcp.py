#!/usr/bin/env python3
"""Tests for the MCP server. The slicing tests need the slicer here or MAKERBOT_SLICER_HOST, and are skipped otherwise."""

import asyncio
import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True  # keep __pycache__ out of the repository
sys.path.insert(0, str(HERE))
import slicing
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

FACES = ((0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4),
         (2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5))
SLICER = os.environ.get("MAKERBOT_SLICER_HOST") or \
    Path(os.environ.get("MAKERBOT_SLICER_DIR") or Path.home() / "makerbot-slicer", "root", ".packages").is_file()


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
        self.assertEqual({item["check"] for item in findings}, {"steep_overhang"})
        self.assertGreater(findings[0]["height_mm"][0], 20)

    def test_open_mesh_is_noted(self):
        self.assertIn("not watertight", self.check(CUBE[9:])[1][0])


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
            parameters = StdioServerParameters(command=sys.executable, args=[str(HERE / "server.py")], env=dict(os.environ))
            async with Client(stdio_client(parameters)) as client:
                names = [item.name for item in (await client.list_tools()).tools]
                return names, [await client.call_tool(name, arguments) for name, arguments in calls]
        return asyncio.run(go())

    def test_lists_tools_and_checks(self):
        names, (good, bad, missing, relative) = self.session(
            ("check_model", {"model": str(self.dir / "cube.stl")}), ("check_model", {"model": str(self.dir / "island.stl")}),
            ("report", {"file": str(self.dir / "none.makerbot")}), ("check_model", {"model": "cube.stl"}))
        self.assertEqual(sorted(names), ["check_model", "report", "slice_model"])
        self.assertEqual(data(good)["findings"], [])
        self.assertEqual(data(bad)["findings"][0]["check"], "unsupported_island")
        self.assertTrue(missing.is_error and relative.is_error)

    @unittest.skipUnless(SLICER, "no slicer: set MAKERBOT_SLICER_HOST or run setup.sh")
    def test_slices(self):
        out = str(self.dir / "cube.makerbot")
        cube = {"model": str(self.dir / "cube.stl"), "output": out, "x": 30, "y": -20}
        _, (made, again, report, large) = self.session(
            ("slice_model", cube), ("slice_model", cube), ("report", {"file": out}),
            ("slice_model", {"model": str(self.dir / "too large.stl"), "output": str(self.dir / "large.makerbot")}))
        self.assertFalse(made.is_error, made.content)
        self.assertEqual((data(made)["layers"], data(made)["findings"]), (105, []))
        self.assertEqual(data(report)["print_bounds_mm"]["x"], [14.76, 45.24])
        self.assertTrue(again.is_error and large.is_error)
        self.assertIn("off the plate", large.content[0].text)
        self.assertEqual(sorted(path.name for path in self.dir.iterdir() if path.suffix != ".stl"), ["cube.makerbot"])

    @unittest.skipUnless(SLICER, "no slicer: set MAKERBOT_SLICER_HOST or run setup.sh")
    def test_supports_clear_findings(self):
        for name in ("shelf", "island"):
            calls = [("slice_model", {"model": str(self.dir / f"{name}.stl"), "output": str(self.dir / f"{name}{on}.makerbot"),
                                      "supports": on}) for on in (False, True)]
            _, (without, with_supports) = self.session(*calls)
            self.assertTrue(data(without)["findings"], name)
            self.assertEqual(data(with_supports)["findings"], [], name)


if __name__ == "__main__":
    unittest.main()
