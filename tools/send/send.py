#!/usr/bin/env python3
"""Read the printer's status, or put a sliced .makerbot file in its internal storage, over the USB cable.

It never starts a print: do that on the printer's screen. Start it with tools/send/send. See docs/sending.md.
"""

import argparse
import importlib.util
import io
import json
import sys
import zipfile
from pathlib import Path

from printer import Printer, PrinterError
from usb_transport import UsbTransport

# Smart Extruders of type mk12, by the number the printer reports (its own table, mbcoreutils/tool_mappings.py).
MK12 = {1: "11.0", 2: "11.1", 3: "11.2", 4: "11.3", 5: "12.0", 6: "12.5", 7: "12.1", 9: "12.2", 10: "12.2.1", 11: "12.3",
        12: "12.4", 13: "12.6"}

# All that slice.py's files contain, with and without supports. Anything else could heat, move or change a setting unchecked.
FUNCTIONS = {"move", "toggle_fan", "fan_duty"}


def load_slice_checks():
    path = Path(__file__).resolve().parents[1] / "slice" / "slice.py"
    spec = importlib.util.spec_from_file_location("makerbot_slice", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_file(data):
    """Raise PrinterError unless this is a file slice.py would accept. Return its summary."""
    checks = load_slice_checks()
    try:
        summary = checks.check_result(io.BytesIO(data))
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            meta = json.loads(archive.read("meta.json"))
            commands = json.loads(archive.read("print.jsontoolpath"))
        # The temperatures meta.json may give; any of them may also be null.
        pla = checks.PLA_TEMPERATURE
        known = {"extruder_temperature": pla, "extruder_temperatures": [pla], "toolhead_0_temperature": pla,
                 "chamber_temperature": 0, "platform_temperature": 0, "build_plane_temperature": 0}
        for key, value in meta.items():
            if "temperature" in key.lower() and (key not in known or value not in (None, known[key])):
                raise checks.SliceError(f"meta.json has {key} {value!r}")
        for entry in commands:
            if entry["command"]["function"] not in FUNCTIONS:
                raise checks.SliceError(f"the toolpath has a command that is not allowed: {entry['command']['function']!r}")
    except (checks.SliceError, zipfile.BadZipFile, KeyError, TypeError, ValueError, AttributeError) as error:
        detail = "" if isinstance(error, checks.SliceError) else type(error).__name__ + ": "
        raise PrinterError(f"not sent, the file failed the checks: {detail}{error}")
    return summary


def describe(info, status):
    """Return the status as lines of text. Fields the printer leaves out are shown as unknown."""
    version = info.get("firmware_version") or {}
    lines = [f"Printer:   {info.get('machine_name', 'unknown')} ({info['bot_type']})",
             "Firmware:  " + ".".join(str(version.get(key, "?")) for key in ("major", "minor", "bugfix", "build")),
             f"API:       {info.get('api_version', 'unknown')}"]
    for tool in (status.get("toolheads") or {}).get("extruder", []):
        number = tool.get("tool_id")
        if number in MK12:
            name = f"Smart Extruder {MK12[number]} (mk12)"
        else:
            name = f"not an mk12 (number {number})" if tool.get("tool_present") else "none attached"
        lines.append(f"Extruder:  {name}, {tool.get('current_temperature', '?')} C, target {tool.get('target_temperature', '?')} C, "
                     f"filament {'present' if tool.get('filament_presence') else 'not detected'}, error {tool.get('error', '?')}")
    process = status.get("current_process")
    if process:
        lines.append(f"Doing:     {process.get('name')}, step {process.get('step')}, {process.get('progress', '?')}%")
    else:
        lines.append("Doing:     nothing (idle)")
    return "\n".join(lines)


def run(args, connect):
    data = None
    if args.command == "upload":
        # Checked and sent from the same bytes, and checked before the printer is contacted.
        data = args.file.read_bytes()
        summary = check_file(data)
        minutes = round((summary["duration_s"] or 0) / 60)
        print(f"Checked: {args.file.name}, {summary['extruder_temperature']} C, {summary['layers']} layers, about {minutes} min")
    transport = connect()
    try:
        printer = Printer(transport)
        info = printer.connect()
        if data is None:
            status = printer.status()
            print(json.dumps({"handshake": info, "system_information": status}, indent=2) if args.json else describe(info, status))
            return
        name = args.name or args.file.name

        def progress(sent, total):
            if sys.stderr.isatty():
                print(f"\r{100 * sent // total}%", end="\n" if sent == total else "", file=sys.stderr, flush=True)

        printer.upload(name, data, progress)
        print(f"{name} is in the printer's internal storage. Nothing was started: choose it on the printer's screen to print it.")
    finally:
        transport.close()


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status", help="show the printer's status; changes nothing")
    status.add_argument("--json", action="store_true", help="show everything the printer answered (includes its serial number)")
    upload = commands.add_parser("upload", help="check a file and copy it to the printer; does not print it")
    upload.add_argument("file", type=Path, help="a .makerbot file made by slice.py")
    upload.add_argument("--name", help="name on the printer, ending in .makerbot (default: the file's own name)")
    return parser.parse_args(argv)


def main(argv=None, connect=UsbTransport):
    args = parse_args(argv)
    try:
        run(args, connect)
    except (PrinterError, OSError) as error:
        print(f"send.py: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("send.py: stopped", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
