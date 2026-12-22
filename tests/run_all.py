"""
tests/run_all.py — the whole suite, one test file per process, several at once.

    python tests/run_all.py                 # every file, 4 at a time
    python tests/run_all.py -j 8 --timeout 600
    python tests/run_all.py tests/test_ledger_review.py tests/test_kg_contents.py

Run serially in one process the suite stalls for hours: Qt state, child
processes and module-level caches pile up from one file to the next. Each file
in its own `python -m pytest` keeps every file's start clean and lets four of
them share the machine. CI (.github/workflows/tests.yml) runs exactly this, so
a green run here is a green run there.

A file that runs past --timeout is stopped and counted as failed, with the
last lines of its output, so one hang cannot hold the run. Logs go to
--logs (default: a temp folder), one per file; the summary at the end lists
every file that failed with the tail of its log. Exit status is 0 only when
every file passed.

Each file's pytest gets a temp folder of its own (--basetemp), removed when
it ends: in the shared pytest-of-<user> folder one file's clean-up unlinks
the pytest-current link while another's is unlinking it, and that file
fails at session end with FileNotFoundError (CI, PR #70). The folder is
kept short (TEMP/raXXXXXXXX/t, shorter than pytest-of-<user>/pytest-N):
tests of Windows' 260-character paths count on it (test_dream3d_e2e).

FILES THAT MEASURE TIME RUN ALONE. A file with the line

    # run_all: alone

near its top (in its first 60 lines) asserts how long something takes, or
that things overlap in time (Stop within 1 s, a hung hook bounded, two
questions out at once, a 0.4 s recording window). Run beside three other
files on CI's 4-core Windows runner those failed at random, a different one
each run (PR #118: a Stop that took 1.13 s, Start held 3.4 s, a 15 s file
taking 51 s), while every one passed alone. They now run after the others,
one at a time, with the machine to themselves: the limits they assert stay
as they are, and a real slowdown still fails them. --no-alone runs them
with the rest, as before.

Standard library only, so it runs before anything else is installed.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
SUITES = ("tests", "inferno_local/tests")
TAIL_LINES = 40
#: The line that puts a test file in the run-alone lane (see above).
ALONE_MARK = "# run_all: alone"
ALONE_SCAN_LINES = 60


def test_files(roots: Sequence[str] = SUITES) -> List[Path]:
    files: List[Path] = []
    for r in roots:
        # pytest's own default: test_*.py and *_test.py (smoke_test.py)
        files.extend(sorted(set((ROOT / r).glob("test_*.py"))
                            | set((ROOT / r).glob("*_test.py"))))
    # Slowest first would be better; largest first is a fair stand-in and
    # keeps a long file from starting last and stretching the run.
    return sorted(files, key=lambda p: -p.stat().st_size)


def runs_alone(path: Path) -> bool:
    """The file says it measures time (ALONE_MARK in its first lines)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for i, line in enumerate(fh):
                if i >= ALONE_SCAN_LINES:
                    break
                if line.strip() == ALONE_MARK:
                    return True
    except OSError:
        pass
    return False


def run_one(path: Path, logs: Path, timeout: int) -> Tuple[Path, str, float]:
    """(file, "passed" | "failed" | "timeout", seconds)."""
    temproot = tempfile.mkdtemp(prefix="ra")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", COUNCIL_NO_DIALOGS="1")
    log = logs / (path.relative_to(ROOT).as_posix().replace("/", "__") + ".log")
    start = time.monotonic()
    try:
        return _run_one(path, log, timeout, env, start,
                        os.path.join(temproot, "t"))
    finally:
        shutil.rmtree(temproot, ignore_errors=True)


def _run_one(path: Path, log: Path, timeout: int, env: dict,
             start: float, basetemp: str) -> Tuple[Path, str, float]:
    with open(log, "w", encoding="utf-8", errors="replace") as out:
        proc = subprocess.Popen(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
             f"--basetemp={basetemp}", str(path.relative_to(ROOT))],
            cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT)
        try:
            rc = proc.wait(timeout=timeout)
            # 5 = no tests collected (a file whose tests all skip at import).
            status = "passed" if rc in (0, 5) else "failed"
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            status = "timeout"
    return path, status, time.monotonic() - start


def tail(log: Path, n: int = TAIL_LINES) -> str:
    try:
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-n:])


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="*", help="test files (default: all)")
    ap.add_argument("-j", "--jobs", type=int, default=4)
    ap.add_argument("--timeout", type=int, default=900,
                    help="seconds one file may take (default 900)")
    ap.add_argument("--logs", default="", help="folder for the per-file logs")
    ap.add_argument("--no-alone", action="store_true",
                    help="run the files marked '# run_all: alone' with the "
                         "rest instead of one at a time at the end")
    args = ap.parse_args(argv)
    # A Windows console is cp1252: one replacement character in a failing
    # file's log would end the summary with a UnicodeEncodeError.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass

    files = ([Path(f).resolve() for f in args.files] if args.files
             else test_files())
    logs = Path(args.logs or tempfile.mkdtemp(prefix="council-tests-"))
    logs.mkdir(parents=True, exist_ok=True)
    alone = [] if args.no_alone else [f for f in files if runs_alone(f)]
    shared = [f for f in files if f not in alone]
    print(f"{len(files)} test files, {args.jobs} at a time; logs in {logs}",
          flush=True)
    if alone:
        print(f"then {len(alone)} that measure time, one at a time: "
              + ", ".join(f.name for f in alone), flush=True)

    results: List[Tuple[Path, str, float]] = []
    began = time.monotonic()

    def said(path: Path, status: str, secs: float, lane: str = "") -> None:
        results.append((path, status, secs))
        mark = "ok  " if status == "passed" else status.upper()
        print(f"[{len(results):3}/{len(files)}] {mark} {secs:6.1f}s "
              f"{path.relative_to(ROOT).as_posix()}{lane}", flush=True)

    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        futures = [pool.submit(run_one, f, logs, args.timeout) for f in shared]
        for fut in as_completed(futures):
            said(*fut.result())
    for f in alone:
        said(*run_one(f, logs, args.timeout), lane=" (alone)")

    bad = [r for r in results if r[1] != "passed"]
    for path, status, _ in sorted(bad):
        name = path.relative_to(ROOT).as_posix()
        log = logs / (name.replace("/", "__") + ".log")
        print(f"\n===== {status.upper()}: {name} =====\n{tail(log)}")
    print(f"\n{len(results) - len(bad)} passed, {len(bad)} failed, "
          f"in {time.monotonic() - began:.0f}s")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
