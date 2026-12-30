#!/usr/bin/env python3
"""Tests for the plate picker. With PLACE_LIVE=1 they also slice, on this computer or the Linux machine (see tools/slice/slice_host.py)."""

import http.client
import io
import json
import os
import re
import resource
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "slice")]
sys.dont_write_bytecode = True  # keep the checkout clean
import place
import slice_host
from test_slice import box, leaning, move
import slice as slicer

CHROME = next(filter(None, map(shutil.which, (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "google-chrome", "chromium"))), None)
SETTINGS = {"layer_height": "0.2", "infill": "10", "raft": "true", "supports": "false"}


def stl(corners):
    with tempfile.NamedTemporaryFile() as file:
        slicer.write_stl(file.name, corners)
        return Path(file.name).read_bytes()


def fake_slice(model, x, y, settings):
    if abs(x) > 100:
        raise slice_host.SliceFailed("the print is off the plate")
    commands = [move(-125, -99, 0.3, 0), move(x - 10, y, 0.3, 0), move(x + 10, y, 0.3, 1), move(x, y, 0.5, 1), move(x, y + 5, 0.5, 2)]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("meta.json", json.dumps({"miracle_config": {"raftBaseWidth": 2.5, "doRaft": settings["raft"]}}))
        archive.writestr("print.jsontoolpath", json.dumps(commands))
    return out.getvalue(), {"print_bounds_mm": {"x": [x - 11.25, x + 11.25], "y": [y - 1.25, y + 5.2], "z": [0.3, 0.5]},
                            "duration_s": 60, "filament_g": 1.0, "model_size_mm": [20, 20, 20], "sliced_on": "this computer"}


class Picker(unittest.TestCase):
    slice_with = staticmethod(fake_slice)

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name) / "prints"
        self.start()

    def start(self):
        self.server = place.make_server(0, self.dir, self.slice_with)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, path, query=None, body=b"", status=200, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port)
        self.addCleanup(connection.close)
        url = path + "?" + "&".join(f"{k}={v}" for k, v in (query or {}).items())
        method = "GET" if path in ("/", "/api/state") else "POST"
        connection.request(method, url, body, {"X-Place": "1"} if headers is None else headers)
        response = connection.getresponse()
        data = response.read()
        self.assertEqual(response.status, status, data[:500])
        return data if path == "/" else json.loads(data)


