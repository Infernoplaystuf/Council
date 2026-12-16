"""
typhon_plugin_api.postprocess — post-processing plugins made from a plain
Python script (Andy, 11 December 2026: "a way to add post processing as a
Plugin easily for users. They should all be python scripts";
docs/typhon_camera_plugins.md section 11.1).

THE SCRIPT (the contract)
One ordinary .py file that never imports Typhon or the Council:

    \"\"\"Smoke plume area per frame.      <- first line: the plugin's name

    The rest of the docstring is shown under the name.
    \"\"\"
    from pathlib import Path

    NEEDS = ["numpy"]                  # pip names, checked, never installed;
                                       # "a|b": either will do
    INPUT = "frames"                   # "frames", "events" or "any"
    SETTINGS = {
        "threshold": 40,               # whole number -> whole-number box
        "min_area_px": 25.0,           # number       -> number box
        "label": "plume",              # text         -> text box
        "save_overlay": True,          # true / false -> tick box
        "method": ["otsu", "fixed"],   # list         -> drop-down (first)
        "mask_file": Path(""),         # Path(...)    -> file box + Browse
    }
    SETTINGS_HELP = {"threshold": "Pixel level counted as smoke"}

    def process(recording, output, settings, report=print):
        ...                            # write results into `output` only
        return {"frames": 12}          # optional: a JSON-able summary

SETTINGS, SETTINGS_HELP, NEEDS, INPUT and NAME are read from the file with
`ast` (`read_contract`): Typhon never imports the script, it runs it in a
child process (postprocess_child.py) under the Python the user picks.

THE PLUGIN
A third-party feature plugin whose folder holds the script and a plugin.py
of four lines:

    from typhon_plugin_api.postprocess import ScriptPlugin

    class Plugin(ScriptPlugin):
        SCRIPT = "script.py"

with "contributes": ["panel", "run_hooks"] in its plugin.json. Its window
(postprocess_panel.py) draws the settings from SETTINGS, picks the
recording (Latest recording, the slider's folder, Browse) and the Python to
use, checks NEEDS there, runs and stops the script, shows its progress and
output, and has "Run after each recording". Results go in a new folder
beside the run, `<run>_<name>` (`_2`, `_3` ... on a rerun: never written
over), with `result.json` in it: the settings, the script's sha256, the
Python, the times and what `process` returned or the error.

From a command line, with a Council checkout on PYTHONPATH:

    python -m typhon_plugin_api.postprocess contract script.py
    python -m typhon_plugin_api.postprocess sample <folder>
    python -m typhon_plugin_api.postprocess run script.py <recording>
        [--out <folder>] [--set key=value ...] [--python <python.exe>]
"""
from __future__ import annotations

import argparse
import ast
import builtins
import hashlib
import json
import math
import os
import re
import struct
import sys
import threading
import time
import uuid
import zlib
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import (Any, Callable, Deque, Dict, Iterable, List, Mapping,
                    Optional, Tuple)

from . import postprocess_child as child

#: What INPUT may say.
INPUTS = ("frames", "events", "any")
#: The kinds of settings box.
KINDS = ("int", "float", "text", "bool", "choice", "path")
#: The file of each job's results, in its output folder.
RESULT_NAME = "result.json"
#: How many output lines a job keeps.
LOG_LINES = 2000
#: Where Typhon's runs are looked for under the capture folder
#: (<folder>/<run>/<camera>/).
SEARCH_DEPTH = 3
#: The project settings' keys (flat, plain values: plugin_lists).
SET_PREFIX = "set."
KEY_PYTHON = "python"
KEY_AFTER_RUN = "after_run"
KEY_WAIT = "wait_for_stop"


class ContractError(ValueError):
    """The script does not follow the contract (what is wrong, in words)."""


# ======================================================================
# The contract, read from the script's text
# ======================================================================
@dataclass(frozen=True)
class Field:
    """One setting: its key, kind (KINDS), default, choices and tooltip."""
    key: str
    kind: str
    default: Any
    choices: Tuple[str, ...] = ()
    help: str = ""

    @property
    def label(self) -> str:
        return self.key.replace("_", " ").strip().capitalize()

    def coerce(self, value: Any) -> Any:
        """`value` as this box keeps it (a plain value), or the default."""
        try:
            if self.kind == "bool":
                if isinstance(value, str):
                    return value.strip().lower() in ("1", "true", "yes",
                                                     "on")
                return bool(value)
            if self.kind == "int":
                if isinstance(value, bool):
                    raise ValueError
                return int(float(value)) if isinstance(value, str) \
                    else int(value)
            if self.kind == "float":
                if isinstance(value, bool):
                    raise ValueError
                number = float(value)
                if not math.isfinite(number):
                    raise ValueError
                return number
            if self.kind == "choice":
                text = str(value)
                return text if text in self.choices else self.default
            if value is None:
                return self.default
            return str(value)
        except (TypeError, ValueError):
            return self.default


@dataclass(frozen=True)
class Contract:
    """What a script says about itself (read_contract)."""
    name: str
    description: str = ""
    fields: Tuple[Field, ...] = ()
    needs: Tuple[str, ...] = ()
    input: str = "any"
    has_process: bool = False
    problems: Tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.problems

    def field(self, key: str) -> Optional[Field]:
        return next((f for f in self.fields if f.key == key), None)

    def defaults(self) -> Dict[str, Any]:
        return {f.key: f.default for f in self.fields}

    def values(self, given: Mapping[str, Any]) -> Dict[str, Any]:
        """Every setting: `given`'s value where it has one, coerced, else
        the default."""
        return {f.key: f.coerce(given[f.key]) if f.key in given
                else f.default for f in self.fields}

    def kinds(self) -> Dict[str, str]:
        return {f.key: f.kind for f in self.fields}


