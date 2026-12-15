"""
typhon_plugin_api.trigger_script — trigger-source plugins made from a plain
Python script (Andy, 15 December 2026: "extend the council's maker so it
can turn trigger scripts into plugins", with live-picture triggers;
docs/typhon_camera_plugins.md section 11.2).

THE SCRIPT (the contract)
One ordinary .py file that never imports Typhon or the Council. Its
SETTINGS, SETTINGS_HELP, NEEDS and NAME are read the way a post-processing
script's are (postprocess.read_parts); in place of process() it has watch()
or look(), or both:

    \"\"\"Photodiode trigger.            <- first line: the plugin's name

    Fires when the photodiode reading crosses the threshold.
    \"\"\"
    NEEDS = ["pyserial"]
    SOURCE = "Photodiode"            # optional: its name under Trigger from
    SETTINGS = {"port": "COM3", "baud": 115200, "threshold": 512}
    PICTURE_SIZE = 320               # look() only: longest side, pixels
    PICTURE_RATE = 10                # look() only: pictures a second, at most

    def check(settings):             # optional, quick: "" means ready
        return ""                    # words refuse Start ("COM3 not found")

    def watch(settings, fire, stopping, report=print):
        ...                          # an outside signal: loop until
        while not stopping():        # stopping() is True, then return
            if seen_it:              # within a second
                fire("light on")     # one trigger; returns at once

    def look(picture, settings, report=print):
        return picture.max() > 200   # a live picture: True or a note fires

The script runs in a process of its own (trigger_child.py) under the Python
the user picks, from Start to Stop of a run that picks its source under
Trigger from. It never drives the camera: Typhon owns it, and fires it
from each fire() as for any trigger source (an exact run: the camera's
software trigger; a snapshot or record run: the frames it saves).

LIVE PICTURES (look)
look() is handed the newest live picture of one camera ("Picture camera":
a tapped camera, Basler or simulated) at most PICTURE_RATE times a second,
reduced to PICTURE_SIZE on its longest side by taking every Nth pixel —
the camera's own values, uint8 or uint16, never rescaled. A camera in a
Triggered: exact run sends no frame until it is triggered, so look() needs
a free-running camera: a snapshot or record run, or a second camera that
watches.

THE PLUGIN
A third-party plugin of kind "source" whose folder holds the script and a
plugin.py of four lines:

    from typhon_plugin_api.trigger_script import TriggerScriptPlugin

    class Plugin(TriggerScriptPlugin):
        SCRIPT = "script.py"

with "contributes": ["panel", "run_hooks"] and "files":
["_<short>_fires.csv"] in its plugin.json. Its window draws the settings,
the Python to use, "Max triggers a second" and the picture camera, and has
Test (the script run for 10 s with no camera: what it would have fired).
Each run that used it gets `<run>_<short>_fires.csv` (every fire: the
script's time, Typhon's, the lag between, kept or dropped, its note) and a
block in its end record.

From a command line, with a Council checkout on PYTHONPATH:

    python -m typhon_plugin_api.trigger_script contract script.py
    python -m typhon_plugin_api.trigger_script test script.py
        [--seconds 10] [--set key=value ...] [--python <python.exe>]
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import os
import statistics
import sys
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import (Any, Callable, Deque, Dict, Iterable, Iterator, List,
                    Mapping, Optional, Tuple)

from . import postprocess as pp
from . import postprocess_child as pp_child
from . import trigger_child as child

#: A run's script is told to stop, then given this long before it is ended.
STOP_GRACE_S = 1.0
#: check(settings) must answer within this (Start's run hooks have 2 s).
CHECK_SECONDS = 1.5
#: Max triggers a second, by default (extras are dropped and counted).
MAX_RATE_DEFAULT = 50.0
MAX_RATE_LIMIT = 10000.0
#: look()'s pictures: the longest side (pixels) and a second, by default
#: and at most.
PICTURE_SIZE_DEFAULT = 320
PICTURE_SIZE_RANGE = (16, 2048)
PICTURE_RATE_DEFAULT = 10.0
PICTURE_RATE_RANGE = (0.2, 60.0)
#: The window's Test, by default.
TEST_SECONDS = 10.0
#: Fires kept in memory for a run's CSV.
FIRES_KEPT = 200_000
#: Lines of the script's output kept.
LOG_LINES = 2000
#: Names a source may not start with (Typhon's and a camera's own).
RESERVED = ("Line", "CC", "CxpTrigger", "Counter", "Timer", "Software",
            "PeriodicSignal", "Action")
#: The project settings' keys (flat, plain values), beside postprocess's
#: "set.<key>" and "python".
KEY_MAX_RATE = "max_rate"
KEY_PICTURE_CAMERA = "picture_camera"
#: The run file's ending after "_<short>".
FIRES_ENDING = "_fires.csv"


# ======================================================================
# The contract, read from the script's text
# ======================================================================
@dataclass(frozen=True)
class TriggerContract(pp.Contract):
    """What a trigger script says about itself (read_trigger_contract)."""
    source: str = ""
    has_watch: bool = False
    has_look: bool = False
    has_check: bool = False
    picture_size: int = PICTURE_SIZE_DEFAULT
    picture_rate: float = PICTURE_RATE_DEFAULT


def _number(parts: pp.Parts, key: str, default: float, low: float,
            high: float, whole: bool) -> float:
    if key not in parts.names:
        return default
    ok, value = pp._const(parts.names[key])
    if not ok or isinstance(value, (bool, str)) or (
            whole and not isinstance(value, int)) or \
            not math.isfinite(float(value)) or \
            not low <= float(value) <= high:
        kind = "a whole number" if whole else "a number"
        parts.problems.append(f"{key} is {kind} from {low:g} to {high:g}")
        return default
    return int(value) if whole else float(value)


def read_trigger_contract(source: Any, filename: str = "script.py"
                          ) -> TriggerContract:
    """The contract of a trigger script, from its text (bytes or str);
    never imports it. Problems are listed, not raised."""
    parts = pp.read_parts(source, filename)
    if parts.tree is None:
        return TriggerContract(parts.name, problems=tuple(parts.problems))
    problems = parts.problems         # parts.takes() below adds to it too
    name = parts.name
    source_name = name
    if "SOURCE" in parts.names:
        ok, value = pp._const(parts.names["SOURCE"])
        if ok and isinstance(value, str) and value.strip():
            source_name = value.strip()
        else:
            problems.append("SOURCE is plain text: the name under Trigger "
                            "from")
    source_name = source_name[:40]
    if source_name.startswith(RESERVED):
        problems.append(f"SOURCE {source_name!r} starts like one of "
                        f"Typhon's or a camera's own sources "
                        f"({', '.join(RESERVED)}): give it another name")
    has_watch = parts.takes("watch", 3, "(settings, fire, stopping), and "
                            "report as a fourth if it wants it") is not None
    has_look = parts.takes("look", 2, "(picture, settings), and report as "
                           "a third if it wants it") is not None
    has_check = parts.takes("check", 1, "(settings)") is not None
    if not has_watch and not has_look:
        if parts.function("process") is not None:
            problems.append("this is a post-processing script (it has "
                            "process()), not a trigger script")
        else:
            problems.append("the script has no watch(settings, fire, "
                            "stopping) or look(picture, settings) function "
                            "at its top level")
    problems.extend(camera_problems(parts.tree, parts.needs))
    if has_look and _never_fires(parts.function("look")):
        problems.append("look() never fires (it only returns None or "
                        "False): remove it, or Typhon sends it live "
                        "pictures for nothing")
    size = _number(parts, "PICTURE_SIZE", PICTURE_SIZE_DEFAULT,
                   *PICTURE_SIZE_RANGE, whole=True)
    rate = _number(parts, "PICTURE_RATE", PICTURE_RATE_DEFAULT,
                   *PICTURE_RATE_RANGE, whole=False)
    # The package-in-NEEDS problems go last, and never for a camera
    # library: the camera rule says to remove it, not to list it.
    later = [p for p in problems if p.startswith(_IMPORTS_PROBLEM)
             and not _camera_name(p[len(_IMPORTS_PROBLEM):].split(" ")[0])]
    problems = [p for p in problems
                if not p.startswith(_IMPORTS_PROBLEM)] + later
    return TriggerContract(
        name=name, description=parts.description, fields=tuple(parts.fields),
        needs=parts.needs, input="any", has_process=False,
        problems=tuple(problems), source=source_name, has_watch=has_watch,
        has_look=has_look, has_check=has_check, picture_size=int(size),
        picture_rate=float(rate))


#: Camera libraries a trigger script must not use (Typhon owns the camera):
#: import names, and the pip names that bring them.
CAMERA_MODULES = ("pypylon", "pylon", "harvesters", "genicam", "metavision",
                  "PySpin", "vmbpy", "vimba", "pymba", "ids_peak", "pyueye",
                  "neoapi", "arena_api", "gxipy", "tisgrabber", "pyrealsense2",
                  "picamera", "picamera2", "pycromanager", "egrabber")
#: Calls that open a camera through a library that is otherwise allowed.
CAMERA_CALLS = ("VideoCapture",)


#: How postprocess.unlisted_imports words its problems.
_IMPORTS_PROBLEM = "it imports "


def _camera_name(module: str) -> str:
    top = (module or "").split(".")[0]
    return next((c for c in CAMERA_MODULES
                 if top == c or (c == "metavision" and
                                 top.startswith("metavision"))), "")


def camera_problems(tree: Optional[ast.AST], needs: Iterable[str] = ()
                    ) -> List[str]:
    """Why the script drives a camera itself (rule 8: Typhon owns the
    camera): its imports and NEEDS of camera libraries, and cv2.VideoCapture.
    [] when it does not."""
    found: List[str] = []
    for need in needs:
        name = _camera_name(str(need).split("|")[0].strip().replace("-", "_"))
        if name and name not in found:
            found.append(name)
    calls: List[str] = []
    if tree is not None:
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                names = []
                if isinstance(node, ast.Attribute) and \
                        node.attr in CAMERA_CALLS and node.attr not in calls:
                    calls.append(node.attr)
            for module in names:
                name = _camera_name(module)
                if name and name not in found:
                    found.append(name)
    if not found and not calls:
        return []
    what = ", ".join(found + [f"{c}()" for c in calls])
    return [f"it drives the camera itself ({what}), but Typhon owns the "
            f"camera: remove every camera call, its import and its NEEDS "
            f"entry, and call fire(\"a short note\") where the original "
            f"triggered or grabbed a picture (ExecuteSoftwareTrigger, "
            f"RetrieveResult, read()). Use look(picture, settings) if it "
            f"decided from the pictures"]


def _never_fires(fn: Optional[ast.AST]) -> bool:
    """A def whose body is only a docstring, pass, and returns of None or
    False (with no value): a look() that can never fire."""
    if fn is None:
        return False
    for stmt in fn.body:
        if isinstance(stmt, ast.Pass):
            continue
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
            continue
        if isinstance(stmt, ast.Return) and (
                stmt.value is None or (isinstance(stmt.value, ast.Constant)
                                       and stmt.value.value in (None, False))):
            continue
        return False
    return True


def read_trigger_contract_file(path: Any) -> TriggerContract:
    path = Path(path)
    return read_trigger_contract(path.read_bytes(), path.name)


def script_kind(source: Any) -> str:
    """"trigger" (a top-level watch or look), "postprocess" (process) or
    "" (neither, or not Python)."""
    if isinstance(source, bytes):
        source = source.decode("utf-8-sig", errors="replace")
    try:
        tree = ast.parse(source or "")
    except SyntaxError:
        return ""
    defs = {n.name for n in tree.body if isinstance(
        n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    if defs & {"watch", "look"}:
        return "trigger"
    if "process" in defs:
        return "postprocess"
    return ""


# ======================================================================
# Pictures for look()
# ======================================================================
@dataclass(frozen=True)
class Picture:
    """A picture as look() is handed it: its size, values and pixels."""
    width: int
    height: int
    channels: int
    itemsize: int
    data: bytes
    at: float = 0.0


def reduce_picture(image: Any, size: int) -> Optional[Picture]:
    """`image` (a numpy array, height x width [x channels], uint8 or
    uint16) with every Nth pixel kept so its longest side is at most
    `size`; None for anything else. Uses the array's own methods (no numpy
    import here)."""
    shape = getattr(image, "shape", None)
    dtype = getattr(image, "dtype", None)
    if shape is None or dtype is None or len(shape) not in (2, 3):
        return None
    itemsize = int(getattr(dtype, "itemsize", 0) or 0)
    kind = str(getattr(dtype, "kind", ""))
    if kind != "u" or itemsize not in (1, 2):
        return None
    h, w = int(shape[0]), int(shape[1])
    channels = int(shape[2]) if len(shape) == 3 else 1
    if h <= 0 or w <= 0 or channels not in (1, 3, 4):
        return None
    step = max(1, int(math.ceil(max(h, w) / float(max(1, size)))))
    small = image[::step, ::step]
    try:
        small = small.astype(small.dtype.newbyteorder("<"), copy=True) \
            if itemsize == 2 else small.copy()
    except (AttributeError, TypeError, ValueError):
        small = small.copy()
    sh = small.shape
    return Picture(int(sh[1]), int(sh[0]), channels, itemsize,
                   small.tobytes(), time.time())


def sample_pictures(width: int = 160, height: int = 120
                    ) -> Iterator[Picture]:
    """Simulated live pictures for a test with no camera: a dark picture
    with a bright square that comes and goes (on for one picture in four)
    and moves along."""
    n = 0
    while True:
        on = n % 4 == 0
        rows = []
        x0 = (n * 7) % max(1, width - 20)
        for y in range(height):
            line = bytearray([20]) * width
            if on and height // 3 <= y < height // 3 + 20:
                line[x0:x0 + 20] = bytes([240]) * 20
            rows.append(bytes(line))
        yield Picture(width, height, 1, 1, b"".join(rows), time.time())
        n += 1


# ======================================================================
# The child process
# ======================================================================
@dataclass
class Fire:
    """One fire() of the script: its number in the script, the script's
    time and Typhon's (time.time()), the lag between (ms), whether Typhon
    fired from it, and its note."""
    number: int
    script_at: float
    typhon_at: float
    kept: bool
    note: str = ""

    @property
    def lag_ms(self) -> float:
        return max(0.0, (self.typhon_at - self.script_at) * 1000.0)


class Runner:
    """The script in its child process, from start() to stop(). Fires are
    handed to `on_fire(Fire-like dict, typhon_time)` on the reader thread
    as each line arrives. Never raises for the script's faults."""

    def __init__(self, script: bytes, contract: TriggerContract,
                 python: str, values: Mapping[str, Any], work: Path, *,
                 network: str = "none", mode: str = "run",
                 on_fire: Optional[Callable[[Dict[str, Any], float],
                                            None]] = None,
                 timeout_s: float = 0.0) -> None:
        self.script = bytes(script)
        self.contract = contract
        self.python = python or pp.default_python()
        self.values = dict(values)
        self.work = Path(work)
        self.network = network
        self.mode = mode
        self.on_fire = on_fire
        self.timeout_s = float(timeout_s or 0.0)
        self.state = "new"            # starting, running, ended, failed
        self.error = ""
        self.text = ""
        self.check_answer: Optional[str] = None
        self.ready_s: Optional[float] = None
        self.ready = threading.Event()
        self.done = threading.Event()
        self.lines: Deque[str] = deque(maxlen=LOG_LINES)
        self.logged = 0
        self.fired = 0
        self.looked: Optional[int] = None
        self.ended_in_time: Optional[bool] = None
        self.started: Optional[float] = None
        self.ended: Optional[float] = None
        self._kill = threading.Event()
        self._deadline: Optional[float] = None
        self._stop_asked: Optional[float] = None
        self._thread: Optional[threading.Thread] = None
        self._seq = 0
        self._pic_lock = threading.Lock()

    # -- the log --------------------------------------------------------
    def log(self, line: str) -> None:
        self.lines.append(str(line))
        self.logged += 1

    def new_lines(self, seen: int) -> List[str]:
        fresh = self.logged - seen
        lines = list(self.lines)
        return lines[-fresh:] if fresh > 0 else []

    @property
    def running(self) -> bool:
        return self.state in ("starting", "running") and \
            not self.done.is_set()

    # -- life -----------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None:
            return
        self.state = "starting"
        self.started = time.time()
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="trigger-script")
        self._thread.start()

    def stop(self, grace: float = STOP_GRACE_S) -> None:
        """Ask the script to stop (stopping() turns True); it is ended
        `grace` seconds later if it has not. Returns at once."""
        if self._stop_asked is not None:
            return
        self._stop_asked = time.monotonic()
        self._deadline = self._stop_asked + max(0.0, grace)
        try:
            self.work.mkdir(parents=True, exist_ok=True)
            (self.work / child.STOP_NAME).write_bytes(b"stop")
        except OSError:
            self._kill.set()

    def kill(self) -> None:
        self._kill.set()

    def wait(self, timeout: Optional[float] = None) -> bool:
        return self.done.wait(timeout)

    def _kill_now(self) -> bool:
        if self._kill.is_set():
            return True
        return self._deadline is not None and \
            time.monotonic() > self._deadline

    def _run(self) -> None:
        from council_core import child_proc

        try:
            problem = pp.python_problem(self.python)
            # Not for a check: Start's hook has 2 s, and asking the Python
            # about NEEDS can take longer (needs_problem asks it ahead).
            if not problem and self.contract.needs and self.mode != "check":
                missing, said = pp.check_needs(self.python,
                                               self.contract.needs)
                if missing:
                    install = " ".join(m.split("|")[0] for m in missing)
                    problem = (f"{', '.join(missing)} not installed in "
                               f"{self.python} ({said}): install with "
                               f"pip install {install}")
            if problem:
                self.error = problem
                self.state = "failed"
                return
            if self._stop_asked is not None or self._kill.is_set():
                self.state = "ended"
                self.ended_in_time = True
                return
            self.work.mkdir(parents=True, exist_ok=True)
            (self.work / "script.py").write_bytes(self.script)
            (self.work / "postprocess_child.py").write_bytes(
                Path(pp_child.__file__).read_bytes())
            runner = self.work / "trigger_child.py"
            runner.write_bytes(Path(child.__file__).read_bytes())
            doc = {"script": str(self.work / "script.py"),
                   "settings": self.values, "kinds": self.contract.kinds(),
                   "network": self.network, "mode": self.mode}
            job_file = self.work / "job.json"
            job_file.write_text(json.dumps(doc, indent=2), encoding="utf-8")
            self.state = "running"
            done = child_proc.run(
                [self.python, "-I", "-u", str(runner), str(job_file)],
                cwd=str(self.work),
                env=child_proc.child_env({"PYTHONIOENCODING": "utf-8"}),
                timeout=self.timeout_s, retries=0,
                # A trigger source starts at once: no wait for memory
                # headroom (up to 60 s by default), which on a PC busy
                # saving pictures would drop a run's first minute of
                # triggers. The child is a small Python.
                commit_wait=0.0,
                should_stop=self._kill_now, on_line=self._feed,
                max_output=256 * 1024)
            for line in (done.stderr or "").strip().splitlines()[-40:]:
                self.log(line)
            if self._stop_asked is not None:
                self.ended_in_time = not done.stopped
                if done.stopped:
                    self.log(f"the script did not return within "
                             f"{self._deadline - self._stop_asked:.1f} s "
                             f"of Stop, so it was ended")
            if done.timed_out:
                self.error = self.error or (
                    f"no answer within {self.timeout_s:.1f} s")
                self.state = "failed"
            elif self.error:
                self.state = "failed"
            elif done.returncode not in (0, None) and not done.stopped:
                self.error = (done.infra or done.error or
                              f"the script's process ended with code "
                              f"{done.returncode}")
                self.state = "failed"
            else:
                self.state = "ended"
        except Exception as exc:                          # noqa: BLE001
            self.error = f"{type(exc).__name__}: {exc}"
            self.state = "failed"
        finally:
            self.ended = time.time()
            self.ready.set()
            self.done.set()

    def _feed(self, line: str) -> None:
        if not line.startswith(child.MARK):
            if line.strip():
                self.log(line)
            return
        try:
            doc = json.loads(line[len(child.MARK):])
        except ValueError:
            self.log(line[len(child.MARK):])
            return
        if "fire" in doc:
            now = time.time()
            self.fired += 1
            if self.on_fire is not None:
                try:
                    self.on_fire(doc, now)
                except Exception as exc:                  # noqa: BLE001
                    self.log(f"a fire was not passed on: "
                             f"{type(exc).__name__}: {exc}")
            return
        if "ready" in doc:
            try:
                self.ready_s = float(doc["ready"])
            except (TypeError, ValueError):
                self.ready_s = None
            self.ready.set()
        if "say" in doc:
            self.log(doc["say"])
        if "err" in doc:
            self.log(doc["err"])
            if doc.get("traceback"):
                for each in str(doc["traceback"]).rstrip().splitlines():
                    self.log(each)
        if "text" in doc and doc["text"]:
            self.text = str(doc["text"])
        if "check" in doc:
            self.check_answer = str(doc["check"] or "")
        if "looked" in doc:
            self.looked = doc["looked"]
        if "error" in doc:
            self.error = str(doc["error"])
            self.log(self.error)
            if doc.get("traceback"):
                for each in str(doc["traceback"]).rstrip().splitlines():
                    self.log(each)

    # -- pictures -------------------------------------------------------
    def picture(self, pic: Picture) -> bool:
        """Leave `pic` for look() (it takes the newest). False when the
        script is not running or the file could not be replaced now (the
        script was reading it: the next picture goes)."""
        if self.state != "running" or self._stop_asked is not None:
            return False
        with self._pic_lock:
            self._seq += 1
            head = child.PICTURE_HEADER.pack(
                child.PICTURE_MAGIC, pic.width, pic.height, pic.channels,
                pic.itemsize, float(pic.at or time.time()), self._seq)
            tmp = self.work / "picture.tmp"
            try:
                with open(tmp, "wb") as handle:
                    handle.write(head)
                    handle.write(pic.data)
                os.replace(tmp, self.work / child.PICTURE_NAME)
            except OSError:
                return False
        return True