class Local(Picker):
    cube = stl(box((20, 20, 20), origin=(50, 0, 0)))

    def add(self, **query):
        return self.call("/api/slice", {**SETTINGS, "name": "cube.stl", "x": 30, "y": -40, **query}, self.cube)

    def test_preview(self):
        answer = self.call("/api/preview", SETTINGS, self.cube)
        self.assertEqual(answer["contact"], {"width": 2.5, "lines": [[-10, 0, 10, 0]]})
        points = place.array("f", place.base64.b64decode(answer["shadow"]))
        self.assertEqual((len(points), min(points), max(points)), (72, -10, 10))
        self.assertEqual(os.listdir(self.dir), [])

    def test_slice_and_history(self):
        first, second = self.add(), self.add(raft="false")
        self.assertEqual((first["file"], second["file"]), ("cube.makerbot", "cube-2.makerbot"))
        self.assertEqual((first["contact"]["lines"], first["printed"]), ([[20, -40, 40, -40]], False))
        self.assertEqual(second["contact"]["width"], 0.4)
        self.call("/api/printed", {"id": first["id"], "value": "true"})
        self.start()  # a new session
        self.assertEqual([e["printed"] for e in self.call("/api/state")["prints"]], [True, False])
        self.assertEqual([e["printed"] for e in self.call("/api/clear")["prints"]], [False, False])
        self.assertEqual([e["id"] for e in self.call("/api/remove", {"id": first["id"]})["prints"]], [second["id"]])
        self.assertTrue((self.dir / "cube.makerbot").exists())
        self.assertIn("error", self.call("/api/printed", {"id": first["id"], "value": "true"}, status=422))

    def test_refuses(self):
        for query, body in (({"x": 120}, self.cube), ({"x": "nan"}, self.cube), ({"infill": "x"}, self.cube), ({}, b""),
                            ({"support_angle": "50"}, self.cube), ({"support_bridges": "true"}, self.cube),
                            ({"supports": "true", "support_angle": "nan"}, self.cube)):
            self.call("/api/slice", {**SETTINGS, "name": "a", **query}, body, status=422)
        self.call("/api/preview", SETTINGS, b"not an stl", status=422)
        self.assertEqual(self.call("/api/state")["prints"], [])

    def test_options(self):
        """The options that reach slice.py. Without the new settings they are the same as before."""
        plain = ["-x", "1.00", "-y", "2.00", "--layer-height", "0.2", "--infill", "10"]
        for query, extra in (({}, []), ({"slow_fill": "true"}, ["--slow-fill"]), ({"supports": "true"}, ["--supports"]),
                             ({"supports": "true", "support_angle": "50", "support_bridges": "true"},
                              ["--supports", "--support-bridges", "--support-angle", "50"])):
            with mock.patch.object(slice_host, "slice_stl") as run:
                place.slice_stl(b"", 1, 2, place.parse_settings({**SETTINGS, **query})[0])
            self.assertEqual(run.call_args.args[1], plain + extra)

    def test_file_name_stays_in_the_directory(self):
        self.assertEqual(self.add(name="..%2F..%2Fa%3Bb.stl")["file"], "a_b.makerbot")
        self.assertEqual(self.add(name="..")["file"], "model.makerbot")

    def test_other_sites_are_refused(self):
        self.call("/api/clear", status=403, headers={})
        self.call("/api/state", status=403, headers={"Host": "evil.example"})
        self.call("/api/clear", status=403, headers={"X-Place": "1", "Origin": "http://evil.example"})
        self.call("/api/clear", headers={"X-Place": "1", "Origin": f"http://127.0.0.1:{self.port}"})
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_damaged_list_is_not_overwritten(self):
        (self.dir / "place.json").write_text("{")
        with self.assertRaises(ValueError):
            place.Store(self.dir)
        self.assertEqual((self.dir / "place.json").read_text(), "{")


    def test_failed_write_leaves_no_file(self):
        first = self.add()
        limits = resource.getrlimit(resource.RLIMIT_FSIZE)
        resource.setrlimit(resource.RLIMIT_FSIZE, (100, limits[1]))  # a real write error after 100 bytes
        try:
            with mock.patch.object(place.Handler, "log_error"):
                self.call("/api/slice", {**SETTINGS, "name": "cube.stl"}, self.cube, status=500)
        finally:
            resource.setrlimit(resource.RLIMIT_FSIZE, limits)
        self.assertEqual(sorted(os.listdir(self.dir)), ["cube.makerbot", "place.json"])
        for broken in (mock.patch.object(place.os, "replace", side_effect=OSError("disk full")),
                       mock.patch.object(place.Store, "save", side_effect=OSError("disk full"))):
            with broken, mock.patch.object(place.Handler, "log_error"):
                self.assertIn("disk full", self.call("/api/slice", {**SETTINGS, "name": "cube.stl"}, self.cube, status=500)["error"])
            self.assertEqual(sorted(os.listdir(self.dir)), ["cube.makerbot", "place.json"])
        self.assertEqual(self.call("/api/state")["prints"], [first])


@unittest.skipUnless(CHROME, "needs Chrome")
class Page(Picker):
    """Runs the real page in headless Chrome, with a script added that uses it and leaves its result in the document."""

    def run_page(self, script):
        page = (HERE / "page.html").read_text() + """<script type="module">
          const set = (id, value) => {
            const field = $(id);
            if (field.type === "checkbox") field.checked = value; else field.value = value;
            field.dispatchEvent(new Event("change"));
          };
          const idle = async () => { do await new Promise(done => setTimeout(done, 50)); while (busy); };
          const choose = async () => {
            const files = new DataTransfer();
            files.items.add(new File([await (await fetch("/cube.stl")).arrayBuffer()], "cube.stl"));
            $("file").files = files.files;
            $("file").dispatchEvent(new Event("change"));
          };
          let result;
          try { result = await (async () => { %s })(); } catch (error) { result = String(error); }
          document.body.innerHTML = "<pre id=result>" + btoa(JSON.stringify(result)) + "</pre>";
        </script>""" % script
        cube = stl(box((20, 20, 20)))

        class Handler(place.Handler):
            def do_GET(self):
                self.answer({"/": lambda: page.encode(), "/cube.stl": lambda: cube, "/api/state": self.state})

        self.server.RequestHandlerClass = Handler
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
            result = subprocess.run([CHROME, "--headless=new", f"--user-data-dir={profile}", "--no-first-run", "--disable-gpu",
                                     "--virtual-time-budget=20000", "--dump-dom", f"http://127.0.0.1:{self.port}/"],
                                    capture_output=True, text=True, timeout=60)
        found = re.search(r'<pre id="result">([^<]*)</pre>', result.stdout)
        self.assertTrue(found, result.stdout[-500:] + result.stderr[-500:])
        return json.loads(place.base64.b64decode(found[1]))

    def test_slices_what_it_shows_after_an_invalid_setting(self):
        result = self.run_page("""
          const seen = [];
          const look = () => seen.push([model && model.contact.width, !$("slice").disabled, $("fallback").hidden]);
          $("raft").checked = false;
          await choose(); await idle(); look();
          set("layer_height", "0.12"); await idle(); look();
          set("layer_height", "0.5"); set("raft", true); await idle(); look();
          set("layer_height", "0.2"); await idle(); look();
          $("slice").click(); await idle();
          return seen;""")
        self.assertEqual(result, [[0.4, True, False], [0.4, True, False], [None, False, True], [2.5, True, False]])
        self.assertEqual([e["contact"]["width"] for e in self.server.store.prints], [2.5])

    def test_invalid_setting_drops_a_running_preview(self):
        result = self.run_page("""
          const real = window.call;
          let release;
          window.call = async (...job) => { const answer = await real(...job); await new Promise(go => { release = go; }); return answer; };
          await choose();
          while (!release) await new Promise(done => setTimeout(done, 20));
          set("infill", "500");
          release();
          await new Promise(done => setTimeout(done, 100));
          return [model, $("slice").disabled, $("status").className];""")
        self.assertEqual(result, [None, True, "error"])

    def test_support_options_and_slow_fill(self):
        result = self.run_page("""
          const seen = [];
          const look = () => seen.push([$("support_angle").checkVisibility(), $("command").textContent.split("--infill 10")[1]]);
          await choose(); await idle(); look();
          set("supports", true); await idle(); look();
          set("support_angle", "50"); set("support_bridges", true); set("slow_fill", true); await idle(); look();
          $("slice").click(); await idle();
          set("support_angle", "5"); await idle(); seen.push([$("slice").disabled, $("status").className]);
          set("supports", false); await idle(); look();
          $("slice").click(); await idle();
          return seen;""")
        self.assertEqual(result, [[False, ""], [True, " --supports --support-angle 68"],
                                  [True, " --supports --support-angle 50 --support-bridges --slow-fill"], [True, "error"], [False, " --slow-fill"]])
        first, second = (entry["settings"] for entry in self.server.store.prints)
        self.assertEqual((first["support_angle"], first["support_bridges"], first["slow_fill"]), (50, True, True))
        self.assertEqual((second["supports"], second["support_bridges"], second["slow_fill"]), (False, False, True))
        self.assertNotIn("support_angle", second)

    def test_slices_with_the_settings_of_the_outline(self):
        # A field changed without the page noticing must not reach the slicer.
        self.run_page("""await choose(); await idle(); $("raft").checked = false; $("slice").click(); await idle(); return true;""")
        self.assertEqual([e["contact"]["width"] for e in self.server.store.prints], [2.5])


