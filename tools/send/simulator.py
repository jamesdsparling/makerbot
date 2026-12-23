"""A pretend printer for the tests. Takes the place of a transport, in memory; it never opens a device.

Written to behave like kaiten in firmware 2.6.1 (json_reader.py, jsonrpc.py, transfer.py, server.py): JSON objects are found by
counting braces, put_raw switches to raw bytes until `length` have arrived, and a wrong CRC deletes the file.
"""

import json
import signal
import zlib

from printer import Disconnected

HANDSHAKE = {"machine_name": "MakerBot Replicator", "bot_type": "replicator_5", "machine_type": "platypus", "vid": 0x23C1, "pid": 5,
             "iserial": "SIMULATED", "api_version": "1.9.0", "firmware_version": {"major": 2, "minor": 6, "bugfix": 1, "build": 724}}
STATUS = {"api_version": "1.9.0", "current_process": None, "toolheads": {"extruder": [{
    "index": 0, "tool_id": 7, "tool_present": True, "current_temperature": 24, "target_temperature": 0,
    "filament_presence": True, "preheating": False, "error": 0}]}}


class SimulatedPrinter:
    def __init__(self, files=None, handshake=HANDSHAKE, status=STATUS, stale=b"", refuse=None, silent=(), flip_byte=None,
                 drop_after=None, interrupt_at=(), read_size=7):
        self.files = dict(files or {})  # what is under /home, by path
        self.calls = []  # (method, params) of everything received
        self.closed = False
        self._handshake, self._status = handshake, status
        self._refuse = refuse or {}  # method: (code, message)
        self._silent = silent  # methods that get no answer
        self._flip_byte = flip_byte  # damage this byte of the file on its way
        self._drop_after = drop_after  # the cable comes out after this many bytes
        self._interrupt_at = interrupt_at  # Ctrl-C is pressed when these many bytes have arrived
        self._read_size = read_size
        self._out = bytearray(stale)
        self._json = bytearray()
        self._raw_left = 0
        self._received = 0
        self._transfers = {}

    # The transport's side.

    def read(self):
        if self._out:
            data = bytes(self._out[: self._read_size])
            del self._out[: self._read_size]
            return data
        if self._drop_after is not None and self._received >= self._drop_after:
            raise Disconnected("lost the connection to the printer: simulated")
        return b""

    def write(self, data):
        for byte in data:
            if self._drop_after is not None and self._received >= self._drop_after:
                raise Disconnected("lost the connection to the printer: simulated")
            self._received += 1
            if self._received in self._interrupt_at:
                signal.raise_signal(signal.SIGINT)
            self._take(byte)

    def close(self):
        self.closed = True

    # The printer's side.

    def _take(self, byte):
        if self._raw_left:
            self._raw_left -= 1
            if self._raw_target is not None:
                content = self.files[self._raw_target["path"]]
                content.append(byte ^ (1 if len(content) == self._flip_byte else 0))
            return
        self._json.append(byte)
        if byte == ord("}") and self._json.count(b"{") == self._json.count(b"}"):
            message = json.loads(self._json)
            self._json.clear()
            self._handle(message)

    def _handle(self, message):
        method, params = message["method"], message["params"]
        self.calls.append((method, params))
        self._send({"jsonrpc": "2.0", "method": "system_notification", "params": {"info": {"text": 'a "}" in a string'}}})
        if method == "put_raw":
            self._raw_left = params["length"]
            self._raw_target = self._transfers.get(params["file_id"])
        if method in self._silent:
            return
        answer = {"jsonrpc": "2.0", "id": message["id"]}
        try:
            if method in self._refuse:
                raise CallError(*self._refuse[method])
            handler = getattr(self, "do_" + method, None)
            if handler is None:
                raise CallError(-32601, "method not found")
            answer["result"] = handler(**params)
        except CallError as error:
            answer["error"] = {"code": error.args[0], "message": error.args[1]}
        self._send(answer)

    def _send(self, message):
        self._out += json.dumps(message).encode()

    def do_handshake(self):
        return self._handshake

    def do_get_system_information(self):
        return self._status

    def do_birdwing_list(self, path):
        return [name for name in self.files if name.startswith(path.strip("/") + "/")]

    def do_put_init(self, file_path, file_id, block_size, length):
        path = file_path.strip("/")
        self._transfers[file_id] = {"path": path}
        self.files[path] = bytearray()

    def do_put_raw(self, file_id, length):
        if file_id not in self._transfers:
            raise CallError(37, "Unknown file_id")

    def do_put_term(self, file_id, length, crc):
        if file_id not in self._transfers:
            raise CallError(37, "Unknown file_id")
        path = self._transfers.pop(file_id)["path"]
        if zlib.crc32(self.files[path]) != crc:
            del self.files[path]
            raise CallError(41, "Transfer failed crc check")


class CallError(Exception):
    pass
