"""
Trigger-source plugins made from a plain Python script
(typhon_plugin_api.trigger_script, trigger_child, trigger_panel;
docs/typhon_camera_plugins.md section 11.2; Andy, 15 December 2026).

The contract read from a script's text, the child process (fires, Stop,
check(), the network tripwire, live pictures for look()), the rate cap,
the plugin in the fake host (a snapshot run fired from a script, from
look() on the simulated camera's live pictures, a script that fails
mid-run), its window and the author's check on the example plugin.
"""
# It asserts how long things take: tests/run_all.py runs it by itself,
# after the other files, so a loaded CI runner does not fail it.
# run_all: alone
from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from typhon_plugin_api import trigger_script as ts               # noqa: E402

EXAMPLE = ROOT / "examples" / "typhon_plugins" / "example_trigger"
PY = ts.pp.default_python()

TICK = '''"""Ticker.

Fires on a timer.
"""
import time
SOURCE = "Ticker box"
SETTINGS = {"every_s": 0.05, "label": "tick"}
SETTINGS_HELP = {"every_s": "Seconds between fires"}

def check(settings):
    return "" if settings["every_s"] > 0 else "every_s must be above 0"

def watch(settings, fire, stopping, report=print):
    while not stopping():
        time.sleep(settings["every_s"])
        fire(settings["label"])
'''

LOOK = '''"""Every third picture."""
PICTURE_RATE = 30
PICTURE_SIZE = 64
SETTINGS = {"every": 3}
SEEN = [0]

def look(picture, settings):
    SEEN[0] += 1
    if SEEN[0] == 1:
        print("first picture", getattr(picture, "shape", None))
    return "pic %d" % SEEN[0] if SEEN[0] % settings["every"] == 0 else None
'''


def contract_of(text: str) -> ts.TriggerContract:
    return ts.read_trigger_contract(text)


def plugin_folder(tmp_path: Path, script: str, pid: str = "test.ticker",
                  short: str = "ticker") -> Path:
    folder = tmp_path / short
    folder.mkdir()
    (folder / "plugin.json").write_text(json.dumps({
        "schema": 1, "id": pid, "short": short, "name": "Test " + short,
        "version": "1.0.0", "api": "1.2", "kind": "source", "scope": "rig",
        "entry": "plugin:Plugin", "author": "tests", "description": "t",
        "licence": "MIT", "contributes": ["panel", "run_hooks"],
        "files": [f"_{short}_fires.csv"], "network": "none"}),
        encoding="utf-8")
    (folder / "plugin.py").write_text(
        "from typhon_plugin_api.trigger_script import TriggerScriptPlugin\n"
        "\n\nclass Plugin(TriggerScriptPlugin):\n    SCRIPT = 'script.py'\n",
        encoding="utf-8")
    (folder / "script.py").write_text(script, encoding="utf-8")
    return folder


# ======================================================================
# The contract
# ======================================================================
def test_the_contract_is_read_from_the_text():
    c = contract_of(TICK)
    assert c.ok, c.problems
    assert c.name == "Ticker" and c.source == "Ticker box"
    assert c.has_watch and c.has_check and not c.has_look
    assert {f.key: f.kind for f in c.fields} == {"every_s": "float",
                                                 "label": "text"}
    assert c.field("every_s").help == "Seconds between fires"
    look = contract_of(LOOK)
    assert look.ok and look.has_look and not look.has_watch
    assert look.source == "Every third picture", "the name, by default"
    assert (look.picture_rate, look.picture_size) == (30.0, 64)


@pytest.mark.parametrize("body, words", [
    ("SETTINGS = {}\n", "no watch(settings, fire, stopping)"),
    ("def process(recording, output, settings):\n    pass\n",
     "post-processing script"),
    ("SOURCE = 'Line2'\ndef watch(s, f, st):\n    pass\n",
     "starts like one of Typhon's"),
    ("PICTURE_RATE = 500\ndef look(p, s):\n    pass\n", "PICTURE_RATE is"),
    ("PICTURE_SIZE = 3.5\ndef look(p, s):\n    pass\n", "PICTURE_SIZE is"),
    ("async def watch(s, f, st):\n    pass\n", "plain def"),
    ("def watch(settings, fire):\n    pass\n", "watch takes"),
    ("def look(picture):\n    pass\n", "look takes"),
    ("def watch(\n", "not valid Python"),
])
def test_what_breaks_the_contract_is_said(body, words):
    c = contract_of(body)
    assert not c.ok
    assert any(words in p for p in c.problems), c.problems