def check_script(script: bytes, contract: TriggerContract, python: str,
                 values: Mapping[str, Any], work: Path, *,
                 network: str = "none",
                 timeout_s: float = CHECK_SECONDS) -> Tuple[Optional[str],
                                                            str]:
    """(the script's check(settings) answer — '' for ready — or None when
    it gave none in time or could not run, and what went wrong)."""
    if not contract.has_check:
        return "", ""
    runner = Runner(script, contract, python, values, work,
                    network=network, mode="check", timeout_s=timeout_s)
    runner.start()
    if not runner.wait(timeout_s + 0.25):
        runner.kill()
        return None, f"no answer within {timeout_s:.1f} s"
    return runner.check_answer, runner.error


@dataclass
class TestResult:
    """What a test of the script did, with no camera."""
    fires: List[Fire] = field(default_factory=list)
    lines: List[str] = field(default_factory=list)
    error: str = ""
    ready_s: Optional[float] = None
    ended_in_time: Optional[bool] = None
    pictures: int = 0
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return not self.error and self.ended_in_time is not False

    def summary(self) -> str:
        if self.error:
            return f"failed: {self.error}"
        parts = [f"{len(self.fires)} fire(s) in {self.seconds:.1f} s"]
        if self.pictures:
            parts.append(f"{self.pictures} picture(s) given to look()")
        if self.ready_s is not None:
            parts.append(f"ready after {self.ready_s:.2f} s")
        if self.fires:
            lags = sorted(f.lag_ms for f in self.fires)
            parts.append(f"lag {statistics.median(lags):.1f} ms median, "
                         f"{lags[-1]:.1f} ms worst")
        if self.ended_in_time is False:
            parts.append("it did NOT return within 1 s of Stop")
        return "; ".join(parts)


