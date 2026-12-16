"""
council_core.postprocess_compare — a user's post-processing script and the
maker's plugin copy of it, run on the same recording, their output files
compared (the benchmark's check for post-processing scripts,
tools/maker_bench.py; the post-processing counterpart of the shadow camera,
council_core.trigger_shadow).

The original is run unchanged except for what its bench.json says: "argv"
(the command line, with {recording} and {output}) and "replace" (hard-coded
paths swapped for those folders). It runs in a child process with windows
made harmless (cv2.imshow / waitKey / destroyAllWindows, plt.show do
nothing), on a copy of the recording. It is never run on a user's own data
by the maker: an original writes wherever its paths say.

The comparison: every CSV the original wrote must have a match in the copy's
output (the same name, else the same number of rows), cell by cell after
the header row: numbers within ROUND_TOLERANCE, file names by their last
part, other text exactly. Pictures are counted. A difference is a
postprocess_maker.Mismatch whose distance is the number of rows (and files)
that differ.
"""
from __future__ import annotations

import csv
import io
import json
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

#: Two numbers are the same when they differ by less than this (an original
#: rounding to 3 places, a copy to 2, still differ).
ROUND_TOLERANCE = 0.0015
WALL_TIMEOUT_S = 120

_RUNNER = r'''
import runpy, sys
try:
    import cv2
    for _n in ("imshow", "destroyAllWindows", "destroyWindow",
               "namedWindow", "moveWindow"):
        if hasattr(cv2, _n):
            setattr(cv2, _n, lambda *a, **k: None)
    cv2.waitKey = lambda *a, **k: -1
except Exception:
    pass
try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as _plt
    _plt.show = lambda *a, **k: None
except Exception:
    pass
script = sys.argv[1]
sys.argv = [script] + sys.argv[2:]
runpy.run_path(script, run_name="__main__")
'''


@dataclass
class OriginalRun:
    ok: bool
    output: Path
    printed: str


def run_original(source: str, spec: Mapping[str, Any], recording: Path,
                 output: Path, python: str = "") -> OriginalRun:
    """The original on `recording`, writing into `output`, as spec says."""
    output.mkdir(parents=True, exist_ok=True)
    text = source
    for old, new in (spec.get("replace") or {}).items():
        text = text.replace(old, str(new).format(recording=recording,
                                                 output=output))
    argv = [str(a).format(recording=recording, output=output)
            for a in spec.get("argv") or []]
    from council_core import child_proc
    with tempfile.TemporaryDirectory(prefix="pp_original_") as tmp:
        script = Path(tmp) / "original.py"
        script.write_text(text, encoding="utf-8")
        runner = Path(tmp) / "run_original.py"
        runner.write_text(_RUNNER, encoding="utf-8")
        done = child_proc.run([python or sys.executable, "-B", str(runner),
                               str(script), *argv], cwd=tmp,
                              env=child_proc.child_env({
                                  "PYTHONDONTWRITEBYTECODE": "1",
                                  "QT_QPA_PLATFORM": "offscreen",
                                  "MPLBACKEND": "Agg"}),
                              timeout=WALL_TIMEOUT_S, retries=0,
                              commit_wait=0.0)
    printed = ((done.stdout or "") + (done.stderr or "")).strip()
    return OriginalRun(done.returncode == 0 and not done.timed_out, output,
                       printed[-3000:])


def _tables(folder: Path) -> Dict[str, List[List[str]]]:
    out = {}
    for path in sorted(folder.rglob("*.csv")):
        try:
            rows = list(csv.reader(io.StringIO(
                path.read_text(encoding="utf-8-sig", errors="replace"))))
        except (OSError, csv.Error):
            continue
        out[path.relative_to(folder).as_posix()] = [r for r in rows
                                                    if any(c.strip()
                                                           for c in r)]
    return out


def _pictures(folder: Path) -> int:
    return sum(1 for p in folder.rglob("*")
               if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".tif",
                                       ".tiff", ".bmp"))


def _number(cell: str) -> Optional[float]:
    try:
        return float(cell.strip().rstrip("%"))
    except ValueError:
        return None