@unittest.skipUnless(os.environ.get("PLACE_LIVE"), "set PLACE_LIVE=1 to slice")
class Live(Picker):
    slice_with = staticmethod(place.slice_stl)
    bracket = stl(box((60, 15, 8)) + box((15, 40, 8), origin=(0, 14.9, 0)))

    def test_prints_where_the_view_showed_it(self):
        for raft in ("true", "false"):
            query = {**SETTINGS, "raft": raft}
            shown = self.call("/api/preview", query, self.bracket)
            entry = self.call("/api/slice", {**query, "name": "bracket.stl", "x": 61, "y": -47}, self.bracket)
            for axis, offset in (("x", 61), ("y", -47)):
                for before, after in zip(shown["summary"]["print_bounds_mm"][axis], entry["bounds"][axis]):
                    self.assertAlmostEqual(before + offset, after, delta=0.05)
            self.assertEqual(len(shown["contact"]["lines"]), len(entry["contact"]["lines"]))
            for before, after in zip(shown["contact"]["lines"], entry["contact"]["lines"]):
                for value, offset, now in zip(before, (61, -47, 61, -47), after):
                    self.assertAlmostEqual(value + offset, now, delta=0.05)

    def test_support_angle_and_slow_fill(self):
        """A 55 degree overhang gets support at 50 and not at the default. Only slower fill changes the fill speed."""
        model = stl(leaning(55))
        def shown(**query):
            return self.call("/api/preview", {**SETTINGS, "raft": "false", **query}, model)
        plain, default, low = shown(), shown(supports="true", support_angle="68"), shown(supports="true", support_angle="50")
        self.assertEqual(default["contact"], plain["contact"])
        self.assertGreater(len(low["contact"]["lines"]), len(plain["contact"]["lines"]))
        self.assertGreater(low["summary"]["filament_mm"], plain["summary"]["filament_mm"])
        self.assertEqual((plain["summary"]["fill_speed_mm_s"], shown(slow_fill="true")["summary"]["fill_speed_mm_s"]), (90, 30))

    def test_refuses_off_plate(self):
        answer = self.call("/api/slice", {**SETTINGS, "name": "b", "x": 94, "y": 0}, self.bracket, status=422)
        self.assertRegex(answer["error"], "off the plate|leaves the build volume")

    def test_says_where_it_was_sliced(self):
        entry = self.call("/api/slice", {**SETTINGS, "name": "bracket.stl"}, self.bracket)
        self.assertRegex(entry["sliced_on"], "^this computer$|^the Linux machine .*, because the slicer on this computer is not available")


if __name__ == "__main__":
    unittest.main()
