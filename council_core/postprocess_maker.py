"""
council_core.postprocess_maker — the Build tab's "Typhon plugin from
script…": a user's Python script turned into a Typhon post-processing
plugin (Andy, 11 December 2026: post-processing "should all be python
scripts and they should be able to be used by the council to turn them into
plugins for Typhon"; docs/typhon_camera_plugins.md section 11.1 is the
contract, typhon_plugin_api.postprocess the kit).

THE STEPS (each its own function, so the window and the tests drive them)
  1. read(text)       the script's contract, read with ast. A script that
                      already follows it needs NO model at all.
  2. convert(...)     otherwise the Council's local coder model (US-made
                      models only, as everywhere in the Council) rewrites it
                      into the contract: hard-coded paths and constants,
                      argparse options and Tk entry boxes become SETTINGS;
                      the main work becomes process(); windows (plt.show,
                      cv2.imshow, Tk) go, a shown plot becomes a saved PNG.
                      Its reply is the whole file in one ```python block,
                      or SEARCH / REPLACE edits (council_core.build_edits).
                      The result is read again and, when given a tester,
                      run; a problem goes back to the model with the error,
                      at most MAX_ROUNDS times, and the same problem twice
                      stops it (the Build tab's stop-when-stuck rule).
     write_new(...)   the same for a description and no script.
  3. settings_found   where each setting came from in the original ("line
                      42: THRESH = 40"), for the side-by-side review.
  4. try_script(...)  process() on a recording (the user's sample, or a
                      simulated one) in a child process, as Typhon runs it.
  5. package(...)     the plugin folder: plugin.json, a four-line plugin.py,
                      script.py and tests/test_script.py. Never over an
                      existing folder.
  6. check(...)       python -m typhon_plugin_api.check on the folder, in a
                      child process.
  7. install(...)     a copy into Typhon's plugins folder; Typhon asks for
                      approval at its next start. An installed plugin of
                      the same id is moved aside first, never written over.

TRIGGER SCRIPTS (Andy, 15 December 2026: "extend the council's maker so it
can turn trigger scripts into plugins", live-picture triggers too). The
same steps make a trigger-source plugin (docs/typhon_camera_plugins.md
section 11.2, typhon_plugin_api.trigger_script) from a script that decides
WHEN to take a picture: `kind` "trigger" everywhere above. guess_kind tells
which a script is (watch / look: trigger; process: post-processing; else by
what it calls: a camera's software trigger, a serial port, a DAQ...). The
model is told to keep the sensor code and turn every call that triggers
the camera itself into fire(), because Typhon owns the camera; try_trigger
runs it 5 s with no camera (simulated pictures for look()) and sees it
return within a second of Stop; package makes a plugin of kind "source"
("network": "camera-link" when the local network is ticked).

The original script is never changed: it is read, and copies are written.
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from council_core import build_edits as be
from typhon_plugin_api import postprocess as pp
from typhon_plugin_api import trigger_script as ts

#: The Council checkout (for the check command's child process).
COUNCIL = Path(__file__).resolve().parent.parent
#: Model rounds at most: the first conversion and two fixes.
MAX_ROUNDS = 3
#: Rounds allowed while each one brings the converted trigger script closer
#: to the original (the shadow camera's difference shrinks).
MAX_ROUNDS_GROWING = 5
#: Where made plugins are kept in the vault before they are installed.
VAULT_DIR = "typhon_postprocess"
#: The id prefix of a plugin made here.
ID_PREFIX = "user."
#: The plugin API a made plugin needs (the post-processing kit's; the
#: trigger-script kit's).
API = "1.1"
TRIGGER_API = "1.2"
#: What the maker makes.
POSTPROCESS, TRIGGER = "postprocess", "trigger"
KINDS = (POSTPROCESS, TRIGGER)
#: How long the maker runs a trigger script with no camera.
TRIGGER_TEST_SECONDS = 5.0
#: Where installed plugins that were replaced are moved to, beside the
#: plugins folder.
REPLACED_DIR = "plugins_replaced"

Chat = Callable[..., str]

# ======================================================================
# What the model is told
# ======================================================================
CONTRACT = '''A Typhon post-processing script is ONE plain Python file that never
imports Typhon or the Council. It has, at its top level:

1. A module docstring. Its FIRST line is the plugin's name (a few words);
   the rest says what it does.
2. NEEDS = [...]: pip package names it imports ("numpy", "pillow",
   "opencv-python|opencv-python-headless" for either). [] when none.
3. INPUT = "frames" (a run's pictures), "events" (an event recording file:
   .raw/.dat/.npz) or "any".
4. SETTINGS = {...}: every value a user may change, written out as a dict
   literal of plain values ONLY:
     a whole number (40), a number (0.5), text ("mean"), True / False,
     a list of choices (["otsu", "fixed"]: the first is the default),
     or Path("...") for a file or folder the user picks.
   Hard-coded paths and constants, argparse options and Tk/GUI input
   boxes all become SETTINGS entries (lower_case_names). NO input paths
   for the recording itself and NO output path: those are given.
5. SETTINGS_HELP = {"name": "one-line tooltip", ...} (optional).
6. def process(recording, output, settings, report=print):
     recording  the recording: path-like (open(), Path(), os.fspath()
                work), the run's folder (or for INPUT "events" the event
                file). Typhon's also has .frames (this run's pictures, in
                order, as Paths), .events, .end_record (a dict). Use
                getattr(recording, "frames", None) and fall back to listing
                the folder, so the script also runs on its own.
     output     a NEW empty folder (a Path): write EVERY result file here,
                and nowhere else.
     settings   a dict with every SETTINGS key; a Path(...) setting
                arrives as a pathlib.Path.
     report     report("12/40 frames", 0.3) for progress (optional).
   It returns a small JSON-able dict summary, or None.
7. NO windows: no plt.show(), cv2.imshow/waitKey, Tk/Qt, input(). Save a
   plot with plt.savefig(Path(output) / "plot.png") instead (and call
   matplotlib.use("Agg") first). No sys.exit() inside process().
8. Keep the original calculations exactly; only move them into this shape.
9. Keep an  if __name__ == "__main__":  block that runs process(sys.argv[1],
   sys.argv[2], <the defaults>) so it still runs on its own.'''

EXAMPLE_BEFORE = '''import cv2, glob, sys
import tkinter as tk
from tkinter import filedialog

THRESH = 40
folder = filedialog.askdirectory()
for f in sorted(glob.glob(folder + "/*.png")):
    img = cv2.imread(f, 0)
    area = (img > THRESH).sum()
    print(f, area)
    cv2.imshow("img", img); cv2.waitKey(1)
'''

EXAMPLE_AFTER = '''"""Bright area per picture.