def _const(node: ast.AST) -> Tuple[bool, Any]:
    """(True, value) for a literal number, text or true/false."""
    if isinstance(node, ast.Constant) and isinstance(
            node.value, (int, float, str, bool)):
        return True, node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub,
                                                              ast.UAdd)):
        ok, value = _const(node.operand)
        if ok and isinstance(value, (int, float)) and \
                not isinstance(value, bool):
            return True, -value if isinstance(node.op, ast.USub) else value
    return False, None


def _is_path_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    name = func.id if isinstance(func, ast.Name) else (
        func.attr if isinstance(func, ast.Attribute) else "")
    return name in ("Path", "PurePath", "PureWindowsPath", "WindowsPath",
                    "PosixPath")


def _field(key: str, node: ast.AST, tip: str) -> Field:
    ok, value = _const(node)
    if ok:
        if isinstance(value, bool):
            return Field(key, "bool", value, help=tip)
        if isinstance(value, int):
            return Field(key, "int", value, help=tip)
        if isinstance(value, float):
            if not math.isfinite(value):
                raise ContractError(f"SETTINGS[{key!r}] is not a finite "
                                    f"number")
            return Field(key, "float", value, help=tip)
        return Field(key, "text", value, help=tip)
    if isinstance(node, (ast.List, ast.Tuple)):
        choices = []
        for item in node.elts:
            good, text = _const(item)
            if not good:
                raise ContractError(f"SETTINGS[{key!r}] is a list of "
                                    f"choices, so each must be plain text "
                                    f"or a number")
            choices.append(str(text))
        if not choices:
            raise ContractError(f"SETTINGS[{key!r}] is an empty list: give "
                                f"at least one choice")
        return Field(key, "choice", choices[0], tuple(choices), tip)
    if _is_path_call(node):
        args = node.args
        if len(args) > 1 or node.keywords:
            raise ContractError(f"SETTINGS[{key!r}]: write Path(\"...\") "
                                f"with one piece of text")
        default = ""
        if args:
            good, text = _const(args[0])
            if not good or not isinstance(text, str):
                raise ContractError(f"SETTINGS[{key!r}]: write Path(\"...\")"
                                    f" with plain text inside")
            default = "" if text in (".", "") else text
        return Field(key, "path", default, help=tip)
    raise ContractError(
        f"SETTINGS[{key!r}] is not a plain value: use a whole number, a "
        f"number, text, True / False, a list of choices, or Path(\"...\")")


def _assigned(tree: ast.Module) -> Dict[str, ast.AST]:
    out: Dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    out[target.id] = node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None \
                and isinstance(node.target, ast.Name):
            out[node.target.id] = node.value
    return out


def _texts(node: Optional[ast.AST], what: str) -> Tuple[str, ...]:
    if node is None:
        return ()
    if not isinstance(node, (ast.List, ast.Tuple)):
        raise ContractError(f"{what} is a list of text")
    out = []
    for item in node.elts:
        ok, value = _const(item)
        if not ok or not isinstance(value, str) or not value.strip():
            raise ContractError(f"{what} holds something that is not text")
        out.append(value.strip())
    return tuple(out)


@dataclass
class Parts:
    """What every script kit reads the same way (read_parts): the parsed
    tree (None when it is not Python), its name and description, its
    top-level assignments, its settings and NEEDS, and the problems."""
    tree: Optional[ast.Module]
    name: str
    description: str = ""
    names: Dict[str, ast.AST] = field(default_factory=dict)
    fields: List[Field] = field(default_factory=list)
    needs: Tuple[str, ...] = ()
    problems: List[str] = field(default_factory=list)

    def function(self, name: str) -> Optional[ast.AST]:
        """The top-level def `name`, or None."""
        if self.tree is None:
            return None
        return next((n for n in self.tree.body if isinstance(
            n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name),
            None)

    def takes(self, name: str, count: int, words: str) -> Optional[bool]:
        """None when there is no def `name`; else True, or False with the
        problem added: it must be a plain def taking `count` positional
        arguments or more (`words` says which)."""
        fn = self.function(name)
        if fn is None:
            return None
        if isinstance(fn, ast.AsyncFunctionDef):
            self.problems.append(f"{name} is a plain def, not async def")
            return False
        a = fn.args
        if len(a.posonlyargs) + len(a.args) < count and a.vararg is None:
            self.problems.append(f"{name} takes {words}")
            return False
        return True


def read_parts(source: Any, filename: str = "script.py") -> Parts:
    """The parts every kind of script shares, from its text (bytes or str);
    never imports it."""
    if isinstance(source, bytes):
        source = source.decode("utf-8-sig", errors="replace")
    stem = Path(filename).stem.replace("_", " ").strip() or "script"
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as exc:
        return Parts(None, stem.capitalize(), problems=[
            f"line {exc.lineno}: the script is not valid Python "
            f"({exc.msg})"])
    problems: List[str] = []
    doc = ast.get_docstring(tree) or ""
    lines = doc.strip().splitlines()
    name = lines[0].strip().rstrip(".") if lines else stem.capitalize()
    description = "\n".join(lines[1:]).strip()
    names = _assigned(tree)
    if "NAME" in names:
        ok, value = _const(names["NAME"])
        if ok and isinstance(value, str) and value.strip():
            name = value.strip()
        else:
            problems.append("NAME is plain text")
    tips: Dict[str, str] = {}
    if "SETTINGS_HELP" in names:
        node = names["SETTINGS_HELP"]
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                ok_k, key = _const(k) if k is not None else (False, None)
                ok_v, tip = _const(v)
                if ok_k and ok_v:
                    tips[str(key)] = str(tip)
                else:
                    problems.append("SETTINGS_HELP holds something that is "
                                    "not text: text")
        else:
            problems.append("SETTINGS_HELP is a dict of setting: text")
    fields: List[Field] = []
    if "SETTINGS" in names:
        node = names["SETTINGS"]
        if not isinstance(node, ast.Dict):
            problems.append("SETTINGS is a dict written out in the script "
                            "({\"name\": value, ...})")
        else:
            seen = set()
            for k, v in zip(node.keys, node.values):
                ok, key = _const(k) if k is not None else (False, None)
                if not ok or not isinstance(key, str) or \
                        not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,59}", key):
                    problems.append("each SETTINGS name is plain text: "
                                    "letters, digits and _, at most 60")
                    continue
                if key in seen:
                    problems.append(f"SETTINGS names {key!r} twice")
                    continue
                seen.add(key)
                try:
                    fields.append(_field(key, v, tips.get(key, "")))
                except ContractError as exc:
                    problems.append(str(exc))
    needs: Tuple[str, ...] = ()
    try:
        needs = _texts(names.get("NEEDS"), "NEEDS")
    except ContractError as exc:
        problems.append(str(exc))
    problems.extend(import_names_in_needs(needs))
    problems.extend(undefined_names(tree))
    problems.extend(unlisted_imports(tree, needs))
    return Parts(tree, name, description, names, fields, needs, problems)


