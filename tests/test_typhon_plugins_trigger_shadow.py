"""
The shadow camera (council_core.trigger_shadow; Andy, 15 December 2026:
"we need the council to be able to reliably write the plugins"): the
user's original trigger script and the maker's conversion run side by side
on a pretend camera with a virtual clock, and the maker refuses a
conversion that does not do what the original does. The scripts are those
of tests/maker_bench/ (tools/maker_bench.py), with hand-written correct
conversions (reference.py) and the wrong ones a small model made.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from council_core import postprocess_maker as pm                 # noqa: E402
from council_core import trigger_shadow as sh                    # noqa: E402
from typhon_plugin_api import trigger_script as ts               # noqa: E402

pytest.importorskip("numpy")
BENCH = ROOT / "tests" / "maker_bench"
_SHADOWS: dict = {}


def text(name: str, file: str = "original.py") -> str:
    return (BENCH / name / file).read_text(encoding="utf-8")


def spec(name: str) -> dict:
    return json.loads((BENCH / name / "bench.json").read_text())


def shadow_of(name: str) -> sh.Shadow:
    if name not in _SHADOWS:
        _SHADOWS[name] = sh.shadow_original(text(name),
                                            serial=spec(name).get("serial"))
    return _SHADOWS[name]


def compare(name: str, converted: str) -> sh.Comparison:
    c = ts.read_trigger_contract(converted)
    assert c.ok, c.problems
    return sh.compare(shadow_of(name), converted, c.defaults())


# -- the original, measured ------------------------------------------------
def test_the_timer_original_is_measured_with_and_without_its_pause_file():
    s = shadow_of("basler_timer")
    assert s.comparable and s.basis == "trigger", s.why
    base = [round(e["t"]) for e in s.runs["default"].fires("trigger")]
    assert base == list(range(0, 20, 2)), "10 shots, every 2 s"
    paused = [round(e["t"]) for e in
              s.runs["file ace_shots/pause"].fires("trigger")]
    assert paused == [0, 2, 4, 6, 8, 20, 22, 24, 26, 28], \
        "shots skipped while the pause file is there, the count kept"
    said = sh.describe(s)
    assert "fires 10 time(s), at 0, 2, 4" in said
    assert "'ace_shots/pause' there from 10 s to 20 s" in said


def test_a_picture_script_is_judged_by_the_pictures_it_keeps():
    s = shadow_of("basler_motion")
    assert s.basis == "picture"
    assert [sc.variant for sc in s.scenarios] == ["mono8", "mono12", "color"]
    frames = [e["frame"] for e in s.runs["default"].fires("picture")]
    assert frames == [20, 70, 120, 170, 220, 270], \
        "the square every 50 pictures, past the holdoff"
    assert s.runs["12-bit"].fires("picture") == [], \
        "the original divides 12-bit pictures by 256: nothing changes enough"
    assert [sc.variant for sc in shadow_of("webcam_motion").scenarios] == \
        ["mono8", "color"], "a webcam never gives 12-bit pictures"


def test_a_serial_script_is_measured_on_the_users_sample():
    s = shadow_of("serial_go")
    times = [e["t"] for e in s.runs["default"].fires("trigger")]
    assert [round(t, 1) for t in times] == [1.0, 2.0, 5.0, 8.0, 12.0, 20.0],\
        "bounces (2.3, 5.1 s), noise and 'go' are not GO triggers"
    no_sample = sh.shadow_original(text("serial_go"))
    assert not no_sample.comparable and "sample" in no_sample.why


def test_a_flag_file_the_original_deletes_is_one_trigger():
    s = shadow_of("folder_flag")
    assert s.basis == "trigger"
    assert [round(e["t"], 1) for e in
            s.runs["file go.flag"].fires("trigger")] == [10.0]


@pytest.mark.parametrize("name", ["gpio_button", "daq_threshold",
                                  "modbus_coil"])
def test_hardware_with_no_stand_in_is_not_compared(name):
    s = sh.shadow_original(text(name))
    assert not s.comparable and "no stand-in" in s.why
    got = sh.compare(s, text("basler_timer", "reference.py"), {})
    assert got.ok and not got.compared


def test_an_original_the_stand_in_cannot_run_is_not_compared():
    s = sh.shadow_original(
        "from pypylon import pylon\n"
        "cam = pylon.InstantCamera(pylon.TlFactory.GetInstance()"
        ".CreateFirstDevice())\ncam.RegisterImageEventHandler(None, 0, 0)\n")
    assert not s.comparable and "NotFaked" in s.why


# -- conversions, right and wrong -----------------------------------------
@pytest.mark.parametrize("name", ["basler_timer", "basler_motion",
                                  "serial_go", "folder_flag",
                                  "webcam_motion"])
def test_a_right_conversion_does_what_the_original_does(name):
    got = compare(name, text(name, "reference.py"))
    assert got.ok and got.compared and got.distance == 0, got.text
    assert "does what the original does" in got.text


def test_a_timer_that_ignores_the_count_differs():
    """Granite 4.2 8B's timer (15 December): it never stopped at count."""
    wrong = text("basler_timer", "reference.py").replace(
        "while (count == 0 or taken < count) and not stopping():",
        "while not stopping():")
    got = compare("basler_timer", wrong)
    assert not got.ok and got.distance == 5, got.text
    assert "the original fires 10 time(s)" in got.text
    assert "the converted script fires 15 time(s)" in got.text
    assert "The first extra one is at 20.00 s" in got.text