Counts the pixels above a threshold in every picture of a run.
"""
import csv
import sys
from pathlib import Path

NEEDS = ["opencv-python|opencv-python-headless"]
INPUT = "frames"
SETTINGS = {"threshold": 40}
SETTINGS_HELP = {"threshold": "Pixels above this level are counted"}


def process(recording, output, settings, report=print):
    import cv2
    frames = getattr(recording, "frames", None)
    if frames is None:
        frames = sorted(Path(recording).glob("*.png"))
    rows = []
    for i, f in enumerate(frames):
        img = cv2.imread(str(f), 0)
        area = int((img > settings["threshold"]).sum())
        rows.append((Path(f).name, area))
        report(f"{i + 1}/{len(frames)}", (i + 1) / max(1, len(frames)))
    with open(Path(output) / "area.csv", "w", newline="") as handle:
        csv.writer(handle).writerows([("frame", "area")] + rows)
    return {"pictures": len(rows)}


if __name__ == "__main__":
    process(sys.argv[1], sys.argv[2], {"threshold": 40})
'''


TRIGGER_CONTRACT = '''A Typhon trigger script is ONE plain Python file that never imports
Typhon or the Council. It decides WHEN Typhon takes a picture; Typhon owns
the camera and fires it. It has, at its top level:

1. A module docstring. Its FIRST line is the plugin's name (a few words);
   the rest says what it does.
2. NEEDS = [...]: pip package names it imports ("pyserial", "nidaqmx",
   "numpy"). [] when none.
3. SOURCE = "...": a short name shown under Trigger from (optional). It
   must not start with Line, CC, CxpTrigger, Counter, Timer, Software,
   PeriodicSignal or Action.
4. SETTINGS = {...}: every value a user may change, written out as a dict
   literal of plain values ONLY:
     a whole number (40), a number (0.5), text ("COM3"), True / False,
     a list of choices (["rising", "falling"]: the first is the default),
     or Path("...") for a file or folder the user picks.
   Hard-coded ports, addresses, thresholds and timings, argparse options
   and GUI input boxes all become SETTINGS entries (lower_case_names).
5. SETTINGS_HELP = {"name": "one-line tooltip", ...} (optional).
6. def check(settings): (optional) return "" when it is ready, or a short
   reason it cannot run ("COM3 is not there"). Quick: under a second.
7. EITHER or BOTH of:
   def watch(settings, fire, stopping, report=print):
       for an OUTSIDE signal (a serial port, a DAQ, GPIO, a socket, a
       file). Open the device, then loop  while not stopping():  reading
       it, and call fire("a short note") for each trigger. fire() returns
       at once. Return within a second after stopping() becomes True
       (short timeouts on every read), and close the device (use with /
       try-finally).
   def look(picture, settings, report=print):
       for LIVE PICTURES: called with the newest live picture (a numpy
       array, height x width [x channels], uint8 or uint16, reduced to
       PICTURE_SIZE pixels on its longest side) at most PICTURE_RATE times
       a second. Return True (or a short note) to fire, None / False not.
       Keep it fast. Then also set PICTURE_SIZE = 320 and PICTURE_RATE = 10
       (or what the script needs) and put "numpy" in NEEDS. Keep what it
       remembers between pictures (a background, the last trigger time)
       in a module-level dict: STATE = {"background": None, "last": 0.0}.
   Write look() ONLY when the original decided from its pictures; a timer
   or an outside signal needs watch() alone.
8. NEVER open, configure or trigger the camera (pypylon, Metavision,
   cv2.VideoCapture, harvesters...): Typhon owns it. Do not import those
   libraries or put them in NEEDS, and drop exposure, gain and trigger
   mode settings. Every place the
   original triggers or grabs from the camera becomes fire(); grabbing
   frames to decide becomes look(). Drop the code that saves pictures:
   Typhon saves them.
9. NO windows: no plt.show(), cv2.imshow/waitKey, Tk/Qt, input(), and no
   sys.exit() inside watch() or look().
10. Keep the original decisions (thresholds, debouncing, counting)
    exactly; only move them into this shape.
11. Keep an  if __name__ == "__main__":  block that runs watch() with the
    defaults and a fire that prints, so it still runs on its own (for
    look(): a few lines calling it on a numpy array). Keep it under 10
    lines, and write no comments that think aloud: the reply is cut off
    if it runs long.'''

TRIGGER_BEFORE = '''import serial, time
from pypylon import pylon

cam = pylon.InstantCamera(pylon.TlFactory.GetInstance().CreateFirstDevice())
cam.Open()
cam.TriggerMode.SetValue("On")
cam.TriggerSource.SetValue("Software")
cam.StartGrabbing()
port = serial.Serial("COM3", 9600, timeout=1)
while True:
    line = port.readline().strip()
    if line == b"GO":
        cam.ExecuteSoftwareTrigger()
        res = cam.RetrieveResult(5000)
        print("grabbed", res.GrabSucceeded())
'''

TRIGGER_AFTER = '''"""Serial GO trigger.

