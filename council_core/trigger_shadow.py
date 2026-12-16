"""
council_core.trigger_shadow — the "shadow camera": does a converted
trigger script behave like the user's original? (Andy, 15 December 2026:
the Council must write trigger plugins reliably; proposal "Make Council
write trigger plugins reliably".)

The maker's own test only shows that a converted script runs. This runs
the ORIGINAL too, and compares:

  1. The original runs as __main__ (its argparse defaults) in a child
     process against stand-ins: a pretend Basler camera for pypylon, a
     pretend webcam for cv2.VideoCapture, OpenCV / Pillow windows and saves
     that do nothing but record, and pyserial replaying a sample the user
     gave. Time is virtual (trigger_shadow_files/_shadow.py): a 30 s run
     takes a moment, and both runs see the same clock.
  2. What it TRIGGERED (a software trigger) is its timeline; a script that
     triggers nothing but KEEPS pictures of a free-running camera (saves
     them) is judged by which pictures it kept.
  3. The converted script runs the same way: watch() with its defaults
     and a fire() that records, look() with the same test pictures.
  4. Scenarios: the defaults; each file the original looked for and did
     not find is made to be there for the middle third of the run (the
     pause file of a timer, a go flag); a picture script is run with
     8-bit, 12-bit and colour pictures too.
  5. The two timelines are compared scenario by scenario (times within
     TIME_TOLERANCE_S, or the same picture numbers); the differences go
     back to the coder model in plain words.

What has no stand-in (a DAQ, GPIO, Modbus, image event handlers ...) is
"not compared", and the maker falls back to its own test. Everything the
scripts write goes into temporary folders; nothing reaches a camera.
"""
from __future__ import annotations

import ast
import json
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

FILES = Path(__file__).resolve().parent / "trigger_shadow_files"
MARK = "\x1eSHADOW "
#: The virtual length of a shadow run.
RUN_S = 30.0
#: A converted watch() must return this long after stopping() turns True.
GRACE_S = 1.0
#: Two trigger times closer than this are the same trigger.
TIME_TOLERANCE_S = 0.06
#: Pictures a second from the pretend camera.
FPS = 10.0
#: Real seconds a shadow run may take.
WALL_TIMEOUT_S = 60.0
#: At most this many files are made to appear (one scenario each).
MAX_FILE_SCENARIOS = 2

#: Imports with a stand-in (or that need none).
FAKED = {"pypylon"}
#: Hardware libraries with no stand-in: the original is not compared.
NO_STAND_IN = {"nidaqmx": "a National Instruments DAQ",
               "PyDAQmx": "a National Instruments DAQ",
               "gpiozero": "GPIO", "RPi": "GPIO", "lgpio": "GPIO",
               "pymodbus": "Modbus", "pyModbusTCP": "Modbus",
               "minimalmodbus": "Modbus", "pyfirmata": "an Arduino",
               "harvesters": "a GenICam camera", "PySpin": "a FLIR camera",
               "vmbpy": "an Allied Vision camera",
               "ids_peak": "an IDS camera", "pyueye": "an IDS camera",
               "metavision_core": "a Prophesee camera",
               "metavision_hal": "a Prophesee camera",
               "u3": "a LabJack", "labjack": "a LabJack",
               "pyvisa": "an instrument (VISA)", "usb": "a USB device",
               "hid": "a USB device", "socket": "a network socket",
               "requests": "the network", "paho": "MQTT"}


@dataclass
class Run:
    events: List[dict] = field(default_factory=list)
    polled: Dict[str, float] = field(default_factory=dict)
    ended: str = ""
    at: Optional[float] = None
    error: str = ""
    check: Optional[str] = None
    printed: str = ""

    def fires(self, basis: str) -> List[dict]:
        """The events that count: the original's triggers (time basis) or
        kept pictures (picture basis); a converted script's fires."""
        if basis == "trigger":
            return [e for e in self.events if e["kind"] in ("trigger",
                                                           "fire")]
        return [e for e in self.events if e["kind"] in ("keep", "fire")]


