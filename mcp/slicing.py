"""Run tools/slice/slice.py, on this machine or over ssh, and read the files it makes."""

import importlib.util
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import numpy as np
import shapely

import checks

SCRIPT = Path(__file__).resolve().parent.parent / "tools" / "slice" / "slice.py"
TIMEOUT = 900

_spec = importlib.util.spec_from_file_location("makerbot_slice", SCRIPT)
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)


class ToolProblem(Exception):
    """A problem to show to the agent."""


# Runs on the slicing machine. The model arrives on stdin and the finished file leaves on stdout.
REMOTE = """set -e
d=$(mktemp -d "${TMPDIR:-/tmp}/makerbot-mcp.XXXXXX")
trap 'rm -rf "${d:?}"' EXIT
cat >"$d/model.stl"
"${MAKERBOT_SLICER_DIR:-$HOME/makerbot-slicer}/tool/slice.py" "$d/model.stl" "$d/out.makerbot" "$@" >"$d/log"
cat "$d/out.makerbot"
"""


def model_path(text):
    path = Path(text).expanduser()
    if not path.is_absolute():
        raise ToolProblem(f"{text}: give an absolute path")
    if path.suffix.lower() != ".stl":
        raise ToolProblem(f"{text}: only STL models are supported")
    if not path.is_file():
        raise ToolProblem(f"{text}: no such file")
    return path


def placed(path, x, y):
    corners = tool.read_stl(path)
    size = tool.place(corners, x, y)
    return corners, [round(value, 2) for value in size]


def run(stl, output, options):
    host = os.environ.get("MAKERBOT_SLICER_HOST")
    if not host:
        command = [sys.executable, str(SCRIPT), str(stl), str(output), *options]
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=TIMEOUT)
    else:
        if host.startswith("-"):
            raise ToolProblem("MAKERBOT_SLICER_HOST is not a host name")
        remote = shlex.join(["sh", "-c", REMOTE, "sh", *options])
        with open(stl, "rb") as model, open(output, "wb") as out:
            result = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, remote],
                                    stdin=model, stdout=out, stderr=subprocess.PIPE, timeout=TIMEOUT)
    if result.returncode:
        where = f"on {host}" if host else "on this machine"
        raise ToolProblem(f"slicing {where} failed:\n{result.stderr.decode('utf-8', 'replace').strip()[-3000:]}")


def move_into_place(made, target, overwrite):
    if overwrite:
        os.replace(made, target)
        return
    # The file may have appeared while slicing. Unlike a check and a move, these fail if it exists.
    try:
        try:
            os.link(made, target)
        except FileExistsError:
            raise
        except OSError:  # no hard links on this disk, such as a FAT USB stick
            with open(made, "rb") as source, open(target, "xb") as out:
                try:
                    shutil.copyfileobj(source, out)
                except BaseException:
                    target.unlink()
                    raise
    except FileExistsError:
        raise ToolProblem(f"{target} was created by something else while slicing; choose another name or set overwrite")


def slice_model(stl, output, x, y, layer_height, infill, supports, raft, overwrite):
    stl = model_path(stl)
    target = Path(output).expanduser()
    if not target.is_absolute() or target.suffix != ".makerbot":
        raise ToolProblem(f"{output}: give an absolute path that ends in .makerbot")
    if not target.parent.is_dir():
        raise ToolProblem(f"{target.parent}: no such directory")
    if target.exists() and not overwrite:
        raise ToolProblem(f"{target} exists; choose another name or set overwrite")
    corners, size = placed(stl, x, y)
    options = ["-x", repr(float(x)), "-y", repr(float(y)), "--layer-height", repr(float(layer_height)), "--infill", repr(float(infill))]
    options += ["--supports"] * supports + ["--no-raft"] * (not raft)
    # Next to the target, so that the finished file can be moved into place in one step.
    with tempfile.TemporaryDirectory(prefix=".makerbot-mcp-", dir=target.parent) as name:
        made = Path(name) / "out.makerbot"
        run(stl, made, options)
        summary = report(made)
        findings, notes = checks.check(corners, layer_height, raft, support_lines(made) if supports else None)
        move_into_place(made, target, overwrite)
    return {**summary, "file": str(target), "model_size_mm": size, "position_mm": [x, y], "findings": findings, "notes": notes}


def report(path):
    """Describe a finished .makerbot file. Raises SliceError if it isn't for this printer or leaves the build volume."""
    summary = tool.check_result(path)
    with zipfile.ZipFile(path) as archive:
        meta = json.loads(archive.read("meta.json"))
    minutes = round(summary["duration_s"] / 60)
    bounds = summary["print_bounds_mm"]
    return {
        "file": str(path),
        **summary,
        "print_time": f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min",
        "print_size_mm": {axis: round(high - low, 2) for axis, (low, high) in bounds.items()},
        "shells": meta["printer_settings"]["shells"],
        "slicer_version": meta["grue_version"],
    }


def support_lines(path):
    """Return a function that gives the support lines printed within 1 mm below a height of the model."""
    with zipfile.ZipFile(path) as archive:
        meta = json.loads(archive.read("meta.json"))
        commands = json.loads(archive.read("print.jsontoolpath"))
    raft = checks.RAFT_HEIGHT if meta["printer_settings"]["raft"] else 0.0
    segments, heights, last = [], [], None
    for entry in commands:
        command = entry["command"]
        if command["function"] != "move":
            continue
        p = command["parameters"]
        # The raft has lines tagged Support as well; they are at or below height 0.
        if last and "Support" in command["tags"] and p["z"] > raft + 0.001 and p["a"] > last["a"] and (p["x"], p["y"]) != (last["x"], last["y"]):
            segments.append(((last["x"], last["y"]), (p["x"], p["y"])))
            heights.append(p["z"] - raft)
        last = p
    lines = shapely.linestrings(np.array(segments).reshape(-1, 2, 2)) if segments else np.array([])
    heights = np.array(heights)
    return lambda z: lines[(heights > z - 1) & (heights <= z + 0.3)] if len(lines) else lines


def check_model(stl, x, y, layer_height, raft):
    corners, size = placed(model_path(stl), x, y)
    findings, notes = checks.check(corners, layer_height, raft)
    return {"file": str(stl), "model_size_mm": size, "position_mm": [x, y], "findings": findings, "notes": notes}