One trigger for each line "GO" that arrives on a serial port.
"""
import sys

NEEDS = ["pyserial"]
SOURCE = "Serial GO"
SETTINGS = {"port": "COM3", "baud": 9600, "word": "GO"}
SETTINGS_HELP = {"word": "The line that means: take a picture"}


def check(settings):
    import serial.tools.list_ports
    ports = [p.device for p in serial.tools.list_ports.comports()]
    return "" if settings["port"] in ports else \\
        f"{settings['port']} is not there (found: {', '.join(ports)})"


def watch(settings, fire, stopping, report=print):
    import serial
    word = settings["word"].encode()
    with serial.Serial(settings["port"], settings["baud"],
                       timeout=0.1) as port:
        report(f"listening on {settings['port']}")
        while not stopping():
            line = port.readline().strip()
            if line == word:
                fire(line.decode(errors="replace"))


if __name__ == "__main__":
    watch({"port": "COM3", "baud": 9600, "word": "GO"},
          lambda note="": print("fire", note), lambda: False)
'''


def system_prompt(kind: str = POSTPROCESS) -> str:
    if kind == TRIGGER:
        return ("You convert a user's Python script into a Typhon trigger "
                "script. Follow this contract exactly:\n\n" +
                TRIGGER_CONTRACT + "\n\nExample. Before:\n```python\n" +
                TRIGGER_BEFORE + "```\nAfter:\n```python\n" +
                TRIGGER_AFTER + "```\n\n"
                "Answer with the WHOLE converted file in ONE ```python "
                "block, then at most three short lines saying what you "
                "changed. Nothing else.")
    return ("You convert a user's Python script into a Typhon post-processing "
            "script. Follow this contract exactly:\n\n" + CONTRACT +
            "\n\nExample. Before:\n```python\n" + EXAMPLE_BEFORE +
            "```\nAfter:\n```python\n" + EXAMPLE_AFTER + "```\n\n"
            "Answer with the WHOLE converted file in ONE ```python block, "
            "then at most three short lines saying what you changed. "
            "Nothing else.")


def convert_request(source: str, name: str = "",
                    kind: str = POSTPROCESS) -> str:
    hint = f" (file {name})" if name else ""
    what = "trigger" if kind == TRIGGER else "post-processing"
    return (f"Convert this script{hint} into a Typhon {what} script."
            f"\n\n```python\n{source.rstrip()}\n```")


def new_request(description: str, kind: str = POSTPROCESS) -> str:
    if kind == TRIGGER:
        return ("Write a NEW Typhon trigger script that does this:\n\n"
                f"{description.strip()}\n\nUse only the standard library, "
                "pyserial, nidaqmx or numpy if a package is needed.")
    return ("Write a NEW Typhon post-processing script that does this:\n\n"
            f"{description.strip()}\n\nUse only numpy, Pillow, OpenCV, "
            "scipy or matplotlib if a package is needed.")


def fix_request(problems: str) -> str:
    return ("That script is not right yet:\n\n" + problems.strip()[-3000:] +
            "\n\nAnswer with the WHOLE corrected file in ONE ```python block.")


# ======================================================================
# Reading a reply
# ======================================================================
_FENCE = re.compile(r"```[ \t]*(?:python|py)?[ \t]*\n(.*?)```", re.S | re.I)


def code_from_reply(reply: str, before: str = "") -> Tuple[str, str]:
    """(the script in `reply`, '' or why none). The longest ```python
    block that parses; else SEARCH / REPLACE edits applied to `before`."""
    reply = reply or ""
    blocks = [m.group(1) for m in _FENCE.finditer(reply)]
    if "SEARCH" in reply and "REPLACE" in reply and before:
        edits = be.parse_blocks(reply, "script.py")
        if edits:
            text = before
            for block in edits:
                edit = be.resolve(text, block)
                if not edit.ok:
                    return "", f"an edit could not be applied: {edit.error}"
                text = text[:edit.start] + edit.new + text[edit.end:]
            return text, ""
    good = [code for code in blocks if _compiles(code)]
    if good:
        return max(good, key=len).rstrip() + "\n", ""
    if blocks:
        return max(blocks, key=len), "the code in the reply is not valid Python"
    cut = _cut_off(reply)
    if cut:
        return cut, ""
    return "", "the reply holds no ```python block"


def _compiles(code: str) -> bool:
    """Whether `code` compiles: ast.parse alone lets through errors such as
    a 'break' outside a loop, which then fail only when it runs."""
    try:
        compile(code, "<reply>", "exec", dont_inherit=True)
    except (SyntaxError, ValueError):
        return False
    return True


_OPEN_FENCE = re.compile(r"```[ \t]*(?:python|py)[ \t]*\n", re.I)


def _cut_off(reply: str) -> str:
    """The code of a reply cut off before its closing ``` (a small model
    that rambled until its reply length ran out), kept to the longest
    start of it that parses as Python; '' when there is none worth
    keeping. A cut-off __main__ block is dropped with what follows."""
    found = list(_OPEN_FENCE.finditer(reply))
    if not found:
        return ""
    lines = reply[found[-1].end():].splitlines()
    for end in range(len(lines), 0, -1):
        code = "\n".join(lines[:end]).rstrip()
        if not code:
            break
        # A cut line or an unfinished block stops it parsing; so does a
        # trailing  if ...:  with no body yet.
        if not _compiles(code):
            continue
        tree = ast.parse(code)
        if any(isinstance(n, ast.FunctionDef) for n in tree.body):
            return code + "\n"
        return ""
    return ""


# ======================================================================
# Converting
# ======================================================================
@dataclass
class Conversion:
    """What a conversion made: the script (or ''), its contract, the model
    rounds used, each round's note, and whether it is done."""
    original: str
    script: str = ""
    contract: Optional[pp.Contract] = None
    rounds: int = 0
    used_model: bool = False
    notes: List[str] = field(default_factory=list)
    problem: str = ""
    test_output: str = ""
    untested: bool = False     # it follows the contract, but the test
    #                            could not run here (its NEEDS are missing)

    @property
    def ok(self) -> bool:
        return bool(self.script) and not self.problem and \
            self.contract is not None and self.contract.ok


