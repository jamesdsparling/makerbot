#!/usr/bin/env python3
"""Choose where on the build plate to print: a local web page that slices a model at the chosen position.

See docs/plate-picker.md. It listens on this computer only and never contacts the printer.
"""

import argparse
import base64
import io
import json
import math
import os
import re
import shlex
import sys
import tempfile
import threading
import time
import uuid
import webbrowser
import zipfile
from array import array
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "slice"))
sys.dont_write_bytecode = True  # keep the checkout clean
import slice_host
import slice as slicer

MAX_STL = 500_000_000  # bytes


class BadRequest(Exception):
    pass


def contact_area(makerbot):
    """Return the lowest printed layer, which is what touches the tape: line width and [x1, y1, x2, y2] lines in mm."""
    with zipfile.ZipFile(io.BytesIO(makerbot)) as archive:
        profile = json.loads(archive.read("meta.json"))["miracle_config"]
        commands = json.loads(archive.read("print.jsontoolpath"))
    lines, lowest, last = [], math.inf, None
    for entry in commands:
        command = entry["command"]
        if command["function"] != "move":
            continue
        p = command["parameters"]
        now = (p["x"], p["y"], p["z"], p["a"])
        if last and now[3] > last[3] and now[:2] != last[:2]:
            if now[2] < lowest - slicer.EPSILON:
                lines, lowest = [], now[2]
            if now[2] <= lowest + slicer.EPSILON:
                lines.append([round(value, 2) for value in (*last[:2], *now[:2])])
        last = now
    width = profile["raftBaseWidth"] if profile["doRaft"] else slicer.LINE_WIDTH
    return {"width": width, "lines": lines}