def run_test(script: bytes, contract: TriggerContract, python: str,
             values: Mapping[str, Any], work: Path, *,
             seconds: float = TEST_SECONDS, network: str = "none",
             pictures: Optional[Iterable[Optional[Picture]]] = None,
             should_stop: Optional[Callable[[], bool]] = None,
             on_line: Optional[Callable[[str], None]] = None) -> TestResult:
    """Run the script as a run would, for `seconds` after it is ready
    (with no camera: `pictures`, or simulated ones, for look()), then stop
    it and see it return within STOP_GRACE_S. Blocks."""
    result = TestResult()
    lock = threading.Lock()

    def on_fire(doc: Dict[str, Any], now: float) -> None:
        with lock:
            result.fires.append(Fire(
                int(doc.get("fire", 0) or 0), float(doc.get("t", now)),
                now, True, str(doc.get("note", "") or "")))
    runner = Runner(script, contract, python, values, work, network=network,
                    mode="run", on_fire=on_fire)
    began = time.monotonic()
    runner.start()
    feed = iter(pictures) if pictures is not None else (
        sample_pictures() if contract.has_look else None)
    gap = 1.0 / max(PICTURE_RATE_RANGE[0], contract.picture_rate)
    shown = 0
    # Ready: the script was imported (its Python started, NEEDS checked).
    while not runner.ready.wait(0.05):
        if should_stop is not None and should_stop():
            break
        if time.monotonic() - began > 120.0:
            runner.error = runner.error or "it was not ready within 120 s"
            break
    end = time.monotonic() + max(0.0, seconds)
    next_pic = time.monotonic()
    while not runner.done.is_set() and time.monotonic() < end:
        if should_stop is not None and should_stop():
            break
        if feed is not None and time.monotonic() >= next_pic:
            try:
                pic = next(feed)
            except StopIteration:
                feed = None
            else:
                if pic is not None and runner.picture(pic):
                    result.pictures += 1
            next_pic = time.monotonic() + gap
        if on_line is not None:
            for line in runner.new_lines(shown):
                on_line(line)
            shown = runner.logged
        time.sleep(0.01)
    result.seconds = max(0.0, time.monotonic() - began -
                         (runner.ready_s or 0.0))
    runner.stop()
    runner.wait(STOP_GRACE_S + 15.0)
    if on_line is not None:
        for line in runner.new_lines(shown):
            on_line(line)
    result.lines = list(runner.lines)
    result.error = runner.error
    result.ready_s = runner.ready_s
    result.ended_in_time = runner.ended_in_time
    return result


