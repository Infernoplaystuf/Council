"""
tests/run_all.py gives every file's pytest a temp folder of its own and
removes it afterwards: four pytest processes sharing pytest-of-<user> race
in their clean-up of the pytest-current link, and the loser fails at session
end with FileNotFoundError (Windows CI on PR #70, tests/test_capture.py).
The folder is no longer than pytest's own: test_dream3d_e2e's 260-character
path test failed when it was (qt-migration CI after PR #70).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import run_all  # noqa: E402


def test_each_file_gets_its_own_temp_root_and_it_is_removed(tmp_path,
                                                            monkeypatch):
    seen = {}

    class FakeProc:
        def __init__(self, argv, cwd=None, env=None, stdout=None,
                     stderr=None):
            flag = next(a for a in argv if a.startswith("--basetemp="))
            base = flag.split("=", 1)[1]
            root = os.path.dirname(base)
            seen.setdefault("bases", []).append(base)
            seen.setdefault("roots", []).append(root)
            seen.setdefault("existed", []).append(os.path.isdir(root))
            seen["shared"] = os.environ.get("PYTEST_DEBUG_TEMPROOT")

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(run_all.subprocess, "Popen", FakeProc)
    test_file = ROOT / "tests" / "test_run_all.py"
    for _ in range(2):
        _path, status, _s = run_all.run_one(test_file, tmp_path, 60)
        assert status == "passed"
    first, second = seen["roots"]
    assert first != second, "one root per file"
    assert all(seen["existed"])
    assert not os.path.exists(first) and not os.path.exists(second), \
        "removed when the file ends"
    import getpass
    import tempfile
    pytests_own = os.path.join(tempfile.gettempdir(),
                               f"pytest-of-{getpass.getuser()}", "pytest-0")
    assert all(len(b) <= len(pytests_own) for b in seen["bases"]), \
        "no longer than pytest's own temp folder (Windows path limits)"


# ── files that measure time run alone, after the rest ─────────────────────
#: The files whose timing tests failed at random beside three others on
#: Windows CI (PR #118 and before) and passed alone.
TIMING_FILES = ("test_basler_real.py", "test_basler_trigger.py",
                "test_ledger_diagnose.py", "test_ledger_spread.py",
                "test_typhon_plugins_p3_review.py",
                "test_typhon_plugins_trigger_script.py",
                "test_typhon_plugins_trigger_sources.py")


def test_the_timing_files_are_marked_to_run_alone():
    for name in TIMING_FILES:
        assert run_all.runs_alone(ROOT / "tests" / name), name
    assert not run_all.runs_alone(ROOT / "tests" / "test_run_all.py")


def test_the_mark_is_a_line_of_its_own_near_the_top(tmp_path):
    top = tmp_path / "test_top.py"
    top.write_text('"""Doc."""\n# run_all: alone\nimport os\n', encoding="utf-8")
    quoted = tmp_path / "test_quoted.py"
    quoted.write_text('X = "# run_all: alone"\n', encoding="utf-8")
    late = tmp_path / "test_late.py"
    late.write_text("\n" * run_all.ALONE_SCAN_LINES + "# run_all: alone\n",
                    encoding="utf-8")
    assert run_all.runs_alone(top)
    assert not run_all.runs_alone(quoted) and not run_all.runs_alone(late)


def test_marked_files_run_one_at_a_time_after_the_others(tmp_path,
                                                         monkeypatch,
                                                         capsys):
    import threading
    files = []
    for name, alone in (("test_a.py", False), ("test_b.py", True),
                        ("test_c.py", False), ("test_d.py", True)):
        f = tmp_path / name
        f.write_text("# run_all: alone\n" if alone else "\n", encoding="utf-8")
        files.append(f)
    lock = threading.Lock()
    state = {"live": 0, "order": [], "alone_with": []}

    def fake_run_one(path, logs, timeout):
        with lock:
            state["live"] += 1
            if run_all.runs_alone(path):
                state["alone_with"].append(state["live"] - 1)
            state["order"].append(path.name)
        try:
            return path, "passed", 0.0
        finally:
            with lock:
                state["live"] -= 1
    monkeypatch.setattr(run_all, "run_one", fake_run_one)
    monkeypatch.setattr(run_all, "ROOT", tmp_path)
    rc = run_all.main([str(f) for f in files] + ["--logs", str(tmp_path / "l")])
    assert rc == 0
    assert state["order"][2:] == ["test_b.py", "test_d.py"], state["order"]
    assert state["alone_with"] == [0, 0], "nothing else ran beside them"
    assert "(alone)" in capsys.readouterr().out
