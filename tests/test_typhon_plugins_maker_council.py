"""
A second model checks the maker's copy (council_core.maker_council; Andy,
16 December 2026: "Don't leverage just one model have another do a quick
scan see if it finds anything and ask the other model questions like a true
council would"). The models are scripted here; the copies are real: the
Basler motion copy Granite 4.2 8B made, which reads 12-bit pictures wrong
(tests/maker_bench/basler_motion/granite_12bit_wrong.py), and the
hand-written right one.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from council_core import maker_council as mc                     # noqa: E402
from council_core import postprocess_maker as pm                 # noqa: E402

pytest.importorskip("numpy")
MOTION = ROOT / "tests" / "maker_bench" / "basler_motion"
_SHADOW: dict = {}


def text(file: str) -> str:
    return (MOTION / file).read_text(encoding="utf-8")


def shadow_test(code: str, contract) -> str:
    from council_core import trigger_shadow
    if "s" not in _SHADOW:
        _SHADOW["s"] = trigger_shadow.shadow_original(text("original.py"))
    return pm.try_trigger(code, contract, shadow=_SHADOW["s"])[0]


class Scripted:
    """A chat that answers from a list, and keeps what it was asked."""

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.asked: list = []

    def __call__(self, messages, on_token=None, should_stop=None) -> str:
        self.asked.append(messages)
        return self.answers.pop(0) if self.answers else "AGREE"


# -- reading the Skeptic -----------------------------------------------------
def test_the_skeptics_lines_are_read_however_they_are_dressed():
    agree, problems, questions = mc.parse(
        "1. **PROBLEM:** grey.dtype is checked after astype (copy line 62)\n"
        "- QUESTION: why is holdoff compared in frames?\n"
        "Some chatter.\n")
    assert not agree
    assert problems == ["grey.dtype is checked after astype (copy line 62)"]
    assert questions == ["why is holdoff compared in frames?"]
    assert mc.parse("AGREE")[0] and mc.parse("**AGREE.**")[0]
    assert not mc.parse("AGREE\nPROBLEM: but this")[0], \
        "a PROBLEM beside AGREE is not agreement"


# -- the review ----------------------------------------------------------------
def test_a_skeptic_finds_the_12_bit_bug_and_the_coders_fix_is_kept():
    wrong = text("granite_12bit_wrong.py")
    problem = shadow_test(wrong, pm.read(wrong, kind=pm.TRIGGER))
    assert problem, "the shadow camera catches Granite's copy"
    skeptic = Scripted(
        "PROBLEM: grey.dtype is uint16 is checked after astype(float32), "
        "so 12-bit pictures are never divided by 256 (copy line 62)",
        "AGREE")
    coder = Scripted("ANSWER: right, the original checks frame.dtype.\n"
                     "```python\n" + text("reference.py") + "```")
    got = mc.review(text("original.py"), wrong, pm.TRIGGER, coder, skeptic,
                    tester=shadow_test, problem=problem)
    assert got.changed and got.agreed and not got.problem and not got.open
    assert got.script.strip() == text("reference.py").strip()
    first = skeptic.asked[0][1]["content"]
    assert "The test found this difference" in first and "12-bit" in first
    assert " 62  " in first, "the copy is shown with line numbers"
    assert "PROBLEM: grey.dtype" in coder.asked[0][1]["content"]
    again = skeptic.asked[1][1]["content"]
    assert "passed the test" in again
    md = got.markdown()
    assert "The Skeptic agreed" in md and "## Coder" in md


def test_a_fix_that_breaks_the_copy_is_not_kept():
    right = text("reference.py")
    broken = right.replace('"threshold": 25', '"threshold": 5')
    assert broken != right
    skeptic = Scripted("PROBLEM: the threshold looks too high (copy line 9)",
                       "PROBLEM: the threshold looks too high")
    coder = Scripted("```python\n" + broken + "```")
    got = mc.review(text("original.py"), right, pm.TRIGGER, coder, skeptic,
                    tester=shadow_test, rounds=2)
    assert not got.changed and got.script == right and not got.problem
    assert got.open == ["the threshold looks too high"]
    assert "failed the test, so the copy was not changed" in \
        skeptic.asked[1][1]["content"]


def test_the_coder_may_disagree_and_the_copy_stays():
    right = text("reference.py")
    skeptic = Scripted("QUESTION: why is there no imwrite?", "AGREE")
    coder = Scripted("ANSWER: Typhon saves the pictures, so it was dropped.")
    got = mc.review(text("original.py"), right, pm.TRIGGER, coder, skeptic,
                    tester=shadow_test)
    assert got.agreed and not got.changed and got.script == right
    assert "It did not change the copy." in skeptic.asked[1][1]["content"]


def test_an_answer_with_no_verdict_ends_the_review_and_says_so():
    right = text("reference.py")
    got = mc.review(text("original.py"), right, pm.TRIGGER,
                    Scripted(), Scripted("Looks fine to me overall."),
                    tester=shadow_test)
    assert not got.agreed and "held no PROBLEM" in got.note


def test_a_skeptic_that_cannot_be_asked_is_not_a_crash():
    def down(messages, **kw):
        raise ConnectionError("no Ollama server")
    got = mc.review(text("original.py"), text("reference.py"), pm.TRIGGER,
                    Scripted(), down)
    assert "could not be asked" in got.note and not got.agreed


# -- the window ----------------------------------------------------------------
@pytest.fixture
def qapp(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("COUNCIL_NO_DIALOGS", "1")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_the_window_has_the_skeptic_fix_the_coders_copy(qapp, tmp_path):
    """The Coder's copy fails on 12-bit pictures in all its rounds; the
    Skeptic points at the line, the Coder fixes it, the fix passes, and the
    plugin is made with the discussion in REVIEW.md."""
    from council_qt.widgets.postprocess_maker import MakerActions, PluginMaker
    original = tmp_path / "motion.py"
    original.write_text(text("original.py"))
    wrong = "```python\n" + text("granite_12bit_wrong.py") + "```"
    coder = Scripted(wrong, wrong,
                     "```python\n" + text("reference.py") + "```")
    skeptic = Scripted("PROBLEM: the dtype is checked after astype (copy "
                       "line 62)", "AGREE")
    actions = MakerActions(
        tmp_path / "vault", coder, skeptic=skeptic,
        plugins_folder=lambda: tmp_path / "plugins",
        check=lambda folder: pm.CheckResult(True, "OK: 0 failed"))
    window = PluginMaker(actions, script=str(original))
    assert window.review_box.isChecked()
    window.convert()
    window.wait(300)
    assert window.after.toPlainText().strip() == text("reference.py").strip()
    assert "The Skeptic agreed" in window.status.text(), window.status.text()
    assert "Skeptic: PROBLEM: the dtype" in window.log.toPlainText()
    window.name_edit.setText("ace motion")
    window.make()
    window.wait(120)
    assert window.made is not None, window.status.text()
    review = (window.made / "REVIEW.md").read_text(encoding="utf-8")
    assert "The Skeptic agreed" in review and "## Coder" in review
    window.deleteLater()


def test_with_no_skeptic_there_is_no_second_opinion(qapp, tmp_path):
    from council_qt.widgets.postprocess_maker import MakerActions, PluginMaker
    window = PluginMaker(MakerActions(tmp_path / "vault", Scripted()))
    assert not window.review_box.isVisibleTo(window)
    assert not window.review_box.isChecked()
    window.deleteLater()


# -- the benchmark: post-processing scripts and the Skeptic -------------------
BENCH = ROOT / "tests" / "maker_bench"


def bench():
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import maker_bench
    finally:
        sys.path.remove(str(ROOT / "tools"))
    return maker_bench


@pytest.mark.parametrize("name", ["pp_brightness", "pp_bright_pixels",
                                  "pp_track_bar"])
def test_a_right_post_processing_copy_writes_what_the_original_writes(
        name, tmp_path):
    if name == "pp_track_bar":
        pytest.importorskip("cv2")
    pytest.importorskip("PIL")
    right = "```python\n" + (BENCH / name / "reference.py").read_text() + "```"
    row = bench().run_one(BENCH / name, Scripted(right), tmp_path,
                          say=lambda _t: None)
    assert row["verdict"] == "passed" and row["timeline"] == "right", row
    assert row["kind"] == "postprocess"


def test_a_copy_that_rounds_differently_is_caught_and_the_model_told(tmp_path):
    pytest.importorskip("PIL")
    right = (BENCH / "pp_bright_pixels" / "reference.py").read_text()
    wrong = right.replace('f"{pc:.2f}"', 'f"{pc:.1f}"')
    assert wrong != right
    coder = Scripted("```python\n" + wrong + "```", "```python\n" + wrong +
                     "```")
    row = bench().run_one(BENCH / "pp_bright_pixels", coder, tmp_path,
                          say=lambda _t: None)
    assert row["verdict"] == "failed" and row["timeline"] == "wrong", row
    first = coder.asked[0][1]["content"]
    assert "bright_pixels.csv: 12 row(s)" in first, \
        "the original's output is in the first request"
    fix = coder.asked[1][-1]["content"]
    assert "row(s) differ" in fix and "9.38" in fix


def test_the_bench_skeptic_leads_to_a_kept_fix(tmp_path):
    pytest.importorskip("PIL")
    right = (BENCH / "pp_bright_pixels" / "reference.py").read_text()
    wrong = right.replace('f"{pc:.2f}"', 'f"{pc:.1f}"')
    # Two rounds: the same difference twice stops the Coder's own rounds.
    coder = Scripted(*(["```python\n" + wrong + "```"] * 2 +
                       ["ANSWER: yes.\n```python\n" + right + "```"]))
    skeptic = Scripted("PROBLEM: percent is written with 1 decimal, the "
                       "original writes 2 (copy line 31)", "AGREE")
    row = bench().run_one(BENCH / "pp_bright_pixels", coder, tmp_path,
                          say=lambda _t: None, reviewer=skeptic)
    assert row["before_review"] == "failed" and row["verdict"] == "passed"
    assert row["review"]["changed"] and row["review"]["agreed"]
    md = bench().report([row], "coder", "skeptic")
    assert "Before the Skeptic's review: 0 of 1" in md and "fixed it" in md
    assert (tmp_path / "pp_bright_pixels_review.md").is_file()


def test_a_problem_line_that_says_none_is_agreement():
    """Phi-4 Mini answered "PROBLEM: None" (bench, 16 Dec 2026)."""
    assert mc.parse("PROBLEM: None")[0]
    assert mc.parse("PROBLEM: none found.\nQUESTION: N/A")[0]
    assert not mc.parse("PROBLEM: None of the frames are skipped")[0]


def test_the_skeptic_is_told_what_is_meant_to_change():
    assert "argparse" in mc.SYSTEM and "never a PROBLEM" in mc.SYSTEM


def test_a_refused_fix_goes_back_to_the_coder_once_with_the_reason():
    """Granite's fix for the bright-pixels copy forgot to import Image, and
    was refused twice without being told why (bench, 16 Dec 2026)."""
    right = text("reference.py")
    wrong = text("granite_12bit_wrong.py")
    problem = shadow_test(wrong, pm.read(wrong, kind=pm.TRIGGER))
    no_import = right.replace("import numpy as np\n", "")
    assert no_import != right
    coder = Scripted("```python\n" + no_import + "```",
                     "```python\n" + right + "```")
    skeptic = Scripted("PROBLEM: the dtype is checked after astype", "AGREE")
    got = mc.review(text("original.py"), wrong, pm.TRIGGER, coder, skeptic,
                    tester=shadow_test, problem=problem)
    assert got.changed and got.agreed and not got.problem
    repair = coder.asked[1][-1]["content"]
    assert "np is used but never imported" in repair, repair