# ======================================================================
# The plugin
# ======================================================================
class _Hub:
    """One child process for every source of one run that picked this
    script (several cameras of a rig make one source each): fires go to
    each source still started, at most `max_rate` a second."""

    def __init__(self, plugin: "TriggerScriptPlugin", runner: Runner,
                 max_rate: float) -> None:
        self.plugin = plugin
        self.runner = runner
        self.gap = 1.0 / max(0.001, float(max_rate))
        self.sources: List["ScriptSource"] = []
        self.fires: List[Fire] = []
        self.dropped = 0
        self.kept = 0
        self._last_kept: Optional[float] = None
        self._lock = threading.Lock()
        self.said_failure = False

    def on_fire(self, doc: Dict[str, Any], now: float) -> None:
        with self._lock:
            at = float(doc.get("t", now) or now)
            keep = self._last_kept is None or \
                now - self._last_kept >= self.gap - 1e-6
            if keep:
                self._last_kept = now
                self.kept += 1
            else:
                self.dropped += 1
            fire = Fire(int(doc.get("fire", 0) or 0), at, now, keep,
                        str(doc.get("note", "") or ""))
            if len(self.fires) < FIRES_KEPT:
                self.fires.append(fire)
            targets = [s for s in self.sources if s.live] if keep else []
        for source in targets:
            source.fire_one(at)