#: pip names of packages whose import name differs (unlisted_imports).
PIP_NAMES = {"cv2": "opencv-python", "PIL": "pillow", "serial": "pyserial",
             "sklearn": "scikit-learn", "skimage": "scikit-image",
             "yaml": "pyyaml", "usb": "pyusb", "RPi": "RPi.GPIO",
             "dateutil": "python-dateutil", "bs4": "beautifulsoup4",
             "pyfirmata": "pyFirmata", "win32api": "pywin32",
             "win32com": "pywin32", "Crypto": "pycryptodome"}


def import_names_in_needs(needs: Iterable[str]) -> List[str]:
    """A problem for each NEEDS entry written as its import name where its
    pip name differs ("cv2" for "opencv-python"): pip cannot install it
    under that name, and Typhon would say it is never installed."""
    out = []
    for need in needs:
        for alt in str(need).split("|"):
            name = re.split(r"[<>=!~\[; ]", alt.strip(), maxsplit=1)[0]
            if name in PIP_NAMES and _norm(name) != _norm(PIP_NAMES[name]):
                out.append(f"NEEDS lists {name!r}, the name it is imported "
                           f"by: write its pip name {PIP_NAMES[name]!r}")
    return out


#: Builds of the same package any one of which will do for the others.
SAME_PACKAGE = ("opencv-python", "opencv-python-headless",
                "opencv-contrib-python", "opencv-contrib-python-headless")


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", str(name).strip().lower())


def _optional(node: ast.AST, parents: Dict[ast.AST, ast.AST]) -> bool:
    """An import inside try: ... except ImportError (or Exception)."""
    while node in parents:
        node = parents[node]
        if isinstance(node, ast.Try) and any(
                h.type is None or any(isinstance(n, ast.Name) and n.id in (
                    "ImportError", "ModuleNotFoundError", "Exception")
                    for n in ast.walk(h.type)) for h in node.handlers):
            return True
    return False


def unlisted_imports(tree: Optional[ast.AST], needs: Iterable[str]
                     ) -> List[str]:
    """A problem for each package the script imports that NEEDS does not
    list (Typhon checks and installs from NEEDS, so one left out fails only
    when it runs). The standard library and imports guarded by
    except ImportError are fine."""
    if tree is None:
        return []
    listed = set()
    for need in needs:
        for alt in str(need).split("|"):
            alt = re.split(r"[<>=!~\[; ]", alt.strip(), maxsplit=1)[0]
            listed.add(_norm(alt))
    parents = {child: node for node in ast.walk(tree)
               for child in ast.iter_child_nodes(node)}
    stdlib = set(getattr(sys, "stdlib_module_names", ())) | {"__future__"}
    out: List[str] = []
    seen = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and not node.level:
            mods = [node.module or ""]
        else:
            continue
        for mod in mods:
            top = mod.split(".")[0]
            if not top or top in stdlib or top in seen:
                continue
            pip = PIP_NAMES.get(top, top)
            ok = {_norm(top), _norm(pip)}
            if top == "cv2":
                ok |= {_norm(n) for n in listed if n.startswith("opencv")}
            if ok & listed or _optional(node, parents):
                continue
            seen.add(top)
            out.append(f"it imports {top} but NEEDS does not list "
                       f"{pip!r}: add it to NEEDS")
    return out


def _main_blocks(tree: ast.Module) -> List[ast.If]:
    """The top-level  if __name__ == "__main__":  blocks."""
    out = []
    for node in tree.body:
        test = getattr(node, "test", None)
        if isinstance(node, ast.If) and isinstance(test, ast.Compare) and \
                isinstance(test.left, ast.Name) and \
                test.left.id == "__name__" and any(
                    isinstance(c, ast.Constant) and c.value == "__main__"
                    for c in test.comparators):
            out.append(node)
    return out


def _bound(nodes: Iterable[ast.AST]) -> set:
    """Every name bound anywhere under `nodes`."""
    bound = set()
    for top in nodes:
        for node in ast.walk(top):
            if isinstance(node, ast.Name) and isinstance(
                    node.ctx, (ast.Store, ast.Del)):
                bound.add(node.id)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                                   ast.ClassDef)):
                bound.add(node.name)
            elif isinstance(node, ast.arg):
                bound.add(node.arg)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for a in node.names:
                    bound.add((a.asname or a.name).split(".")[0])
            elif isinstance(node, ast.ExceptHandler) and node.name:
                bound.add(node.name)
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                bound.update(node.names)
            elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
                bound.add(node.name)
            elif isinstance(node, ast.MatchMapping) and node.rest:
                bound.add(node.rest)
    return bound


