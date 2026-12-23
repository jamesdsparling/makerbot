"""Accept only .makerbot files with exactly the shape that tools/slice/slice.py produces. See docs/sending.md.

Everything is compared with what is known, nothing is searched for known dangers. A file that differs in any way is refused, also a
harmless one. The printer reads the file with its own zip and JSON code, so anything that two readers could understand differently is
refused too.
"""

import hashlib
import importlib.util
import io
import json
import math
import re
import struct
import zipfile
import zlib
from pathlib import Path

from printer import PrinterError

THUMBNAIL = re.compile(r"(isometric_)?thumbnail_[0-9]{2,4}x[0-9]{2,4}\.png")
COMMENT = b"MakerBot file"
MAX_FEEDRATE = 150  # mm/s, the slicer's travel speed and the highest in its files
# Filament, in mm. The slicer's thickest line (raft, 2.5 x 0.3 mm) takes 0.305 per mm of travel.
MAX_EXTRUSION = 0.35  # per mm of travel
MAX_EXTRA = 0.5  # on top of that; the slicer pushes 0.1 extra after each retraction
MAX_RETRACTION = 1.5  # the slicer retracts 1.0

# Settings in miracle_config that follow from the options of slice.py, with their type.
VARIABLE = {
    "doRaft": bool, "doSupport": bool, "doSupportUnderBridges": bool, "infillDensity": float, "layerHeight": float, "supportAngle": float,
    "floorThickness": float, "roofThickness": float, "maxSparseFillThickness": float, "raftModelSpacing": float,
    "raftSurfaceLayers": int, "sparseInfillPattern": str, "supportLayerHeight": float,
}
# Speeds of the fill and the inner outlines, in mm/s: the slicer's default and slice.py --slow-fill. Both always have the same one.
FILL_SPEEDS = (90, 30)
# SHA-256 of all other settings, see settings_hash(). They are the same in every file from slice.py.
SETTINGS = "ed91b0e57d386866223ef188a632445de1a935545d710c49a15512f23fb330b0"


class BadFile(Exception):
    pass


def same(value, expected):
    """Equal in type as well: 215, 215.0 and "215" differ, and so do 1 and true."""
    return json.dumps(value, sort_keys=True) == json.dumps(expected, sort_keys=True)


def expect(good, message):
    if not good:
        raise BadFile(message)


def expect_keys(value, keys, where):
    expect(isinstance(value, dict), f"{where} is not an object")
    different = sorted(set(value) ^ set(keys))
    expect(not different, f"{where} has missing or unexpected keys: {', '.join(map(repr, different[:5]))}")


def number(value, low=-1e9, high=1e9):
    return type(value) in (int, float) and low <= value <= high


def read_archive(data):
    """Return the files in the zip by name. Every byte must belong to one listed file, so all zip readers see the same."""
    files, position, listing = {}, 0, 0
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        for entry in entries:
            name = entry.orig_filename
            expect(name in ("meta.json", "print.jsontoolpath") or THUMBNAIL.fullmatch(name), f"unexpected file in the zip: {name!r}")
            expect(name not in files, f"{name} is in the zip twice")
            expect(entry.header_offset == position and not entry.flag_bits and not entry.extra and not entry.comment
                   and entry.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED), f"unusual zip structure at {name}")
            header = struct.unpack_from("<4s5H3L2H", data, position)
            expect(header[0] == b"PK\3\4" and header[2:4] == (0, entry.compress_type)
                   and header[6:] == (entry.CRC, entry.compress_size, entry.file_size, len(name), 0)
                   and data[position + 30 : position + 30 + len(name)] == name.encode(), f"the zip describes {name} in two ways")
            position += 30 + len(name) + entry.compress_size
            listing += 46 + len(name)
            files[name] = archive.read(entry)
    end = struct.pack("<4s4H2LH", b"PK\5\6", 0, 0, len(entries), len(entries), listing, position, len(COMMENT)) + COMMENT
    expect(data[position + listing :] == end, "unusual end of the zip, or data that belongs to no file")
    for name in ("meta.json", "print.jsontoolpath"):
        expect(name in files, f"no {name} in the zip")
    for name, content in files.items():
        expect(not THUMBNAIL.fullmatch(name) or content.startswith(b"\x89PNG\r\n\x1a\n"), f"{name} is not a PNG")
    return files