def test_a_timer_that_bursts_after_a_pause_differs():
    """Granite's other miss: waiting out the pause, then catching up."""
    wrong = text("basler_timer", "reference.py").replace(
        '''        next_shot += interval
        if os.path.exists(pause):
            report("paused, skipping a shot")
            continue''',
        '''        if os.path.exists(pause):
            time.sleep(0.1)
            continue
        next_shot += interval''')
    got = compare("basler_timer", wrong)
    assert not got.ok, got.text
    assert "'ace_shots/pause' there from 10 s to 20 s" in got.text
    assert "default settings" not in got.text, \
        "only the pause scenario differs"


def test_a_picture_script_that_reads_12_bit_wrong_differs():
    wrong = text("basler_motion", "reference.py").replace(
        "        grey /= 256.0\n", "        grey /= 16.0\n")
    got = compare("basler_motion", wrong)
    assert not got.ok and "12-bit" in got.text, got.text
    assert "default settings" not in got.text


def test_a_conversion_that_fails_on_colour_pictures_says_so():
    wrong = text("basler_motion", "reference.py").replace(
        "cv2.COLOR_BGR2GRAY", "cv2.COLOR_GRAY2BGR")
    got = compare("basler_motion", wrong)
    assert not got.ok and "colour pictures" in got.text, got.text


def test_a_watch_that_ignores_stopping_is_said():
    wrong = text("folder_flag", "reference.py").replace(
        "while not stopping():", "while True:")
    got = compare("folder_flag", wrong)
    assert not got.ok and got.not_stopped
    assert "did not return within 1 s after stopping()" in got.text


def test_a_check_that_refuses_a_missing_folder_is_reported():
    with_check = text("basler_timer", "reference.py").replace(
        "def watch(", 'def check(settings):\n    import os\n    return "" '
        'if os.path.isdir("ace_shots") else "ace_shots is not a '
        'directory"\n\n\ndef watch(')
    got = compare("basler_timer", with_check)
    assert got.ok and got.check_refusal == "ace_shots is not a directory"
    c = ts.read_trigger_contract(with_check)
    problem, _ = pm.try_trigger(with_check, c, seconds=0.3,
                                shadow=shadow_of("basler_timer"))
    assert "check() refuses Start with the default settings" in problem


# -- the maker ------------------------------------------------------------
def test_settings_that_change_nothing_are_found():
    s = text("basler_timer", "reference.py")
    assert pm.unused_settings(s, ts.read_trigger_contract(s)) == []
    unused = s.replace('"delay": 0.0,', '"delay": 0.0, "exposure": 5000.0,'
                       ' "out": "ace_shots",').replace(
        '    pause = str(settings["pause_file"])\n',
        '    pause = str(settings["pause_file"])\n'
        '    exposure = settings["exposure"]\n')
    found = pm.unused_settings(unused, ts.read_trigger_contract(unused))
    assert [f.split("'")[1] for f in found] == ["exposure", "out"]
    loop = unused.replace("def watch(settings, fire, stopping, "
                          "report=print):\n",
                          "def watch(settings, fire, stopping, "
                          "report=print):\n    for k in settings:\n"
                          "        report(k)\n")
    assert pm.unused_settings(loop, ts.read_trigger_contract(loop)) == [], \
        "settings read by a loop: it cannot tell"


def test_try_trigger_puts_the_difference_and_unused_settings_together():
    wrong = text("basler_timer", "reference.py").replace(
        "while (count == 0 or taken < count) and not stopping():",
        "while not stopping():").replace(
        '"delay": 0.0,', '"delay": 0.0, "out": "ace_shots",')
    c = ts.read_trigger_contract(wrong)
    problem, said = pm.try_trigger(wrong, c, seconds=0.3,
                                   shadow=shadow_of("basler_timer"))
    assert isinstance(problem, pm.Mismatch) and problem.distance == 6
    assert problem.startswith("It does not do what the original does")
    assert "the setting 'out' changes nothing" in problem