class ScriptSource:
    """The script's trigger source for one run (see TriggerSource):
    start(fire) joins (or starts) the plugin's child process for the run,
    stop() leaves it; nothing is fired after stop."""

    camera_line = False

    def __init__(self, plugin: "TriggerScriptPlugin", name: str) -> None:
        self.plugin = plugin
        self.name = name
        self.live = False
        self._fire: Optional[Callable[[Any], None]] = None
        self._started = False
        self._stopped = False
        self._number = 0
        self._lock = threading.Lock()

    def needs(self, mode: str = "Triggered: snapshot") -> frozenset:
        import typhon_plugin_api as api
        if str(mode) == api.MODE_EXACT:
            return frozenset({"frames", "software_trigger"})
        return frozenset({"frames"})

    def start(self, fire: Callable[[Any], None]) -> None:
        if self._started or self._stopped:
            return
        self._started = True
        self._fire = fire
        self.live = True
        self.plugin._join(self)

    def fire_one(self, at: float) -> None:
        import typhon_plugin_api as api
        with self._lock:
            if not self.live or self._fire is None:
                return
            self._number += 1
            number = self._number
        try:
            self._fire(api.TriggerEvent(source=self.name, number=number,
                                        at=at))
        except Exception:                                 # noqa: BLE001
            pass

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        with self._lock:
            self.live = False
        self.plugin._leave(self)