def read_json(data, name):
    def no_repeats(pairs):
        result = dict(pairs)
        expect(len(result) == len(pairs), f"{name} has a repeated key")
        return result

    def no_constant(text):
        raise BadFile(f"{name} contains {text}")

    return json.loads(data.decode("utf-8"), object_pairs_hook=no_repeats, parse_constant=no_constant)


def settings_hash(meta):
    """Hash machine_config and miracle_config without the settings that vary. check_meta() checks those."""
    miracle = {key: value for key, value in meta["miracle_config"].items() if key not in VARIABLE}
    # One varying value is repeated in here.
    miracle["extruderProfiles"] = [{**profile, "maxSparseFillThickness": 0} for profile in miracle["extruderProfiles"]]
    profiles = miracle["extrusionProfiles"]
    miracle["extrusionProfiles"] = {**profiles, **{name: {**profiles[name], "feedrate": FILL_SPEEDS[0]} for name in ("infill", "insets")}}
    return hashlib.sha256(json.dumps([meta["machine_config"], miracle], sort_keys=True).encode()).hexdigest()


def check_meta(meta, temperature):
    fixed = {
        "bot_type": "replicator_5", "tool_type": "mk12", "material": "PLA", "version": "1.0.0", "grue_version": "3.9.4", "thing_id": None,
        "extruder_temperature": temperature, "toolhead_0_temperature": temperature, "chamber_temperature": 0,
        "max_extrusion_flow_b_gps": 0.0,
    }
    amounts = ("duration_s", "extrusion_distance_a_mm", "extrusion_distance_mm", "extrusion_mass_a_grams", "extrusion_mass_g",
               "max_extrusion_flow_a_gps", "num_z_layers", "num_z_transitions", "total_commands")
    expect_keys(meta, {*fixed, *amounts, "uuid", "machine_config", "miracle_config", "printer_settings"}, "meta.json")
    for key, value in fixed.items():
        expect(same(meta[key], value), f"meta.json has {key} {meta[key]!r:.60}, expected {value!r}")
    for key in amounts:
        expect(number(meta[key], 0), f"meta.json has {key} {meta[key]!r:.60}")
    expect(isinstance(meta["uuid"], str) and re.fullmatch("[0-9a-f-]{36}", meta["uuid"]), "meta.json has a bad uuid")

    settings = meta["printer_settings"]
    expect_keys(settings, ("extruder_temperatures", "infill", "layer_height", "materials", "raft", "shells", "support"), "printer_settings")
    # The second extruder is one this printer does not have.
    for key, value in (("extruder_temperatures", [temperature, 0]), ("materials", ["PLA", "PLA"]), ("shells", 2)):
        expect(same(settings[key], value), f"printer_settings has {key} {settings[key]!r}, expected {value!r}")
    expect(number(settings["infill"], 0, 1) and number(settings["layer_height"], 0.1, 0.3)
           and type(settings["raft"]) is bool and type(settings["support"]) is bool, "printer_settings has a bad value")

    miracle = meta["miracle_config"]
    for key, kind in VARIABLE.items():
        value = miracle[key]
        expect(number(value, 0, 100) if kind in (int, float) else type(value) is kind and len(str(value)) < 40,
               f"miracle_config has {key} {value!r}")
    expect(all(number(profile["maxSparseFillThickness"], 0, 100) for profile in miracle["extruderProfiles"]), "bad extruderProfiles")
    speeds = [miracle["extrusionProfiles"][name]["feedrate"] for name in ("infill", "insets")]
    expect(any(same(speeds, [speed, speed]) for speed in FILL_SPEEDS), f"fill and inner outlines have speeds {speeds!r:.60}")
    expect(settings_hash(meta) == SETTINGS, "machine_config or miracle_config differs from the files slice.py makes")


