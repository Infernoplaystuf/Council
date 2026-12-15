"""
The Build tab's "Typhon plugin from script…" (council_core.postprocess_
maker, council_qt.widgets.postprocess_maker; Andy, 11 December 2026): a
user's script read, converted by the coder model when needed (a fake model
here), tested, packaged, checked and installed; the window offscreen.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from council_core import postprocess_maker as pm                 # noqa: E402
from typhon_plugin_api import postprocess as pp                  # noqa: E402

#: A script that does not follow the contract: Tk, a hard-coded constant.
BEFORE = '''import glob, sys
from pathlib import Path
import tkinter as tk
from tkinter import filedialog

THRESH = 40
SCALE = 2.5
folder = filedialog.askdirectory()
for f in sorted(glob.glob(folder + "/*.png")):
    print(f, Path(f).stat().st_size * SCALE)
'''

#: What a good model makes of it (standard library only, so it runs here).
AFTER = '''"""File sizes.

The size of every picture of a run.
"""
import sys
from pathlib import Path

NEEDS = []
INPUT = "frames"
SETTINGS = {"thresh": 40, "scale": 2.5}


def process(recording, output, settings, report=print):
    frames = getattr(recording, "frames", None)
    if frames is None:
        frames = sorted(Path(recording).glob("*.png"))
    with open(Path(output) / "sizes.csv", "w") as handle:
        for f in frames:
            handle.write(f"{Path(f).name},{Path(f).stat().st_size * settings['scale']}\\n")
    return {"pictures": len(frames)}


if __name__ == "__main__":
    process(sys.argv[1], sys.argv[2], {"thresh": 40, "scale": 2.5})
'''


class FakeModel:
    """The coder model: the given replies in turn, and what it was sent."""

    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)
        self.sent = []

    def __call__(self, messages, on_token=None, should_stop=None) -> str:
        self.sent.append([dict(m) for m in messages])
        reply = self.replies.pop(0) if self.replies else self.last
        self.last = reply
        if on_token is not None:
            for line in reply.splitlines(keepends=True):
                on_token(line)
        return reply


def fenced(code: str, note: str = "Moved the constants into SETTINGS.") -> str:
    return f"Here it is:\n```python\n{code}```\n{note}\n"


def run_it(code, contract):
    return pm.try_script(code, contract)[0]


# ======================================================================
# Converting
# ======================================================================
def test_a_script_that_follows_the_contract_needs_no_model():
    model = FakeModel()
    got = pm.convert(AFTER, model, tester=run_it)
    assert got.ok and not got.used_model and model.sent == []
    assert got.script == AFTER


def test_the_model_converts_and_its_script_is_run():
    model = FakeModel(fenced(AFTER))
    got = pm.convert(BEFORE, model, name="sizes.py", tester=run_it)
    assert got.ok, got.problem
    assert got.rounds == 1 and got.used_model
    assert got.notes == ["Here it is:\n\nMoved the constants into SETTINGS."]
    system, user = model.sent[0]
    assert system["role"] == "system" and "SETTINGS" in system["content"]
    assert "THRESH = 40" in user["content"] and "sizes.py" in user["content"]


def test_a_problem_goes_back_to_the_model():
    broken = AFTER.replace("def process(recording, output, settings, "
                           "report=print)", "def run(recording)")
    model = FakeModel(fenced(broken), fenced(AFTER))
    got = pm.convert(BEFORE, model, tester=run_it)
    assert got.ok and got.rounds == 2
    assert "no process" in model.sent[1][-1]["content"]


def test_the_same_problem_twice_stops_the_model():
    crashes = AFTER.replace("Path(f).name", "undefined_name")
    model = FakeModel(fenced(crashes), fenced(crashes), fenced(AFTER))
    got = pm.convert(BEFORE, model, tester=run_it)
    assert not got.ok and got.rounds == 2
    assert got.problem.startswith("The same problem came back")
    assert "undefined_name" in got.problem


def test_at_most_three_rounds():
    model = FakeModel("no code at all", fenced("x = ("), "still nothing")
    got = pm.convert(BEFORE, model, tester=run_it)
    assert not got.ok and got.rounds <= pm.MAX_ROUNDS


def test_a_new_script_from_a_description():
    model = FakeModel(fenced(AFTER))
    got = pm.convert("", model, description="the size of each picture",
                     tester=run_it)
    assert got.ok
    assert "the size of each picture" in model.sent[0][1]["content"]
    assert pm.convert("", model).problem == "give a script or a description"


def test_a_failing_model_is_said_not_raised():
    def broken(messages, on_token=None, should_stop=None):
        raise ConnectionError("no model is loaded")
    got = pm.convert(BEFORE, broken)
    assert not got.ok and "no model is loaded" in got.problem


def test_search_replace_edits_are_applied_too():
    reply = ("script.py\n```python\n<<<<<<< SEARCH\nTHRESH = 40\n=======\n"
             "THRESH = 41\n>>>>>>> REPLACE\n```\n")
    code, why = pm.code_from_reply(reply, BEFORE)
    assert why == "" and "THRESH = 41" in code and "SCALE = 2.5" in code


def test_the_longest_block_that_parses_is_taken():
    reply = "```python\nx = 1\n```\n```python\n" + AFTER + "```\n```python\nx = (\n```"
    code, why = pm.code_from_reply(reply)
    assert why == "" and code == AFTER


def test_where_each_setting_came_from():
    contract = pm.read(AFTER)
    found = dict(pm.settings_found(BEFORE, contract))
    assert found["thresh"] == "line 6: THRESH = 40"
    assert found["scale"] == "line 7: SCALE = 2.5"
    argparse_src = "p.add_argument('--min-area', type=float, default=3.0)\n"
    c2 = pm.read("SETTINGS = {'min_area': 3.0, 'other': 1}\n"
                 "def process(a, b, c): pass\n")
    found = dict(pm.settings_found(argparse_src, c2))
    assert found["min_area"].startswith("line 1: p.add_argument")
    assert found["other"] == "new"


# ======================================================================
# Packaging, checking, installing
# ======================================================================
def test_ids_follow_the_manifest_rules():
    from council_core import plugin_manifest as man
    for name in ("Smoke plume area", "3D melt pool!", "x", "Über café"):
        pid, short, output = pm.ids_for(name)
        assert man.ID_RE.match(pid) and "_" not in pid, pid
        assert man.SHORT_RE.match(short), short
        assert output


def test_a_package_is_a_plugin_folder_and_never_over_one(tmp_path):
    first = pm.package(AFTER, "File sizes", tmp_path)
    second = pm.package(AFTER, "File sizes", tmp_path)
    assert first.name == "file_sizes" and second.name == "file_sizes_2"
    manifest = json.loads((first / "plugin.json").read_text())
    assert manifest["id"] == "user.file.sizes" and manifest["api"] == "1.1"
    assert manifest["contributes"] == ["panel", "run_hooks"]
    assert manifest["network"] == "none"
    assert (first / "script.py").read_text() == AFTER
    assert "ScriptPlugin" in (first / "plugin.py").read_text()
    with pytest.raises(ValueError):
        pm.package(BEFORE, "x", tmp_path)


def test_a_made_plugin_passes_the_check(tmp_path):
    pytest.importorskip("PySide6")
    folder = pm.package(AFTER, "File sizes", tmp_path)
    got = pm.check(folder)
    assert got.ok, got.output[-3000:]
    assert "post-processing contract" in got.output
    assert not list(folder.rglob("__pycache__")), "nothing left behind"


def test_install_moves_an_installed_one_aside(tmp_path):
    folder = pm.package(AFTER, "File sizes", tmp_path / "made")
    plugins = tmp_path / "home" / "plugins"
    first = pm.install(folder, plugins)
    assert first.replaced is None
    (first.folder / "mine.txt").write_text("the user's own")
    second = pm.install(folder, plugins)
    assert second.replaced is not None and \
        second.replaced.parent.name == pm.REPLACED_DIR
    assert (second.replaced / "mine.txt").read_text() == "the user's own"
    assert not (second.folder / "mine.txt").exists()


def test_the_original_script_is_never_changed(tmp_path):
    original = tmp_path / "mine.py"
    original.write_text(BEFORE)
    before = original.stat().st_mtime_ns
    pm.convert(original.read_text(), FakeModel(fenced(AFTER)), tester=run_it)
    assert original.read_text() == BEFORE
    assert original.stat().st_mtime_ns == before


# ======================================================================
# The window
# ======================================================================
@pytest.fixture
def qapp(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("COUNCIL_NO_DIALOGS", "1")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def maker(tmp_path, model, script=""):
    from council_qt.widgets.postprocess_maker import MakerActions, PluginMaker
    opened = []
    checks = []

    def fake_check(folder):
        checks.append(folder)
        return pm.CheckResult(True, "OK: 0 failed")
    actions = MakerActions(tmp_path / "vault", model,
                           open_folder=opened.append,
                           plugins_folder=lambda: tmp_path / "home" / "plugins",
                           check=fake_check)
    return PluginMaker(actions, script=script), opened, checks


def test_the_window_converts_makes_and_installs(qapp, tmp_path):
    script = tmp_path / "sizes.py"
    script.write_text(BEFORE)
    window, opened, checks = maker(tmp_path, FakeModel(fenced(AFTER)),
                                   str(script))
    assert window.before.toPlainText() == BEFORE
    assert "does not follow" in window.status.text()
    assert window.convert_btn.isEnabled() and not window.make_btn.isEnabled()
    window.convert()
    window.wait()
    assert window.after.toPlainText() == AFTER
    assert "Converted in 1 round" in window.status.text()
    rows = [window.found.topLevelItem(i).text(3)
            for i in range(window.found.topLevelItemCount())]
    assert rows == ["line 6: THRESH = 40", "line 7: SCALE = 2.5"]
    assert window.make_btn.isEnabled() and not window.install_btn.isEnabled()
    window.name_edit.setText("File sizes")
    window.make()
    window.wait()
    assert window.made is not None and checks == [window.made]
    assert window.made.parent == tmp_path / "vault" / pm.VAULT_DIR
    assert opened == [window.made]
    assert window.install_btn.isEnabled()
    window.install()
    assert (tmp_path / "home" / "plugins" / "file_sizes" /
            "script.py").read_text() == AFTER
    assert "Review and approve" in window.status.text()
    window.deleteLater()


def test_a_script_already_in_shape_skips_the_model(qapp, tmp_path):
    script = tmp_path / "ok.py"
    script.write_text(AFTER)
    model = FakeModel()
    window, _o, _c = maker(tmp_path, model, str(script))
    assert "no model" in window.status.text()
    assert window.after.toPlainText() == AFTER
    assert window.name_edit.text() == "File sizes"
    window.test()
    window.wait()
    assert "It ran" in window.status.text()
    assert model.sent == []
    window.deleteLater()


def test_the_build_tab_opens_it_with_the_open_script(qapp, tmp_path):
    from council_qt.tabs.build import BuildActions, BuildTab
    folder = tmp_path / "proj"
    folder.mkdir()
    (folder / "mine.py").write_text(BEFORE)
    actions = BuildActions(vault_dir=tmp_path / "vault",
                           state_file=tmp_path / "state.json",
                           unsaved_dir=tmp_path / "unsaved",
                           chat=FakeModel(fenced(AFTER)))
    tab = BuildTab(None, actions)
    tab.open_folder(folder)
    tab.open_file(folder / "mine.py")
    assert tab.typhon_btn.text() == "Typhon plugin from script…"
    tab.on_typhon_plugin()
    assert tab.maker.script_edit.text() == str(folder / "mine.py")
    assert tab.maker.before.toPlainText() == BEFORE
    tab.maker.close()
    tab.deleteLater()


# ======================================================================
# Trigger scripts (15 December 2026: section 11.2 of the guide)
# ======================================================================
#: A script that triggers the camera itself from a file appearing (no
#: pyserial or camera here, so a file stands in for the outside signal).
TRIGGER_BEFORE = '''import os, time
from pypylon import pylon

cam = pylon.InstantCamera(pylon.TlFactory.GetInstance().CreateFirstDevice())
cam.Open()
WATCH = "C:/rig/go.flag"
while True:
    if os.path.exists(WATCH):
        os.remove(WATCH)
        cam.ExecuteSoftwareTrigger()
    time.sleep(0.02)
'''

TRIGGER_AFTER = '''"""Go flag trigger.