#: What a script that triggers or listens calls (guess_kind).
_TRIGGER_WORDS = re.compile(
    r"ExecuteSoftwareTrigger|TriggerSoftware|SoftwareTrigger|"
    r"serial\.Serial|nidaqmx|RPi\.GPIO|gpiozero|pyfirmata|pymodbus|"
    r"\bTriggerMode\b|\bTriggerSource\b|Execute\(\)")
_PICTURE_WORDS = re.compile(r"imread|glob\(|listdir|savefig|to_csv|"
                            r"\.raw\b|\.npz\b")


def guess_kind(text: str) -> str:
    """TRIGGER or POSTPROCESS: what the script is (watch / look, or
    process), else what it looks like (a camera's software trigger, a
    serial port, a DAQ, GPIO: TRIGGER; reading pictures: POSTPROCESS)."""
    kind = ts.script_kind(text)
    if kind:
        return kind
    text = text or ""
    if _TRIGGER_WORDS.search(text):
        return TRIGGER
    low = text.lower()
    if "trigger" in low and not _PICTURE_WORDS.search(text):
        return TRIGGER
    return POSTPROCESS


def read(text: str, name: str = "script.py",
         kind: str = "") -> pp.Contract:
    """The script's contract (never imports it), as `kind` reads it ("" :
    a trigger script if it has watch / look, else post-processing)."""
    if not kind:
        kind = TRIGGER if ts.script_kind(text) == TRIGGER else POSTPROCESS
    if kind == TRIGGER:
        return ts.read_trigger_contract(text, name)
    return pp.read_contract(text, name)


Tester = Callable[[str, pp.Contract], str]


def convert(source: str, chat: Chat, *, name: str = "",
            description: str = "", kind: str = POSTPROCESS,
            tester: Optional[Tester] = None,
            on_token: Optional[Callable[[str], None]] = None,
            should_stop: Optional[Callable[[], bool]] = None,
            say: Optional[Callable[[str], None]] = None,
            max_rounds: int = MAX_ROUNDS, target: str = "",
            max_rounds_growing: int = MAX_ROUNDS_GROWING) -> Conversion:
    """Turn `source` into a contract script (or, with `description` and no
    source, write one). No model when it already follows the contract.
    `tester(script, contract)` returns '' when the script ran, else the
    error to send back (a Mismatch, with its distance, when it differs
    from the original: rounds then go on up to `max_rounds_growing` while
    the distance shrinks). `target`: what the original does, measured on
    the shadow camera, put in the first request. Never raises for the
    model's faults."""
    say = say or (lambda _t: None)
    result = Conversion(original=source)
    if source.strip():
        first = read(source, name or "script.py", kind)
        if first.ok:
            result.script, result.contract = source, first
            result.notes.append("It already follows the contract: no model "
                                "was needed.")
            if tester is not None:
                problem = tester(source, first)
                result.test_output = problem
                if problem:
                    result.problem = problem
                    result.untested = problem.startswith(NOT_TESTED)
            return result
    elif not description.strip():
        result.problem = "give a script or a description"
        return result
    messages: List[Dict[str, str]] = [
        {"role": "system", "content": system_prompt(kind)},
        {"role": "user", "content": (convert_request(source, name, kind)
         if source.strip() else new_request(description, kind)) + (
             "\n\nWhat the original does, measured by running it:\n" +
             target.strip() if target.strip() else "")}]
    last_problem = ""
    last_distance: Optional[int] = None
    allowed = max_rounds
    current = source
    while result.rounds < allowed:
        if should_stop is not None and should_stop():
            result.problem = "stopped"
            return result
        result.rounds += 1
        result.used_model = True
        more = (", more while it gets closer"
                if target.strip() and allowed < max_rounds_growing else "")
        say(f"Asking the coder model (round {result.rounds} of "
            f"{allowed}{more})…")
        try:
            reply = chat(messages, on_token=on_token, should_stop=should_stop)
        except Exception as exc:                          # noqa: BLE001
            result.problem = f"the model could not be asked: {exc}"
            return result
        code, why = code_from_reply(str(reply or ""), current)
        problem = why
        contract = None
        if code:
            contract = read(code, kind=kind)
            current = code
            result.script, result.contract = code, contract
            if not problem and not contract.ok:
                problem = "It does not follow the contract:\n- " + \
                    "\n- ".join(contract.problems)
            if not problem and tester is not None:
                say("Testing it with no camera…" if kind == TRIGGER
                    else "Testing it on a recording…")
                problem = tester(code, contract)
                result.test_output = problem
                if problem.startswith(NOT_TESTED):
                    # Not the model's fault: another round cannot install
                    # a package. The user installs it and presses Test.
                    result.problem, result.untested = problem, True
                    note = _FENCE.sub("", be.prose(str(reply or ""))).strip()
                    if note:
                        result.notes.append(note[:600])
                    return result
        note = _FENCE.sub("", be.prose(str(reply or ""))).strip()
        if note:
            result.notes.append(note[:600])
        if not problem:
            result.problem = ""
            return result
        if _gist(problem) == _gist(last_problem):
            result.problem = ("The same problem came back, so the model was "
                              "stopped:\n" + problem)
            return result
        distance = getattr(problem, "distance", None)
        if distance is not None and last_distance is not None and \
                distance < last_distance:
            allowed = max(allowed, min(max_rounds_growing,
                                       result.rounds + 1))
        last_distance = distance
        last_problem = problem
        result.problem = problem
        # Only the last attempt and what is wrong with it: a small model's
        # context (8K) holds the request and two rounds, not five.
        del messages[2:]
        messages.append({"role": "assistant", "content": str(reply or "")})
        messages.append({"role": "user", "content": fix_request(problem)})
    return result