def test_the_kind_of_a_script_is_told_by_its_functions():
    assert ts.script_kind(TICK) == "trigger"
    assert ts.script_kind(LOOK) == "trigger"
    assert ts.script_kind("def process(r, o, s):\n    pass\n") == \
        "postprocess"
    assert ts.script_kind("print('hello')\n") == ""
    assert ts.script_kind("def (\n") == ""


def test_the_contract_is_never_imported(tmp_path):
    marker = tmp_path / "ran.txt"
    text = (f"open({str(marker)!r}, 'w').write('x')\n"
            "def watch(settings, fire, stopping):\n    pass\n")
    assert contract_of(text).ok
    assert not marker.exists()


# ======================================================================
# The child process
# ======================================================================
def test_a_script_fires_and_returns_when_stopped(tmp_path):
    c = contract_of(TICK)
    result = ts.run_test(TICK.encode(), c, PY, c.defaults(), tmp_path / "w",
                         seconds=1.0)
    assert result.ok, (result.error, result.lines)
    assert 8 <= len(result.fires) <= 30, len(result.fires)
    assert all(f.note == "tick" and f.kept for f in result.fires)
    assert [f.number for f in result.fires] == list(
        range(1, len(result.fires) + 1))
    assert result.ended_in_time is True
    assert all(0 <= f.lag_ms < 1000 for f in result.fires)
    assert "lag" in result.summary()


def test_a_script_that_ignores_stop_is_ended(tmp_path):
    text = ('"""Stubborn."""\nimport time\n'
            "def watch(settings, fire, stopping):\n"
            "    while True:\n        time.sleep(0.05)\n")
    c = contract_of(text)
    began = time.monotonic()
    result = ts.run_test(text.encode(), c, PY, {}, tmp_path / "w",
                         seconds=0.3)
    assert result.ended_in_time is False and not result.ok
    assert "did NOT return" in result.summary()
    assert time.monotonic() - began < 15


def test_a_fault_in_the_script_is_said_not_raised(tmp_path):
    text = ('"""Broken."""\n'
            "def watch(settings, fire, stopping):\n"
            "    fire('one')\n    raise ValueError('the box is unplugged')\n")
    c = contract_of(text)
    result = ts.run_test(text.encode(), c, PY, {}, tmp_path / "w",
                         seconds=1.0)
    assert "ValueError: the box is unplugged" in result.error
    assert len(result.fires) == 1


def test_check_answers_and_a_slow_check_gives_no_answer(tmp_path):
    c = contract_of(TICK)
    answer, error = ts.check_script(TICK.encode(), c, PY, {"every_s": 0},
                                    tmp_path / "a")
    assert answer == "every_s must be above 0" and not error
    answer, _ = ts.check_script(TICK.encode(), c, PY, c.defaults(),
                                tmp_path / "b")
    assert answer == ""
    slow = TICK.replace('return "" if', 'import time; time.sleep(5); '
                                        'return "" if')
    began = time.monotonic()
    answer, error = ts.check_script(slow.encode(), contract_of(slow), PY,
                                    {"every_s": 1.0}, tmp_path / "c",
                                    timeout_s=0.5)
    assert answer is None and "no answer" in error
    assert time.monotonic() - began < 5


def test_missing_packages_are_named_before_running(tmp_path):
    text = ('"""Needs."""\nNEEDS = ["surely-not-installed-pkg"]\n'
            "def watch(settings, fire, stopping):\n    pass\n")
    c = contract_of(text)
    result = ts.run_test(text.encode(), c, PY, {}, tmp_path / "w",
                         seconds=0.2)
    assert "surely-not-installed-pkg not installed" in result.error


@pytest.mark.parametrize("network, refused", [("none", True),
                                              ("camera-link", True)])
