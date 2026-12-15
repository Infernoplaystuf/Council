"""
typhon_plugin_api.trigger_child — the child process that runs ONE trigger
script for a run (docs/typhon_camera_plugins.md section 11.2).

STANDARD LIBRARY ONLY, PYTHON 3.8+
Typhon copies this file and postprocess_child.py, with the approved bytes
of the plugin's script, into a temporary folder and starts

    <Python to use> -I -u trigger_child.py <job.json>

so the script may run under another Python than Typhon's (an Anaconda env
with a DAQ maker's SDK, say). Nothing of Typhon or the Council is imported
here, and nothing here may need anything but the standard library (numpy
is used for look()'s pictures only when the script's Python has it).

WHAT IT DOES
  1. Says nothing to the network but this PC ("network": "none"), or this
     PC and the local network ("camera-link"): an audit hook, a tripwire
     for mistakes, not a fence. Its priority is left as it is: a trigger
     is about time.
  2. Imports the script from its file.
  3. mode "check": calls check(settings) and says what it answered.
     mode "run" (a run, or the window's Test): says {"ready": seconds}, then
       * watch(settings, fire, stopping[, report]) on the main thread,
       * look(picture, settings[, report]) on a thread of its own, for
         every new picture Typhon leaves in picture.bin,
     until the file "stop" appears in its folder (stopping() turns True).
     watch must return within a second of that; Typhon then ends the
     process.
  4. Each fire(note) is one line on stdout at once: MARK + {"fire": n,
     "t": time.time(), "note": ...}. Anything else the script prints is a
     line of the window's log.

THE PICTURE FILE (look only)
picture.bin, replaced whole (written beside it, then renamed) by Typhon at
most PICTURE_RATE times a second: a 36-byte header struct "<4sIIIIdQ" —
b"TYPC", width, height, channels (1 or 3), bytes per value (1 or 2), the
time Typhon took it (time.time()), its sequence number — then the pixels,
row by row, little-endian. look() gets a numpy array (height, width) or
(height, width, channels) of uint8 / uint16 when numpy is there, else a
Picture with .width .height .channels .itemsize .data (bytes).
"""
from __future__ import annotations

import json
import os
import struct
import sys
import threading
import time
import traceback
from pathlib import Path

#: The header of picture.bin.
PICTURE_HEADER = struct.Struct("<4sIIIIdQ")
PICTURE_MAGIC = b"TYPC"
PICTURE_NAME = "picture.bin"
STOP_NAME = "stop"
#: How often stopping() looks for the stop file.
STOP_POLL_S = 0.01
#: How often the look thread looks for a new picture.
PICTURE_POLL_S = 0.004
#: Faults in a row after which look() is given up for the run.
LOOK_FAULTS = 20

_LOCK = threading.Lock()
_OUT = None
_FOLDER = Path(".")
_STOPPED = threading.Event()
_NEXT_LOOK = [0.0]


#: The start of a line that carries JSON for Typhon (postprocess_child's).
MARK = "\x1ePP "


def emit(doc):
    """One JSON line for Typhon (any thread)."""
    out = _OUT if _OUT is not None else sys.__stdout__
    line = MARK + json.dumps(doc, default=str) + "\n"
    with _LOCK:
        try:
            out.write(line)
            out.flush()
        except (OSError, ValueError):
            pass


def stopping():
    """True once Typhon said stop (the run ended, or the window's Test)."""
    if _STOPPED.is_set():
        return True
    now = time.monotonic()
    if now >= _NEXT_LOOK[0]:
        _NEXT_LOOK[0] = now + STOP_POLL_S
        if (_FOLDER / STOP_NAME).exists():
            _STOPPED.set()
    return _STOPPED.is_set()