def _gist(problem: str) -> str:
    """A problem without its temporary paths, to tell when one repeats (a
    Mismatch whole: its first line is always the same)."""
    if isinstance(problem, Mismatch):
        return re.sub(r"\s+", " ", str(problem)).strip()
    first = (problem or "").strip().splitlines()[:1]
    return re.sub(r"\S*(?:pp_make|tmp|temp)\S*", "<tmp>",
                  first[0] if first else "", flags=re.I)


# ======================================================================
# Where each setting came from
# ======================================================================
def _literal_text(field_: pp.Field) -> List[str]:
    value = field_.default
    if field_.kind == "choice":
        return [repr(c) for c in field_.choices] + [
            f'"{c}"' for c in field_.choices]
    if field_.kind in ("text", "path"):
        return [repr(str(value)), f'"{value}"'] if value else []
    if field_.kind == "bool":
        return [str(value)]
    return [repr(value), str(value)]


def settings_found(original: str, contract: pp.Contract) -> List[Tuple[str, str]]:
    """(setting, where it came from in `original`) for each setting: the
    line that assigned its default ("line 12: THRESH = 40"), an argparse
    option of its name, or "new"."""
    lines = original.splitlines()
    out: List[Tuple[str, str]] = []
    for f in contract.fields:
        where = ""
        bare = f.key.lower().replace("_", "")
        for i, line in enumerate(lines, 1):
            text = line.strip()
            if not text or text.startswith("#"):
                continue
            low = text.lower().replace("_", "").replace("-", "")
            if "addargument" in low and bare in low:
                where = f"line {i}: {text[:80]}"
                break
            m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)$", text)
            if m and any(lit and m.group(2).strip().rstrip(",") == lit
                         for lit in _literal_text(f)):
                where = f"line {i}: {text[:80]}"
                break
        if not where:
            for i, line in enumerate(lines, 1):
                low = line.lower().replace("_", "")
                if bare and bare in low and "=" in line:
                    where = f"line {i}: {line.strip()[:80]}"
                    break
        out.append((f.key, where or "new"))
    return out


# ======================================================================
# Testing, packaging, checking, installing
# ======================================================================
def try_script(script: str, contract: pp.Contract, *,
         recording: Optional[Any] = None, python: str = "",
         timeout_s: float = 300.0,
         stop: Optional[Any] = None,
         keep_output: Optional[Path] = None) -> Tuple[str, str]:
    """Run `script` as Typhon would, in a child process, on `recording`
    (the user's sample) or on a 5-frame simulated recording (INPUT
    "events" needs a recording). ('' or the error, what it printed).
    Nothing is written beside the user's recording: its output goes into
    a temporary folder (copied into `keep_output` when given, for a
    comparison with the original's)."""
    if recording is None and contract.input == "events":
        return "", "(not run: an events script needs a sample recording)"
    python = python or pp.default_python()
    missing = not_installed(contract, python)
    if missing:
        return missing, missing
    with tempfile.TemporaryDirectory(prefix="pp_make_") as tmp:
        base = Path(tmp)
        if recording is None:
            rec_path = pp.make_sample(base / "sample", frames=5)
            run = "sample_run"
        else:
            rec_path = Path(str(recording))
            run = pp.Recording(rec_path).run
        out = base / "output"
        out.mkdir()
        job = pp.Job(rec_path, run, out, contract.defaults(), python,
                     "test")
        if stop is not None:
            job.stop = stop               # the caller's Stop ends it too
        import threading
        timer = threading.Timer(timeout_s, job.stop.set)
        timer.start()
        try:
            pp.run_job(job, script.encode("utf-8"), contract, base / "work")
        finally:
            timer.cancel()
        printed = "\n".join(list(job.lines)[-60:])
        made = sorted(p.name for p in out.iterdir()
                      if p.name != pp.RESULT_NAME)
        if keep_output is not None:
            shutil.copytree(out, Path(keep_output), dirs_exist_ok=True)
        if job.ok:
            return "", (printed + f"\nWrote: {', '.join(made) or 'nothing'}"
                        f"\nReturned: {json.dumps(job.result)}").strip()
        why = job.error
        if job.state == "stopped" and not job.error.startswith("stopped"):
            why = f"stopped after {timeout_s:.0f} s"
        return (f"Running it failed: {why}\n{printed}".strip(),
                printed)


class Mismatch(str):
    """A tester's answer when the converted trigger script runs but does
    not do what the original does (council_core.trigger_shadow): the text
    for the model, and how many triggers differ."""
    distance: int = 0

    def __new__(cls, text: str, distance: int = 0) -> "Mismatch":
        obj = super().__new__(cls, text)
        obj.distance = int(distance)
        return obj


def _reads(tree: ast.AST, keys: set) -> Dict[str, List[ast.AST]]:
    """Where each SETTINGS key is read (x["key"], x.get("key")), outside
    the if __name__ == "__main__": block."""
    mains = pp._main_blocks(tree) if isinstance(tree, ast.Module) else []
    skip = {id(n) for m in mains for n in ast.walk(m)}
    found: Dict[str, List[ast.AST]] = {k: [] for k in keys}
    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        key = None
        if isinstance(node, ast.Subscript) and isinstance(
                node.slice, ast.Constant) and isinstance(node.slice.value,
                                                         str):
            key = node.slice.value
        elif isinstance(node, ast.Call) and isinstance(
                node.func, ast.Attribute) and node.func.attr == "get" and \
                node.args and isinstance(node.args[0], ast.Constant) and \
                isinstance(node.args[0].value, str):
            key = node.args[0].value
        if key in found:
            found[key].append(node)
    return found