One trigger each time the go flag file appears.
"""
import os
import time
from pathlib import Path

SOURCE = "Go flag"
SETTINGS = {"flag": Path("C:/rig/go.flag"), "poll_ms": 20}


def watch(settings, fire, stopping, report=print):
    flag = str(settings["flag"])
    while not stopping():
        if os.path.exists(flag):
            fire("go")
        time.sleep(settings["poll_ms"] / 1000)


if __name__ == "__main__":
    watch({"flag": "C:/rig/go.flag", "poll_ms": 20},
          lambda note="": print("fire", note), lambda: False)
'''


def test_the_kind_of_a_script_is_guessed():
    assert pm.guess_kind(TRIGGER_BEFORE) == pm.TRIGGER
    assert pm.guess_kind(TRIGGER_AFTER) == pm.TRIGGER
    assert pm.guess_kind(BEFORE) == pm.POSTPROCESS
    assert pm.guess_kind(AFTER) == pm.POSTPROCESS
    assert pm.guess_kind("import serial\nserial.Serial('COM3')\n") == \
        pm.TRIGGER
    assert pm.read(TRIGGER_AFTER).ok, "a watch() script reads as a trigger"
    assert not pm.read(TRIGGER_AFTER, kind=pm.POSTPROCESS).ok


def test_the_model_converts_a_trigger_script_and_it_is_run():
    model = FakeModel(fenced(TRIGGER_AFTER))
    result = pm.convert(TRIGGER_BEFORE, model, kind=pm.TRIGGER,
                        tester=lambda code, c: pm.try_trigger(
                            code, c, seconds=0.5)[0])
    assert result.ok, result.problem
    assert result.contract.source == "Go flag"
    system = model.sent[0][0]["content"]
    assert "trigger script" in system and "fire()" in system
    assert "NEVER open, configure or trigger the camera" in system
    assert "Typhon trigger script" in model.sent[0][1]["content"]


def test_a_trigger_script_that_ignores_stop_goes_back_to_the_model():
    stubborn = TRIGGER_AFTER.replace("while not stopping():",
                                     "while True:")
    model = FakeModel(fenced(stubborn), fenced(TRIGGER_AFTER))
    result = pm.convert(TRIGGER_BEFORE, model, kind=pm.TRIGGER,
                        tester=lambda code, c: pm.try_trigger(
                            code, c, seconds=0.3)[0])
    assert result.ok and result.rounds == 2, result.problem
    assert "within 1 s after stopping()" in model.sent[1][-1]["content"]


def test_a_new_trigger_script_from_a_description():
    model = FakeModel(fenced(TRIGGER_AFTER))
    result = pm.convert("", model, kind=pm.TRIGGER,
                        description="fire when a flag file appears")
    assert result.ok
    assert "Write a NEW Typhon trigger script" in model.sent[0][1]["content"]


def test_try_trigger_says_what_fired(tmp_path):
    flagged = TRIGGER_AFTER.replace('Path("C:/rig/go.flag")',
                                    f'Path({str(tmp_path / "go")!r})')
    (tmp_path / "go").write_text("x")
    contract = pm.read(flagged)
    problem, said = pm.try_trigger(flagged, contract, seconds=0.5)
    assert problem == "" and "fire 1: go" in said and "Test:" in said
    (tmp_path / "go").unlink()
    problem, said = pm.try_trigger(flagged, contract, seconds=0.3)
    assert problem == "" and "fired nothing" in said


def test_a_trigger_package_is_a_source_plugin_that_passes_the_check(
        tmp_path):
    pytest.importorskip("PySide6")
    folder = pm.package(TRIGGER_AFTER, "Go flag", tmp_path,
                        local_network=True)
    manifest = json.loads((folder / "plugin.json").read_text())
    assert manifest["kind"] == "source" and manifest["api"] == "1.2"
    assert manifest["network"] == "camera-link"
    assert manifest["files"] == ["_goflag_fires.csv"]
    assert "TriggerScriptPlugin" in (folder / "plugin.py").read_text()
    got = pm.check(folder)
    assert got.ok, got.output[-3000:]
    assert "trigger-script contract" in got.output
    assert not list(folder.rglob("__pycache__")), "nothing left behind"


def test_the_window_makes_a_trigger_plugin(qapp, tmp_path):
    script = tmp_path / "go.py"
    script.write_text(TRIGGER_BEFORE)
    window, _opened, checks = maker(tmp_path, FakeModel(fenced(
        TRIGGER_AFTER)), str(script))
    assert window.kind() == pm.TRIGGER, "Auto tells it from the script"
    assert "trigger-source" in window.kind_said.text()
    assert window.local_box.isEnabled()
    window.convert()
    window.wait()
    assert window.after.toPlainText() == TRIGGER_AFTER
    assert window.kind_box.currentText() == "Trigger"
    rows = [window.found.topLevelItem(i).text(0)
            for i in range(window.found.topLevelItemCount())]
    assert rows == ["flag", "poll_ms"]
    window.test()
    window.wait(60)
    assert window.status.text().startswith("It ran"), window.status.text()
    window.name_edit.setText("Go flag")
    window.make()
    window.wait()
    assert checks and json.loads((window.made / "plugin.json").read_text())[
        "kind"] == "source"
    window.kind_box.setCurrentText("Post-processing")
    assert not window.make_btn.isEnabled(), \
        "a watch() script is no post-processing script"
    window.deleteLater()


# -- found by the first real-model run (Granite 4.2 8B, 15 December 2026) --
#: What a weak model made of a Basler timer script: it kept driving the
#: camera, listed pypylon in NEEDS and added a look() that never fires.
STILL_DRIVES_CAMERA = TRIGGER_AFTER.replace(
    "import os\n", "import os\nfrom pypylon import pylon\n").replace(
    'SOURCE = "Go flag"', 'NEEDS = ["pypylon"]\nSOURCE = "Go flag"') + '''

def look(picture, settings, report=print):
    return None
'''


def test_a_script_that_still_drives_the_camera_goes_back_to_the_model():
    model = FakeModel(fenced(STILL_DRIVES_CAMERA), fenced(TRIGGER_AFTER))
    ran = []
    result = pm.convert(TRIGGER_BEFORE, model, kind=pm.TRIGGER,
                        tester=lambda code, c: ran.append(code) or "")
    assert result.ok and result.rounds == 2, result.problem
    assert ran == [TRIGGER_AFTER], "the camera script was never run"
    told = model.sent[1][-1]["content"]
    assert "drives the camera itself (pypylon)" in told
    assert "look() never fires" in told


def test_missing_packages_stop_the_rounds_and_say_what_to_install():
    needs_pkg = TRIGGER_AFTER.replace(
        'SOURCE = "Go flag"',
        'NEEDS = ["surely_not_a_package_xyz"]\nSOURCE = "Go flag"')
    model = FakeModel(fenced(needs_pkg), fenced(TRIGGER_AFTER))
    result = pm.convert(TRIGGER_BEFORE, model, kind=pm.TRIGGER,
                        tester=lambda code, c: pm.try_trigger(
                            code, c, seconds=0.3)[0])
    assert result.rounds == 1, "a model round cannot install a package"
    assert result.untested and not result.ok
    assert result.problem.startswith(pm.NOT_TESTED)
    assert "pip install surely_not_a_package_xyz" in result.problem
    assert result.script == needs_pkg and result.contract.ok


def test_try_script_says_missing_packages_too():
    needs_pkg = AFTER.replace("NEEDS = []",
                              'NEEDS = ["surely_not_a_package_xyz"]')
    contract = pm.read(needs_pkg, kind=pm.POSTPROCESS)
    assert contract.ok, contract.problems
    problem, _said = pm.try_script(needs_pkg, contract)
    assert problem.startswith(pm.NOT_TESTED)


def test_the_window_says_when_the_check_did_not_run_the_script(qapp,
                                                                tmp_path):
    script = tmp_path / "go.py"
    script.write_text(TRIGGER_AFTER)
    window, _opened, _checks = maker(tmp_path, FakeModel(), str(script))
    window.actions.check = lambda folder: pm.CheckResult(
        True, "  PASS  its contract\n  SKIP  its script in a child process "
        "— pypylon not installed\nOK: 0 failed, 1 passed, 1 skipped")
    window.after.setPlainText(TRIGGER_AFTER)
    window.name_edit.setText("Go flag")
    window.make()
    window.wait()
    said = window.status.text()
    assert "passed the check, but some of it was not run here" in said
    assert "pypylon not installed" in said
    window.deleteLater()


def test_the_window_says_not_run_when_packages_are_missing(qapp, tmp_path):
    needs_pkg = TRIGGER_AFTER.replace(
        'SOURCE = "Go flag"',
        'NEEDS = ["surely_not_a_package_xyz"]\nSOURCE = "Go flag"')
    script = tmp_path / "go.py"
    script.write_text(TRIGGER_BEFORE)
    window, _opened, _checks = maker(tmp_path, FakeModel(fenced(needs_pkg)),
                                     str(script))
    window.convert()
    window.wait()
    said = window.status.text()
    assert said.startswith("Converted in 1 round(s), but not run:"), said
    assert "surely_not_a_package_xyz not installed" in said
    assert window.after.toPlainText() == needs_pkg
    window.deleteLater()
