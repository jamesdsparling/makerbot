#!/usr/bin/env python3
"""Tests for slice_host.py. No other machine is contacted: ssh is replaced by a program that runs the command here."""

import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # keep the checkout clean
import slice_host
import slice as tool
from test_slice import box

SET_UP = (tool.slicer_dir() / "root/.packages").is_file()
MADE = "import sys, pathlib; pathlib.Path(sys.argv[2]).write_bytes(b'%s'); print('{\"options\": %%d}' %% len(sys.argv[3:]))"


class Dispatch(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.log = self.dir / "ssh.log"
        self.program("ssh", f'#!/bin/sh\necho "$5" >>"{self.log}"\nshift 6\neval "$1"\n')
        self.program("far/tool/slice.py", f"#!{sys.executable}\n" + MADE % "far")
        self.here(MADE % "here")
        environment = {"PATH": f"{self.dir}:{os.environ['PATH']}", "MAKERBOT_SLICER_DIR": str(self.dir / "far")}
        patch = mock.patch.dict(os.environ, environment)
        patch.start()
        self.addCleanup(patch.stop)

    def program(self, name, text):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def here(self, text):
        """Replace slice.py on this computer."""
        (self.dir / "here.py").write_text(text)
        patch = mock.patch.object(slice_host, "SCRIPT", self.dir / "here.py")
        patch.start()
        self.addCleanup(patch.stop)

    def fail(self, code, message):
        return f"import sys; print('slice.py: {message}', file=sys.stderr); sys.exit({code})"

    def test_this_computer_first(self):
        made, summary = slice_host.slice_stl(b"stl", ["-x", "1"], "far")
        self.assertEqual((made, summary), (b"here", {"options": 2, "sliced_on": "this computer"}))
        self.assertFalse(self.log.exists())

    def test_other_machine_if_there_is_no_slicer_here(self):
        self.here(self.fail(3, "no slicer"))
        made, summary = slice_host.slice_stl(b"stl", ["-x", "1", "a b"], "far")
        self.assertEqual((made, summary["options"]), (b"far", 3))
        self.assertEqual(summary["sliced_on"], "the Linux machine (far), because the slicer on this computer is not available (no slicer)")

    def test_a_slicing_error_is_not_tried_elsewhere(self):
        self.here(self.fail(1, "off the plate"))
        with self.assertRaisesRegex(slice_host.SliceFailed, "^off the plate$"):
            slice_host.slice_stl(b"stl", [], "far")
        self.assertFalse(self.log.exists())

    def test_a_slicing_error_on_the_other_machine(self):
        self.here(self.fail(3, "no slicer"))
        self.program("far/tool/slice.py", f"#!{sys.executable}\n" + self.fail(1, "off the plate"))
        with self.assertRaisesRegex(slice_host.SliceFailed, "(?s)^off the plate\n.*Linux machine.*no slicer"):
            slice_host.slice_stl(b"stl", [], "far")

    def test_no_slicer_anywhere(self):
        self.here(self.fail(3, "no slicer"))
        with self.assertRaisesRegex(slice_host.SliceFailed, "no slicer.*no other machine"):
            slice_host.slice_stl(b"stl", [], "")
        self.program("ssh", "#!/bin/sh\necho 'no route' >&2\nexit 255\n")
        with self.assertRaisesRegex(slice_host.SliceFailed, "no slicer.*can't reach it: no route"):
            slice_host.slice_stl(b"stl", [], "far")

    def test_timeout_stops_everything(self):
        mark = self.dir / "mark"
        self.here(f"import subprocess; subprocess.run(['sh', '-c', 'sleep 2; touch {mark}'])")
        with mock.patch.object(slice_host, "TIMEOUT", 0.5), self.assertRaisesRegex(slice_host.SliceFailed, "did not finish"):
            slice_host.slice_stl(b"stl", [], "far")
        time.sleep(2.5)
        self.assertFalse(mark.exists())


@unittest.skipUnless(SET_UP, "needs the slicer on this computer")
class Real(unittest.TestCase):
    """The real slicer here, with the name of the other machine wrong."""

    def setUp(self):
        with tempfile.NamedTemporaryFile() as file:
            tool.write_stl(file.name, box((20, 20, 20)))
            self.cube = Path(file.name).read_bytes()

    def test_cube_without_the_linux_machine(self):
        made, summary = slice_host.slice_stl(self.cube, [], "nobody@no-such-host.invalid")
        self.assertEqual((summary["sliced_on"], summary["layers"], made[:2]), ("this computer", 105, b"PK"))

    def test_refused_model(self):
        with self.assertRaisesRegex(slice_host.SliceFailed, "^the model is off the plate"):
            slice_host.slice_stl(self.cube, ["-x", "120"], "nobody@no-such-host.invalid")

    @unittest.skipUnless(sys.platform == "darwin", "tests the macOS slicer")
    def test_slicer_that_cannot_start(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve() / "root"
            root.mkdir()
            for path in (tool.slicer_dir() / "root").iterdir():
                if path.name != "miracle_grue":
                    (root / path.name).symlink_to(path)
            (root / "miracle_grue").write_bytes(b"\xcf\xfa\xed\xfe")
            (root / "miracle_grue").chmod(0o755)
            with mock.patch.dict(os.environ, MAKERBOT_SLICER_DIR=name), self.assertRaisesRegex(slice_host.SliceFailed, "can't start"):
                slice_host.slice_stl(self.cube, [], "nobody@no-such-host.invalid")


if __name__ == "__main__":
    unittest.main()