def model_shadow(stl):
    """Return the model's triangles seen from above, centred on 0, 0: x, y pairs as base64 32-bit floats."""
    with tempfile.NamedTemporaryFile(suffix=".stl") as file:
        file.write(stl)
        file.flush()
        try:
            corners = slicer.read_stl(file.name)
        except slicer.SliceError as error:
            raise BadRequest(str(error).replace(file.name, "The model"))
    slicer.place(corners, 0, 0)
    flat = array("f", bytes(len(corners) // 3 * 8))
    flat[0::2], flat[1::2] = corners[0::3], corners[1::3]
    if sys.byteorder == "big":
        flat.byteswap()
    return base64.b64encode(flat.tobytes()).decode()


class Store:
    """The sliced files and the list of them (place.json), in one directory."""

    def __init__(self, directory):
        self.directory = Path(directory).expanduser()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "place.json"
        self.lock = threading.Lock()
        self.prints = json.loads(self.path.read_text())["prints"] if self.path.exists() else []

    def save(self, prints):
        part = self.path.with_name("place.json.part")
        part.write_text(json.dumps({"prints": prints}))
        os.replace(part, self.path)
        self.prints = prints

    def add(self, name, makerbot, entry):
        """Write the file under a name that is not taken yet, and list it."""
        stem = re.sub(r"[^\w .-]+", "_", Path(name).stem).strip(" .")[:80] or "model"
        key = uuid.uuid4().hex
        part, path = self.directory / f".{key}.part", None
        with self.lock:
            try:
                # Only a complete file gets a printable name.
                part.write_bytes(makerbot)
                path = self.claim(stem)
                os.replace(part, path)
                entry = {"id": key, "file": path.name, "sliced": time.time(), "printed": False, **entry}
                self.save(self.prints + [entry])
            except BaseException:
                part.unlink(missing_ok=True)
                if path:
                    path.unlink(missing_ok=True)
                raise
        return entry

    def claim(self, stem):
        """Create an empty file under the first name that is not taken."""
        number = 1
        while True:
            path = self.directory / f"{stem}{'' if number == 1 else f'-{number}'}.makerbot"
            try:
                path.touch(exist_ok=False)
                return path
            except FileExistsError:
                number += 1

    def set_printed(self, wanted, printed):
        with self.lock:
            if not any(entry["id"] == wanted for entry in self.prints):
                raise BadRequest("That file is not in the list any more.")
            self.save([{**e, "printed": printed} if e["id"] == wanted else e for e in self.prints])

    def clear(self):
        with self.lock:
            self.save([{**entry, "printed": False} for entry in self.prints])

    def remove(self, wanted):
        """Take an entry off the list. The .makerbot file stays."""
        with self.lock:
            self.save([entry for entry in self.prints if entry["id"] != wanted])


def parse_settings(query):
    try:
        settings = {"layer_height": float(query["layer_height"]), "infill": float(query["infill"]),
                    "supports": query["supports"] == "true", "raft": query["raft"] == "true",
                    "support_bridges": query.get("support_bridges") == "true", "slow_fill": query.get("slow_fill") == "true"}
        if "support_angle" in query:
            settings["support_angle"] = float(query["support_angle"])
        x, y = float(query.get("x", 0)), float(query.get("y", 0))
    except (KeyError, ValueError):
        raise BadRequest("A setting is missing or is not a number.")
    if not all(map(math.isfinite, (x, y, settings["layer_height"], settings["infill"], settings.get("support_angle", 0)))):
        raise BadRequest("A setting is not a number.")
    if not settings["supports"] and (settings["support_bridges"] or "support_angle" in settings):
        raise BadRequest("The support angle and support under bridges need supports.")
    return settings, x, y


def slice_stl(stl, x, y, settings, host=None):
    """Slice the STL bytes with the model centred on (x, y). Return the .makerbot bytes and the summary."""
    options = ["-x", f"{x:.2f}", "-y", f"{y:.2f}",
               "--layer-height", f"{settings['layer_height']:g}", "--infill", f"{settings['infill']:g}"]
    options += ["--supports"] * settings["supports"] + ["--support-bridges"] * settings["support_bridges"]
    options += ["--support-angle", f"{settings['support_angle']:g}"] if "support_angle" in settings else []
    options += ["--no-raft"] * (not settings["raft"]) + ["--slow-fill"] * settings["slow_fill"]
    return slice_host.slice_stl(stl, options, host)


def slice_command():
    """Return the shell command of slice.py on this computer or, if there is no slicer here, on the Linux machine."""
    here = (slicer.slicer_dir() / "root/.packages").is_file()
    return shlex.quote(str(slice_host.SCRIPT)) if here else "~/makerbot-slicer/tool/slice.py"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.answer({"/": self.page, "/api/state": self.state})

    def do_POST(self):
        self.answer({"/api/preview": self.preview, "/api/slice": self.slice, "/api/printed": self.printed,
                     "/api/clear": self.clear, "/api/remove": self.remove}, post=True)

    def answer(self, routes, post=False):
        url = urlsplit(self.path)
        self.query = dict(parse_qsl(url.query))
        port = self.server.server_address[1]
        # Other web sites open in the browser must not reach this server: they can't send our header or our host name.
        host = self.headers.get("Host")
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}") \
                or self.headers.get("Origin", f"http://{host}") != f"http://{host}" \
                or post and self.headers.get("X-Place") != "1":
            return self.send(403, {"error": "Refused."})
        if url.path not in routes:
            return self.send(404, {"error": "Not found."})
        try:
            self.send(200, routes[url.path]())
        except (BadRequest, slicer.SliceError, slice_host.SliceFailed) as error:
            self.send(422, {"error": str(error)})
        except Exception as error:
            self.log_error("%r", error)
            self.send(500, {"error": f"{type(error).__name__}: {error}"})

    def send(self, status, body):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8" if isinstance(body, bytes) else "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= MAX_STL:
            raise BadRequest("The model is empty or larger than 500 MB.")
        return self.rfile.read(length)

    def page(self):
        return (HERE / "page.html").read_bytes()

    def state(self):
        return {"plate": slicer.PLATE[:2], "directory": str(self.server.store.directory), "prints": self.server.store.prints,
                "command": slice_command()}

    def preview(self):
        """Slice at the centre of the plate to learn the real outline. Nothing is kept."""
        stl = self.body()
        settings, _, _ = parse_settings(self.query)
        shadow = model_shadow(stl)
        makerbot, summary = self.server.slice(stl, 0, 0, settings)
        return {"shadow": shadow, "contact": contact_area(makerbot), "summary": summary}

    def slice(self):
        stl = self.body()
        settings, x, y = parse_settings(self.query)
        makerbot, summary = self.server.slice(stl, x, y, settings)
        return self.server.store.add(self.query.get("name", ""), makerbot, {
            "position": [x, y], "settings": settings, "bounds": summary["print_bounds_mm"],
            "duration_s": summary["duration_s"], "filament_g": summary["filament_g"], "contact": contact_area(makerbot),
            "sliced_on": summary["sliced_on"]})

    def printed(self):
        self.server.store.set_printed(self.query.get("id"), self.query.get("value") == "true")
        return self.state()

    def clear(self):
        self.server.store.clear()
        return self.state()

    def remove(self):
        self.server.store.remove(self.query.get("id"))
        return self.state()

    def log_request(self, *args):
        pass


def make_server(port, directory, slice_stl):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    server.store = Store(directory)
    server.slice = slice_stl
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dir", default="~/makerbot-prints", help="where the sliced files and the list are kept (default %(default)s)")
    parser.add_argument("--host", default=slice_host.backup_host(),
                        help="ssh name of the machine that slices if this computer can't; empty for none (default %(default)s)")
    parser.add_argument("--port", type=int, default=8252, help="default %(default)s")
    parser.add_argument("--no-browser", action="store_true", help="don't open the page")
    args = parser.parse_args()
    try:
        server = make_server(args.port, args.dir, lambda *job: slice_stl(*job, host=args.host))
    except (OSError, ValueError, KeyError) as error:
        return f"place.py: can't start: {error}"
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"{url}  (files in {server.store.directory}; stop with Ctrl-C)", flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.exit(main())
