"""Talk to the printer's own JSON-RPC service, limited to the calls in ALLOWED. See docs/sending.md for the evidence.

A transport moves the bytes and knows nothing about the calls. It has write(data), read() (b"" when nothing arrived for a
moment) and close(), and raises Disconnected when the printer is gone. usb_transport.py is the only one so far.
"""

import contextlib
import json
import random
import re
import signal
import time
import zlib

BOT_TYPE = "replicator_5"
STORAGE = "/things"  # the printer puts /home in front: its internal storage, listed on its screen
BLOCK = 32768  # bytes per put_raw, as MakerBot Desktop sent
FILE_ID = 1
MAX_REPLY = 1 << 20
FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,70}\.makerbot")
STORED_PATH = re.compile(re.escape(STORAGE) + "/" + FILE_NAME.pattern)


class PrinterError(Exception):
    pass


class Disconnected(PrinterError):
    pass


class NoAnswer(PrinterError):
    pass


class Refused(PrinterError):
    """The printer answered a call with an error."""

    def __init__(self, method, error):
        error = error if isinstance(error, dict) else {"message": error}
        self.code = error.get("code")
        super().__init__(f"the printer refused {method}: {error.get('message')} (code {self.code})")


class NotAllowed(Exception):
    """This program tried to send something it must never send. Always a bug here, so not a PrinterError."""


def whole(low, high):
    return lambda value: type(value) is int and low <= value <= high


# Every call this program can send, with a check for every parameter. Nothing here prints, moves, heats or changes a setting.
ALLOWED = {
    "handshake": {},
    "get_system_information": {},
    "birdwing_list": {"path": lambda value: value == STORAGE},
    "put_init": {
        "file_path": lambda value: isinstance(value, str) and STORED_PATH.fullmatch(value) is not None,
        "file_id": lambda value: value == FILE_ID,
        "block_size": lambda value: value == BLOCK,
        "length": whole(1, 1 << 30),
    },
    "put_raw": {"file_id": lambda value: value == FILE_ID, "length": whole(1, BLOCK)},
    "put_term": {
        "file_id": lambda value: value == FILE_ID,
        "length": whole(0, 1 << 30),
        "crc": whole(-1, 0xFFFFFFFF),
    },
}


def encode(method, params, call_id, block=None):
    """Return the bytes of one call, or raise NotAllowed. Everything sent to the printer comes from here."""
    checks = ALLOWED.get(method)
    if checks is None:
        raise NotAllowed(f"call not allowed: {method!r}")
    if set(params) != set(checks) or not all(check(params[name]) for name, check in checks.items()):
        raise NotAllowed(f"parameters not allowed for {method}: {params!r}")
    if (block is not None) != (method == "put_raw") or (block is not None and len(block) != params["length"]):
        raise NotAllowed(f"file data does not belong with this {method} call")
    return json.dumps({"jsonrpc": "2.0", "id": call_id, "method": method, "params": params}).encode("ascii")


@contextlib.contextmanager
def uninterrupted():
    """Hold back Ctrl-C until the block is done. If the block fails, its error is raised instead. Main thread only."""
    pressed = []
    previous = signal.signal(signal.SIGINT, lambda *_: pressed.append(True))
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, previous)
    if pressed:
        signal.raise_signal(signal.SIGINT)


