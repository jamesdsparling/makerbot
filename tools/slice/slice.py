#!/usr/bin/env python3
"""Slice an STL into a .makerbot file for the Replicator (5th Generation) with MakerBot's command-line slicer.

Runs on Linux x86_64 after setup.sh (docs/slicing.md) and on a Mac after setup-mac.sh (docs/mac.md).
Prints a JSON summary. Exits with 1 if slicing fails and with 3 if the slicer is missing or can't start.
"""

import argparse
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from array import array
from pathlib import Path

BOT_TYPE = "replicator_5"
TOOL_TYPE = "mk12"
PLA_TEMPERATURE = 215
PLATE = (252.0, 199.0, 148.0)  # build volume in mm; X0 Y0 is the centre of the plate
LINE_WIDTH = 0.4  # nozzle diameter
SUPPORT_ANGLE = 68.0  # MakerBot's default for PLA, degrees from vertical
SLOW_FILL = 30  # mm/s for the fill and the inner outlines with --slow-fill; MakerBot's default is 90
EPSILON = 0.001
UNAVAILABLE = 3  # exit code: the slicer is missing or can't start


class SliceError(Exception):
    pass


class SlicerUnavailable(SliceError):
    """The slicer is missing or can't start on this computer, whatever the model is."""


def slicer_dir():
    """Return the directory made by setup.sh or setup-mac.sh."""
    default = "~/.local/share/makerbot-slicer" if sys.platform == "darwin" else "~/makerbot-slicer"
    return Path(os.environ.get("MAKERBOT_SLICER_DIR") or default).expanduser()


def read_stl(path):
    """Return the triangle corners of a binary or ASCII STL as a flat array x, y, z, x, y, z, ..."""
    data = Path(path).read_bytes()
    corners = array("f")
    if len(data) >= 84 and len(data) == 84 + 50 * struct.unpack_from("<I", data, 80)[0]:
        for triangle in struct.iter_unpack("<12x9f2x", data[84:]):
            corners.extend(triangle)
    elif data.lstrip()[:5].lower() == b"solid" and b"endsolid" in data[-1000:].lower():
        try:
            for line in data.decode("utf-8", "replace").splitlines():
                words = line.split()
                if words and words[0].lower() == "vertex":
                    x, y, z = words[1:]
                    corners.extend((float(x), float(y), float(z)))
        except (ValueError, OverflowError) as error:
            raise SliceError(f"{path}: bad vertex in ASCII STL: {error}")
    else:
        raise SliceError(f"{path}: not an STL file, or it is cut short")
    if not corners or len(corners) % 9:
        raise SliceError(f"{path}: no complete triangles")
    if not all(map(math.isfinite, corners)):
        raise SliceError(f"{path}: contains coordinates that are not numbers")
    return corners


def place(corners, x, y):
    """Move the model so its bounding box is centred on (x, y) and stands on the plate. Return its size."""
    low = [min(corners[axis::3]) for axis in range(3)]
    high = [max(corners[axis::3]) for axis in range(3)]
    size = [high[axis] - low[axis] for axis in range(3)]
    shift = (x - (low[0] + high[0]) / 2, y - (low[1] + high[1]) / 2, -low[2])
    for axis in range(3):
        corners[axis::3] = array("f", (value + shift[axis] for value in corners[axis::3]))
    return size


