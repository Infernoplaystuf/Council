"""
typhon_plugin_api.postprocess_child — the child process that runs ONE
post-processing script (docs/typhon_camera_plugins.md section 11.1).

STANDARD LIBRARY ONLY, PYTHON 3.8+
Typhon copies this file, with the approved bytes of the plugin's script,
into a temporary folder and starts

    <Python to use> -I -u postprocess_child.py <job.json>

so the script may run under another Python than Typhon's (an Anaconda env
with the camera maker's SDK, say). Nothing of Typhon or the Council is
imported here, and nothing here may need anything but the standard library.

WHAT IT DOES
  1. Lowers its own priority (below normal), so a recording keeps the CPU.
  2. With "offline" in the job (the plugin's manifest says "network":
     "none"), an audit hook refuses any connection that is not to this PC:
     a tripwire for mistakes, not a fence.
  3. Imports the script from its file and calls
     process(recording, output, settings[, report]).
  4. Says what happens on stdout, one line each: a line starting with
     MARK is JSON ({"say": ...}, {"progress": f, "text": t},
     {"result": ...}, {"error": ...}); anything else is plain output from
     the script or a library.

THE RECORDING
`recording` is a Recording: path-like (open(), Path(), os.fspath() take
it) and its str is the path the user picked — a run's folder, or an event
recording's file. It also says which files belong to the run:
`.folder`, `.run`, `.frames` (this run's pictures, in order),
`.frames_csv`, `.end_record` (the run's end record as a dict), `.events`
(.raw / .dat / .npz / .hdf5 files), `.tyraw` (a raw-format run's frame
stack) and `.camera_record`. A script run on its own gets a plain path
string instead, so a script that needs the extras builds one with
`recording_info(path)`, which works without Typhon too.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import traceback
from pathlib import Path

#: The start of a line that carries JSON for Typhon.
MARK = "\x1ePP "

FRAME_EXT = (".png", ".tif", ".tiff", ".bmp", ".jpg", ".jpeg")
EVENT_EXT = (".raw", ".dat", ".npz", ".hdf5", ".h5")
#: The run files capture.py writes (council_core.capture: INDEX_SUFFIX,
#: RUN_END_SUFFIX; raw_frames.RAW_NAME; the camera record).
FRAMES_CSV = "_frames.csv"
RUN_END = "_run_end.json"
EVENTS_RAW = "_events.raw"
TYRAW = "_frames.tyraw"
CAMERA_JSON = "_camera.json"
#: Endings that name a run in a folder, newest wins.
RUN_ENDINGS = (FRAMES_CSV, RUN_END, EVENTS_RAW, TYRAW)


def _natural(name):
    return [int(p) if p.isdigit() else p.lower()
            for p in re.split(r"(\d+)", name)]


class Recording(os.PathLike):
    """One recording, as a script's `process` gets it (see the module)."""

    def __init__(self, path, run=None):
        self.path = Path(str(path))
        given = self.path
        if given.is_file():
            self.folder = given.parent
            name = given.name
            if run is None:
                run = _run_of_file(name)
        else:
            self.folder = given
            if run is None:
                run = newest_run(given)
        self.run = run or ""
        self._end = None

    # path-like ---------------------------------------------------------
    def __fspath__(self):
        return str(self.path)

    def __str__(self):
        return str(self.path)

    def __repr__(self):
        return "Recording(%r, run=%r)" % (str(self.path), self.run)

    # the run's files -----------------------------------------------------
    def _named(self, ending):
        if not self.run:
            return None
        p = self.folder / (self.run + ending)
        return p if p.is_file() else None

    @property
    def frames_csv(self):
        return self._named(FRAMES_CSV)

    @property
    def end_record_path(self):
        return self._named(RUN_END)

    @property
    def camera_record(self):
        return self._named(CAMERA_JSON)

    @property
    def tyraw(self):
        return self._named(TYRAW)

    @property
    def end_record(self):
        """The run's end record ({} when it has none)."""
        if self._end is None:
            p = self.end_record_path
            try:
                self._end = json.loads(p.read_text(encoding="utf-8")) \
                    if p else {}
            except (OSError, ValueError):
                self._end = {}
        return self._end

    @property
    def frames(self):
        """This run's pictures, in order: <run>_frame_*.png ... when the run
        is known, else every picture in the folder (or the one picked)."""
        if self.path.is_file():
            return [self.path] if self.path.suffix.lower() in FRAME_EXT \
                else []
        try:
            names = os.listdir(str(self.folder))
        except OSError:
            return []
        pics = [n for n in names if n.lower().endswith(FRAME_EXT)]
        if self.run:
            mine = [n for n in pics if n.startswith(self.run + "_frame_")]
            if mine or self.frames_csv or self.end_record_path:
                pics = mine
        return [self.folder / n for n in sorted(pics, key=_natural)]

    @property
    def events(self):
        """Event recordings: the file picked, or the run's (or the
        folder's) .raw / .dat / .npz / .hdf5 files."""
        if self.path.is_file():
            return [self.path] if self.path.suffix.lower() in EVENT_EXT \
                else []
        try:
            names = os.listdir(str(self.folder))
        except OSError:
            return []
        found = [n for n in names if n.lower().endswith(EVENT_EXT)]
        if self.run:
            mine = [n for n in found if n.startswith(self.run + "_")]
            if mine:
                found = mine
        return [self.folder / n for n in sorted(found, key=_natural)]