def unused_settings(source: str, contract: Any) -> List[str]:
    """Settings that change nothing: never read outside the __main__
    block, or only copied into a name that is never used. [] when it
    cannot tell (the settings handed on whole, read by a computed key)."""
    keys = {f.key for f in getattr(contract, "fields", ())}
    if not keys:
        return []
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    mains = pp._main_blocks(tree)
    skip = {id(n) for m in mains for n in ast.walk(m)}
    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        if isinstance(node, ast.Subscript) and not isinstance(
                node.slice, ast.Constant) and isinstance(node.value,
                                                         ast.Name) \
                and node.value.id in ("settings", "s", "cfg", "config"):
            return []                       # settings[some_name]
        if isinstance(node, (ast.For, ast.comprehension)) and isinstance(
                getattr(node, "iter", None), (ast.Name, ast.Call)):
            it = node.iter
            name = it.id if isinstance(it, ast.Name) else getattr(
                getattr(it, "func", None), "value", None)
            name = name.id if isinstance(name, ast.Name) else name
            if name in ("settings", "s", "cfg", "config"):
                return []                   # for k in settings
    reads = _reads(tree, keys)
    loads = {n.id for n in ast.walk(tree) if id(n) not in skip and
             isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    parents = {id(c): n for n in ast.walk(tree)
               for c in ast.iter_child_nodes(n)}
    out = []
    for key in sorted(keys):
        used = False
        for node in reads[key]:
            parent = parents.get(id(node))
            if isinstance(parent, ast.Assign) and len(parent.targets) == 1 \
                    and isinstance(parent.targets[0], ast.Name) and \
                    parent.value is node:
                if parent.targets[0].id in loads:
                    used = True
                    break
                continue
            used = True
            break
        if not used:
            out.append(f"the setting {key!r} changes nothing (it is never "
                       f"used outside the __main__ block): remove it from "
                       f"SETTINGS and SETTINGS_HELP (a camera setting "
                       f"such as exposure or gain is set in Typhon's "
                       f"camera window, not by the plugin), or use it as "
                       f"the original did")
    return out


#: A check() answer about a file or folder, not a device: with the
#: defaults it must not refuse Start for that.
_PATHISH = re.compile(r"[/\\]|\b(folder|director|file|path|exist)", re.I)


#: How a tester's answer starts when the script could not be run here
#: because packages in its NEEDS are missing (convert stops: no model round
#: can fix that).
NOT_TESTED = "Not tested: "


def not_installed(contract: pp.Contract, python: str) -> str:
    """'' when every NEEDS package is in `python`; else the NOT_TESTED
    problem saying what to install where."""
    if not contract.needs:
        return ""
    missing, said = pp.check_needs(python, contract.needs)
    if not missing:
        return ""
    install = " ".join(m.split("|")[0] for m in missing)
    return (f"{NOT_TESTED}{', '.join(missing)} not installed in {python} "
            f"({said}). Install it there (pip install {install}) and press "
            f"Test, or set the Python that has it.")


def try_trigger(script: str, contract: pp.Contract, *, python: str = "",
                seconds: float = TRIGGER_TEST_SECONDS,
                local_network: bool = False,
                stop: Optional[Any] = None,
                shadow: Optional[Any] = None) -> Tuple[str, str]:
    """Run a trigger script as a run would, in a child process with no
    camera (simulated pictures for look()), for `seconds`, then Stop:
    ('' or the problem, what it printed and fired). A script that never
    fired is not a problem (the test has no real sensor), but it is said;
    one that did not return within a second of Stop is. With `shadow`
    (council_core.trigger_shadow.shadow_original of the user's original),
    it is then run beside the original on the shadow camera: a difference
    is a Mismatch. Settings that change nothing are a problem first."""
    if not isinstance(contract, ts.TriggerContract):
        contract = ts.read_trigger_contract(script)
    if not contract.ok:
        return ("It does not follow the contract:\n- " +
                "\n- ".join(contract.problems), "")
    unused = unused_settings(script, contract)
    lint = ("Settings that change nothing:\n- " + "\n- ".join(unused)
            if unused else "")
    python = python or pp.default_python()
    missing = not_installed(contract, python)
    if missing:
        return missing, missing
    with tempfile.TemporaryDirectory(prefix="pp_make_trigger_") as tmp:
        result = ts.run_test(
            script.encode("utf-8"), contract, python,
            contract.defaults(), Path(tmp) / "work", seconds=seconds,
            network="camera-link" if local_network else "none",
            should_stop=stop.is_set if stop is not None else None)
    printed = "\n".join(result.lines[-60:])
    fires = "\n".join(f"fire {f.number}: {f.note}".rstrip()
                      for f in result.fires[:20])
    said = (printed + ("\n" + fires if fires else "") +
            f"\nTest: {result.summary()}").strip()
    if not result.fires and not result.error:
        said += ("\n(It fired nothing in the test: with no real sensor that "
                 "can be right. Try it in Typhon's window with its Test.)")
    no_device = ""
    if result.error and shadow is None:
        return f"Running it failed: {result.error}\n{printed}".strip(), said
    if result.error:
        # With no device here (a serial port, a camera) a right copy fails
        # this run; the shadow camera below, with its stand-ins, decides.
        no_device = f"Running it with no device failed: {result.error}"
        said = (said + "\n" + no_device).strip()
    elif result.ended_in_time is False:
        return ("It did not return within 1 s after stopping() became "
                "True: loop  while not stopping():  with short timeouts on "
                "every read.\n" + printed).strip(), said
    problems = [lint] if lint else []
    distance = len(unused)
    differs = False
    if shadow is not None:
        from council_core import trigger_shadow
        got = trigger_shadow.compare(shadow, script, contract.defaults(),
                                     python=python, stop=stop)
        said = (said + "\n" + got.text).strip()
        if not got.ok:
            problems.insert(0, got.text)
            distance += got.distance
            differs = True
            if no_device:
                problems.append(f"{no_device}\n{printed}".strip())
        if got.check_refusal and _PATHISH.search(got.check_refusal):
            problems.append(
                f"check() refuses Start with the default settings: "
                f"{got.check_refusal!r}. Only refuse for something the user "
                f"must fix (a missing port or device); make folders "
                f"yourself, and drop settings Typhon does not need.")
            distance += 1
    if not problems:
        return "", said
    text = "\n\n".join(problems)
    return (Mismatch(text, distance) if differs or shadow is not None
            else text), said


MADE_ANYWAY = "MADE_ANYWAY.txt"


def write_made_anyway(folder: Path, differences: str) -> Path:
    """Keep, in a plugin made with Make anyway, how it differs from the
    user's original on the shadow camera."""
    path = Path(folder) / MADE_ANYWAY
    text = ("This plugin was made with Make anyway: on the shadow camera "
            "(council_core.trigger_shadow) it did not do what the original "
            f"script does.\n\n{differences.strip()}\n")
    return write_text_atomic(path, text)


def write_text_atomic(path: Path, text: str) -> Path:
    """`text` into `path`, through a temporary file beside it."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    return path


def model_size_b(name: str) -> Optional[float]:
    """The size in billions of parameters a model's name says ("granite4.2:
    8b", "gpt-oss-20b", "Phi-4-14B-Q4.gguf"), or None."""
    found = re.findall(r"(?<![a-z0-9.])(\d+(?:\.\d+)?)\s*b(?![a-z])",
                       str(name).lower().replace("_", "-"))
    if not found:
        found = re.findall(r"[-:](\d+(?:\.\d+)?)b\b", str(name).lower())
    return float(found[-1]) if found else None


def ids_for(name: str) -> Tuple[str, str, str]:
    """(plugin id, short name, output name) for a plugin called `name`."""
    words = re.findall(r"[a-z0-9]+", name.lower()) or ["script"]
    if words[0][0].isdigit():
        words.insert(0, "pp")
    pid = ID_PREFIX + ".".join(w if w[0].isalpha() else "n" + w
                               for w in words[:4])
    short = "".join(words)[:12]
    if len(short) < 2:
        short = (short + "pp")[:12]
    return pid, short, "_".join(words)[:40]


TEST_FILE = '''"""{name}: its own tests, made by the Council's "Typhon plugin from
script…". Run by `python -m typhon_plugin_api.check <this folder>` or
pytest, with a Council checkout on PYTHONPATH."""
from pathlib import Path

import pytest

from typhon_plugin_api import postprocess as pp

SCRIPT = Path(__file__).resolve().parents[1] / "script.py"


def test_the_script_follows_the_contract():
    assert pp.read_contract_file(SCRIPT).problems == ()


def test_it_runs_on_a_simulated_recording(tmp_path):
    contract = pp.read_contract_file(SCRIPT)
    if contract.input == "events":
        pytest.skip("an events script: no simulated event recording")
    missing, said = pp.check_needs(pp.default_python(), contract.needs)
    if missing:
        pytest.skip(f"not installed: {{', '.join(missing)}} ({{said}})")
    rec = pp.make_sample(tmp_path / "runs", frames=4)
    assert pp.main(["run", str(SCRIPT), str(rec)]) == 0
'''


TRIGGER_TEST_FILE = '''"""{name}: its own tests, made by the Council's "Typhon plugin from
script…". Run by `python -m typhon_plugin_api.check <this folder>` or
pytest, with a Council checkout on PYTHONPATH."""
from pathlib import Path

import pytest

from typhon_plugin_api import trigger_script as ts

SCRIPT = Path(__file__).resolve().parents[1] / "script.py"


def test_the_script_follows_the_contract():
    assert ts.read_trigger_contract_file(SCRIPT).problems == ()


def test_it_runs_and_stops_when_told(tmp_path):
    contract = ts.read_trigger_contract_file(SCRIPT)
    missing, said = ts.pp.check_needs(ts.pp.default_python(), contract.needs)
    if missing:
        pytest.skip(f"not installed: {{', '.join(missing)}} ({{said}})")
    result = ts.run_test(SCRIPT.read_bytes(), contract,
                         ts.pp.default_python(), contract.defaults(),
                         tmp_path / "work", seconds=2.0,
                         network={network!r})
    if result.error and contract.has_watch and not contract.has_look:
        pytest.skip(f"no sensor here: {{result.error}}")
    assert result.ended_in_time is not False, "it returns within 1 s of Stop"
'''


def package(script: str, name: str, dest_parent: Any, *,
            description: str = "", author: str = "",
            kind: str = "", local_network: bool = False) -> Path:
    """The plugin folder for `script` under `dest_parent`: a new folder
    (never over one there), with plugin.json, plugin.py, script.py and
    tests/test_script.py. Its path. `kind` "" is read from the script
    (watch / look: a trigger-source plugin, else post-processing);
    `local_network` lets a trigger script reach the local network."""
    if not kind:
        kind = TRIGGER if ts.script_kind(script) == TRIGGER else POSTPROCESS
    if kind == TRIGGER:
        return _package_trigger(script, name, dest_parent,
                                description=description, author=author,
                                local_network=local_network)
    contract = read(script, kind=POSTPROCESS)
    if not contract.ok:
        raise ValueError("the script does not follow the contract: " +
                         "; ".join(contract.problems))
    pid, short, output = ids_for(name or contract.name)
    parent = Path(str(dest_parent))
    parent.mkdir(parents=True, exist_ok=True)
    stem = output or "postprocess"
    folder = parent / stem
    n = 2
    while folder.exists():
        folder = parent / f"{stem}_{n}"
        n += 1
    folder.mkdir()
    manifest = {
        "schema": 1, "id": pid, "short": short,
        "name": (name or contract.name)[:80],
        "version": "1.0.0", "api": API, "kind": "feature", "scope": "rig",
        "entry": "plugin:Plugin",
        "author": author or "Made with the Council",
        "description": (description or contract.description or
                        contract.name)[:400],
        "licence": "Private",
        "contributes": ["panel", "run_hooks"],
        "network": "none",
    }
    (folder / "plugin.json").write_text(json.dumps(manifest, indent=2) + "\n",
                                        encoding="utf-8")
    (folder / "plugin.py").write_text(
        f'"""{manifest["name"]}: a post-processing plugin made from '
        f'script.py\n(docs/typhon_camera_plugins.md section 11.1)."""\n'
        "from typhon_plugin_api.postprocess import ScriptPlugin\n\n\n"
        "class Plugin(ScriptPlugin):\n"
        '    SCRIPT = "script.py"\n'
        f"    OUTPUT = {output!r}\n", encoding="utf-8")
    (folder / "script.py").write_text(script, encoding="utf-8")
    (folder / "tests").mkdir()
    (folder / "tests" / "test_script.py").write_text(
        TEST_FILE.format(name=manifest["name"]), encoding="utf-8")
    return folder


def _new_folder(parent: Path, stem: str) -> Path:
    parent.mkdir(parents=True, exist_ok=True)
    folder = parent / stem
    n = 2
    while folder.exists():
        folder = parent / f"{stem}_{n}"
        n += 1
    folder.mkdir()
    return folder


def _package_trigger(script: str, name: str, dest_parent: Any, *,
                     description: str = "", author: str = "",
                     local_network: bool = False) -> Path:
    contract = ts.read_trigger_contract(script)
    if not contract.ok:
        raise ValueError("the script does not follow the trigger contract: "
                         + "; ".join(contract.problems))
    pid, short, output = ids_for(name or contract.name)
    folder = _new_folder(Path(str(dest_parent)), output or "trigger")
    network = "camera-link" if local_network else "none"
    manifest = {
        "schema": 1, "id": pid, "short": short,
        "name": (name or contract.name)[:80],
        "version": "1.0.0", "api": TRIGGER_API, "kind": "source",
        "scope": "rig", "entry": "plugin:Plugin",
        "author": author or "Made with the Council",
        "description": (description or contract.description or
                        contract.name)[:400],
        "licence": "Private",
        "contributes": ["panel", "run_hooks"],
        "files": [f"_{short}{ts.FIRES_ENDING}"],
        "network": network,
    }
    (folder / "plugin.json").write_text(json.dumps(manifest, indent=2) + "\n",
                                        encoding="utf-8")
    (folder / "plugin.py").write_text(
        f'"""{manifest["name"]}: a trigger-source plugin made from '
        f'script.py\n(docs/typhon_camera_plugins.md section 11.2)."""\n'
        "from typhon_plugin_api.trigger_script import TriggerScriptPlugin"
        "\n\n\nclass Plugin(TriggerScriptPlugin):\n"
        '    SCRIPT = "script.py"\n', encoding="utf-8")
    (folder / "script.py").write_text(script, encoding="utf-8")
    (folder / "tests").mkdir()
    (folder / "tests" / "test_script.py").write_text(
        TRIGGER_TEST_FILE.format(name=manifest["name"], network=network),
        encoding="utf-8")
    return folder


@dataclass
class CheckResult:
    ok: bool
    output: str


def check(folder: Any, timeout_s: float = 900.0,
          python: str = "") -> CheckResult:
    """python -m typhon_plugin_api.check <folder>, in a child process."""
    from council_core import child_proc

    env = child_proc.child_env({
        "PYTHONPATH": str(COUNCIL), "PYTHONDONTWRITEBYTECODE": "1",
        "QT_QPA_PLATFORM": "offscreen", "COUNCIL_NO_DIALOGS": "1"})
    done = child_proc.run([python or sys.executable, "-B", "-m",
                           "typhon_plugin_api.check", str(folder)],
                          cwd=str(COUNCIL), env=env, timeout=timeout_s,
                          retries=0)
    text = (done.stdout or "") + (("\n" + done.stderr.strip()[-2000:])
                                  if done.returncode and done.stderr else "")
    _drop_bytecode(Path(str(folder)))
    return CheckResult(done.returncode == 0 and not done.timed_out,
                       text.strip() or (done.error or "no output"))


def _drop_bytecode(folder: Path) -> None:
    """Typhon refuses a folder with compiled code: a test run's
    __pycache__ goes (it is ours, made by that run)."""
    for cache in folder.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)


