#!/usr/bin/env python3
"""Tests for send.py. They use simulator.py and a pretend pyusb, and never open a USB device."""

import contextlib
import errno
import io
import json
import os
import re
import signal
import sys
import tempfile
import types
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import file_check
import printer as client
import send
import usb_transport
from simulator import HANDSHAKE, STATUS, SimulatedPrinter

DATA = bytes(i * 7 % 251 for i in range(client.BLOCK * 2 + 1000))
REAL_SETTINGS = file_check.SETTINGS
READ_ONLY = {"handshake", "get_system_information", "birdwing_list"}
UPLOAD = READ_ONLY | {"put_init", "put_raw", "put_term"}


MIRACLE = {"doRaft": False, "raftBaseWidth": 2.5, "raftBaseThickness": 0.3, "doSupport": False, "doSupportUnderBridges": False,
           "infillDensity": 0.1, "layerHeight": 0.2, "supportAngle": 68.0, "floorThickness": 0.8, "roofThickness": 0.8,
           "maxSparseFillThickness": 0.4, "raftModelSpacing": 0.29, "raftSurfaceLayers": 2, "sparseInfillPattern": "linear",
           "supportLayerHeight": 0.2, "extruderTemp0": 215, "extruderProfiles": [{"feedDiameter": 1.77, "maxSparseFillThickness": 0.4}],
           "extrusionProfiles": {"infill": {"feedrate": 90, "fanSpeed": 0.5}, "insets": {"feedrate": 90, "fanSpeed": 0.5},
                                 "outlines": {"feedrate": 20, "fanSpeed": 0.5}}}
META = {"bot_type": "replicator_5", "tool_type": "mk12", "material": "PLA", "version": "1.0.0", "grue_version": "3.9.4", "thing_id": None,
        "extruder_temperature": 215, "toolhead_0_temperature": 215, "chamber_temperature": 0, "max_extrusion_flow_b_gps": 0.0,
        "duration_s": 460.5, "extrusion_distance_a_mm": 1.0, "extrusion_distance_mm": 1.0, "extrusion_mass_a_grams": 1.0,
        "extrusion_mass_g": 1.0, "max_extrusion_flow_a_gps": 0.01, "num_z_layers": 2, "num_z_transitions": 1, "total_commands": 4,
        "uuid": "481fcb07-24ee-4537-ae57-4ed8b3a56a80", "miracle_config": MIRACLE,
        "machine_config": {"extruder_profiles": {"mk12": {"materials": {"pla": {"temperature": 215}}}}},
        "printer_settings": {"extruder_temperatures": [215, 0], "infill": 0.1, "layer_height": 0.2, "materials": ["PLA", "PLA"],
                             "raft": False, "shells": 2, "support": False}}
SETTINGS = file_check.settings_hash(META)  # the made-up settings above, in place of the slicer's
PNG = b"\x89PNG\r\n\x1a\n"


def command(function, parameters, metadata=None):
    return {"command": {"function": function, "parameters": parameters, "tags": [], "metadata": metadata or {}}}


def move(x, y, z, a, **extra):
    return command("move", {"x": x, "y": y, "z": z, "a": a, "feedrate": 50.0, **extra}, {"relative": dict.fromkeys("xyza", False)})


TOOLPATH = [move(0.0, 0.0, 0.2, 0.0), move(10.0, 0.0, 0.2, 1.0), command("toggle_fan", {"value": True}),
            command("fan_duty", {"value": 0.5})]


def changed(value, path, new):
    """Copy value with the item at path set to new."""
    value = json.loads(json.dumps(value))
    place = value
    for key in path[:-1]:
        place = place[key]
    place[path[-1]] = new
    return value


def packed(*entries):
    out = io.BytesIO()
    with warnings.catch_warnings(), zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        warnings.simplefilter("ignore")  # about the repeated names
        archive.comment = b"MakerBot file"
        for name, content in entries:
            archive.writestr(name, content if isinstance(content, (bytes, str)) else json.dumps(content))
    return out.getvalue()


def makerbot_file(meta=META, toolpath=TOOLPATH, extra=()):
    return packed(("print.jsontoolpath", toolpath), ("meta.json", meta), *extra)


def connected(simulated, timeout=0.05):
    result = client.Printer(simulated, timeout)
    result.connect()
    return result