class Printer:
    def __init__(self, transport, timeout=10.0):
        self._transport = transport
        self._timeout = timeout
        self._decoder = json.JSONDecoder()
        self._received = ""
        self._id = random.randrange(1, 1 << 30)  # so an answer left over from an earlier run never matches

    def connect(self):
        """Throw away what an earlier connection left behind, then check that this is the right printer."""
        deadline = time.monotonic() + self._timeout
        while self._transport.read():
            if time.monotonic() > deadline:
                raise PrinterError("the printer keeps sending data; wait 10 seconds and try again")
        info = self.call("handshake")
        if not isinstance(info, dict) or info.get("bot_type") != BOT_TYPE:
            found = info.get("bot_type") if isinstance(info, dict) else info
            raise PrinterError(f"this is not a {BOT_TYPE}: it says {found!r}")
        return info

    def call(self, method, params=None, block=None, timeout=None):
        """Send one call and return its result. The printer's notifications in between are ignored.

        Ctrl-C waits for the answer: a printer left with half a block would take the next call for file data.
        """
        with uninterrupted():
            self._id += 1
            message = encode(method, params or {}, self._id, block)
            try:
                self._transport.write(message)
                if block is not None:
                    self._transport.write(block)
            except Disconnected as error:
                raise Disconnected(f"{error}\nWait 10 seconds before the next command.") from error
            return self._answer(method, timeout or self._timeout)

    def _answer(self, method, timeout):
        deadline = time.monotonic() + timeout
        while True:
            for reply in self._messages():
                if not isinstance(reply, dict) or "method" in reply or reply.get("id") not in (self._id, None):
                    continue
                if "error" in reply:
                    raise Refused(method, reply["error"])
                if "result" in reply and reply.get("id") == self._id:
                    return reply["result"]
            if time.monotonic() > deadline:
                raise NoAnswer(f"no answer to {method}; wait 10 seconds and try again")
            self._received += self._transport.read().decode("ascii", "replace")

    def _messages(self):
        """Yield every complete JSON object received so far."""
        while True:
            start = self._received.find("{")
            if start < 0:
                self._received = ""
                return
            self._received = self._received[start:]
            try:
                message, end = self._decoder.raw_decode(self._received)
            except ValueError:
                if len(self._received) > MAX_REPLY:
                    raise PrinterError("the printer sent something that is not JSON")
                return
            self._received = self._received[end:]
            yield message

    def status(self):
        return self.call("get_system_information")

    def stored_files(self):
        """Return the names of the files in the printer's internal storage, folders included."""
        prefix = STORAGE.strip("/") + "/"
        return [path.removeprefix(prefix) for path in self.call("birdwing_list", {"path": STORAGE})]

    def upload(self, name, data, progress=lambda sent, total: None):
        """Put a file in the internal storage. Never replaces a file and never starts a print."""
        if not FILE_NAME.fullmatch(name):
            raise PrinterError(f"can't use the name {name!r}: letters, digits, space, dot, _ and - only, "
                               "at most 80 characters, ending in .makerbot")
        process = self.status().get("current_process")
        if process:
            raise PrinterError(f"the printer is busy ({process.get('name')}, {process.get('step')})")
        # The printer itself would overwrite without asking.
        if name.lower() in (stored.lower() for stored in self.stored_files()):
            raise PrinterError(f"the printer already has a file {name}; choose another name with --name")
        finished = False
        try:
            crc = self._send_blocks(name, data, progress)
            with uninterrupted():
                self.call("put_term", {"file_id": FILE_ID, "length": len(data), "crc": crc}, timeout=3 * self._timeout)
                finished = True
                if name not in self.stored_files():
                    raise PrinterError(f"the printer accepted {name} but does not list it")
        except (PrinterError, KeyboardInterrupt) as error:
            if finished and isinstance(error, PrinterError):
                raise
            if finished:
                raise PrinterError(f"stopped too late: {name} is complete on the printer") from error
            with uninterrupted():
                if self._abandon(name, error):
                    raise
                raise PrinterError(f"{str(error) or 'stopped'}\nAn incomplete {name} may be left on the printer. Don't print it: "
                                   "delete it on the printer's screen.") from error

    def _send_blocks(self, name, data, progress):
        """Send everything but the closing put_term. Return the CRC32 for it."""
        self.call("put_init", {"file_path": f"{STORAGE}/{name}", "file_id": FILE_ID, "block_size": BLOCK, "length": len(data)})
        crc = 0
        for start in range(0, len(data), BLOCK):
            block = data[start : start + BLOCK]
            self.call("put_raw", {"file_id": FILE_ID, "length": len(block)}, block)
            crc = zlib.crc32(block, crc)
            progress(start + len(block), len(data))
        return crc

    def _abandon(self, name, error):
        """End a failed upload with a wrong CRC, which makes the printer delete the file. Return whether it is gone."""
        if isinstance(error, Disconnected):
            return False
        try:
            try:
                self.call("put_term", {"file_id": FILE_ID, "length": 0, "crc": -1})
            except Refused:
                pass  # always: the CRC is wrong, or the printer had already dropped the upload
            return name not in self.stored_files()
        except PrinterError:
            return False