class TriggerScriptPlugin:
    """A trigger-source plugin made from one trigger script (see the
    module). Subclass it in the plugin's plugin.py and set SCRIPT."""

    #: The script's file in the plugin's folder.
    SCRIPT = "script.py"

    def __init__(self) -> None:
        self.ctx: Any = None
        self.script = b""
        self.contract = TriggerContract("Trigger script")
        self.network = "none"
        self.short = ""
        self.load_problem = ""
        self.hub: Optional[_Hub] = None
        self.last_hub: Optional[_Hub] = None
        self.test_result: Optional[TestResult] = None
        self.testing: Optional[threading.Thread] = None
        self._test_stop = threading.Event()
        self._test_lines: Deque[str] = deque(maxlen=LOG_LINES)
        self._test_logged = 0
        self._lock = threading.RLock()
        self._watching = False
        self._latest: Dict[int, Tuple[Any, Any]] = {}
        self._pump: Optional[threading.Thread] = None
        self._needs_answer: Dict[str, Tuple[List[str], str]] = {}
        self.run_name = ""
        self.run_folders: Dict[str, Path] = {}

    # -- life -----------------------------------------------------------
    def activate(self, ctx: Any) -> None:
        self.ctx = ctx
        try:
            self.script = bytes(ctx.read_data(self.SCRIPT))
            self.contract = read_trigger_contract(self.script, self.SCRIPT)
            self.load_problem = ""
        except Exception as exc:                          # noqa: BLE001
            self.script = b""
            self.load_problem = f"{self.SCRIPT} could not be read: {exc}"
            self.contract = TriggerContract(
                "Trigger script", problems=(self.load_problem,))
        try:
            manifest = json.loads(bytes(ctx.read_data("plugin.json")))
            self.network = str(manifest.get("network", "none") or "none")
            self.short = str(manifest.get("short", "") or "")
        except Exception:                                 # noqa: BLE001
            self.network = "none"
        if not self.short:
            pid = self.plugin_id
            self.short = pp.slug(pid.split(".")[-1] if pid else "script")
        self._prefetch_needs()

    def deactivate(self) -> None:
        hub = self.hub
        if hub is not None:
            for source in list(hub.sources):
                source.stop()
        self.stop_test()
        self._unwatch()
        self.ctx = None

    @property
    def plugin_id(self) -> str:
        return str(getattr(self.ctx, "plugin_id", "") or "")

    @property
    def fires_ending(self) -> str:
        return f"_{self.short}{FIRES_ENDING}"

    # -- settings -------------------------------------------------------
    def _saved(self) -> Dict[str, Any]:
        if self.ctx is None:
            return {}
        try:
            return dict(self.ctx.settings())
        except Exception:                                 # noqa: BLE001
            return {}

    def values(self) -> Dict[str, Any]:
        saved = self._saved()
        given = {k[len(pp.SET_PREFIX):]: v for k, v in saved.items()
                 if k.startswith(pp.SET_PREFIX)}
        return self.contract.values(given)

    def python(self) -> str:
        return str(self._saved().get(pp.KEY_PYTHON) or "") or \
            pp.default_python()

    def max_rate(self) -> float:
        try:
            rate = float(self._saved().get(KEY_MAX_RATE, MAX_RATE_DEFAULT))
        except (TypeError, ValueError):
            rate = MAX_RATE_DEFAULT
        if not math.isfinite(rate) or rate <= 0:
            rate = MAX_RATE_DEFAULT
        return min(rate, MAX_RATE_LIMIT)

    def picture_camera(self) -> str:
        """The camera look() watches: a camera's name, or '' for the one
        the main window shows."""
        return str(self._saved().get(KEY_PICTURE_CAMERA, "") or "")

    def remember(self, values: Optional[Mapping[str, Any]] = None, *,
                 python: Optional[str] = None,
                 max_rate: Optional[float] = None,
                 picture_camera: Optional[str] = None) -> str:
        """Keep them in this project; '' or why not (never fatal)."""
        out: Dict[str, Any] = {}
        if values is not None:
            for key, value in self.contract.values(values).items():
                out[pp.SET_PREFIX + key] = value
        if python is not None:
            out[pp.KEY_PYTHON] = "" if python == pp.default_python() \
                else python
        if max_rate is not None:
            out[KEY_MAX_RATE] = float(max_rate)
        if picture_camera is not None:
            out[KEY_PICTURE_CAMERA] = str(picture_camera)
        if not out or self.ctx is None:
            return ""
        try:
            self.ctx.save_settings(out)
        except Exception as exc:                          # noqa: BLE001
            return f"(not kept: {exc})"
        return ""

    def reset(self) -> str:
        return self.remember(self.contract.defaults())

    def cameras(self) -> List[str]:
        if self.ctx is None:
            return []
        try:
            return [str(n) for n, h in self.ctx.cameras().items()
                    if getattr(h, "connected", True)]
        except Exception:                                 # noqa: BLE001
            return []

    def _work(self, what: str) -> Path:
        try:
            base = Path(self.ctx.temp_dir()) if self.ctx is not None \
                else None
        except Exception:                                 # noqa: BLE001
            base = None
        if base is None:
            import tempfile
            base = Path(tempfile.gettempdir()) / "typhon_trigger_script"
        return base / f"{what}_{uuid.uuid4().hex[:8]}"

    # -- packages -------------------------------------------------------
    def _prefetch_needs(self) -> None:
        """Ask the Python about NEEDS once, off the UI thread, so Start's
        check never waits for it."""
        if not self.contract.needs:
            return
        python = self.python()

        def ask() -> None:
            try:
                self._needs_answer[python] = pp.check_needs(
                    python, self.contract.needs)
            except Exception:                             # noqa: BLE001
                pass
        threading.Thread(target=ask, daemon=True,
                         name="trigger-script-needs").start()

    def needs_problem(self) -> str:
        """Missing NEEDS in the Python to use, as far as known now."""
        python = self.python()
        problem = pp.python_problem(python)
        if problem:
            return problem
        answer = self._needs_answer.get(python)
        if answer is None:
            return ""
        missing, said = answer
        if not missing:
            return ""
        install = " ".join(m.split("|")[0] for m in missing)
        return (f"{', '.join(missing)} not installed in {python} ({said}): "
                f"install with \"{python}\" -m pip install {install}")

    # -- the trigger source ---------------------------------------------
    def sources(self) -> List[str]:
        if self.contract.ok and self.script:
            return [self.contract.source]
        return []

    def make_source(self, name: str) -> ScriptSource:
        return ScriptSource(self, name)

    def _join(self, source: ScriptSource) -> None:
        with self._lock:
            hub = self.hub
            if hub is None or not hub.runner.running:
                runner = Runner(self.script, self.contract, self.python(),
                                self.values(), self._work("run"),
                                network=self.network, mode="run")
                hub = _Hub(self, runner, self.max_rate())
                runner.on_fire = hub.on_fire
                self.hub = self.last_hub = hub
                runner.start()
                threading.Thread(target=self._watch_runner, args=(hub,),
                                 daemon=True,
                                 name="trigger-script-watch").start()
                if self.contract.has_look:
                    self._start_pictures(hub)
            hub.sources.append(source)

    def _leave(self, source: ScriptSource) -> None:
        with self._lock:
            hub = self.hub
            if hub is None or source not in hub.sources:
                return
            source.live = False
            if any(s.live for s in hub.sources):
                return
            self.hub = None
        hub.runner.stop()

    def _watch_runner(self, hub: _Hub) -> None:
        """Say once when the script fails during a run (the run goes on:
        Capture now still fires)."""
        hub.runner.wait()
        if hub.runner.error and not hub.said_failure:
            hub.said_failure = True
            self._say(f"{self.contract.source}: the script stopped: "
                      f"{hub.runner.error}")

    def _say(self, text: str) -> None:
        ctx = self.ctx
        if ctx is None:
            return
        try:
            ctx.say(text[:80])
        except Exception:                                 # noqa: BLE001
            pass

    # -- live pictures (look) -------------------------------------------
    def _frame_seen(self, tap: Any, frame: Any) -> None:
        """On the grab thread: keep a reference to the newest frame of
        each tapped camera (nothing copied)."""
        image = getattr(frame, "image", None)
        if image is not None:
            self._latest[id(tap)] = (tap, image)

    def _watch(self) -> bool:
        if self._watching:
            return True
        try:
            from . import builtin
            builtin.watch_frames(self._frame_seen)
        except Exception as exc:                          # noqa: BLE001
            self._say(f"{self.contract.source}: no live pictures: {exc}")
            return False
        self._watching = True
        return True

    def _unwatch(self) -> None:
        if not self._watching:
            return
        try:
            from . import builtin
            builtin.unwatch_frames(self._frame_seen)
        except Exception:                                 # noqa: BLE001
            pass
        self._watching = False
        self._latest.clear()

    def _camera_info(self) -> Any:
        """The CameraInfo of the picture camera (or the active one)."""
        ctx = self.ctx
        if ctx is None:
            return None
        name = self.picture_camera()
        try:
            if not name:
                name = ctx.active_camera() or ""
            handle = ctx.cameras().get(name) if name else None
        except Exception:                                 # noqa: BLE001
            return None
        return getattr(handle, "info", None)

    def newest_picture(self) -> Optional[Any]:
        """The newest frame's image of the picture camera, or None."""
        info = self._camera_info()
        pairs = list(self._latest.values())
        if not pairs:
            return None
        if info is not None:
            for tap, image in pairs:
                t_info = getattr(tap, "info", None)
                if t_info is not None and \
                        getattr(t_info, "backend", None) == getattr(
                            info, "backend", None) and \
                        getattr(t_info, "key", None) == getattr(
                            info, "key", None):
                    return image
            return None
        return pairs[0][1] if len(pairs) == 1 else None

    def _start_pictures(self, hub: _Hub) -> None:
        if not self._watch():
            return
        self._pump = threading.Thread(target=self._pump_pictures,
                                      args=(hub,), daemon=True,
                                      name="trigger-script-pictures")
        self._pump.start()

    def _pump_pictures(self, hub: _Hub) -> None:
        gap = 1.0 / self.contract.picture_rate
        last = None
        warned = False
        runner = hub.runner
        while not runner.done.is_set() and runner._stop_asked is None:
            time.sleep(gap)
            image = self.newest_picture()
            if image is None or image is last:
                continue
            last = image
            pic = reduce_picture(image, self.contract.picture_size)
            if pic is None:
                if not warned:
                    warned = True
                    runner.log("a live picture look() cannot be given "
                               "(not 8- or 16-bit): passed over")
                continue
            runner.picture(pic)
        if self.hub is None:
            self._unwatch()

    # -- the run hooks --------------------------------------------------
    def _picked_by(self, plan: Any) -> List[str]:
        cameras = dict(getattr(plan, "cameras", {}) or {})
        out = []
        for name, cam in cameras.items():
            capture = dict(getattr(cam, "capture", {}) or {})
            if str(capture.get("source", "")) == self.contract.source:
                out.append(str(name))
        return out

    def check_start(self, plan: Any) -> str:
        """Refuse a Start that picks this script's source when it cannot
        run: the contract, the Python, NEEDS, and the script's check()."""
        if not self._picked_by(plan):
            return ""
        if not self.contract.ok:
            return (f"{self.contract.source}: the script does not follow the "
                    f"contract: " + "; ".join(self.contract.problems))
        problem = self.needs_problem()
        if problem:
            return f"{self.contract.source}: {problem}"
        if self.contract.has_check:
            answer, error = check_script(
                self.script, self.contract, self.python(), self.values(),
                self._work("check"), network=self.network)
            if answer:
                return f"{self.contract.source}: {answer}"
            if answer is None and error and "no answer" not in error:
                return f"{self.contract.source}: check() failed: {error}"
            if answer is None:
                self._say(f"{self.contract.source}: check() gave no answer "
                          f"in {CHECK_SECONDS:g} s; Start went ahead")
        return ""

    def on_run_started(self, run: Any) -> None:
        self.run_name = str(getattr(run, "run", "") or "")
        self.run_folders = {str(k): Path(str(v)) for k, v in dict(
            getattr(run, "folders", {}) or {}).items() if v is not None}

    def on_run_finished(self, run: Any) -> Optional[Dict[str, Any]]:
        """Its block in the run's end record, and <run>_<short>_fires.csv
        in the first camera's folder; None when the run did not use it."""
        hub = self.last_hub
        if hub is None or hub.runner.started is None or \
                (run is not None and getattr(run, "started", 0) and
                 hub.runner.started < float(getattr(run, "started", 0))
                 - 5.0):
            return None
        self.last_hub = None
        runner = hub.runner
        lags = sorted(f.lag_ms for f in hub.fires if f.kept)
        block: Dict[str, Any] = {
            "script": self.contract.name, "source": self.contract.source,
            "script_sha256": hashlib.sha256(self.script).hexdigest(),
            "python": runner.python, "fired": hub.kept,
            "dropped": hub.dropped, "max_rate": round(1.0 / hub.gap, 3),
            "ready_s": runner.ready_s,
            "lag_ms_median": round(statistics.median(lags), 2)
            if lags else None,
            "lag_ms_worst": round(lags[-1], 2) if lags else None,
            "error": runner.error or None}
        if self.contract.has_look:
            block["pictures_looked"] = runner.looked
        name = str(getattr(run, "run", "") or self.run_name)
        folders = dict(getattr(run, "folders", {}) or {}) or \
            self.run_folders
        folder = next((Path(str(f)) for f in folders.values()
                       if f is not None), None)
        if folder is not None and name and self.ctx is not None:
            try:
                written = self.ctx.write_new(
                    folder, f"{name}{self.fires_ending}",
                    fires_csv(hub.fires).encode("utf-8"))
                block["file"] = Path(str(written)).name
            except Exception as exc:                      # noqa: BLE001
                block["file_error"] = f"{type(exc).__name__}: {exc}"
        return block

    # -- the window's Test ----------------------------------------------
    def start_test(self, seconds: float = TEST_SECONDS,
                   values: Optional[Mapping[str, Any]] = None,
                   python: Optional[str] = None,
                   live: bool = True) -> str:
        """The script run for `seconds` with no trigger to Typhon, on a
        thread: '' or why not. Live pictures of the picture camera when
        there are some (and `live`), else simulated ones."""
        if self.testing is not None and self.testing.is_alive():
            return "a test is running"
        if not self.contract.ok:
            return "; ".join(self.contract.problems)
        vals = self.contract.values(values if values is not None
                                    else self.values())
        py = python or self.python()
        self._test_stop.clear()
        self._test_lines.clear()
        self._test_logged = 0
        self.test_result = None
        pictures = None
        if self.contract.has_look and live and self._watch() and \
                self.newest_picture() is not None:
            pictures = self._live_pictures()

        def body() -> None:
            try:
                self.test_result = run_test(
                    self.script, self.contract, py, vals,
                    self._work("test"), seconds=seconds,
                    network=self.network, pictures=pictures,
                    should_stop=self._test_stop.is_set,
                    on_line=self._test_line)
            except Exception as exc:                      # noqa: BLE001
                self.test_result = TestResult(
                    error=f"{type(exc).__name__}: {exc}")
            finally:
                if self.hub is None:
                    self._unwatch()
        self.testing = threading.Thread(target=body, daemon=True,
                                        name="trigger-script-test")
        self.testing.start()
        return ""

    def _live_pictures(self) -> Iterator[Optional[Picture]]:
        """The picture camera's newest pictures, reduced; None while there
        is no new one."""
        last = None
        while True:
            image = self.newest_picture()
            pic = None
            if image is not None and image is not last:
                last = image
                pic = reduce_picture(image, self.contract.picture_size)
            yield pic

    def _test_line(self, line: str) -> None:
        self._test_lines.append(line)
        self._test_logged += 1

    def test_lines(self, seen: int) -> Tuple[List[str], int]:
        fresh = self._test_logged - seen
        lines = list(self._test_lines)
        return (lines[-fresh:] if fresh > 0 else []), self._test_logged

    def stop_test(self) -> None:
        self._test_stop.set()

    def testing_now(self) -> bool:
        return self.testing is not None and self.testing.is_alive()

    # -- the window -----------------------------------------------------
    def panel(self, parent: Any = None) -> Any:
        from .trigger_panel import TriggerPanel
        return TriggerPanel(self, parent)