def _run_of_file(name):
    for ending in RUN_ENDINGS + (CAMERA_JSON,):
        if name.endswith(ending):
            return name[:-len(ending)]
    if "_frame_" in name:
        return name.rsplit("_frame_", 1)[0]
    return os.path.splitext(name)[0]


def runs_in(folder):
    """{run name: newest time} of the runs whose files are in `folder`."""
    out = {}
    try:
        entries = list(os.scandir(str(folder)))
    except OSError:
        return out
    for e in entries:
        for ending in RUN_ENDINGS:
            if e.name.endswith(ending):
                try:
                    when = e.stat().st_mtime
                except OSError:
                    continue
                run = e.name[:-len(ending)]
                out[run] = max(out.get(run, 0.0), when)
    return out


def newest_run(folder):
    """The newest run in `folder`, or None."""
    found = runs_in(folder)
    if not found:
        return None
    return max(found, key=lambda r: (found[r], r))


def recording_info(path, run=None):
    """A Recording for `path` (a run's folder or a file), with or without
    Typhon."""
    return Recording(path, run)


# ======================================================================
# Running the script
# ======================================================================
_OUT = None


def emit(doc):
    """One JSON line for Typhon."""
    out = _OUT if _OUT is not None else sys.__stdout__
    try:
        out.write(MARK + json.dumps(doc, default=str) + "\n")
        out.flush()
    except (OSError, ValueError):
        pass


class _Lines:
    """sys.stdout / sys.stderr for the script: each line said to Typhon."""

    def __init__(self, key):
        self.key = key
        self.pending = ""

    def write(self, text):
        text = str(text)
        self.pending += text
        while "\n" in self.pending:
            line, self.pending = self.pending.split("\n", 1)
            emit({self.key: line.rstrip("\r")})
        return len(text)

    def flush(self):
        if len(self.pending) > 4096:
            emit({self.key: self.pending})
            self.pending = ""

    def close_out(self):
        if self.pending:
            emit({self.key: self.pending})
            self.pending = ""

    def isatty(self):
        return False

    @property
    def encoding(self):
        return "utf-8"


def report(text="", fraction=None):
    """Progress for Typhon's bar and status line: report("12/40 frames",
    0.3). A number alone is taken as the fraction."""
    if isinstance(text, (int, float)) and not isinstance(text, bool) and \
            fraction is None:
        text, fraction = "", text
    doc = {"text": str(text)}
    if fraction is not None:
        try:
            doc["progress"] = max(0.0, min(1.0, float(fraction)))
        except (TypeError, ValueError):
            pass
    emit(doc)