class FakeModel:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.sent = []

    def __call__(self, messages, on_token=None, should_stop=None):
        self.sent.append([dict(m) for m in messages])
        reply = self.replies.pop(0) if self.replies else self.last
        self.last = reply
        return reply


def fenced(code):
    return f"```python\n{code}```\nDone.\n"


def test_the_first_request_says_what_the_original_does():
    ref = text("basler_timer", "reference.py")
    model = FakeModel(fenced(ref))
    target = sh.describe(shadow_of("basler_timer"))
    result = pm.convert(text("basler_timer"), model, kind=pm.TRIGGER,
                        tester=lambda code, c: pm.try_trigger(
                            code, c, seconds=0.3,
                            shadow=shadow_of("basler_timer"))[0],
                        target=target)
    assert result.ok and result.rounds == 1, result.problem
    first = model.sent[0][1]["content"]
    assert "What the original does, measured by running it" in first
    assert "fires 10 time(s), at 0, 2, 4" in first


def _versions(n):
    """n distinct scripts (a comment apart)."""
    base = text("basler_timer", "reference.py")
    return [fenced(base + f"\n# version {i}\n") for i in range(n)]


def test_rounds_go_on_to_five_while_the_difference_shrinks():
    distances = [8, 6, 4, 2]
    model = FakeModel(*_versions(5))

    def tester(code, c):
        return pm.Mismatch(f"differs by {distances[0]}",
                           distances.pop(0)) if distances else ""
    result = pm.convert(text("basler_timer"), model, kind=pm.TRIGGER,
                        tester=tester)
    assert result.ok and result.rounds == 5, (result.rounds, result.problem)
    assert all(len(m) <= 4 for m in model.sent), \
        "only the last attempt goes back: system, request, reply, fix"


def test_rounds_stop_at_three_when_the_difference_does_not_shrink():
    distances = [5, 5, 6, 4, 2]
    model = FakeModel(*_versions(6))

    def tester(code, c):
        d = distances.pop(0)
        return pm.Mismatch(f"differs by {d} ({len(distances)})", d)
    result = pm.convert(text("basler_timer"), model, kind=pm.TRIGGER,
                        tester=tester)
    assert result.rounds == 3 and not result.ok


def test_model_sizes_are_read_from_names():
    assert pm.model_size_b("granite4.2:8b") == 8
    assert pm.model_size_b("gpt-oss:20b") == 20
    assert pm.model_size_b("Phi-4-14B-Q4_K_M.gguf") == 14
    assert pm.model_size_b("Llama-3.2-3B-Instruct-Q5_K_M.gguf") == 3
    assert pm.model_size_b("mystery") is None