@dataclass
class Scenario:
    name: str
    variant: str = "mono8"
    windows: Tuple[Tuple[str, float, float], ...] = ()

    def words(self) -> str:
        bits = []
        if self.variant == "mono12":
            bits.append("12-bit pictures (uint16, values up to 4095)")
        elif self.variant == "color":
            bits.append("colour pictures (uint8, height x width x 3, BGR)")
        for path, start, end in self.windows:
            bits.append(f"the file {path!r} there from {start:g} s to "
                        f"{end:g} s")
        return "with " + " and ".join(bits) if bits else \
            "with its default settings"

    def job(self) -> dict:
        return {"variant": self.variant,
                "windows": [list(w) for w in self.windows]}


@dataclass
class Shadow:
    """The original's behaviour, scenario by scenario."""
    comparable: bool
    why: str = ""
    basis: str = "trigger"           # "trigger" (times) or "picture"
    scenarios: List[Scenario] = field(default_factory=list)
    runs: Dict[str, Run] = field(default_factory=dict)
    seconds: float = RUN_S
    serial: Optional[List[Tuple[float, str]]] = None


@dataclass
class Comparison:
    ok: bool
    compared: bool = True
    distance: int = 0                # differing triggers, all scenarios
    text: str = ""                   # for the model and the window
    check_refusal: str = ""          # check() refused with the defaults
    not_stopped: bool = False