def undefined_names(tree: Optional[ast.AST]) -> List[str]:
    """Names the script uses but never imports, defines or assigns (a
    forgotten `import cv2` fails only on the branch that uses it, which a
    test may not reach). Deliberately loose: a name bound anywhere in the
    file counts as defined everywhere, except that what only the
    if __name__ == "__main__": block binds does not count for the rest
    (Typhon never runs that block)."""
    if not isinstance(tree, ast.Module) or any(
            isinstance(n, ast.ImportFrom) and any(a.name == "*"
                                                  for a in n.names)
            for n in ast.walk(tree)):
        return []
    mains = _main_blocks(tree)
    rest = [n for n in tree.body if n not in mains]
    known = set(dir(builtins)) | {"__file__", "__name__", "__doc__",
                                  "__spec__", "__builtins__", "__loader__",
                                  "__package__"}
    bound = known | _bound(rest)
    in_main = bound | _bound(mains)
    missing: List[str] = []
    only_main: List[str] = []
    for part, names in ((rest, bound), (mains, in_main)):
        for top in part:
            for node in ast.walk(top):
                if isinstance(node, ast.Name) and isinstance(
                        node.ctx, ast.Load) and node.id not in names:
                    if node.id in in_main and node.id not in only_main:
                        only_main.append(node.id)
                    elif node.id not in in_main and node.id not in missing:
                        missing.append(node.id)
    return ([f"{name} is used but never imported or defined"
             for name in missing] +
            [f"{name} is only imported or defined in the "
             f"if __name__ == \"__main__\": block, which Typhon never "
             f"runs: import or define it at the top" for name in only_main])


def read_contract(source: Any, filename: str = "script.py") -> Contract:
    """The contract of a script, from its text (bytes or str); never
    imports it. Problems are listed, not raised."""
    parts = read_parts(source, filename)
    if parts.tree is None:
        return Contract(parts.name, problems=tuple(parts.problems))
    name, description, names = parts.name, parts.description, parts.names
    fields, needs, problems = parts.fields, parts.needs, parts.problems
    kind = "any"
    if "INPUT" in names:
        ok, value = _const(names["INPUT"])
        if ok and value in INPUTS:
            kind = str(value)
        else:
            problems.append(f"INPUT is one of {', '.join(INPUTS)}")
    has_process = parts.takes("process", 3, "(recording, output, "
                              "settings), and report as a fourth if it "
                              "wants it") is not None
    if not has_process:
        problems.append("the script has no process(recording, output, "
                        "settings) function at its top level")
    return Contract(name=name, description=description, fields=tuple(fields),
                    needs=needs, input=kind, has_process=has_process,
                    problems=tuple(problems))


def read_contract_file(path: Any) -> Contract:
    path = Path(path)
    return read_contract(path.read_bytes(), path.name)


# ======================================================================
# Recordings and output folders
# ======================================================================
Recording = child.Recording
recording_info = child.recording_info


def find_latest(folder: Any, kind: str = "any"
                ) -> Optional[Tuple[Path, str]]:
    """The newest run under `folder` (its own files, or <run>/<camera>/
    below it): (the path to give the script, the run's name), or None.
    The path is the run's folder, or its <run>_events.raw for INPUT
    "events"."""
    if folder is None:
        return None
    base = Path(str(folder))
    if not base.is_dir():
        return None
    best: Optional[Tuple[float, Path, str]] = None
    for root, dirs, _files in os.walk(base):
        depth = len(Path(root).relative_to(base).parts)
        if depth >= SEARCH_DEPTH:
            dirs[:] = []
        for run, when in child.runs_in(root).items():
            rec = Recording(root, run)
            if kind == "events" and not rec.events:
                continue
            if kind == "frames" and not (rec.frames or rec.tyraw):
                continue
            if best is None or (when, run) > (best[0], best[2]):
                best = (when, Path(root), run)
    if best is None:
        return None
    _when, where, run = best
    return input_path(where, run, kind), run


def input_path(folder: Path, run: str, kind: str) -> Path:
    """What a script is given for run `run` in `folder`: the folder, or the
    run's event file for INPUT "events" (or "any" with no pictures)."""
    rec = Recording(folder, run)
    if kind == "events" or (kind == "any" and not rec.frames and
                            not rec.tyraw):
        events = rec.events
        if events:
            return events[0]
    return Path(folder)


def output_folder(recording: Any, run: str, name: str) -> Path:
    """A NEW folder `<run>_<name>` beside the recording (`_2`, `_3` ...
    when it is there): made here, exclusively, so nothing is written
    over."""
    path = Path(str(recording))
    where = path.parent if path.is_file() else path
    stem = f"{run or path.stem or 'recording'}_{name}"
    n = 1
    while True:
        candidate = where / (stem if n == 1 else f"{stem}_{n}")
        try:
            candidate.mkdir(parents=False)
            return candidate
        except FileExistsError:
            n += 1
            if n > 9999:
                raise


def slug(text: str) -> str:
    out = re.sub(r"[^A-Za-z0-9]+", "_", str(text)).strip("_").lower()
    return out[:40] or "postprocess"


# ======================================================================
# A simulated recording (for tests and the check)
# ======================================================================
def png_bytes(width: int, height: int, pixels: bytes) -> bytes:
    """An 8-bit grey PNG of `pixels` (rows top to bottom), standard
    library only."""
    raw = b"".join(b"\x00" + pixels[y * width:(y + 1) * width]
                   for y in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
    return (b"\x89PNG\r\n\x1a\n" +
            chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0,
                                       0, 0)) +
            chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def make_sample(folder: Any, frames: int = 5, run: str = "sample_run",
                width: int = 64, height: int = 48) -> Path:
    """A small run as Typhon saves one, in `folder`: <run>_frame_NNNNNN.png
    (a bright bar moving across), <run>_frames.csv and <run>_run_end.json.
    Returns the folder."""
    folder = Path(str(folder))
    folder.mkdir(parents=True, exist_ok=True)
    rows = ["frame_index,file,saved_at"]
    for i in range(frames):
        x0 = (i * 7) % width
        pixels = bytearray(20 for _ in range(width * height))
        for y in range(height):
            for x in range(x0, min(width, x0 + 6)):
                pixels[y * width + x] = 220
        name = f"{run}_frame_{i:06d}.png"
        (folder / name).write_bytes(png_bytes(width, height, bytes(pixels)))
        rows.append(f"{i},{name},{time.time():.3f}")
    (folder / f"{run}{child.FRAMES_CSV}").write_text(
        "\n".join(rows) + "\n", encoding="utf-8")
    (folder / f"{run}{child.RUN_END}").write_text(json.dumps(
        {"frames_saved": frames, "frames_not_saved": 0,
         "first_index": 0, "last_index": frames - 1}, indent=2),
        encoding="utf-8")
    return folder