# -- the window -----------------------------------------------------------
@pytest.fixture
def qapp(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("COUNCIL_NO_DIALOGS", "1")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_the_window_will_not_make_a_plugin_that_differs(qapp, tmp_path):
    from council_qt.widgets.postprocess_maker import MakerActions, PluginMaker
    original = tmp_path / "timer.py"
    original.write_text(text("basler_timer"))
    checks = []

    def fake_check(folder):
        checks.append(folder)
        return pm.CheckResult(True, "OK: 0 failed")
    actions = MakerActions(tmp_path / "vault", FakeModel(),
                           plugins_folder=lambda: tmp_path / "plugins",
                           check=fake_check)
    window = PluginMaker(actions, script=str(original))
    assert window.serial_edit.isVisibleTo(window), "a trigger script"
    assert window.model_said.text().startswith("Coder model:")
    wrong = text("basler_timer", "reference.py").replace(
        "while (count == 0 or taken < count) and not stopping():",
        "while not stopping():")
    window.after.setPlainText(wrong)
    window.name_edit.setText("ace interval")
    window.make()
    window.wait(120)
    assert window.made is None and not checks
    assert window.status.text().startswith("Not made: it does not do what "
                                           "your script does"), \
        window.status.text()
    assert window.anyway_btn.isVisibleTo(window)
    assert "fires 15 time(s)" in window.log.toPlainText()
    window.make_anyway()
    window.wait(120)
    assert window.made is not None and checks
    kept = (window.made / pm.MADE_ANYWAY).read_text()
    assert "Make anyway" in kept and "fires 15 time(s)" in kept
    window.after.setPlainText(text("basler_timer", "reference.py"))
    assert not window.anyway_btn.isVisibleTo(window)
    window.name_edit.setText("ace interval right")
    window.make()
    window.wait(120)
    assert window.made is not None and window.made.name != "ace_interval"
    assert not (window.made / pm.MADE_ANYWAY).exists()
    window.deleteLater()


# -- the benchmark tool ------------------------------------------------------
def test_the_bench_passes_a_right_reply_and_keeps_every_reply(tmp_path):
    pytest.importorskip("serial")     # the copy NEEDS pyserial to be run
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import maker_bench
    finally:
        sys.path.remove(str(ROOT / "tools"))
    right = "```python\n" + text("serial_go", "reference.py") + "```"
    row = maker_bench.run_one(BENCH / "serial_go",
                              lambda messages, **kw: right, tmp_path,
                              say=lambda _line: None)
    assert row["verdict"] == "passed", row
    assert (tmp_path / "serial_go.py").is_file()
    kept = (tmp_path / "serial_go_replies.md").read_text(encoding="utf-8")
    assert kept.startswith("## Coder 1") and "def watch" in kept
    md = maker_bench.report([row], "test")
    assert "Passed 1 of 1" in md and "1 of 1." in md
    assert row["timeline"] == "right"


def test_a_right_serial_plugin_passes_the_check_with_no_port_here(tmp_path):
    """Its check() refuses COM3 on this PC, so the check skips the no-camera
    run (which could only fail opening the port) instead of failing it."""
    pytest.importorskip("serial")
    folder = pm.package(text("serial_go", "reference.py"), "serial go",
                        tmp_path)
    got = pm.check(folder)
    assert got.ok, got.output
    assert "SKIP  its script for 3 s" in got.output
    assert "refuses the default settings on this PC" in got.output


# -- a reply cut off before its closing fence ------------------------------
def test_a_reply_cut_off_in_its_main_block_keeps_the_code_before_it():
    """Granite 4.2 8B wrote a right look() for the motion script, then
    thought aloud in comments under __main__ until its reply ran out, so
    the closing ``` never came (bench run, 16 December 2026)."""
    right = text("basler_motion", "reference.py").split(
        'if __name__ == "__main__":')[0].rstrip()
    reply = ("Here it is:\n```python\n" + right +
             '\n\nif __name__ == "__main__":\n    import numpy as np\n'
             "    # We'll call look() on a few pictures and see whether\n"
             "    for k in range(3):\n        pic = np.zeros((240, 320), np.ui")
    code, why = pm.code_from_reply(reply)
    assert why == ""
    assert "def look" in code and "pic = np.zeros" not in code
    assert compare("basler_motion", code).ok


def test_a_reply_with_no_function_is_still_no_code():
    assert pm.code_from_reply("```python\nimport os\nx = (")[1] == \
        "the reply holds no ```python block"
    assert pm.code_from_reply("I cannot do that.")[1] == \
        "the reply holds no ```python block"


# -- NEEDS written as import names (Granite, webcam_motion, 16 Dec 2026) ----
def test_needs_written_as_an_import_name_is_a_contract_problem():
    script = text("webcam_motion", "reference.py")
    bad = script.replace('"opencv-python"', '"cv2"')
    assert bad != script
    problems = ts.read_trigger_contract(bad).problems
    assert any("NEEDS lists 'cv2'" in p and "'opencv-python'" in p
               for p in problems), problems
    assert ts.read_trigger_contract(script).ok


def test_any_opencv_build_meets_opencv_python():
    pytest.importorskip("cv2")
    from typhon_plugin_api import postprocess as pp
    missing, _said = pp.check_needs(sys.executable, ("opencv-python",),
                                    fresh=True)
    assert missing == []


def test_a_break_outside_a_loop_is_not_valid_python():
    """ast.parse accepts it; it failed only on the shadow camera (Granite,
    Basler timer, 16 Dec 2026)."""
    reply = "```python\ndef watch(settings, fire, stopping, report=print):\n" \
            "    break\n```"
    assert pm.code_from_reply(reply)[1] == \
        "the code in the reply is not valid Python"


def test_the_bench_says_not_tested_when_a_package_is_missing(tmp_path,
                                                             monkeypatch):
    """Windows CI has no pyserial: that is not the model's failure."""
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import maker_bench
    finally:
        sys.path.remove(str(ROOT / "tools"))
    from typhon_plugin_api import postprocess as pp
    real = pp.check_needs

    def no_pyserial(python, needs, fresh=False):
        missing, said = real(python, tuple(n for n in needs
                                           if n != "pyserial"), fresh)
        return missing + [n for n in needs if n == "pyserial"], said
    monkeypatch.setattr(pp, "check_needs", no_pyserial)
    right = "```python\n" + text("serial_go", "reference.py") + "```"
    row = maker_bench.run_one(BENCH / "serial_go",
                              lambda messages, **kw: right, tmp_path,
                              say=lambda _line: None)
    assert row["verdict"] in ("not tested", "not compared"), row
    assert "Passed 0 of 0" in maker_bench.report([row], "test")