# ======================================================================
# Running one script
# ======================================================================
def _run(script: str, mode: str, python: str, *, scenario: Scenario,
         seconds: float, settings: Optional[dict] = None,
         serial: Optional[Sequence[Tuple[float, str]]] = None,
         stop: Optional[Any] = None) -> Run:
    from council_core import child_proc
    with tempfile.TemporaryDirectory(prefix="trigger_shadow_") as tmp:
        base = Path(tmp)
        home = base / "child"
        shutil.copytree(FILES, home, ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc"))
        script_dir = base / "script"
        script_dir.mkdir()
        path = script_dir / ("original.py" if mode == "original"
                             else "converted.py")
        path.write_text(script, encoding="utf-8")
        cwd = base / "run"
        cwd.mkdir()
        job = {"mode": mode, "script": str(path), "cwd": str(cwd),
               "limit": seconds, "grace": GRACE_S if mode != "original"
               else 0.0, "fps": FPS, "settings": settings or {},
               "serial": [list(x) for x in serial or []]}
        job.update(scenario.job())
        job_file = base / "job.json"
        job_file.write_text(json.dumps(job), encoding="utf-8")
        done = child_proc.run(
            [python, "-I", "-u", str(home / "shadow_child.py"),
             str(job_file)], cwd=str(cwd),
            env=child_proc.child_env({"PYTHONIOENCODING": "utf-8",
                                      "MPLBACKEND": "Agg"}),
            timeout=WALL_TIMEOUT_S, retries=0, commit_wait=0.0,
            should_stop=stop.is_set if stop is not None else None,
            max_output=512 * 1024)
    out = done.stdout or ""
    run = Run(printed=out[-4000:])
    line = next((ln.rstrip("\r") for ln in reversed(out.split("\n"))
                 if ln.startswith(MARK)), None)
    if line is None:
        why = (done.stderr or done.error or "").strip()[-400:]
        if done.timed_out:
            why = (f"it ran past {WALL_TIMEOUT_S:.0f} s of real time "
                   f"(a wait the pretend camera does not cover?)")
        run.error = why or "it said nothing"
        return run
    try:
        doc = json.loads(line[len(MARK):])
    except ValueError as exc:
        run.error = f"its answer could not be read: {exc}"
        return run
    run.events = list(doc.get("events") or [])
    run.polled = dict(doc.get("polled") or {})
    run.ended = str(doc.get("ended") or "")
    run.at = doc.get("at")
    run.error = str(doc.get("error") or "")
    run.check = doc.get("check")
    if run.check:
        for prefix in (str(cwd) + "/", str(cwd) + "\\", str(cwd)):
            run.check = run.check.replace(prefix, "")
    return run


# ======================================================================
# The original
# ======================================================================
def imports_of(source: str) -> List[str]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [a.name.split(".")[0] for a in node.names]
        elif isinstance(node, ast.ImportFrom) and not node.level:
            out.append((node.module or "").split(".")[0])
    return out


def shadow_original(source: str, python: str = "", *,
                    seconds: float = RUN_S,
                    serial: Optional[Sequence[Tuple[float, str]]] = None,
                    stop: Optional[Any] = None) -> Shadow:
    """Run the original in every scenario. Never raises: a script that
    cannot be run here comes back not comparable, with why."""
    from typhon_plugin_api import postprocess as pp
    python = python or pp.default_python()
    mods = imports_of(source)
    for mod in mods:
        if mod in NO_STAND_IN:
            return Shadow(False, f"it uses {NO_STAND_IN[mod]} ({mod}), "
                                 f"which has no stand-in yet")
    if "serial" in mods and not serial:
        return Shadow(False, "it reads a serial port: give a sample of "
                             "what the port sends to compare it")
    missing, _said = pp.check_needs(python, ("numpy",))
    if missing:
        return Shadow(False, f"numpy is not installed in {python}")
    serial_l = [(float(t), str(x)) for t, x in serial or []]
    base = Scenario("default")
    first = _run(source, "original", python, scenario=base,
                 seconds=seconds, serial=serial_l, stop=stop)
    if first.error:
        return Shadow(False, f"the original failed on the pretend camera: "
                             f"{first.error}")
    shadow = Shadow(True, seconds=seconds, serial=serial_l or None)
    shadow.scenarios.append(base)
    shadow.runs[base.name] = first

    def add(sc: Scenario) -> None:
        run = _run(source, "original", python, scenario=sc,
                   seconds=seconds, serial=serial_l, stop=stop)
        if not run.error:
            shadow.scenarios.append(sc)
            shadow.runs[sc.name] = run
    third = round(seconds / 3.0, 3)
    for path in list(first.polled)[:MAX_FILE_SCENARIOS]:
        if path.startswith(("/", "\\")) or ":" in path:
            continue
        add(Scenario(f"file {path}", windows=((path, third, 2 * third),)))
    shadow.basis = "trigger" if any(
        e["kind"] == "trigger" for run in shadow.runs.values()
        for e in run.events) else "picture"
    if shadow.basis == "picture":
        if "pypylon" in mods:          # a webcam never gives 12-bit
            add(Scenario("12-bit", "mono12"))
        add(Scenario("colour", "color"))
    return shadow


def _times(events: List[dict]) -> List[float]:
    return [float(e["t"]) for e in events]


def _short(values: List[Any], most: int = 12) -> str:
    def f(v):
        return f"{v:.2f}".rstrip("0").rstrip(".") if isinstance(
            v, float) else str(v)
    if len(values) <= most:
        return ", ".join(f(v) for v in values)
    return ", ".join(f(v) for v in values[:most - 2]) + \
        f", … {f(values[-1])} ({len(values)} in all)"


def timeline(run: Run, basis: str, seconds: float) -> str:
    events = run.fires(basis)
    if basis == "trigger":
        if not events:
            body = "fires nothing"
        else:
            body = (f"fires {len(events)} time(s), at "
                    f"{_short(_times(events))} s")
    else:
        if not events:
            body = "fires on no picture"
        else:
            body = (f"fires on {len(events)} picture(s), numbers "
                    f"{_short([e['frame'] for e in events])}")
    return body


def describe(shadow: Shadow) -> str:
    """The original's behaviour in words, for the coder model's first
    request and the window."""
    if not shadow.comparable:
        return ""
    lines = [f"On a pretend camera over {shadow.seconds:g} s (virtual "
             f"time), the original does this; the converted script must do "
             f"the same with its default SETTINGS:"]
    if shadow.basis == "picture":
        lines.append(
            f"(The test pictures: {FPS:g} a second, numbered from 0, "
            f"320 x 240, dark, with a bright 48 x 48 square on pictures "
            f"20-25, 70-75, 120-125 ... of every 50. Typhon hands look() "
            f"each picture; it fires on the picture for which look() "
            f"returns True.)")
    for sc in shadow.scenarios:
        run = shadow.runs.get(sc.name)
        if run is None:
            continue
        lines.append(f"- {sc.words()}: {timeline(run, shadow.basis, shadow.seconds)}.")
    return "\n".join(lines)


# ======================================================================
# The converted script
# ======================================================================
def _match_times(a: List[float], b: List[float]) -> Tuple[int, int]:
    """(how many of `a` have a partner in `b` within TIME_TOLERANCE_S,
    the index of the first one in `a` that has none, or -1)."""
    used = [False] * len(b)
    matched = 0
    first = -1
    for i, t in enumerate(a):
        j = next((j for j, x in enumerate(b) if not used[j] and
                  abs(x - t) <= TIME_TOLERANCE_S), None)
        if j is None:
            if first < 0:
                first = i
            continue
        used[j] = True
        matched += 1
    return matched, first


def compare(shadow: Shadow, converted: str, settings: Dict[str, Any],
            python: str = "", stop: Optional[Any] = None) -> Comparison:
    """Run the converted script in every scenario of `shadow` and compare.
    `settings`: the converted script's defaults."""
    from typhon_plugin_api import postprocess as pp
    if not shadow.comparable:
        return Comparison(True, compared=False, text=f"Not compared with "
                          f"the original: {shadow.why}.")
    python = python or pp.default_python()
    rows: List[str] = []
    distance = 0
    refusal = ""
    late = False
    for sc in shadow.scenarios:
        want = shadow.runs.get(sc.name)
        if want is None:
            continue
        got = _run(converted, "converted", python, scenario=sc,
                   seconds=shadow.seconds, settings=settings,
                   serial=shadow.serial, stop=stop)
        if got.error:
            return Comparison(False, distance=10_000, text=(
                f"On the pretend camera {sc.words()}, the converted script "
                f"failed: {got.error}"))
        if sc.name == "default" and got.check:
            refusal = got.check
        if got.ended == "late":
            late = True
        a = want.fires(shadow.basis)
        b = [e for e in got.events if e["kind"] == "fire"]
        if shadow.basis == "trigger":
            ta, tb = _times(a), _times(b)
            matched, first = _match_times(ta, tb)
            extra = len(tb) - matched
            missing = len(ta) - matched
            if missing or extra:
                distance += missing + extra
                where = ""
                if first >= 0:
                    where = f" The first missing one is at {ta[first]:.2f} s."
                elif extra:
                    unmatched = [t for t in tb if all(
                        abs(t - x) > TIME_TOLERANCE_S for x in ta)]
                    where = (f" The first extra one is at "
                             f"{unmatched[0]:.2f} s." if unmatched else "")
                rows.append(
                    f"- {sc.words()}: the original fires {len(ta)} time(s) "
                    f"at {_short(ta) or '-'} s; the converted script fires "
                    f"{len(tb)} time(s) at {_short(tb) or '-'} s.{where}")
        else:
            fa = sorted(e["frame"] for e in a)
            fb = sorted(e["frame"] for e in b)
            if fa != fb:
                sa, sb = set(fa), set(fb)
                distance += len(sa ^ sb) + abs(len(fa) - len(fb)) - \
                    abs(len(sa) - len(sb))
                rows.append(
                    f"- {sc.words()}: the original fires on pictures "
                    f"{_short(fa) or 'none'}; the converted script on "
                    f"{_short(fb) or 'none'}.")
    if late:
        rows.append(f"- it did not return within {GRACE_S:g} s after "
                    f"stopping() became True.")
        distance += 1
    if not rows:
        return Comparison(True, text=(
            f"It does what the original does on the pretend camera "
            f"({len(shadow.scenarios)} scenario(s), {shadow.seconds:g} s "
            f"each)."), check_refusal=refusal, not_stopped=late)
    text = ("It does not do what the original does. On a pretend camera "
            f"over {shadow.seconds:g} s (virtual time):\n" +
            "\n".join(rows) +
            "\nKeep the original's decisions exactly (counts, timings, "
            "what it skips, how it reads the pictures) and its default "
            "values.")
    return Comparison(False, distance=distance, text=text,
                      check_refusal=refusal, not_stopped=late)


def parse_sample(text: str) -> List[Tuple[float, str]]:
    """A serial sample as the user types it: one line per row, "1.5 GO"
    (a time in seconds, then the text) or just "GO" (one a second)."""
    out: List[Tuple[float, str]] = []
    t = 0.0
    for raw in (text or "").splitlines():
        raw = raw.rstrip("\r\n")
        if not raw.strip():
            continue
        head, _, rest = raw.strip().partition(" ")
        try:
            t = float(head)
            line = rest
        except ValueError:
            t = t + 1.0 if out else 1.0
            line = raw.strip()
        out.append((t, line))
    return out