class Calls(unittest.TestCase):
    def test_only_the_listed_calls_exist(self):
        self.assertEqual(set(client.ALLOWED), UPLOAD)

    def test_other_calls_are_never_sent(self):
        simulated = SimulatedPrinter()
        printer = connected(simulated)
        before = len(simulated.calls)
        for method in ("print", "print_again", "process_method", "brooklyn_upload", "preheat", "load_filament", "home", "park",
                       "machine_action_command", "machine_query_command", "update_mac_address", "set_keys", "cancel",
                       "reset_to_factory", "toggle_sound", "change_machine_name", "PUT_INIT", "", None):
            with self.assertRaises(client.NotAllowed):
                printer.call(method, {})
        self.assertEqual(len(simulated.calls), before)

    def test_parameters_are_checked(self):
        init = {"file_path": "/things/a.makerbot", "file_id": 1, "block_size": client.BLOCK, "length": 5}
        client.encode("put_init", init, 1)
        for path in ("/firmware/a.makerbot", "/things/../firmware/a.makerbot", "/current_thing/a.makerbot", "/things/a.zip",
                     "/things/x/a.makerbot", "things/a.makerbot", "/things/a.makerbot\n", "/things/.makerbot", None):
            with self.assertRaises(client.NotAllowed):
                client.encode("put_init", {**init, "file_path": path}, 1)
        for method, params, block in (("put_init", {**init, "extra": 1}, None), ("put_init", {}, None), ("put_init", init, b"x"),
                                      ("put_init", {**init, "length": True}, None), ("birdwing_list", {"path": "/"}, None),
                                      ("handshake", {"username": "x"}, None), ("put_raw", {"file_id": 1, "length": 2}, b"x"),
                                      ("put_raw", {"file_id": 1, "length": 1}, None)):
            with self.assertRaises(client.NotAllowed):
                client.encode(method, params, 1, block)

    def test_only_the_client_writes_to_a_transport(self):
        directory = Path(send.__file__).parent
        writes = {path.name: len(re.findall(r"transport\.write\(", path.read_text())) for path in directory.glob("*.py")
                  if path.name != Path(__file__).name}
        self.assertEqual({name: count for name, count in writes.items() if count}, {"printer.py": 2})


class Upload(unittest.TestCase):
    def test_file_arrives_byte_for_byte(self):
        for size in (1, 512, client.BLOCK - 1, client.BLOCK, client.BLOCK + 1, len(DATA)):
            simulated = SimulatedPrinter()
            connected(simulated).upload("a.makerbot", DATA[:size])
            self.assertEqual(simulated.files, {"things/a.makerbot": DATA[:size]})
            self.assertLessEqual({method for method, _ in simulated.calls}, UPLOAD)

    def fails(self, simulated, error, text):
        with self.assertRaisesRegex(error, text) as caught:
            connected(simulated).upload("a.makerbot", DATA)
        return str(caught.exception)

    def test_damaged_file_is_refused_and_gone(self):
        simulated = SimulatedPrinter(flip_byte=40000)
        self.assertNotIn("incomplete", self.fails(simulated, client.Refused, "crc check"))
        self.assertEqual(simulated.files, {})

    def test_disconnect(self):
        text = self.fails(SimulatedPrinter(drop_after=50000), client.PrinterError, "^lost the connection")
        self.assertIn("incomplete a.makerbot", text)
        self.assertIn("Wait 10 seconds", text)

    def test_refusals(self):
        for method in ("put_init", "put_raw", "put_term"):
            simulated = SimulatedPrinter(refuse={method: (45, "Open for write failure")})
            text = self.fails(simulated, client.PrinterError, f"refused {method}: Open for write failure \\(code 45\\)")
            self.assertEqual("incomplete" in text, bool(simulated.files))

    def test_no_answer(self):
        simulated = SimulatedPrinter(silent=("put_raw",))
        self.assertNotIn("incomplete", self.fails(simulated, client.NoAnswer, "no answer to put_raw"))
        self.assertEqual(simulated.files, {})

    def test_stopped_by_the_user(self):
        simulated = SimulatedPrinter()
        with self.assertRaises(KeyboardInterrupt):
            connected(simulated).upload("a.makerbot", DATA, mock.Mock(side_effect=KeyboardInterrupt))
        self.assertEqual(simulated.files, {})

    def test_ctrl_c_during_a_write(self):
        for presses in ((50000,), (50000, 50001, 65900)):  # inside the second block, also pressed again
            simulated = SimulatedPrinter(interrupt_at=presses)
            with self.assertRaises(KeyboardInterrupt):
                connected(simulated).upload("a.makerbot", DATA)
            self.assertEqual(simulated.files, {})
            connected(simulated).upload("a.makerbot", DATA)
            self.assertEqual(simulated.files, {"things/a.makerbot": DATA})

    def test_ctrl_c_and_the_file_stays(self):
        simulated = SimulatedPrinter(silent=("put_term",))
        with self.assertRaisesRegex(client.PrinterError, r"^stopped\nAn incomplete a.makerbot"):
            connected(simulated).upload("a.makerbot", DATA, mock.Mock(side_effect=KeyboardInterrupt))

    def test_ctrl_c_too_late(self):
        class Late(SimulatedPrinter):
            def do_put_term(self, **params):
                super().do_put_term(**params)
                signal.raise_signal(signal.SIGINT)

        simulated = Late()
        self.fails(simulated, client.PrinterError, "^stopped too late: a.makerbot is complete")
        self.assertEqual(simulated.files, {"things/a.makerbot": DATA})

    def test_nothing_is_written_when_busy_or_taken(self):
        busy = {**STATUS, "current_process": {"name": "PrintProcess", "step": "printing"}}
        for simulated, text in ((SimulatedPrinter(status=busy), "busy \\(PrintProcess, printing"),
                                (SimulatedPrinter({"things/A.makerbot": b"old"}), "already has")):
            self.fails(simulated, client.PrinterError, text)
            self.assertLessEqual({method for method, _ in simulated.calls}, READ_ONLY)

    def test_bad_names(self):
        for name in ("a.gcode", "../a.makerbot", "a/b.makerbot", ".makerbot", "é.makerbot", "a" * 80 + ".makerbot"):
            with self.assertRaisesRegex(client.PrinterError, "can't use the name"):
                connected(SimulatedPrinter()).upload(name, DATA)