def test_the_network_tripwire(tmp_path, network, refused):
    text = ('"""Net."""\nimport socket\n'
            "def watch(settings, fire, stopping):\n"
            "    s = socket.socket()\n    s.settimeout(0.2)\n"
            "    try:\n        s.connect(('8.8.8.8', 53))\n"
            "    except PermissionError as exc:\n"
            "        print('refused:', exc)\n"
            "    except OSError as exc:\n        print('other:', exc)\n")
    c = contract_of(text)
    result = ts.run_test(text.encode(), c, PY, {}, tmp_path / "w",
                         seconds=0.5, network=network)
    said = "\n".join(result.lines)
    assert ("refused:" in said) is refused, said


def test_the_local_network_is_allowed_with_camera_link():
    from typhon_plugin_api import trigger_child as child
    assert child._private("192.168.1.20") and child._private("10.0.0.5")
    assert child._private("172.20.1.1") and not child._private("172.40.1.1")
    assert not child._private("8.8.8.8")
    assert child._local_pc("127.0.0.1") and not child._local_pc("10.0.0.5")


def test_look_is_handed_pictures_and_fires(tmp_path):
    c = contract_of(LOOK)
    # 3 s of pictures at 30 a second for at least 10 handed over: 1 s
    # handed 8 on a loaded Windows runner (CI, 2026-12-16).
    result = ts.run_test(LOOK.encode(), c, PY, c.defaults(),
                         tmp_path / "w", seconds=3.0)
    assert result.ok, (result.error, result.lines)
    assert result.pictures >= 10
    assert len(result.fires) >= 3
    assert all(f.note.startswith("pic ") for f in result.fires)


def test_pictures_are_reduced_with_their_own_values():
    np = pytest.importorskip("numpy")
    image = np.arange(480 * 640, dtype=np.uint16).reshape(480, 640)
    pic = ts.reduce_picture(image, 100)
    assert (pic.width, pic.height, pic.channels, pic.itemsize) == \
        (92, 69, 1, 2)
    back = np.frombuffer(pic.data, dtype="<u2").reshape(69, 92)
    assert back[1, 1] == image[7, 7], "every Nth pixel, never rescaled"
    rgb = np.zeros((100, 200, 3), dtype=np.uint8)
    pic = ts.reduce_picture(rgb, 50)
    assert (pic.width, pic.height, pic.channels) == (50, 25, 3)
    assert ts.reduce_picture(np.zeros((4, 4), dtype=np.float32), 8) is None
    assert ts.reduce_picture(None, 8) is None


def test_the_picture_file_reads_back(tmp_path):
    from typhon_plugin_api import trigger_child as child
    path = tmp_path / child.PICTURE_NAME
    data = bytes(range(12))
    path.write_bytes(child.PICTURE_HEADER.pack(child.PICTURE_MAGIC, 4, 3, 1,
                                               1, 1.0, 7) + data)
    picture, seq = child.read_picture(path)
    assert seq == 7 and tuple(picture.shape) == (3, 4)
    assert child.read_picture(path, 7) == (None, 7), "the same one again"
    path.write_bytes(child.PICTURE_HEADER.pack(child.PICTURE_MAGIC, 4, 3, 1,
                                               1, 1.0, 8) + data[:5])
    assert child.read_picture(path, 7) == (None, 7), "half written"


def test_the_rate_cap_drops_and_counts():
    class Source:
        live = True
        got = []

        def fire_one(self, at):
            self.got.append(at)
    runner = ts.Runner(b"", contract_of(TICK), PY, {}, Path("."))
    hub = ts._Hub(None, runner, max_rate=10.0)
    source = Source()
    hub.sources.append(source)
    now = time.time()
    for i in range(5):
        hub.on_fire({"fire": i + 1, "t": now}, now + i * 0.03)
    hub.on_fire({"fire": 6, "t": now}, now + 0.25)
    assert (hub.kept, hub.dropped) == (3, 3)
    assert len(source.got) == 3
    csv_text = ts.fires_csv(hub.fires)
    assert csv_text.splitlines()[0].startswith("number,kept,script_time")
    assert csv_text.count("dropped") == 3


def test_the_command_line_tests_a_script(tmp_path, capsys):
    path = tmp_path / "tick.py"
    path.write_text(TICK, encoding="utf-8")
    assert ts.main(["contract", str(path)]) == 0
    assert ts.main(["test", str(path), "--seconds", "0.5",
                    "--set", "label=hey"]) == 0
    out = capsys.readouterr().out
    assert "hey" in out and "fire(s)" in out