def fires_csv(fires: Iterable[Fire]) -> str:
    """A run's fires as CSV text: number, kept, the two times, the lag
    and the note."""
    import csv
    import io
    buf = io.StringIO()
    out = csv.writer(buf, lineterminator="\n")
    out.writerow(["number", "kept", "script_time", "typhon_time", "lag_ms",
                  "note"])
    for f in fires:
        out.writerow([f.number, "yes" if f.kept else "dropped",
                      f"{f.script_at:.6f}", f"{f.typhon_at:.6f}",
                      f"{f.lag_ms:.3f}", f.note])
    return buf.getvalue()


# ======================================================================
# The command line
# ======================================================================
def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m typhon_plugin_api.trigger_script",
        description="Read and test a Typhon trigger script.")
    sub = parser.add_subparsers(dest="what", required=True)
    c = sub.add_parser("contract", help="what Typhon reads from a script")
    c.add_argument("script")
    t = sub.add_parser("test", help="run it as a run would, with no camera "
                                    "(simulated pictures for look())")
    t.add_argument("script")
    t.add_argument("--seconds", type=float, default=TEST_SECONDS)
    t.add_argument("--set", action="append", default=[],
                   metavar="KEY=VALUE")
    t.add_argument("--python", default=pp.default_python())
    t.add_argument("--network", default="none",
                   choices=("none", "camera-link", "internet"))
    args = parser.parse_args(argv)
    script = Path(args.script).read_bytes()
    contract = read_trigger_contract(script, Path(args.script).name)
    if args.what == "contract":
        print(json.dumps({
            "name": contract.name, "source": contract.source,
            "description": contract.description,
            "watch": contract.has_watch, "look": contract.has_look,
            "check": contract.has_check, "needs": list(contract.needs),
            "picture_size": contract.picture_size,
            "picture_rate": contract.picture_rate,
            "settings": [{"key": f.key, "kind": f.kind,
                          "default": f.default, "choices": list(f.choices),
                          "help": f.help} for f in contract.fields],
            "problems": list(contract.problems)}, indent=2))
        return 0 if contract.ok else 1
    if not contract.ok:
        print("The script does not follow the contract:\n  " +
              "\n  ".join(contract.problems))
        return 1
    values = pp._parse_sets(args.set, contract)
    import tempfile
    with tempfile.TemporaryDirectory(prefix="trigger_test_") as tmp:
        result = run_test(script, contract, args.python, values, Path(tmp),
                          seconds=args.seconds, network=args.network,
                          on_line=print)
    for f in result.fires[:50]:
        print(f"fire {f.number}: lag {f.lag_ms:.1f} ms {f.note}".rstrip())
    print(f"{contract.name}: {result.summary()}")
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