def check_toolpath(commands):
    still = {"relative": {"x": False, "y": False, "z": False, "a": False}}
    expect(isinstance(commands, list), "the toolpath is not a list")
    for entry in commands:
        expect_keys(entry, ("command",), "a toolpath entry")
        command = entry["command"]
        expect_keys(command, ("function", "parameters", "metadata", "tags"), "a toolpath command")
        function, parameters = command["function"], command["parameters"]
        expect(function in ("move", "toggle_fan", "fan_duty"), f"the toolpath has a command that is not allowed: {function!r}")
        expect_keys(parameters, ("x", "y", "z", "a", "feedrate") if function == "move" else ("value",), f"a {function} command")
        if function == "move":
            good = all(map(number, parameters.values())) and 0 < parameters["feedrate"] <= MAX_FEEDRATE
        elif function == "fan_duty":
            good = number(parameters["value"], 0, 1)
        else:
            good = type(parameters["value"]) is bool
        expect(good, f"a {function} command has bad parameters: {parameters!r}")
        expect(same(command["metadata"], still if function == "move" else {}), f"a {function} command has unexpected metadata")
        expect(isinstance(command["tags"], list) and all(isinstance(tag, str) for tag in command["tags"]), "bad tags in the toolpath")


def check_extrusion(commands, meta):
    """Compare the extruder positions with the distance travelled and with the amount in meta.json."""
    moves = [entry["command"]["parameters"] for entry in commands if entry["command"]["function"] == "move"]
    expect(moves, "the toolpath has no moves")
    # The extruder starts at 0. Filament pushed back after a retraction is not new, so only positions above the highest one count.
    highest, spare, place = 0, MAX_EXTRA, None
    for move in moves:
        previous, place = place, [move[axis] for axis in "xyz"]
        travel = math.dist(previous, place) if previous else 0
        new = max(0, move["a"] - highest)
        highest += new
        # Travel allows extrusion only during the same move; what it leaves unused is kept up to MAX_EXTRA.
        spare = min(MAX_EXTRA, spare + travel * MAX_EXTRUSION - new)
        expect(spare >= 0, f"a move extrudes too much: {new:g} mm of filament in {travel:g} mm of travel")
        expect(highest - move["a"] <= MAX_RETRACTION, f"a move retracts too much: {highest - move['a']:g} mm of filament")
    for key in ("extrusion_distance_mm", "extrusion_distance_a_mm"):
        expect(abs(moves[-1]["a"] - meta[key]) <= 0.01,
               f"the toolpath extrudes {moves[-1]['a']:g} mm, but meta.json has {key} {meta[key]:g}")


def load_slice_checks():
    path = Path(__file__).resolve().parents[1] / "slice" / "slice.py"
    spec = importlib.util.spec_from_file_location("makerbot_slice", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_file(data):
    """Raise PrinterError unless data is a file as slice.py makes them, with every move inside the build volume. Return its summary."""
    checks = load_slice_checks()
    try:
        files = read_archive(data)
        meta = read_json(files["meta.json"], "meta.json")
        check_meta(meta, checks.PLA_TEMPERATURE)
        commands = read_json(files["print.jsontoolpath"], "the toolpath")
        check_toolpath(commands)
        check_extrusion(commands, meta)
        return checks.check_result(io.BytesIO(data))
    except (BadFile, checks.SliceError) as error:
        raise PrinterError(f"not sent, the file failed the checks: {error}")
    except (zipfile.BadZipFile, zlib.error, struct.error, EOFError, LookupError, TypeError, ValueError, AttributeError,
            NotImplementedError, OverflowError, RuntimeError) as error:
        raise PrinterError(f"not sent, the file failed the checks: {type(error).__name__}: {error}")