def _same(a: str, b: str) -> bool:
    a, b = a.strip(), b.strip()
    if a == b:
        return True
    x, y = _number(a), _number(b)
    if x is not None and y is not None:
        return abs(x - y) <= ROUND_TOLERANCE + 1e-9 * max(abs(x), abs(y))
    return a.replace("\\", "/").rsplit("/", 1)[-1] == \
        b.replace("\\", "/").rsplit("/", 1)[-1]


def _row_differences(a: List[List[str]], b: List[List[str]]
                     ) -> Tuple[int, str]:
    """(rows that differ, the first one in words). Headers are skipped."""
    first, count = "", 0
    body_a, body_b = a[1:], b[1:]
    for i in range(max(len(body_a), len(body_b))):
        ra = body_a[i] if i < len(body_a) else None
        rb = body_b[i] if i < len(body_b) else None
        if ra is not None and rb is not None and len(ra) == len(rb) and \
                all(_same(x, y) for x, y in zip(ra, rb)):
            continue
        count += 1
        if not first:
            first = (f"row {i + 1}: the original has "
                     f"{','.join(ra) if ra is not None else 'no row'}, the "
                     f"copy {','.join(rb) if rb is not None else 'no row'}")
    return count, first


@dataclass
class Comparison:
    ok: bool
    distance: int
    text: str


def compare(original_out: Path, copy_out: Path,
            ignore: Tuple[str, ...] = ("result.json",)) -> Comparison:
    """The copy's output against the original's."""
    mine = _tables(original_out)
    theirs = {k: v for k, v in _tables(copy_out).items()
              if Path(k).name not in ignore}
    lines: List[str] = []
    distance = 0
    used = set()
    for name, rows in mine.items():
        match = name if name in theirs else next(
            (k for k, v in theirs.items() if k not in used and
             len(v) == len(rows)), None)
        if match is None:
            distance += max(1, len(rows) - 1)
            lines.append(f"- the original writes {name} ({len(rows) - 1} "
                         f"row(s), columns {', '.join(rows[0]) if rows else ''}"
                         f"); the copy writes no CSV like it")
            continue
        used.add(match)
        count, first = _row_differences(rows, theirs[match])
        if count:
            distance += count
            lines.append(f"- {name} (the copy's {match}): {count} row(s) "
                         f"differ; {first}")
    pa, pb = _pictures(original_out), _pictures(copy_out)
    if pa != pb:
        distance += 1
        lines.append(f"- the original writes {pa} picture(s), the copy {pb}")
    if not mine and not pa:
        return Comparison(True, 0, "The original wrote no CSV or picture to "
                          "compare.")
    if not lines:
        return Comparison(True, 0, f"The copy writes what the original "
                          f"writes ({len(mine)} CSV file(s), {pa} "
                          f"picture(s)).")
    return Comparison(False, distance, "Run on the same recording, the copy "
                      "does not write what the original writes:\n" +
                      "\n".join(lines) + "\nKeep the original's "
                      "calculations, rounding, columns and rows exactly.")


def describe_output(folder: Path) -> str:
    """What the original wrote, for the first request to the model."""
    parts = []
    for name, rows in _tables(folder).items():
        head = ", ".join(rows[0]) if rows else ""
        sample = "; ".join(",".join(r) for r in rows[1:3])
        parts.append(f"- {name}: {len(rows) - 1} row(s), columns {head}"
                     f"{' (first rows: ' + sample + ')' if sample else ''}")
    pictures = _pictures(folder)
    if pictures:
        parts.append(f"- {pictures} picture(s)")
    return ("Run on a recording, the original writes:\n" + "\n".join(parts)
            if parts else "")


def sample_recording(folder: Path, frames: int = 12) -> Path:
    """The recording the benchmark runs both on: Typhon's simulated run
    (a bright bar moving across), 12 frames."""
    from typhon_plugin_api import postprocess as pp
    return pp.make_sample(folder, frames=frames)


def load_spec(folder: Path) -> Dict[str, Any]:
    path = folder / "bench.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() \
        else {}