def read_png_grey(path: Any) -> Tuple[int, int, bytes]:
    """(width, height, grey bytes) of an 8-bit grey or RGB(A) PNG without
    interlace, standard library only (for small scripts and tests)."""
    data = Path(str(path)).read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path} is not a PNG")
    pos, idat, width, height, depth, colour = 8, b"", 0, 0, 8, 0
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        tag = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        if tag == b"IHDR":
            width, height, depth, colour = struct.unpack(">IIBB", body[:10])
        elif tag == b"IDAT":
            idat += body
        pos += 12 + length
    if depth != 8 or colour not in (0, 2, 6):
        raise ValueError(f"{path}: only 8-bit grey / RGB / RGBA PNGs")
    channels = {0: 1, 2: 3, 6: 4}[colour]
    raw = zlib.decompress(idat)
    stride = width * channels
    out = bytearray()
    prev = bytearray(stride)
    pos = 0
    for _y in range(height):
        kind = raw[pos]
        line = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += 1 + stride
        for i in range(stride):
            left = line[i - channels] if i >= channels else 0
            up = prev[i]
            corner = prev[i - channels] if i >= channels else 0
            if kind == 1:
                line[i] = (line[i] + left) & 255
            elif kind == 2:
                line[i] = (line[i] + up) & 255
            elif kind == 3:
                line[i] = (line[i] + (left + up) // 2) & 255
            elif kind == 4:
                p = left + up - corner
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - corner)
                pred = left if pa <= pb and pa <= pc else (
                    up if pb <= pc else corner)
                line[i] = (line[i] + pred) & 255
        prev = line
        if channels == 1:
            out += line
        else:
            for x in range(width):
                px = line[x * channels:x * channels + 3]
                out.append((px[0] * 299 + px[1] * 587 + px[2] * 114) // 1000)
    return width, height, bytes(out)


# ======================================================================
# Running a script in a child process
# ======================================================================
def default_python() -> str:
    return sys.executable or "python"


_NEEDS_CODE = (
    "import json,sys\n"
    "try:\n"
    "    from importlib import metadata\n"
    "except ImportError:\n"
    "    metadata = None\n"
    "missing = []\n"
    "same = json.loads(sys.argv[2]) if len(sys.argv) > 2 else []\n"
    "for need in json.loads(sys.argv[1]):\n"
    "    found = False\n"
    "    names = need.split('|')\n"
    "    if any(n.strip().lower() in same for n in names):\n"
    "        names = names + same\n"
    "    for name in names:\n"
    "        try:\n"
    "            metadata.distribution(name.strip())\n"
    "            found = True\n"
    "            break\n"
    "        except Exception:\n"
    "            pass\n"
    "    if not found:\n"
    "        missing.append(need)\n"
    "print(json.dumps({'missing': missing, 'version': sys.version.split()[0]}))\n")

_NEEDS_CACHE: Dict[Tuple[str, Tuple[str, ...]], Tuple[List[str], str]] = {}


def python_problem(python: str) -> str:
    """'' when `python` is a file that can run, else why not."""
    if not python:
        return "no Python is set"
    if not Path(python).is_file():
        return f"{python} is not a file: pick a python.exe"
    return ""


def check_needs(python: str, needs: Tuple[str, ...], fresh: bool = False
                ) -> Tuple[List[str], str]:
    """(the NEEDS not installed in `python`, its version or why it could
    not be asked). Asked once per Python and list unless `fresh`."""
    key = (python, tuple(needs))
    if not fresh and key in _NEEDS_CACHE:
        return _NEEDS_CACHE[key]
    problem = python_problem(python)
    if problem:
        return list(needs), problem
    from council_core import child_proc

    done = child_proc.run([python, "-I", "-c", _NEEDS_CODE,
                           json.dumps(list(needs)),
                           json.dumps(list(SAME_PACKAGE))],
                          env=child_proc.child_env(), timeout=60, retries=0,
                          commit_wait=0.0)    # a one-line question: no wait
    try:
        doc = json.loads((done.stdout or "").strip().splitlines()[-1])
        answer = (list(doc.get("missing", [])),
                  f"Python {doc.get('version', '?')}")
    except (ValueError, IndexError, AttributeError):
        why = (done.stderr or done.error or "no answer").strip()
        return list(needs), f"{python} did not answer: {why[-300:]}"
    _NEEDS_CACHE[key] = answer
    return answer


class Job:
    """One run of a script: queued, running, then done, failed or
    stopped."""

    def __init__(self, recording: Any, run: str, output: Path,
                 values: Mapping[str, Any], python: str, why: str = "") -> None:
        self.id = uuid.uuid4().hex[:8]
        self.recording = Path(str(recording))
        self.run = run
        self.output = output
        self.values = dict(values)
        self.python = python
        self.why = why or "by hand"
        self.state = "queued"
        self.stop = threading.Event()
        self.done = threading.Event()
        self.lines: Deque[str] = deque(maxlen=LOG_LINES)
        self.logged = 0
        self.progress: Optional[float] = None
        self.text = ""
        self.result: Any = None
        self.error = ""
        self.started: Optional[float] = None
        self.ended: Optional[float] = None
        self._finished_ok = False

    def log(self, line: str) -> None:
        self.lines.append(str(line))
        self.logged += 1

    def new_lines(self, seen: int) -> List[str]:
        fresh = self.logged - seen
        lines = list(self.lines)
        return lines[-fresh:] if fresh > 0 else []

    @property
    def finished(self) -> bool:
        return self.done.is_set()

    @property
    def ok(self) -> bool:
        return self.state == "done"

    def feed(self, line: str) -> None:
        """One line from the child."""
        if not line.startswith(child.MARK):
            if line.strip():
                self.log(line)
            return
        try:
            doc = json.loads(line[len(child.MARK):])
        except ValueError:
            self.log(line[len(child.MARK):])
            return
        if "say" in doc:
            self.log(doc["say"])
        if "err" in doc:
            self.log(doc["err"])
        if "progress" in doc:
            self.progress = doc["progress"]
        if "text" in doc and doc["text"]:
            self.text = str(doc["text"])
        if "result" in doc:
            self.result = doc["result"]
            self._finished_ok = True
        if "error" in doc:
            self.error = str(doc["error"])
            if doc.get("traceback"):
                for each in str(doc["traceback"]).rstrip().splitlines():
                    self.log(each)

    def summary(self) -> str:
        if self.state == "queued":
            return "waiting to run"
        if self.state == "running":
            return self.text or "running"
        if self.state == "done":
            return f"done in {self.ended - self.started:.1f} s"
        if self.state == "stopped":
            return "stopped"
        return f"failed: {self.error}"


def run_job(job: Job, script: bytes, contract: Contract, work: Path, *,
            offline: bool = True, plugin_id: str = "",
            low_priority: bool = True) -> Job:
    """Run `job` now, in this thread, in a child process (council_core.
    child_proc: a Job Object on Windows, the whole tree killed on Stop).
    `script` is the bytes to run (the approved bytes, from ctx.read_data);
    `work` a folder of this job's own for the copies. Writes result.json
    in the job's output folder. Never raises for the script's faults."""
    from council_core import child_proc

    job.state = "running"
    job.started = time.time()
    problem = python_problem(job.python)
    if not problem and contract.needs:
        missing, said = check_needs(job.python, contract.needs)
        if missing:
            install = " ".join(m.split("|")[0] for m in missing)
            problem = (f"{', '.join(missing)} not installed in "
                       f"{job.python} ({said}): install with "
                       f"pip install {install}")
    if problem:
        job.error = problem
        job.state = "failed"
        job.ended = time.time()
        _write_result(job, script, plugin_id)
        job.done.set()
        return job
    work.mkdir(parents=True, exist_ok=True)
    script_path = work / "script.py"
    script_path.write_bytes(script)
    runner = work / "postprocess_child.py"
    runner.write_bytes(Path(child.__file__).read_bytes())
    doc = {"script": str(script_path), "recording": str(job.recording),
           "run": job.run, "output": str(job.output),
           "settings": job.values, "kinds": contract.kinds(),
           "offline": bool(offline), "low_priority": bool(low_priority)}
    job_file = work / "job.json"
    job_file.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    done = child_proc.run(
        [job.python, "-I", "-u", str(runner), str(job_file)],
        cwd=str(work), env=child_proc.child_env({"PYTHONIOENCODING":
                                                 "utf-8"}),
        timeout=0, retries=1, should_stop=job.stop.is_set,
        on_line=job.feed, max_output=256 * 1024)
    for line in (done.stderr or "").strip().splitlines()[-40:]:
        job.log(line)
    job.ended = time.time()
    if done.stopped or job.stop.is_set():
        job.state = "stopped"
        job.error = job.error or "stopped"
    elif done.returncode == 0 and not job.error and \
            getattr(job, "_finished_ok", False):
        job.state = "done"
        job.progress = 1.0
    else:
        job.state = "failed"
        if not job.error:
            job.error = (done.infra or done.error or
                         f"the script's process ended with code "
                         f"{done.returncode}")
    _write_result(job, script, plugin_id)
    job.done.set()
    return job


def _write_result(job: Job, script: bytes, plugin_id: str) -> None:
    doc = {
        "plugin": plugin_id,
        "state": job.state,
        "recording": str(job.recording),
        "run": job.run,
        "why": job.why,
        "settings": job.values,
        "script_sha256": hashlib.sha256(script).hexdigest(),
        "python": job.python,
        "started": _stamp(job.started),
        "ended": _stamp(job.ended),
        "seconds": round((job.ended or 0) - (job.started or 0), 3),
        "result": job.result,
        "error": job.error or None,
    }
    try:
        job.output.mkdir(parents=True, exist_ok=True)
        target = job.output / RESULT_NAME
        n = 2
        while target.exists():
            target = job.output / f"result_{n}.json"
            n += 1
        with open(target, "x", encoding="utf-8") as handle:
            handle.write(json.dumps(doc, indent=2, default=str) + "\n")
    except OSError as exc:
        job.log(f"result.json was not written: {exc}")


def _stamp(when: Optional[float]) -> Optional[str]:
    if when is None:
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(when))