class _Fire:
    """fire(note=""): ask Typhon for one trigger. Returns at once."""

    def __init__(self):
        self.count = 0
        self._lock = threading.Lock()

    def __call__(self, note=""):
        if _STOPPED.is_set():
            return False
        with self._lock:
            self.count += 1
            n = self.count
        emit({"fire": n, "t": time.time(),
              "note": "" if note is None else str(note)[:200]})
        return True


fire = _Fire()


def report(text="", fraction=None):
    """A status line for Typhon's window ("waiting for light")."""
    if isinstance(text, (int, float)) and not isinstance(text, bool) and \
            fraction is None:
        text = str(text)
    emit({"text": str(text)})


# ======================================================================
# The network tripwire
# ======================================================================
def _private(host):
    host = str(host).strip("[]").lower()
    if host in ("", "localhost") or host.startswith(("127.", "::1", "0.")):
        return True
    if host.startswith(("10.", "192.168.", "169.254.", "fe80:", "fc", "fd")):
        return True
    if host.startswith("172."):
        try:
            return 16 <= int(host.split(".")[1]) <= 31
        except (IndexError, ValueError):
            return False
    return False


def _local_pc(host):
    host = str(host).strip("[]").lower()
    return host in ("", "localhost") or host.startswith(
        ("127.", "::1", "0:0:0:0:0:0:0:1"))


def guard_network(network):
    """Refuse connections the manifest does not allow: "none" this PC
    only, "camera-link" this PC and the local network."""
    if network == "internet":
        return
    allowed = _private if network == "camera-link" else _local_pc
    words = ("this PC and the local network" if network == "camera-link"
             else "this PC only")

    def hook(event, args):
        if event in ("socket.connect", "socket.sendto") and len(args) >= 2:
            address = args[1]
            if isinstance(address, tuple) and address and \
                    not allowed(address[0]):
                raise PermissionError(
                    "this trigger plugin may reach %s (its manifest's "
                    "\"network\"): no connection to %r" % (words, address))
    sys.addaudithook(hook)


# ======================================================================
# Pictures
# ======================================================================
class Picture:
    """A picture for look() when the script's Python has no numpy."""

    def __init__(self, width, height, channels, itemsize, data, at, number):
        self.width, self.height = width, height
        self.channels, self.itemsize = channels, itemsize
        self.data, self.at, self.number = data, at, number

    @property
    def shape(self):
        return (self.height, self.width) if self.channels == 1 else \
            (self.height, self.width, self.channels)


def read_picture(path, last=None):
    """(the picture, its sequence number) from picture.bin, or (None,
    last) when there is none, it is the same one, or it is half there."""
    try:
        with open(str(path), "rb") as handle:
            blob = handle.read()
    except OSError:
        return None, last
    if len(blob) < PICTURE_HEADER.size:
        return None, last
    magic, w, h, c, size, at, seq = PICTURE_HEADER.unpack_from(blob)
    if magic != PICTURE_MAGIC or seq == last:
        return None, last
    data = blob[PICTURE_HEADER.size:]
    if len(data) != w * h * c * size or size not in (1, 2) or \
            c not in (1, 3, 4):
        return None, last
    try:
        import numpy as np
        dtype = np.uint8 if size == 1 else np.dtype("<u2")
        shape = (h, w) if c == 1 else (h, w, c)
        picture = np.frombuffer(data, dtype=dtype).reshape(shape)
    except ImportError:
        picture = Picture(w, h, c, size, data, at, seq)
    return picture, seq