def plugins_folder() -> Path:
    """Typhon's plugins folder (the plugin home's plugins/)."""
    from council_core import plugin_lists as pl
    return pl.plugins_folder(pl.resolve_home().path)


def _manifest_id(folder: Path) -> str:
    try:
        return str(json.loads((folder / "plugin.json").read_text(
            encoding="utf-8")).get("id", ""))
    except (OSError, ValueError):
        return ""


@dataclass
class Installed:
    folder: Path
    replaced: Optional[Path] = None


def install(folder: Any, target: Optional[Any] = None) -> Installed:
    """Copy the plugin folder into Typhon's plugins folder. An installed
    folder with the same id (or the same name) is MOVED to
    <plugin home>/plugins_replaced/<name>_<time> first, never written
    over. Typhon asks for approval at its next start (or Rescan)."""
    source = Path(str(folder))
    pid = _manifest_id(source)
    if not pid:
        raise ValueError(f"{source} holds no plugin.json with an id")
    plugins = Path(str(target)) if target else plugins_folder()
    plugins.mkdir(parents=True, exist_ok=True)
    _drop_bytecode(source)
    dest = plugins / source.name
    replaced: Optional[Path] = None
    clash = [p for p in plugins.iterdir() if p.is_dir() and (
        p.name == source.name or _manifest_id(p) == pid)]
    if clash:
        aside = plugins.parent / REPLACED_DIR
        aside.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for old in clash:
            where = aside / f"{old.name}_{stamp}"
            n = 2
            while where.exists():
                where = aside / f"{old.name}_{stamp}_{n}"
                n += 1
            shutil.move(str(old), str(where))
            replaced = where
    shutil.copytree(source, dest,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return Installed(dest, replaced)


def vault_folder(vault_dir: Any) -> Path:
    """Where made plugins are kept in the vault before they are
    installed."""
    return Path(str(vault_dir)) / VAULT_DIR