# ======================================================================
# The plugin
# ======================================================================
class ScriptPlugin:
    """A feature plugin made from one post-processing script (see the
    module). Subclass it in the plugin's plugin.py and set SCRIPT."""

    #: The script's file in the plugin's folder.
    SCRIPT = "script.py"
    #: The output folder's ending, `<run>_<OUTPUT>`; "" for one made from
    #: the plugin's id ("user.smoke.area" -> "smoke_area").
    OUTPUT = ""

    def __init__(self) -> None:
        self.ctx: Any = None
        self.script = b""
        self.contract = Contract("Post-processing")
        self.offline = True
        self.jobs: List[Job] = []
        self._queue: Deque[Job] = deque()
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._worker: Optional[threading.Thread] = None
        self._closing = False
        self.recording_now = False
        self._unlisten: List[Callable[[], None]] = []
        self.load_problem = ""

    # -- life -----------------------------------------------------------
    def activate(self, ctx: Any) -> None:
        self.ctx = ctx
        self._closing = False
        try:
            self.script = bytes(ctx.read_data(self.SCRIPT))
            self.contract = read_contract(self.script, self.SCRIPT)
            self.load_problem = ""
        except Exception as exc:                          # noqa: BLE001
            self.script = b""
            self.load_problem = f"{self.SCRIPT} could not be read: {exc}"
            self.contract = Contract("Post-processing",
                                     problems=(self.load_problem,))
        try:
            manifest = json.loads(bytes(ctx.read_data("plugin.json")))
            self.offline = str(manifest.get("network", "none")) == "none"
        except Exception:                                 # noqa: BLE001
            self.offline = True
        for event, flag in (("run_started", True), ("run_stopped", False)):
            try:
                self._unlisten.append(ctx.on(
                    event, lambda _e, f=flag: self._recording(f)))
            except Exception:                             # noqa: BLE001
                pass

    def deactivate(self) -> None:
        self._closing = True
        for undo in self._unlisten:
            try:
                undo()
            except Exception:                             # noqa: BLE001
                pass
        self._unlisten = []
        with self._lock:
            for job in list(self._queue):
                job.state = "stopped"
                job.done.set()
            self._queue.clear()
        for job in self.jobs:
            job.stop.set()
        self._wake.set()
        self.ctx = None

    def _recording(self, on: bool) -> None:
        self.recording_now = on
        if not on:
            self._wake.set()

    # -- names ----------------------------------------------------------
    @property
    def plugin_id(self) -> str:
        return str(getattr(self.ctx, "plugin_id", "") or "")

    def output_name(self) -> str:
        if self.OUTPUT:
            return slug(self.OUTPUT)
        pid = self.plugin_id
        parts = pid.split(".")[1:] if "." in pid else [pid]
        return slug("_".join(parts) or self.contract.name)

    # -- settings -------------------------------------------------------
    def _saved(self) -> Dict[str, Any]:
        if self.ctx is None:
            return {}
        try:
            return dict(self.ctx.settings())
        except Exception:                                 # noqa: BLE001
            return {}

    def values(self) -> Dict[str, Any]:
        """The script's settings as this project keeps them."""
        saved = self._saved()
        given = {k[len(SET_PREFIX):]: v for k, v in saved.items()
                 if k.startswith(SET_PREFIX)}
        return self.contract.values(given)

    def python(self) -> str:
        return str(self._saved().get(KEY_PYTHON) or "") or default_python()

    def after_run(self) -> bool:
        return bool(self._saved().get(KEY_AFTER_RUN, False))

    def wait_for_stop(self) -> bool:
        return bool(self._saved().get(KEY_WAIT, True))

    def remember(self, values: Optional[Mapping[str, Any]] = None, *,
                 python: Optional[str] = None,
                 after_run: Optional[bool] = None,
                 wait_for_stop: Optional[bool] = None) -> str:
        """Keep them in this project; '' or why not (never fatal)."""
        out: Dict[str, Any] = {}
        if values is not None:
            for key, value in self.contract.values(values).items():
                out[SET_PREFIX + key] = value
        if python is not None:
            out[KEY_PYTHON] = "" if python == default_python() else python
        if after_run is not None:
            out[KEY_AFTER_RUN] = bool(after_run)
        if wait_for_stop is not None:
            out[KEY_WAIT] = bool(wait_for_stop)
        if not out or self.ctx is None:
            return ""
        try:
            self.ctx.save_settings(out)
        except Exception as exc:                          # noqa: BLE001
            return f"(not kept: {exc})"
        return ""

    def reset(self) -> str:
        return self.remember(self.contract.defaults())

    # -- recordings -----------------------------------------------------
    def latest(self) -> Optional[Tuple[Path, str]]:
        """The newest run in the active camera's capture folder."""
        ctx = self.ctx
        if ctx is None:
            return None
        try:
            folder = ctx.capture_folder(ctx.active_camera())
        except Exception:                                 # noqa: BLE001
            folder = None
        return find_latest(folder, self.contract.input) if folder else None

    def slider_folder(self) -> Optional[Path]:
        ctx = self.ctx
        if ctx is None:
            return None
        try:
            folder = ctx.image_folder()
        except Exception:                                 # noqa: BLE001
            folder = None
        return Path(folder) if folder else None

    # -- running --------------------------------------------------------
    def busy(self) -> bool:
        return any(not j.finished for j in self.jobs)

    def current(self) -> Optional[Job]:
        """The job running now, else the newest."""
        for job in self.jobs:
            if job.state == "running":
                return job
        return self.jobs[-1] if self.jobs else None

    def queue(self, recording: Any, run: Optional[str] = None,
              values: Optional[Mapping[str, Any]] = None,
              python: Optional[str] = None, why: str = ""
              ) -> Tuple[Optional[Job], str]:
        """Queue the script on `recording`: (job, '') or (None, why not).
        Its output folder is made now."""
        if self.ctx is None:
            return None, "the plugin is switched off"
        if not self.contract.ok:
            return None, "; ".join(self.contract.problems)
        if not recording:
            return None, "pick a recording first"
        path = Path(str(recording))
        if not path.exists():
            return None, f"{path} is not there"
        if run is None:
            run = Recording(path).run
        try:
            out = output_folder(path, run or "", self.output_name())
        except OSError as exc:
            return None, f"the output folder could not be made: {exc}"
        vals = self.contract.values(values if values is not None
                                    else self.values())
        job = Job(path, run or "", out, vals, python or self.python(), why)
        with self._lock:
            self.jobs.append(job)
            self.jobs[:] = self.jobs[-50:]
            self._queue.append(job)
        self._start_worker()
        return job, ""

    def stop(self) -> None:
        """Stop the job running and those waiting."""
        with self._lock:
            for job in list(self._queue):
                job.state = "stopped"
                job.ended = time.time()
                job.done.set()
            self._queue.clear()
        for job in self.jobs:
            job.stop.set()

    def _start_worker(self) -> None:
        self._wake.set()
        if self._worker is not None and self._worker.is_alive():
            return
        self._worker = threading.Thread(
            target=self._work, daemon=True,
            name=f"postprocess-{self.output_name()}")
        self._worker.start()

    def _work(self) -> None:
        while not self._closing:
            with self._lock:
                job = self._queue[0] if self._queue else None
            if job is None:
                return
            if self.recording_now and self.wait_for_stop():
                job.text = "waiting for the recording to stop"
                self._wake.clear()
                self._wake.wait(0.5)
                continue
            with self._lock:
                if self._queue and self._queue[0] is job:
                    self._queue.popleft()
                else:
                    continue
            if job.stop.is_set() or job.finished:
                continue
            try:
                temp = Path(self.ctx.temp_dir()) if self.ctx is not None \
                    else Path(os.environ.get("TEMP", "/tmp"))
                run_job(job, self.script, self.contract, temp / job.id,
                        offline=self.offline, plugin_id=self.plugin_id)
            except Exception as exc:                      # noqa: BLE001
                job.error = f"{type(exc).__name__}: {exc}"
                job.state = "failed"
                job.ended = time.time()
                job.done.set()
            self._say(job)

    def _say(self, job: Job) -> None:
        ctx = self.ctx
        if ctx is None:
            return
        try:
            ctx.say(f"{self.contract.name}: {job.summary()}"[:80])
        except Exception:                                 # noqa: BLE001
            pass

    # -- the run hook ---------------------------------------------------
    def on_run_finished(self, run: Any) -> Optional[Dict[str, Any]]:
        """With "Run after each recording" on: the script queued on each
        camera's part of the run (started, never waited for)."""
        if not self.after_run():
            return None
        queued, skipped = [], []
        for camera, folder in dict(getattr(run, "folders", {}) or {}).items():
            if folder is None:
                continue
            name = str(getattr(run, "run", "") or "")
            rec = Recording(folder, name or None)
            kind = self.contract.input
            if kind == "frames" and not (rec.frames or rec.tyraw):
                skipped.append(f"{camera}: no pictures")
                continue
            if kind == "events" and not rec.events:
                skipped.append(f"{camera}: no event file")
                continue
            given = input_path(Path(folder), rec.run, kind)
            job, why = self.queue(given, rec.run, why="after the recording")
            if job is None:
                skipped.append(f"{camera}: {why}")
            else:
                queued.append({"camera": camera, "output": str(job.output)})
        block: Dict[str, Any] = {"script": self.contract.name,
                                 "queued": queued}
        if skipped:
            block["skipped"] = skipped
        return block

    # -- the window -----------------------------------------------------
    def panel(self, parent: Any = None) -> Any:
        from .postprocess_panel import ScriptPanel
        return ScriptPanel(self, parent)