def write_stl(path, corners):
    with open(path, "wb") as out:
        out.write(b"\0" * 80 + struct.pack("<I", len(corners) // 9))
        for i in range(0, len(corners), 9):
            # The normal is left at zero: readers work it out from the corner order.
            out.write(struct.pack("<12x9f2x", *corners[i : i + 9]))


def sandbox():
    """Return the bubblewrap command. nix fetches it for this run only if it is not on PATH."""
    if shutil.which("bwrap"):
        return ["bwrap"]
    if shutil.which("nix"):
        return ["nix", "--extra-experimental-features", "nix-command flakes",
                "shell", "nixpkgs#bubblewrap", "-c", "bwrap"]
    raise SlicerUnavailable("bubblewrap (bwrap) not found, and no nix to fetch it with")


def linux_command(root, work):
    """Return the start of a command that runs without network and sees only root and work, the paths in there, and its environment."""
    command = sandbox() + ["--unshare-all", "--die-with-parent", "--clearenv"]
    for name in ("usr", "lib", "lib64", "etc"):
        command += ["--ro-bind", str(root / name), "/" + name]
    command += [
        "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--bind", str(work), "/work", "--chdir", "/work",
        "--setenv", "PATH", "/usr/bin", "--setenv", "HOME", "/tmp",
        "--setenv", "LC_ALL", "C.UTF-8", "--setenv", "LD_LIBRARY_PATH", "/usr/lib",
        "/usr/bin/python3.5", "/usr/bin/sliceconfig",
    ]
    return command, "/work", None


def mac_command(root, work):
    """The same for the macOS slicer. It is an Intel program that macOS runs through Rosetta, without a sandbox."""
    environment = {
        "PATH": f"{root}:/usr/bin:/bin", "HOME": str(work), "TMPDIR": str(work), "LC_ALL": "en_US.UTF-8",
        "PYTHONHOME": str(root), "PYTHONDONTWRITEBYTECODE": "1", "DYLD_LIBRARY_PATH": str(root / "lib"),
    }
    return [str(root / "python3.4m"), str(root / "sliceconfig")], str(work), environment


def check_mac_start(root, environment):
    """Raise SlicerUnavailable if one of the slicer's programs can't start, for example because macOS has no Rosetta."""
    for command in (["python3.4m", "-c", "import ctypes, jsonschema"], ["miracle_grue", "--help"], ["mbacceleration", "--help"]):
        try:
            result = subprocess.run([str(root / command[0]), *command[1:]], env=environment, stdin=subprocess.DEVNULL,
                                    capture_output=True, text=True, errors="replace", timeout=120)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise SlicerUnavailable(f"the slicer can't start: {error}")
        if result.returncode:
            raise SlicerUnavailable(f"the slicer can't start: {command[0]} (exit {result.returncode}): {result.stderr.strip()[-500:]}")


def run_slicer(root, work, overrides):
    """Run MakerBot's sliceconfig on work/model.stl."""
    mac = sys.platform == "darwin"
    command, inside, environment = (mac_command if mac else linux_command)(root, work)
    command += [
        "slice", "--machine_id", BOT_TYPE,
        "--user-overrides", json.dumps(overrides), "--input", f"{inside}/model.stl", "--output", f"{inside}/out.makerbot",
    ]
    try:
        result = subprocess.run(command, env=environment, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace")
    except OSError as error:
        raise SlicerUnavailable(f"the slicer can't start: {error}")
    if result.returncode or not (work / "out.makerbot").is_file():
        if mac:
            check_mac_start(root, environment)
        output = (result.stdout + result.stderr).strip()
        raise SliceError(f"the slicer failed (exit {result.returncode}):\n{output[-3000:]}")


def print_bounds(commands, raft_width=0.0, raft_height=0.0):
    """Return ((low, high), layers) of the printed lines, line width included.

    Lines up to raft_height are raft_width wide, others LINE_WIDTH.
    """
    low, high = [math.inf] * 3, [-math.inf] * 3
    heights = set()
    last = None
    for entry in commands:
        command = entry["command"]
        if command["function"] != "move":
            continue
        relative = command["metadata"]["relative"]
        if any(relative.values()):
            raise SliceError("the toolpath has relative moves, which this check does not understand")
        p = command["parameters"]
        now = (p["x"], p["y"], p["z"], p["a"])
        if not all(map(math.isfinite, now)):
            raise SliceError("the toolpath has coordinates that are not numbers")
        # Travel has to stay inside the build volume as well.
        if abs(now[0]) > PLATE[0] / 2 + EPSILON or abs(now[1]) > PLATE[1] / 2 + EPSILON \
                or not -EPSILON <= now[2] <= PLATE[2] + EPSILON:
            raise SliceError("a move leaves the build volume: X %.2f Y %.2f Z %.2f" % now[:3])
        if last and now[3] > last[3] and now[:2] != last[:2]:
            margin = max(raft_width if now[2] <= raft_height + EPSILON else 0, LINE_WIDTH) / 2
            for point in (last, now):
                for axis, extra in ((0, margin), (1, margin), (2, 0)):
                    low[axis] = min(low[axis], point[axis] - extra)
                    high[axis] = max(high[axis], point[axis] + extra)
            heights.add(round(now[2], 3))
        last = now
    if not heights:
        raise SliceError("the toolpath prints nothing")
    return (low, high), len(heights)


def check_on_plate(low, high, what):
    for axis, name in enumerate("XY"):
        limit = PLATE[axis] / 2
        if low[axis] < -limit - EPSILON or high[axis] > limit + EPSILON:
            raise SliceError(f"{what} is off the plate: {name} {low[axis]:.2f} to {high[axis]:.2f} mm, "
                             f"the plate is {-limit:g} to {limit:g} mm")
    if high[2] > PLATE[2] + EPSILON:
        raise SliceError(f"{what} is too high: {high[2]:.2f} mm, the limit is {PLATE[2]:g} mm")


def check_result(path):
    """Check a finished .makerbot file and return its summary."""
    with zipfile.ZipFile(path) as archive:
        meta = json.loads(archive.read("meta.json"))
        commands = json.loads(archive.read("print.jsontoolpath"))
    for key, wanted in (("bot_type", BOT_TYPE), ("tool_type", TOOL_TYPE), ("extruder_temperature", PLA_TEMPERATURE)):
        if meta.get(key) != wanted:
            raise SliceError(f"meta.json has {key} {meta.get(key)!r}, expected {wanted!r}")
    profile = meta["miracle_config"]
    raft = (profile["raftBaseWidth"], profile["raftBaseThickness"]) if profile["doRaft"] else (0.0, 0.0)
    (low, high), layers = print_bounds(commands, *raft)
    check_on_plate(low, high, "the print (raft and supports included)")
    settings = meta["printer_settings"]
    return {
        "bot_type": meta["bot_type"],
        "tool_type": meta["tool_type"],
        "material": meta["material"],
        "extruder_temperature": meta["extruder_temperature"],
        "layer_height_mm": settings["layer_height"],
        "infill_percent": round(settings["infill"] * 100, 3),
        "supports": settings["support"],
        "raft": settings["raft"],
        "fill_speed_mm_s": profile["extrusionProfiles"]["infill"]["feedrate"],
        "layers": layers,
        "duration_s": meta["duration_s"],
        "filament_mm": round(meta["extrusion_distance_mm"], 1),
        "filament_g": round(meta["extrusion_mass_g"], 2),
        "print_bounds_mm": {name: [round(low[i], 2), round(high[i], 2)] for i, name in enumerate("xyz")},
    }


def number(low, high):
    def parse(text):
        value = float(text)
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f"{text} is not between {low:g} and {high:g}")
        return value
    return parse


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("stl", type=Path, help="model, in mm")
    parser.add_argument("output", type=Path, help="file to write, ending in .makerbot")
    parser.add_argument("-x", type=number(-126, 126), default=0.0, metavar="MM",
                        help="centre of the model, mm to the right of the plate's centre (default 0)")
    parser.add_argument("-y", type=number(-99.5, 99.5), default=0.0, metavar="MM",
                        help="centre of the model, mm behind the plate's centre (default 0)")
    parser.add_argument("--layer-height", type=number(0.1, 0.3), default=0.2, metavar="MM", help="0.1 to 0.3 (default 0.2)")
    parser.add_argument("--infill", type=number(0, 100), default=10.0, metavar="PERCENT", help="0 to 100 (default 10)")
    parser.add_argument("--supports", action="store_true", help="print supports under overhangs (default: none)")
    parser.add_argument("--support-angle", type=number(10, 80), metavar="DEGREES",
                        help="with --supports: support surfaces that lean out more than this from vertical, 10 to 80 "
                             f"(default {SUPPORT_ANGLE:g}); lower means more support")
    parser.add_argument("--support-bridges", action="store_true",
                        help="with --supports: also support spans held up at both ends (default: none)")
    parser.add_argument("--no-raft", dest="raft", action="store_false", help="print without a raft (default: raft)")
    parser.add_argument("--slow-fill", action="store_true",
                        help=f"print the fill and the inner outlines at {SLOW_FILL} mm/s instead of 90 (default: off)")
    parser.add_argument("--slicer-dir", type=Path, metavar="DIR", default=slicer_dir(),
                        help="directory made by setup.sh or setup-mac.sh (default $MAKERBOT_SLICER_DIR or %(default)s)")
    args = parser.parse_args(argv)
    if args.output.suffix != ".makerbot":
        parser.error("the output file must end in .makerbot")
    if not args.supports and (args.support_angle is not None or args.support_bridges):
        parser.error("--support-angle and --support-bridges need --supports")
    if args.support_angle is None:
        args.support_angle = SUPPORT_ANGLE
    return args


def slice_model(args):
    root = (args.slicer_dir / "root").resolve()
    if not (root / ".packages").is_file():
        setup = "setup-mac.sh" if sys.platform == "darwin" else "setup.sh"
        raise SlicerUnavailable(f"no slicer in {root}: run tools/slice/{setup} first")
    corners = read_stl(args.stl)
    size = place(corners, args.x, args.y)
    half = (size[0] / 2, size[1] / 2)
    check_on_plate((args.x - half[0], args.y - half[1]), (args.x + half[0], args.y + half[1], size[2]), "the model")
    overrides = {
        "layerHeight": args.layer_height,
        "infillDensity": args.infill / 100,
        "doSupport": args.supports,
        "supportAngle": args.support_angle,
        "doSupportUnderBridges": args.support_bridges,
        "doRaft": args.raft,
    }
    if args.slow_fill:
        overrides.update({f"extrusionProfiles.{name}.feedrate": SLOW_FILL for name in ("infill", "insets")})
    with tempfile.TemporaryDirectory(prefix="makerbot-slice-") as name:
        work = Path(name)
        write_stl(work / "model.stl", corners)
        run_slicer(root, work, overrides)
        summary = check_result(work / "out.makerbot")
        # Only a checked file gets the final name.
        part = args.output.with_name(args.output.name + ".part")
        try:
            shutil.copyfile(work / "out.makerbot", part)
            os.replace(part, args.output)
        finally:
            part.unlink(missing_ok=True)
    return {"file": str(args.output), "model_size_mm": [round(value, 2) for value in size],
            "position_mm": [args.x, args.y], **summary}


def main(argv=None):
    args = parse_args(argv)
    try:
        summary = slice_model(args)
    except (SliceError, OSError, KeyError, ValueError, zipfile.BadZipFile) as error:
        print(f"slice.py: {type(error).__name__ + ': ' if not isinstance(error, SliceError) else ''}{error}", file=sys.stderr)
        return UNAVAILABLE if isinstance(error, SlicerUnavailable) else 1
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
