"""Slice on this computer, or over ssh on the Linux machine if the slicer here is missing or can't start.

For the plate picker and the MCP server. A model that the slicer refuses or fails on is reported, not tried again elsewhere.
"""

import atexit
import io
import json
import os
import shlex
import signal
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

TIMEOUT = 1800  # seconds
SCRIPT = Path(__file__).resolve().with_name("slice.py")
UNAVAILABLE = 3  # slice.py's exit code when the slicer is missing or can't start

# The STL arrives on stdin; the result and its summary go back as a tar on stdout.
REMOTE = """set -e
d=$(mktemp -d "${TMPDIR:-/tmp}/makerbot-slice.XXXXXX")
trap 'rm -rf "${d:?}"' EXIT
cat >"$d/model.stl"
"${MAKERBOT_SLICER_DIR:-$HOME/makerbot-slicer}/tool/slice.py" "$d/model.stl" "$d/out.makerbot" "$@" >"$d/summary.json"
tar -C "$d" -cf - out.makerbot summary.json
"""

running = set()


class SliceFailed(Exception):
    pass


class Unavailable(Exception):
    """There is no working slicer at this place."""


def stop(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


@atexit.register
def stop_all():
    for process in list(running):
        stop(process)


def run(command, **options):
    """Like subprocess.run, but a timeout or the end of this program also stops the programs that the command started."""
    data = options.pop("input", None)
    process = subprocess.Popen(command, stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, start_new_session=True, **options)
    running.add(process)
    try:
        out, err = process.communicate(data, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise SliceFailed(f"The slicer did not finish within {TIMEOUT // 60} minutes and was stopped.")
    finally:
        if process.returncode is None:
            stop(process)
            process.communicate()
        running.discard(process)
    return process.returncode, out, err.decode("utf-8", "replace").strip()[-3000:].removeprefix("slice.py: ")


def slice_here(stl, options):
    with tempfile.TemporaryDirectory(prefix="makerbot-dispatch-") as name:
        model, made = Path(name, "model.stl"), Path(name, "out.makerbot")
        model.write_bytes(stl)
        code, out, message = run([sys.executable, str(SCRIPT), str(model), str(made), *options])
        if code == UNAVAILABLE:
            raise Unavailable(message)
        if code:
            raise SliceFailed(message.replace(f"{model}: ", "") or f"The slicer failed (exit {code}).")
        return made.read_bytes(), json.loads(out)


def slice_there(stl, options, host):
    command = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "--", host, shlex.join(["sh", "-c", REMOTE, "sh", *options])]
    code, out, message = run(command, input=stl)
    if code == 255:
        raise Unavailable(f"can't reach it: {message}")
    if code == UNAVAILABLE:
        raise Unavailable(message)
    if code:
        raise SliceFailed(message or f"The slicer failed (exit {code}).")
    with tarfile.open(fileobj=io.BytesIO(out)) as archive:
        return archive.extractfile("out.makerbot").read(), json.load(archive.extractfile("summary.json"))


def backup_host():
    """Return $MAKERBOT_SLICER_HOST, the second choice (docs/slicing.md). Empty means there is none."""
    return os.environ.get("MAKERBOT_SLICER_HOST", "")


def slice_stl(stl, options, host=None):
    """Slice the bytes of an STL with these options of slice.py. Return the .makerbot bytes and slice.py's summary.

    summary["sliced_on"] says where it was sliced and why, for the user.
    """
    host = backup_host() if host is None else host
    try:
        made, summary = slice_here(stl, options)
        return made, {**summary, "sliced_on": "this computer"}
    except Unavailable as error:
        reason = f"the slicer on this computer is not available ({error})"
    if not host:
        raise SliceFailed(f"Not sliced: {reason}, and no other machine is set.")
    where = f"the Linux machine ({host})"
    try:
        made, summary = slice_there(stl, options, host)
    except Unavailable as error:
        raise SliceFailed(f"Not sliced: {reason}, and neither is the one on {where}: {error}")
    except SliceFailed as error:
        raise SliceFailed(f"{error}\nTried on {where}, because {reason}.")
    return made, {**summary, "sliced_on": f"{where}, because {reason}"}