def test_the_kit_is_named_by_has():
    import typhon_plugin_api as api
    # 1.2 added the kit; a later 1.x keeps it.
    major, minor = (int(p) for p in api.API_VERSION.split("."))
    assert api.has("kit.trigger_script") and (major, minor) >= (1, 2)


def test_the_frame_tap_hands_frames_to_watchers():
    from typhon_plugins.homography import tap

    class Device:
        def read(self, timeout=0):
            return type("F", (), {"image": object()})()
    seen = []

    def watcher(t, frame):
        seen.append((t, frame))
    tap.watch(watcher)
    try:
        device = Device()
        made = tap.attach(device)
        device.read()
        assert len(seen) == 1 and seen[0][0] is made
        tap.watch(lambda t, f: 1 / 0)
        device.read()
        assert len(seen) == 2, "a watcher that raises is passed over"
    finally:
        tap._WATCHERS.clear()
    device.read()
    assert len(seen) == 2


# ======================================================================
# The plugin in Typhon (the fake host)
# ======================================================================
@pytest.fixture
def fake(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("COUNCIL_NO_DIALOGS", "1")
    from typhon_plugin_api.fake_host import FakeHost
    host = FakeHost(tmp_path / "fake")
    try:
        yield host
    finally:
        host.close()


def _run(fake, source, seconds, during=None):
    from council_core import triggered as tg
    from typhon_plugin_api.fake_host import wait_for
    fake.connect("frame")
    fake.set(tg.MODE_KEY, tg.MODE_SNAPSHOT)
    fake.set(tg.SOURCE_KEY, source)
    started = fake.start()
    try:
        if during is not None:
            during()
        time.sleep(seconds)
    finally:
        fake.stop()
    run = started["run"]
    end = fake.runs / f"{run}_run_end.json"
    assert wait_for(end.exists, 10)
    return run, json.loads(end.read_text(encoding="utf-8"))


def test_a_snapshot_run_is_fired_from_the_example(fake, tmp_path):
    from council_core import triggered as tg
    folder = tmp_path / "example"
    shutil.copytree(EXAMPLE, folder,
                    ignore=shutil.ignore_patterns("__pycache__"))
    fake.load(folder)
    plugin = fake.instance("example.newfile")
    assert isinstance(plugin, ts.TriggerScriptPlugin)
    assert fake.host.trigger_sources() == {
        "New file in folder": "example.newfile"}
    watched = tmp_path / "watched"
    watched.mkdir()
    (watched / "old.txt").write_text("there before")
    assert plugin.remember({"folder": str(watched), "poll_ms": 10}) == ""

    def drop():
        time.sleep(1.0)
        for i in range(3):
            (watched / f"new_{i}.txt").write_text("x")
            time.sleep(0.3)
    run, end = _run(fake, "New file in folder", 1.0, drop)
    block = end["plugins"]["example.newfile"]
    assert block["fired"] == 3 and block["dropped"] == 0, block
    assert block["error"] is None and block["lag_ms_worst"] < 1000
    fires = (fake.runs / f"{run}_newfile_fires.csv").read_text()
    assert [line.rsplit(",", 1)[-1] for line in fires.splitlines()[1:]] == \
        ["new_0.txt", "new_1.txt", "new_2.txt"]
    triggers = (fake.runs / f"{run}{tg.TRIGGERS_SUFFIX}").read_text()
    assert triggers.count("New file in folder") == 3
    assert "example.newfile" not in fake.faults


def test_check_refuses_start_in_words(fake, tmp_path):
    from council_core import triggered as tg
    folder = tmp_path / "example"
    shutil.copytree(EXAMPLE, folder,
                    ignore=shutil.ignore_patterns("__pycache__"))
    fake.load(folder)
    fake.connect("frame")
    fake.set(tg.MODE_KEY, tg.MODE_SNAPSHOT)
    fake.set(tg.SOURCE_KEY, "New file in folder")
    with pytest.raises(RuntimeError, match="pick the folder to watch"):
        fake.start()


def test_look_fires_from_the_simulated_cameras_live_pictures(fake,
                                                             tmp_path):
    fake.load(plugin_folder(tmp_path, LOOK, "test.look", "look"))
    plugin = fake.instance("test.look")
    # 3 s at 30 pictures a second; the floors leave room for a slow
    # child start (numpy import) on a busy machine.
    run, end = _run(fake, plugin.contract.source, 3.0)
    block = end["plugins"]["test.look"]
    assert block["pictures_looked"] >= 6, block
    assert block["fired"] >= 2 and block["error"] is None, block
    assert (fake.runs / f"{run}_look_fires.csv").is_file()
    assert not plugin._watching, "the frames are no longer watched"


def test_a_script_that_fails_mid_run_leaves_the_run_going(fake, tmp_path):
    broken = TICK.replace("fire(settings[\"label\"])",
                          "fire(settings[\"label\"])\n"
                          "        raise RuntimeError('cable pulled')")
    fake.load(plugin_folder(tmp_path, broken))
    plugin = fake.instance("test.ticker")
    run, end = _run(fake, "Ticker box", 1.0)
    block = end["plugins"]["test.ticker"]
    assert block["fired"] == 1 and "cable pulled" in block["error"]
    assert "test.ticker" not in fake.faults, "said, never switched off"
    assert any("cable pulled" in s for s in fake.said), fake.said
    assert plugin.sources() == ["Ticker box"]


def test_the_window_draws_the_settings_and_tests(fake, tmp_path):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    fake.load(plugin_folder(tmp_path, TICK))
    plugin = fake.instance("test.ticker")
    panel = plugin.panel(None)
    assert set(panel.boxes) == {"every_s", "label"}
    assert panel.camera.isHidden(), "no picture camera without look()"
    panel.boxes["label"].setText("hello")
    panel.max_rate.setValue(5.0)
    panel.keep()
    assert plugin.values()["label"] == "hello"
    assert plugin.max_rate() == 5.0
    panel.test()
    assert plugin.testing_now()
    time.sleep(1.0)
    plugin.stop_test()                    # as its Stop test button does
    plugin.testing.join(20)
    app.processEvents()
    panel.poll()
    assert plugin.test_result is not None, "the test ended"
    assert "fire(s)" in panel.status.text(), panel.status.text()
    assert "hello" in panel.log.toPlainText()
    panel.reset()
    assert plugin.values()["label"] == "tick"
    panel.deleteLater()


def test_the_check_passes_the_example(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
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
    assert any("trigger-script contract" in w for w in passed)
    assert any("Triggered: snapshot run" in w for w in passed)


# -- rule 8: Typhon owns the camera (found by a real-model run) -----------
_PLAIN = '''"""Flag.

Fires on a flag.
"""
SETTINGS = {"n": 1}


def watch(settings, fire, stopping, report=print):
    while not stopping():
        pass
'''


@pytest.mark.parametrize("line, said", [
    ("from pypylon import pylon", "pypylon"),
    ("import pylon", "pylon"),
    ("import metavision_core.event_io", "metavision"),
    ("from harvesters.core import Harvester", "harvesters"),
    ("import cv2\ncap = cv2.VideoCapture(0)", "VideoCapture()"),
])
def test_a_script_that_drives_the_camera_breaks_the_contract(line, said):
    c = ts.read_trigger_contract(_PLAIN.replace('SETTINGS', line + "\nSETTINGS"))
    assert not c.ok
    assert any(f"drives the camera itself ({said}" in p for p in c.problems)


def test_a_camera_library_in_needs_breaks_the_contract_too():
    c = ts.read_trigger_contract(_PLAIN.replace(
        'SETTINGS', 'NEEDS = ["pyserial", "pypylon"]\nSETTINGS'))
    assert not c.ok and "(pypylon)" in c.problems[0]


def test_cv2_for_pictures_is_fine():
    c = ts.read_trigger_contract(_PLAIN.replace(
        'SETTINGS', 'import cv2\nNEEDS = ["opencv-python"]\nSETTINGS'))
    assert c.ok, c.problems


def test_a_look_that_never_fires_breaks_the_contract():
    stub = _PLAIN + '''

def look(picture, settings, report=print):
    """Not used."""
    return None
'''
    c = ts.read_trigger_contract(stub)
    assert not c.ok and any("look() never fires" in p for p in c.problems)
    real = _PLAIN + '''

def look(picture, settings, report=print):
    return picture.max() > 200
'''
    assert ts.read_trigger_contract(real).ok


def test_the_script_starts_at_once_on_a_pc_short_of_memory(tmp_path,
                                                            monkeypatch):
    """child_proc waits up to 60 s for memory headroom by default; a
    trigger source must not (a PC busy saving pictures would lose the
    run's first minute of triggers)."""
    from council_core import child_proc
    real = child_proc.wait_for_commit
    waits = []

    def short_of_memory(min_mb=None, max_wait=60.0, should_stop=None, **kw):
        waits.append(max_wait)
        return real(min_mb, max_wait, should_stop,
                    status=lambda: {"commit_free_mb": 0})
    monkeypatch.setattr(child_proc, "wait_for_commit", short_of_memory)
    c = contract_of(TICK)
    began = time.monotonic()
    result = ts.run_test(TICK.encode(), c, PY, c.defaults(), tmp_path / "w",
                         seconds=0.5)
    assert result.ok and result.fires, (result.error, result.lines)
    assert waits and max(waits) == 0.0, waits
    assert time.monotonic() - began < 15


# -- also found by the real-model runs: a forgotten import, NEEDS left out --
def test_a_name_used_but_never_imported_breaks_the_contract():
    """Granite's motion script called cv2.cvtColor for colour pictures but
    never imported cv2: the mono test pictures never reached that line."""
    text = _PLAIN + """

def look(picture, settings, report=print):
    if picture.ndim == 3:
        picture = cv2.cvtColor(picture, 6)
    return picture.max() > 200
"""
    c = ts.read_trigger_contract(text)
    assert "cv2 is used but never imported or defined" in c.problems
    fixed = text.replace("SETTINGS", "import cv2\nNEEDS = ['opencv-python']"
                         "\nSETTINGS", 1)
    assert ts.read_trigger_contract(fixed).ok


@pytest.mark.parametrize("imports, needs, ok", [
    ("import numpy as np", '["numpy"]', True),
    ("import numpy as np", "[]", False),
    ("import serial", '["pyserial"]', True),
    # "serial" is the import name; pip's "serial" is another package
    # (PR 109: an import name in NEEDS breaks the contract).
    ("import serial", '["serial"]', False),
    ("from PIL import Image", '["Pillow"]', True),
    ("import cv2", '["opencv-python-headless"]', True),
    ("import os, json, time", "[]", True),
    ("try:\n    import nidaqmx\nexcept ImportError:\n    nidaqmx = None",
     "[]", True),
])
def test_every_package_imported_is_in_needs(imports, needs, ok):
    text = _PLAIN.replace("SETTINGS", f"{imports}\nNEEDS = {needs}\nSETTINGS")
    c = ts.read_trigger_contract(text)
    assert c.ok is ok, c.problems
    if not ok and "numpy" in imports:
        assert "NEEDS does not list 'numpy'" in c.problems[0]
    elif not ok:
        assert "write its pip name 'pyserial'" in c.problems[0]


def test_a_camera_import_is_never_said_to_belong_in_needs():
    c = ts.read_trigger_contract(_PLAIN.replace(
        "SETTINGS", "from pypylon import pylon\nimport numpy\nSETTINGS"))
    assert not any("'pypylon'" in p for p in c.problems), c.problems
    assert "drives the camera itself" in c.problems[0]
    assert "NEEDS does not list 'numpy'" in c.problems[-1], \
        "the package problems come last"


def test_an_import_only_in_the_main_block_does_not_count():
    """Granite's second try imported cv2 only under __main__, which Typhon
    never runs; look() would fail on the first colour picture."""
    text = _PLAIN.replace("SETTINGS", "NEEDS = ['opencv-python']\nSETTINGS") + """

def look(picture, settings, report=print):
    if picture.ndim == 3:
        picture = cv2.cvtColor(picture, 6)
    return picture.max() > 200


if __name__ == "__main__":
    import cv2
    print(look(cv2.imread("x.png"), {}))
"""
    c = ts.read_trigger_contract(text)
    assert any(p.startswith("cv2 is only imported or defined in the if "
                            "__name__") for p in c.problems), c.problems
    moved = text.replace("    import cv2\n", "").replace(
        "NEEDS =", "import cv2\nNEEDS =", 1)
    assert ts.read_trigger_contract(moved).ok, \
        ts.read_trigger_contract(moved).problems
