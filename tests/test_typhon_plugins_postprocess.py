"""
Post-processing plugins made from a plain Python script
(typhon_plugin_api.postprocess, postprocess_child, postprocess_panel;
docs/typhon_camera_plugins.md section 11.1; Andy, 11 December 2026).

The contract read from a script's text, recordings and output folders, the
child process (results, faults, Stop, offline), the plugin in the fake host
(its window, Run after each recording) and the author's check on the
example plugin.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from typhon_plugin_api import postprocess as pp                 # noqa: E402
from typhon_plugin_api import postprocess_child as child         # noqa: E402

EXAMPLE = ROOT / "examples" / "typhon_plugins" / "example_postprocess"

GOOD = '''"""Plume area.

Counts bright pixels.
"""
from pathlib import Path
NEEDS = ["numpy", "opencv-python|opencv-python-headless"]
INPUT = "frames"
SETTINGS = {
    "threshold": 40,
    "gain": -1.5,
    "label": "plume",
    "overlay": True,
    "method": ["otsu", "fixed", 3],
    "mask": Path("C:/masks/a.png"),
    "empty": Path(),
}
SETTINGS_HELP = {"threshold": "Pixel level"}

def process(recording, output, settings, report=print):
    return {}
'''


def script(tmp_path: Path, body: str, name: str = "s.py") -> Path:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


# ======================================================================
# The contract
# ======================================================================
def test_the_contract_is_read_from_the_text():
    c = pp.read_contract(GOOD)
    assert c.ok, c.problems
    assert c.name == "Plume area" and c.description == "Counts bright pixels."
    assert c.input == "frames"
    assert c.needs == ("numpy", "opencv-python|opencv-python-headless")
    kinds = {f.key: (f.kind, f.default) for f in c.fields}
    assert kinds == {"threshold": ("int", 40), "gain": ("float", -1.5),
                     "label": ("text", "plume"), "overlay": ("bool", True),
                     "method": ("choice", "otsu"),
                     "mask": ("path", "C:/masks/a.png"),
                     "empty": ("path", "")}
    assert c.field("method").choices == ("otsu", "fixed", "3")
    assert c.field("threshold").help == "Pixel level"


def test_the_contract_is_never_imported(tmp_path):
    marker = tmp_path / "ran.txt"
    body = (f"open({str(marker)!r}, 'w').write('x')\n"
            "SETTINGS = {'a': 1}\n"
            "def process(recording, output, settings):\n    pass\n")
    assert pp.read_contract(body).ok
    assert not marker.exists()


@pytest.mark.parametrize("body, words", [
    ("SETTINGS = {'a': 1}\n", "no process"),
    ("def process(a, b):\n    pass\n", "takes (recording, output, settings)"),
    ("SETTINGS = {'a': [1, x]}\ndef process(a, b, c): pass\n",
     "list of choices"),
    ("SETTINGS = {'a': []}\ndef process(a, b, c): pass\n", "empty list"),
    ("SETTINGS = {'a': open('x')}\ndef process(a, b, c): pass\n",
     "not a plain value"),
    ("SETTINGS = dict(a=1)\ndef process(a, b, c): pass\n",
     "dict written out"),
    ("INPUT = 'video'\ndef process(a, b, c): pass\n", "INPUT is one of"),
    ("NEEDS = 'numpy'\ndef process(a, b, c): pass\n", "list of text"),
    ("def process(a, b, c):\n  pass\n  oops(\n", "not valid Python"),
    ("SETTINGS = {'a b': 1}\ndef process(a, b, c): pass\n",
     "letters, digits"),
])
def test_what_breaks_the_contract_is_said(body, words):
    c = pp.read_contract(body)
    assert not c.ok
    assert any(words in p for p in c.problems), c.problems


def test_values_are_coerced_to_their_boxes():
    c = pp.read_contract(GOOD)
    got = c.values({"threshold": "12", "gain": "nan", "overlay": "no",
                    "method": "nope", "mask": None, "unknown": 5})
    assert got["threshold"] == 12
    assert got["gain"] == -1.5, "not finite: the default"
    assert got["overlay"] is False
    assert got["method"] == "otsu", "not a choice: the default"
    assert got["mask"] == "C:/masks/a.png"
    assert "unknown" not in got


# ======================================================================
# Recordings and output folders
# ======================================================================
def test_a_recording_knows_its_run(tmp_path):
    rec_dir = pp.make_sample(tmp_path, frames=3, run="run_a")
    pp.make_sample(tmp_path, frames=2, run="run_b")
    (tmp_path / "run_b_events.raw").write_bytes(b"x")
    a = child.Recording(tmp_path, "run_a")
    assert [p.name for p in a.frames] == [
        f"run_a_frame_{i:06d}.png" for i in range(3)]
    assert a.end_record["frames_saved"] == 3
    assert a.frames_csv.name == "run_a_frames.csv"
    assert os.fspath(a) == str(tmp_path) and str(a) == str(tmp_path)
    b = child.Recording(tmp_path / "run_b_events.raw")
    assert b.run == "run_b" and b.events == [tmp_path / "run_b_events.raw"]
    assert rec_dir == tmp_path


def test_a_folder_with_no_run_gives_every_picture(tmp_path):
    for name in ("b10.png", "b9.png", "note.txt"):
        (tmp_path / name).write_bytes(b"x")
    rec = child.Recording(tmp_path)
    assert rec.run == ""
    assert [p.name for p in rec.frames] == ["b9.png", "b10.png"]


def test_latest_finds_the_newest_run_below_the_capture_folder(tmp_path):
    pp.make_sample(tmp_path / "old", frames=1, run="r1")
    time.sleep(0.05)
    newer = pp.make_sample(tmp_path / "multi" / "r2" / "cam1", frames=1,
                           run="r2")
    path, run = pp.find_latest(tmp_path, "frames")
    assert run == "r2" and path == newer
    assert pp.find_latest(tmp_path, "events") is None
    raw = tmp_path / "old" / "r1_events.raw"
    raw.write_bytes(b"x")
    path, run = pp.find_latest(tmp_path, "events")
    assert path == raw and run == "r1"


def test_an_output_folder_is_never_written_over(tmp_path):
    first = pp.output_folder(tmp_path, "run", "area")
    second = pp.output_folder(tmp_path, "run", "area")
    assert first.name == "run_area" and second.name == "run_area_2"
    (first / "keep.txt").write_text("mine")
    assert (first / "keep.txt").read_text() == "mine"


def test_the_sample_pictures_read_back():
    w, h, grey = pp.read_png_grey(_sample_png())
    assert (w, h) == (64, 48) and grey[0] == 220 and grey[10] == 20


def _sample_png() -> Path:
    import tempfile
    folder = Path(tempfile.mkdtemp())
    pp.make_sample(folder, frames=1)
    return folder / "sample_run_frame_000000.png"


# ======================================================================
# The child process
# ======================================================================
def _job(tmp_path: Path, body: str, values=None, rec=None):
    path = script(tmp_path, body)
    contract = pp.read_contract_file(path)
    assert contract.ok, contract.problems
    rec = rec or pp.make_sample(tmp_path / "runs", frames=3)
    out = pp.output_folder(rec, "sample_run", "t")
    job = pp.Job(rec, "sample_run", out, contract.values(values or {}),
                 sys.executable)
    return job, path.read_bytes(), contract


def test_a_script_runs_in_a_child_and_its_result_is_kept(tmp_path):
    body = (
        "from pathlib import Path\n"
        "SETTINGS = {'n': 2, 'where': Path('')}\n"
        "def process(recording, output, settings, report):\n"
        "    import os\n"
        "    print('frames', len(recording.frames))\n"
        "    report('half', 0.5)\n"
        "    (Path(output) / 'x.txt').write_text(str(settings['n']))\n"
        "    return {'pid': os.getpid(), 'kind': type(settings['where'])"
        ".__name__, 'run': recording.run}\n")
    job, data, contract = _job(tmp_path, body, {"n": 7})
    pp.run_job(job, data, contract, tmp_path / "work", plugin_id="t.x")
    assert job.ok, (job.error, list(job.lines))
    assert job.result["pid"] != os.getpid(), "a process of its own"
    assert job.result["kind"].endswith("Path") and \
        job.result["run"] == "sample_run"
    assert "frames 3" in list(job.lines)
    assert (job.output / "x.txt").read_text() == "7"
    doc = json.loads((job.output / pp.RESULT_NAME).read_text())
    assert doc["state"] == "done" and doc["plugin"] == "t.x"
    assert doc["settings"] == {"n": 7, "where": ""}
    assert len(doc["script_sha256"]) == 64


def test_a_script_without_report_still_runs(tmp_path):
    body = ("def process(recording, output, settings):\n"
            "    return 5\n")
    job, data, contract = _job(tmp_path, body)
    pp.run_job(job, data, contract, tmp_path / "work")
    assert job.ok and job.result == 5


def test_a_fault_is_reported_not_raised(tmp_path):
    body = ("def process(recording, output, settings):\n"
            "    raise ValueError('bad frame 3')\n")
    job, data, contract = _job(tmp_path, body)
    pp.run_job(job, data, contract, tmp_path / "work")
    assert job.state == "failed" and "bad frame 3" in job.error
    assert any("Traceback" in line for line in job.lines)
    doc = json.loads((job.output / pp.RESULT_NAME).read_text())
    assert doc["state"] == "failed" and "bad frame 3" in doc["error"]


def test_a_crash_of_the_process_is_a_failure(tmp_path):
    body = ("import os\n"
            "def process(recording, output, settings):\n"
            "    os._exit(7)\n")
    job, data, contract = _job(tmp_path, body)
    pp.run_job(job, data, contract, tmp_path / "work")
    assert job.state == "failed" and "7" in job.error


def test_stop_ends_the_process(tmp_path):
    body = ("import time\n"
            "def process(recording, output, settings):\n"
            "    print('started', flush=True)\n"
            "    time.sleep(60)\n")
    job, data, contract = _job(tmp_path, body)
    import threading
    t = threading.Thread(target=pp.run_job,
                         args=(job, data, contract, tmp_path / "work"))
    began = time.monotonic()
    t.start()
    deadline = time.monotonic() + 20
    while "started" not in list(job.lines) and time.monotonic() < deadline:
        time.sleep(0.05)
    job.stop.set()
    t.join(30)
    assert not t.is_alive() and job.state == "stopped"
    assert time.monotonic() - began < 30


def test_an_offline_script_cannot_connect(tmp_path):
    body = ("import socket\n"
            "def process(recording, output, settings):\n"
            "    try:\n"
            "        socket.create_connection(('192.0.2.1', 80), timeout=1)\n"
            "    except PermissionError as exc:\n"
            "        return 'refused: ' + str(exc)\n"
            "    except OSError as exc:\n"
            "        return 'other: ' + str(exc)\n")
    job, data, contract = _job(tmp_path, body)
    pp.run_job(job, data, contract, tmp_path / "work", offline=True)
    assert job.ok and str(job.result).startswith("refused"), job.result


def test_missing_packages_are_named_before_running(tmp_path):
    body = ("NEEDS = ['surely-not-installed-pkg', 'numpy']\n"
            "def process(recording, output, settings):\n"
            "    return 1\n")
    job, data, contract = _job(tmp_path, body)
    pp.run_job(job, data, contract, tmp_path / "work")
    assert job.state == "failed"
    assert "surely-not-installed-pkg" in job.error and \
        "pip install surely-not-installed-pkg" in job.error
    missing, said = pp.check_needs(sys.executable,
                                   ("numpy", "nope-x|numpy"), fresh=True)
    assert missing == [] and said.startswith("Python")


def test_a_python_that_is_not_there_is_said(tmp_path):
    body = "def process(recording, output, settings):\n    return 1\n"
    job, data, contract = _job(tmp_path, body)
    job.python = str(tmp_path / "no_python.exe")
    pp.run_job(job, data, contract, tmp_path / "work")
    assert job.state == "failed" and "not a file" in job.error


def test_the_command_line_runs_a_script(tmp_path, capsys):
    path = script(tmp_path, "SETTINGS = {'n': 1}\n"
                  "def process(recording, output, settings):\n"
                  "    print('n is', settings['n'])\n"
                  "    return settings['n']\n")
    rec = pp.make_sample(tmp_path / "runs", frames=2)
    assert pp.main(["run", str(path), str(rec), "--set", "n=4"]) == 0
    said = capsys.readouterr().out
    assert "n is 4" in said and "done" in said
    assert pp.main(["contract", str(path)]) == 0


# ======================================================================
# The plugin in Typhon (the fake host)
# ======================================================================
@pytest.fixture
def fake(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    pytest.importorskip("PIL")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("COUNCIL_NO_DIALOGS", "1")
    from typhon_plugin_api.fake_host import FakeHost
    folder = tmp_path / "example"
    shutil.copytree(EXAMPLE, folder,
                    ignore=shutil.ignore_patterns("__pycache__"))
    host = FakeHost(tmp_path / "fake")
    try:
        host.load(folder)
        yield host
    finally:
        host.close()


def test_the_plugin_runs_after_each_recording(fake):
    plugin = fake.instance("example.brightness")
    assert isinstance(plugin, pp.ScriptPlugin)
    assert plugin.contract.name == "Brightness over time"
    assert plugin.offline, "its manifest says network none"
    fake.connect("frame")
    run = fake.capture(frames=3)
    assert "example.brightness" not in run.end.get("plugins", {}), \
        "off by default: nothing queued"
    assert plugin.remember(after_run=True, values={"statistic": "max"}) == ""
    run = fake.capture(frames=3)
    block = run.end["plugins"]["example.brightness"]
    assert block["queued"] and block["script"] == "Brightness over time"
    job = plugin.jobs[-1]
    assert job.done.wait(60) and job.ok, (job.error, list(job.lines))
    assert job.output.name == f"{run.run}_brightness"
    assert job.output.parent == run.folder
    assert (job.output / "brightness.csv").is_file()
    assert job.values["statistic"] == "max"
    assert run.problems() == [], "the run itself is untouched"


def test_the_window_draws_the_settings_and_runs(fake, tmp_path):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    plugin = fake.instance("example.brightness")
    panel = plugin.panel(None)
    keys = set(panel.boxes)
    assert keys == {"statistic", "threshold", "every_nth", "scale",
                    "dark_frame", "write_csv", "label"}
    panel.boxes["threshold"].setValue(99)
    panel.boxes["statistic"].setCurrentText("median")
    assert panel.box_values()["threshold"] == 99
    rec = pp.make_sample(tmp_path / "picked", frames=2)
    panel.recording.setText(str(rec))
    panel.run_name = None
    panel.run()
    job = plugin.current()
    assert job is not None and job.done.wait(60) and job.ok, job.error
    panel.poll()
    app.processEvents()
    assert "done" in panel.status.text()
    assert plugin.values()["threshold"] == 99, "kept in the project"
    panel.reset()
    assert plugin.values()["threshold"] == 128
    panel.deleteLater()


def test_a_broken_script_shows_why_and_does_not_run(fake, tmp_path):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    plugin = fake.instance("example.brightness")
    plugin.contract = pp.read_contract("SETTINGS = 3\n")
    job, why = plugin.queue(pp.make_sample(tmp_path / "r"), None)
    assert job is None and "process" in why
    panel = plugin.panel(None)
    assert "does not follow" in panel.problems.text()
    assert not panel.run_button.isEnabled()
    panel.deleteLater()


def test_the_check_passes_the_example(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    pytest.importorskip("PIL")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("COUNCIL_NO_DIALOGS", "1")
    from typhon_plugin_api import check
    folder = tmp_path / "example"
    shutil.copytree(EXAMPLE, folder,
                    ignore=shutil.ignore_patterns("__pycache__"))
    lines = []
    report = check.run_check(folder, own_tests=False, out=lines.append)
    assert report.failed == 0, "\n".join(lines)
    passed = [w for s, w, _d in report.lines if s == check.PASS]
    assert any("post-processing contract" in w for w in passed)
    assert any("Run after each recording" in w for w in passed)


def test_the_kit_is_named_by_has():
    import typhon_plugin_api as api
    assert api.has("kit.postprocess")