# ======================================================================
# The command line
# ======================================================================
def _parse_sets(pairs: List[str], contract: Contract) -> Dict[str, Any]:
    given: Dict[str, Any] = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or contract.field(key) is None:
            raise SystemExit(f"--set {pair!r}: use name=value with one of "
                             f"{', '.join(f.key for f in contract.fields)}")
        given[key] = value
    return contract.values(given)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m typhon_plugin_api.postprocess",
        description="Read, test and run a Typhon post-processing script.")
    sub = parser.add_subparsers(dest="what", required=True)
    c = sub.add_parser("contract", help="what Typhon reads from a script")
    c.add_argument("script")
    s = sub.add_parser("sample", help="make a small simulated recording")
    s.add_argument("folder")
    s.add_argument("--frames", type=int, default=5)
    r = sub.add_parser("run", help="run a script on a recording, as Typhon "
                                   "does (a child process)")
    r.add_argument("script")
    r.add_argument("recording")
    r.add_argument("--out", help="the output folder (default: a new "
                                 "<run>_<script> beside the recording)")
    r.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    r.add_argument("--python", default=default_python())
    r.add_argument("--online", action="store_true",
                   help="allow network connections")
    args = parser.parse_args(argv)
    if args.what == "sample":
        print(make_sample(args.folder, frames=args.frames))
        return 0
    script = Path(args.script).read_bytes()
    contract = read_contract(script, Path(args.script).name)
    if args.what == "contract":
        print(json.dumps({
            "name": contract.name, "description": contract.description,
            "input": contract.input, "needs": list(contract.needs),
            "settings": [{"key": f.key, "kind": f.kind,
                          "default": f.default, "choices": list(f.choices),
                          "help": f.help} for f in contract.fields],
            "problems": list(contract.problems)}, indent=2))
        return 0 if contract.ok else 1
    if not contract.ok:
        print("The script does not follow the contract:\n  " +
              "\n  ".join(contract.problems))
        return 1
    values = _parse_sets(args.set, contract)
    rec = Recording(args.recording)
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=False)
    else:
        out = output_folder(args.recording, rec.run,
                            slug(Path(args.script).stem))
    job = Job(args.recording, rec.run, out, values, args.python, "command")
    shown = [0]

    def show(line: str) -> None:
        Job.feed(job, line)
        for each in job.new_lines(shown[0]):
            print(each)
        shown[0] = job.logged
    import tempfile
    with tempfile.TemporaryDirectory(prefix="postprocess_") as tmp:
        job.feed = show                                   # type: ignore
        run_job(job, script, contract, Path(tmp),
                offline=not args.online, plugin_id="")
    print(f"{contract.name}: {job.summary()} -> {out}")
    return 0 if job.ok else 1


if __name__ == "__main__":
    sys.exit(main())