class Connect(unittest.TestCase):
    def test_leftovers_are_dropped(self):
        for stale in (b'"x": {"a": 1}}}', b'{"jsonrpc": "2.0", "id": 1, "result": 5}', b'\xff\x00 {"cut of'):
            simulated = SimulatedPrinter(stale=stale)
            printer = connected(simulated)
            self.assertEqual(printer.status(), STATUS)

    def test_wrong_printer(self):
        for handshake in ({**HANDSHAKE, "bot_type": "mini_4"}, {}, None):
            with self.assertRaisesRegex(client.PrinterError, "not a replicator_5"):
                connected(SimulatedPrinter(handshake=handshake))

    def test_silent_printer(self):
        with self.assertRaisesRegex(client.NoAnswer, "handshake"):
            connected(SimulatedPrinter(silent=("handshake",)))


@mock.patch.object(file_check, "SETTINGS", SETTINGS)
class Command(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.file = Path(directory.name) / "cube.makerbot"

    def run_main(self, *argv, simulated=None):
        connect = mock.Mock(return_value=simulated)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = send.main([str(arg) for arg in argv], connect)
        return code, out.getvalue(), err.getvalue(), connect

    def test_status_only_reads(self):
        simulated = SimulatedPrinter()
        code, out, _, _ = self.run_main("status", simulated=simulated)
        self.assertEqual(code, 0)
        for text in ("2.6.1.724", "Smart Extruder 12.1 (mk12), 24 C", "idle"):
            self.assertIn(text, out)
        self.assertNotIn("SIMULATED", out)
        self.assertEqual([method for method, _ in simulated.calls], ["handshake", "get_system_information"])
        self.assertTrue(simulated.closed)

    def test_status_with_missing_fields(self):
        code, out, _, _ = self.run_main("status", simulated=SimulatedPrinter(handshake={"bot_type": "replicator_5"}, status={}))
        self.assertEqual((code, "?.?.?.?" in out), (0, True))

    def test_upload(self):
        self.file.write_bytes(makerbot_file())
        simulated = SimulatedPrinter()
        code, out, err, _ = self.run_main("upload", self.file, "--name", "other.makerbot", simulated=simulated)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Nothing was started", out)
        self.assertEqual(simulated.files, {"things/other.makerbot": self.file.read_bytes()})

    def test_unchecked_files_never_reach_the_printer(self):
        self.file.write_bytes(makerbot_file(changed(META, ["extruder_temperature"], 230)))
        code, _, err, connect = self.run_main("upload", self.file)
        self.assertEqual(code, 1)
        self.assertIn("failed the checks: meta.json has extruder_temperature 230", err)
        connect.assert_not_called()

    def test_errors_are_one_message(self):
        code, _, err, _ = self.run_main("upload", self.file)
        self.assertEqual((code, "No such file" in err), (1, True))


@mock.patch.object(file_check, "SETTINGS", SETTINGS)
class FileCheck(unittest.TestCase):
    def refused(self, data, text=""):
        with self.assertRaisesRegex(client.PrinterError, "failed the checks: .*" + text):
            file_check.check_file(data)

    def test_good_files(self):
        file_check.check_file(makerbot_file())
        file_check.check_file(makerbot_file(extra=[("thumbnail_55x40.png", PNG), ("isometric_thumbnail_120x120.png", PNG)]))

    def test_our_slicers_files(self):
        """Set MAKERBOT_TEST_FILES to a directory of files from slice.py to check them all."""
        files = sorted(Path(os.environ.get("MAKERBOT_TEST_FILES", "/nonexistent")).glob("*.makerbot"))
        if not files:
            self.skipTest("MAKERBOT_TEST_FILES has no files")
        with mock.patch.object(file_check, "SETTINGS", REAL_SETTINGS):
            for path in files:
                with self.subTest(path.name):
                    file_check.check_file(path.read_bytes())

    def test_other_commands(self):
        for name in ("set_toolhead_temperature", "heat", "set_heater_duty", "load_print_meta_settings", "move_axis", "set_position",
                     "home_axis", "Move", None):
            self.refused(makerbot_file(toolpath=TOOLPATH + [command(name, {})]), "not allowed")

    def test_command_shape(self):
        first = [0, "command"]
        still = dict.fromkeys("xyza", False)
        for path, new in (([*first, "metadata"], {"relative": {}}), ([*first, "metadata"], {"relative": {"x": False}}),
                          ([*first, "metadata"], {}),
                          ([*first, "metadata", "relative", "x"], True), ([*first, "metadata", "relative", "x"], 0),
                          ([*first, "metadata", "relative"], {**still, "b": False}), ([*first, "metadata", "extra"], 1),
                          ([*first, "parameters", "b"], 500.0), ([*first, "parameters", "x"], "0"), ([*first, "parameters", "x"], 200.0),
                          ([*first, "parameters", "feedrate"], 151.0), ([*first, "parameters", "feedrate"], 0),
                          ([*first, "parameters"], {}),
                          ([*first, "extra"], 1), ([*first, "tags"], [1]), ([0, "extra"], 1), ([0], []),
                          ([2, "command", "parameters", "value"], 1), ([2, "command", "metadata", "x"], 1),
                          ([3, "command", "parameters", "value"], 1.5), ([3, "command", "parameters", "index"], 0)):
            with self.subTest(path=path, new=new):
                self.refused(makerbot_file(toolpath=changed(TOOLPATH, path, new)))
        self.refused(makerbot_file(toolpath={}), "not a list")

    def test_meta(self):
        pla = ["machine_config", "extruder_profiles", "mk12", "materials", "pla"]
        for path, new in ((["bot_type"], "mini_4"), (["tool_type"], "mk13"), (["extruder_temperature"], 280),
                          (["extruder_temperature"], None),
                          (["extruder_temperature"], "215"), (["toolhead_0_temperature"], 280), (["toolhead_1_temperature"], 0),
                          (["extruder_temperatures"], [215]), (["chamber_temperature"], 60), (["chamber_temperature"], False),
                          (["platform_temperature"], 60), (["build_plane_temperature"], 60), (["anything"], 1), (["duration_s"], -1),
                          (["uuid"], 5), (["printer_settings", "extruder_temperatures"], [280, 0]),
                          (["printer_settings", "extruder_temperature"], 280), (["printer_settings", "materials"], ["ABS", "ABS"]),
                          (["miracle_config", "extruderTemp0"], 280), (["miracle_config", "anything"], 1),
                          (["miracle_config", "layerHeight"], "x"), (["miracle_config", "extruderProfiles", 0, "feedDiameter"], 3),
                          ([*pla, "temperature"], 280), ([*pla, "extruder_temperature"], 280), (["miracle_config"], 5)):
            with self.subTest(path=path, new=new):
                self.refused(makerbot_file(changed(META, path, new)))
        for key in META:
            self.refused(makerbot_file({name: value for name, value in META.items() if name != key}), "missing or unexpected keys")

    def test_fill_speeds(self):
        def file(infill, insets, outlines=20):
            meta = META
            for name, speed in (("infill", infill), ("insets", insets), ("outlines", outlines)):
                meta = changed(meta, ["miracle_config", "extrusionProfiles", name, "feedrate"], speed)
            return makerbot_file(meta)
        self.assertEqual(file_check.FILL_SPEEDS, (90, file_check.load_slice_checks().SLOW_FILL))
        for speed in (90, 30):
            self.assertEqual(file_check.check_file(file(speed, speed))["fill_speed_mm_s"], speed)
        for speeds in ((90, 30), (30, 90), (60, 60), (30, 31), (150, 150), (0, 0), (30.0, 30.0), ("30", "30"), (None, None)):
            with self.subTest(speeds):
                self.refused(file(*speeds), "fill and inner outlines have speeds")
        for speed in (90, 30):
            self.refused(file(speed, speed, outlines=30), "differs from the files")
            slow_fan = changed(META, ["miracle_config", "extrusionProfiles", "infill"], {"feedrate": speed, "fanSpeed": 0.4})
            slow_fan = changed(slow_fan, ["miracle_config", "extrusionProfiles", "insets", "feedrate"], speed)
            self.refused(makerbot_file(slow_fan), "differs from the files")

    def test_extrusion(self):
        def file(*positions, total=None):
            total = positions[-1][1] if total is None else total
            meta = {**META, "extrusion_distance_mm": total, "extrusion_distance_a_mm": total}
            return makerbot_file(meta, [move(x, 0.0, 0.2, a) for x, a in positions])

        # As the slicer does it: retracted at the start, pushed back with 0.1 extra, and retracted at the end.
        file_check.check_file(file((0.0, -1.0), (0.0, 0.0), (0.0, 0.1), (10.0, 3.1), (10.0, 2.1), (20.0, 2.1), (20.0, 3.1), (20.0, 3.2),
                                   (30.0, 6.2), (30.0, 5.2)))
        self.refused(file((0.0, 0.0), (10.0, 1000000)), "extrudes too much")
        self.refused(file((0.0, 1000000), (10.0, 1000000)), "extrudes too much")
        self.refused(file((0.0, 0.0), (10.0, 4.1)), "extrudes too much")
        self.refused(file((0.0, 0.0), *((0.0, i / 10) for i in range(1, 7))), "extrudes too much")  # in small steps
        self.refused(file((0.0, 0.0), (100.0, 0.0), (100.0, 5.0)), "extrudes too much")  # travel first, then extrude in place
        self.refused(file((0.0, 0.0), (10.0, 3.0), (10.0, 1.0)), "retracts too much")
        self.refused(file((0.0, -1000000), (10.0, 0.0)), "retracts too much")
        self.refused(file((0.0, 0.0), (10.0, 3.0), total=2.0), "extrusion_distance_mm")
        self.refused(makerbot_file(changed(META, ["extrusion_distance_a_mm"], 2.0)), "extrusion_distance_a_mm")
        self.refused(makerbot_file(toolpath=TOOLPATH[2:]), "no moves")

    def test_huge_numbers(self):
        huge = 10 ** 400
        for key in ("num_z_layers", "extrusion_distance_mm", "extruder_temperature"):
            self.refused(makerbot_file(changed(META, [key], huge)), key)
        self.refused(makerbot_file(changed(META, ["printer_settings", "infill"], huge)), "printer_settings")
        self.refused(makerbot_file(changed(META, ["miracle_config", "layerHeight"], huge)), "layerHeight")
        for key in ("x", "a", "feedrate"):
            for value in (huge, -huge):
                self.refused(makerbot_file(toolpath=changed(TOOLPATH, [1, "command", "parameters", key], value)), "bad parameters")

    def test_repeated_keys_and_odd_json(self):
        meta, toolpath = json.dumps(META), json.dumps(TOOLPATH)
        self.refused(makerbot_file('{"extruder_temperature": 280, ' + meta[1:]), "repeated key")
        self.refused(makerbot_file(meta.replace('{"feedDiameter"', '{"feedDiameter": 3, "feedDiameter"')), "repeated key")
        self.refused(makerbot_file(toolpath=toolpath.replace('"function": "fan_duty"', '"function": "heat", "function": "fan_duty"')),
                     "repeated key")
        self.refused(makerbot_file(meta.replace("460.5", "NaN")), "contains NaN")
        self.refused(makerbot_file(meta.replace("460.5", "1e999")), "duration_s")
        self.refused(makerbot_file(toolpath="[" * 200000), "RecursionError|JSONDecodeError")
        self.refused(makerbot_file(meta.encode("utf-16")))
        self.refused(makerbot_file(meta + "{}"))

    def test_zip_structure(self):
        good, hot = makerbot_file(), changed(META, ["extruder_temperature"], 280)
        path, meta = ("print.jsontoolpath", TOOLPATH), ("meta.json", META)
        self.refused(packed(path, ("meta.json", hot), meta), "twice")
        self.refused(packed(("print.jsontoolpath", [command("heat", {})]), path, meta), "twice")
        for name in ("start.json", "META.JSON", "a/meta.json", "thumbnail_1x1.png/x"):
            self.refused(packed(path, meta, (name, "x")), "unexpected file")
        self.refused(packed(path, meta, ("meta.json#x", "x")).replace(b"meta.json#x", b"meta.json\0x"), "unexpected file")
        self.refused(packed(path, meta, ("thumbnail_55x40.png", "x")), "not a PNG")
        self.refused(packed(path), "no meta.json")
        self.refused(makerbot_file(hot) + good, "")
        self.refused(b"x" + good)
        self.refused(good + b"x")
        self.refused(good[:-30])
        self.refused(b"not a zip")
        # A local header that disagrees with the list at the end, and bytes between the files.
        self.refused(good.replace(b"meta.json", b"data.json", 1))
        self.refused(good[:14] + bytes([good[14] ^ 1]) + good[15:], "in two ways")
        list_start = good.index(b"PK\1\2")
        self.refused(good[:list_start] + b"PK\3\4" + good[list_start:])


class FakeUsbError(OSError):
    pass


class Usb(unittest.TestCase):
    """The USB transport against a pretend pyusb."""

    def setUp(self):
        self.incoming = mock.Mock(bEndpointAddress=0x81, bmAttributes=2, wMaxPacketSize=512)
        self.outgoing = mock.Mock(bEndpointAddress=0x02, bmAttributes=2, wMaxPacketSize=512)
        self.outgoing.write.side_effect = lambda data, timeout: len(data)
        self.core = types.SimpleNamespace(USBError=FakeUsbError, NoBackendError=type("NoBackendError", (ValueError,), {}),
                                          find=mock.Mock(return_value=[mock.Mock()]))
        self.util = types.SimpleNamespace(
            ENDPOINT_TYPE_BULK=2, ENDPOINT_IN=0x80, ENDPOINT_OUT=0, endpoint_type=lambda attributes: attributes & 3,
            endpoint_direction=lambda address: address & 0x80, claim_interface=mock.Mock(), dispose_resources=mock.Mock(),
            find_descriptor=mock.Mock(return_value=[self.outgoing, self.incoming]))
        usb = types.ModuleType("usb")
        usb.core, usb.util = self.core, self.util
        patch = mock.patch.dict(sys.modules, {"usb": usb, "usb.core": self.core, "usb.util": self.util})
        patch.start()
        self.addCleanup(patch.stop)

    def test_every_write_ends_with_a_short_packet_or_is_full_size(self):
        for size in (1, 511, 512, 1024, 8192, 8192 + 512, 32768, 1000):
            self.outgoing.write.reset_mock()
            usb_transport.UsbTransport().write(DATA[:size])
            chunks = [call.args[0] for call in self.outgoing.write.call_args_list]
            self.assertEqual(b"".join(chunks), DATA[:size])
            for chunk in chunks:
                self.assertTrue(len(chunk) == 8192 or len(chunk) % 512, len(chunk))

    def test_read(self):
        transport = usb_transport.UsbTransport()
        self.incoming.read.side_effect = [b"abc", FakeUsbError(errno.ETIMEDOUT, "timeout"), FakeUsbError(errno.ENODEV, "gone")]
        self.assertEqual((transport.read(), transport.read()), (b"abc", b""))
        with self.assertRaises(client.Disconnected):
            transport.read()

    def test_write_errors(self):
        transport = usb_transport.UsbTransport()
        for effect in (FakeUsbError(errno.ENODEV, "gone"), [0]):
            self.outgoing.write.side_effect = effect
            with self.assertRaises(client.Disconnected):
                transport.write(b"x")

    def test_wrong_number_of_printers(self):
        for devices, text in (([], "no printer"), ([1, 2], "more than one")):
            self.core.find.return_value = devices
            with self.assertRaisesRegex(client.PrinterError, text):
                usb_transport.UsbTransport()

    def test_busy_device_is_released(self):
        self.util.claim_interface.side_effect = FakeUsbError(errno.EACCES, "Access denied")
        with self.assertRaisesRegex(client.PrinterError, "Access denied"):
            usb_transport.UsbTransport()
        self.util.dispose_resources.assert_called_once()


if __name__ == "__main__":
    unittest.main()