def lower_priority():
    try:
        if sys.platform == "win32":
            import ctypes
            k32 = ctypes.windll.kernel32
            k32.SetPriorityClass(k32.GetCurrentProcess(), 0x00004000)
        else:
            os.nice(5)
    except Exception:                                     # noqa: BLE001
        pass


_LOCAL = ("127.", "::1", "localhost", "0:0:0:0:0:0:0:1")


def _local(address):
    if not isinstance(address, tuple) or not address:
        return True                       # a Unix socket's path
    host = str(address[0])
    return host.startswith(_LOCAL) or host == ""


def go_offline():
    """Refuse connections off this PC (a tripwire for mistakes)."""
    def hook(event, args):
        if event in ("socket.connect", "socket.sendto") and len(args) >= 2:
            if not _local(args[1]):
                raise PermissionError(
                    "this post-processing plugin is offline (its manifest "
                    "says \"network\": \"none\"): no connection to %r"
                    % (args[1],))
    sys.addaudithook(hook)


def _call(process, recording, output, settings):
    import inspect
    try:
        params = inspect.signature(process).parameters.values()
    except (TypeError, ValueError):
        return process(recording, output, settings, report)
    positional = [p for p in params if p.kind in (
        p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    var = any(p.kind == p.VAR_POSITIONAL for p in params)
    if var or len(positional) >= 4:
        return process(recording, output, settings, report)
    if any(p.name == "report" for p in params):
        return process(recording, output, settings, report=report)
    return process(recording, output, settings)


def _plain(value):
    try:
        json.dumps(value, allow_nan=False)
        return value
    except (TypeError, ValueError):
        if isinstance(value, dict):
            return {str(k): _plain(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [_plain(v) for v in value]
        return str(value)


def settings_from(job):
    """The settings as the script gets them: a Path for a path box."""
    out = {}
    kinds = job.get("kinds") or {}
    for key, value in (job.get("settings") or {}).items():
        if kinds.get(key) == "path":
            out[key] = Path(str(value)) if value not in (None, "") \
                else Path("")
        else:
            out[key] = value
    return out


def run_job(job):
    """Run the job (a dict as job.json holds it); the exit status."""
    import importlib.util

    script = Path(job["script"])
    output = Path(job["output"])
    output.mkdir(parents=True, exist_ok=True)
    recording = Recording(job["recording"], job.get("run") or None)
    settings = settings_from(job)
    sys.argv = [str(script)]
    sys.path.insert(0, str(script.parent))
    spec = importlib.util.spec_from_file_location("postprocess_script",
                                                  str(script))
    module = importlib.util.module_from_spec(spec)
    sys.modules["postprocess_script"] = module
    try:
        spec.loader.exec_module(module)
        process = getattr(module, "process", None)
        if not callable(process):
            emit({"error": "the script has no process(recording, output, "
                           "settings) function"})
            return 2
        began = time.time()
        result = _call(process, recording, output, settings)
        emit({"result": _plain(result) if result is not None else None,
              "seconds": round(time.time() - began, 3)})
        return 0
    except KeyboardInterrupt:
        emit({"error": "stopped"})
        return 3
    except BaseException as exc:                          # noqa: BLE001
        if isinstance(exc, SystemExit) and exc.code in (0, None):
            emit({"result": None})
            return 0
        emit({"error": "%s: %s" % (type(exc).__name__, exc),
              "traceback": traceback.format_exc()})
        return 2


def main(argv=None):
    global _OUT
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        sys.stderr.write("usage: postprocess_child.py <job.json>\n")
        return 64
    with open(argv[0], encoding="utf-8") as handle:
        job = json.load(handle)
    _OUT = sys.stdout
    if job.get("low_priority", True):
        lower_priority()
    if job.get("offline"):
        go_offline()
    out, err = _Lines("say"), _Lines("err")
    sys.stdout, sys.stderr = out, err
    try:
        return run_job(job)
    finally:
        out.close_out()
        err.close_out()
        sys.stdout, sys.stderr = sys.__stdout__, sys.__stderr__


if __name__ == "__main__":
    sys.exit(main())