def _wants_report(fn, count):
    import inspect
    try:
        params = list(inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        return True
    if any(p.kind == p.VAR_POSITIONAL for p in params):
        return True
    positional = [p for p in params if p.kind in (
        p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    return len(positional) > count or any(p.name == "report"
                                          for p in params)


def _look_loop(look, settings):
    with_report = _wants_report(look, 2)
    path = _FOLDER / PICTURE_NAME
    last = None
    faults = 0
    looked = 0
    while not stopping():
        picture, seq = read_picture(path, last)
        if picture is None:
            time.sleep(PICTURE_POLL_S)
            continue
        last = seq
        looked += 1
        try:
            said = look(picture, settings, report) if with_report \
                else look(picture, settings)
            faults = 0
        except Exception as exc:                          # noqa: BLE001
            faults += 1
            if faults == 1:
                emit({"err": "look() failed: %s: %s" % (type(exc).__name__,
                                                        exc),
                      "traceback": traceback.format_exc()})
            if faults >= LOOK_FAULTS:
                emit({"error": "look() failed %d times in a row, so it was "
                               "stopped for this run: %s: %s"
                               % (faults, type(exc).__name__, exc)})
                return
            continue
        if said:
            fire(said if isinstance(said, str) else "")
    emit({"looked": looked})


# ======================================================================
# Running the script
# ======================================================================
def load_script(job):
    import importlib.util
    script = Path(job["script"])
    sys.argv = [str(script)]
    if str(script.parent) not in sys.path:
        sys.path.insert(0, str(script.parent))
    spec = importlib.util.spec_from_file_location("trigger_script",
                                                  str(script))
    module = importlib.util.module_from_spec(spec)
    sys.modules["trigger_script"] = module
    spec.loader.exec_module(module)
    return module


def run_check(module, settings):
    check = getattr(module, "check", None)
    if not callable(check):
        emit({"check": ""})
        return 0
    said = check(settings)
    emit({"check": "" if not said else str(said)[:500]})
    return 0


def run_watch(module, settings, began):
    watch = getattr(module, "watch", None)
    look = getattr(module, "look", None)
    if not callable(watch) and not callable(look):
        emit({"error": "the script has no watch(settings, fire, stopping) "
                       "or look(picture, settings) function"})
        return 2
    emit({"ready": round(time.time() - began, 3)})
    looker = None
    if callable(look):
        looker = threading.Thread(target=_look_loop, args=(look, settings),
                                  daemon=True, name="look")
        looker.start()
    if callable(watch):
        if _wants_report(watch, 3):
            watch(settings, fire, stopping, report)
        else:
            watch(settings, fire, stopping)
        if not stopping():
            emit({"say": "watch() returned before Stop: it fires no more "
                         "for this run"})
    while looker is not None and looker.is_alive() and not stopping():
        time.sleep(0.02)
    if looker is not None:
        looker.join(0.5)
    emit({"ended": fire.count})
    return 0


def main(argv=None):
    global _OUT, _FOLDER
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        sys.stderr.write("usage: trigger_child.py <job.json>\n")
        return 64
    began = time.time()
    with open(argv[0], encoding="utf-8") as handle:
        job = json.load(handle)
    _FOLDER = Path(argv[0]).resolve().parent
    if str(_FOLDER) not in sys.path:
        sys.path.insert(0, str(_FOLDER))
    import postprocess_child as pc
    _OUT = sys.stdout
    pc._OUT = sys.stdout
    pc.emit = emit                  # the script's print()s, under the lock
    guard_network(job.get("network", "none"))
    out, err = pc._Lines("say"), pc._Lines("err")
    sys.stdout, sys.stderr = out, err
    try:
        settings = pc.settings_from(job)
        module = load_script(job)
        if job.get("mode") == "check":
            return run_check(module, settings)
        return run_watch(module, settings, began)
    except KeyboardInterrupt:
        emit({"error": "stopped"})
        return 3
    except BaseException as exc:                          # noqa: BLE001
        if isinstance(exc, SystemExit) and exc.code in (0, None):
            emit({"ended": fire.count})
            return 0
        emit({"error": "%s: %s" % (type(exc).__name__, exc),
              "traceback": traceback.format_exc()})
        return 2
    finally:
        out.close_out()
        err.close_out()
        sys.stdout, sys.stderr = sys.__stdout__, sys.__stderr__


if __name__ == "__main__":
    sys.exit(main())
