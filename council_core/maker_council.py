"""
council_core.maker_council — a second model checks the maker's copy, as a
council would (Andy, 16 December 2026: "Don't leverage just one model have
another do a quick scan see if it finds anything and ask the other model
questions like a true council would").

The Build tab's "Typhon plugin from script…" (council_core.postprocess_maker)
has one model, the Coder, turn a user's script into a Typhon plugin, and
tests the copy (for a trigger script, on the shadow camera beside the
original). review() then hands the original and the copy to another model,
the Council's Skeptic (its own role in Models, so a different US model can
answer for it):

  1. The Skeptic reads both and answers in PROBLEM: / QUESTION: lines, or
     AGREE. When the test found a difference, it is told what, and asked
     which line of the copy causes it.
  2. The Coder answers each QUESTION, and for each PROBLEM either fixes the
     copy (the whole file again) or says why it is not one.
  3. A fix is tested as the first copy was. It is kept only when it passes,
     or, for a copy that was failing, when it fails less; else the copy
     stays as it was and the Skeptic is told.
  4. The Skeptic reads the answers and AGREEs or keeps what is still open.

At most `rounds` exchanges. The test (the shadow camera, the recording run)
stays the judge: what the Skeptic says never blocks Make on its own (a
small model also raises false alarms), but every concern still open is
shown, and written into the plugin as REVIEW.md. Never raises for a
model's fault.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from council_core import postprocess_maker as pm

Chat = Callable[..., str]
Tester = Callable[[str, Any], str]

#: Exchanges between the Skeptic and the Coder.
ROUNDS = 2
#: The longest original or copy put in a review request, in characters.
MAX_SCRIPT = 9000

SKEPTIC = "Skeptic"
NO_CHANGE = "It did not change the copy."
CODER = "Coder"

_WHAT = {
    pm.TRIGGER: (
        "The plugin decides WHEN Typhon takes a picture: watch(settings, "
        "fire, stopping) calls fire() for an outside signal; look(picture, "
        "settings) returns True for a live picture. Typhon owns the camera, "
        "so opening, configuring, triggering the camera and saving "
        "pictures are MEANT to be gone, and so are windows."),
    pm.POSTPROCESS: (
        "The plugin is process(recording, output, settings, report): it "
        "reads a finished recording folder and writes its results into "
        "output. Hard-coded paths and argparse options become SETTINGS; "
        "windows are MEANT to be gone (a shown plot becomes a saved PNG)."),
}

SYSTEM = '''You are the Skeptic on a council of local models. Another model,
the Coder, turned a user's Python script (the ORIGINAL) into a Typhon
plugin (the COPY). {what}

Check that the COPY decides and computes exactly as the ORIGINAL: the same
thresholds, counts, timings, units, scaling of pixel values (uint8 /
uint16), what it skips, what it writes, and the same default values.

These are MEANT to change and are never a PROBLEM: command-line options
(argparse, sys.argv), input() and hard-coded values becoming SETTINGS;
folders becoming the recording / output given to it; print() becoming
report(); windows, plots shown and the main() wrapper going away.

Answer ONLY with lines like these, at most 6:
PROBLEM: <what the copy does differently> (copy line N)
QUESTION: <one question for the Coder>
or the single word AGREE when you find nothing wrong. Name only real
differences you can point to. Do not write code.'''


@dataclass
class Turn:
    who: str          # SKEPTIC or CODER
    text: str


@dataclass
class Review:
    """What the council said, and the copy it left."""
    script: str
    contract: Any = None
    problem: str = ""                 # the test's answer for `script`
    turns: List[Turn] = field(default_factory=list)
    open: List[str] = field(default_factory=list)   # PROBLEM lines left
    agreed: bool = False
    changed: bool = False             # the Coder's fix was kept
    note: str = ""                    # why the review ended early

    def markdown(self) -> str:
        """The discussion, for REVIEW.md and the window's log."""
        lines = ["# Second opinion", ""]
        if self.agreed:
            lines.append("The Skeptic agreed with the copy.")
        elif self.open:
            lines.append("Still open when the review ended:")
            lines += [f"- {p}" for p in self.open]
        if self.note:
            lines.append(self.note)
        if self.changed:
            lines.append("The Coder changed the copy during the review, "
                         "and the change passed the test.")
        lines.append("")
        for turn in self.turns:
            lines += [f"## {turn.who}", "", turn.text.strip(), ""]
        return "\n".join(lines).rstrip() + "\n"


def parse(reply: str) -> Tuple[bool, List[str], List[str]]:
    """(AGREE?, PROBLEM lines, QUESTION lines) of a Skeptic's reply.
    Bullets, numbers and bold are allowed in front of each word."""
    problems: List[str] = []
    questions: List[str] = []
    agree = False
    for raw in str(reply or "").splitlines():
        line = re.sub(r"^[\s>*\-•\d.)#]*", "", raw).replace("**", "").strip()
        head, _, rest = line.partition(":")
        word = head.strip().upper()
        if word == "PROBLEM" and not _nothing(rest):
            problems.append(rest.strip())
        elif word == "QUESTION" and not _nothing(rest):
            questions.append(rest.strip())
        elif word in ("PROBLEM", "QUESTION"):
            agree = True        # "PROBLEM: None": nothing found
        elif re.fullmatch(r"AGREE[.!]?", line.strip().upper()):
            agree = True
    return agree and not problems, problems, questions


def _nothing(text: str) -> bool:
    """A PROBLEM or QUESTION line that says there is none."""
    return re.fullmatch(r"\s*(none|nothing|n/?a|no( problems?| questions?)?"
                        r"|-+)?[\s.!]*(found)?[\s.!]*", text, re.I) is not None


def _numbered(code: str) -> str:
    code = code if len(code) <= MAX_SCRIPT else code[:MAX_SCRIPT] + \
        "\n# ... (cut here)"
    return "\n".join(f"{i:3d}  {line}"
                     for i, line in enumerate(code.splitlines(), 1))


def _short(text: str, limit: int = 1500) -> str:
    text = str(text or "").strip()
    return text if len(text) <= limit else text[:limit] + " …"


def first_request(original: str, copy: str, problem: str,
                  measured: str = "") -> str:
    """The Skeptic's first look: both scripts, and what the test found."""
    parts = ["ORIGINAL:", "```", _numbered(original), "```", "",
             "COPY (line numbers in front):", "```", _numbered(copy), "```"]
    if problem:
        parts += ["", "The test found this difference, which the Coder "
                  "could not fix:", _short(problem),
                  "Say which line of the COPY causes it and how the "
                  "ORIGINAL does it (a PROBLEM line)."]
    elif measured:
        parts += ["", "Measured by running both: " + _short(measured, 600)]
    return "\n".join(parts)


def coder_request(original: str, copy: str, problems: List[str],
                  questions: List[str]) -> str:
    """What the Coder is asked after the Skeptic spoke."""
    said = [f"PROBLEM: {p}" for p in problems] + \
        [f"QUESTION: {q}" for q in questions]
    return "\n".join([
        "Your copy of the user's script:", "```python", copy.rstrip(), "```",
        "", "The original:", "```python", original.rstrip()[:MAX_SCRIPT],
        "```", "",
        "The Skeptic, another model on the council, reviewed your copy:",
        *said, "",
        "Answer each QUESTION in one line starting ANSWER:. For each "
        "PROBLEM: when it is right, fix it and give the WHOLE corrected "
        "file in ONE ```python block; when it is wrong, say why in one "
        "line starting NO:. Write nothing else."])


def skeptic_again(answer: str, outcome: str, copy: str) -> str:
    """The Skeptic's next look, after the Coder answered."""
    return "\n".join([
        "The Coder answered:", _short(answer, 1200) or "(nothing)", "",
        outcome, "", "The COPY now:", "```", _numbered(copy), "```", "",
        "Reply AGREE, or only the PROBLEM lines that are still open."])


def _prose(reply: str) -> str:
    return pm._FENCE.sub("[the whole file]", str(reply or "")).strip()


def review(original: str, script: str, kind: str, coder: Chat,
           skeptic: Chat, *, tester: Optional[Tester] = None,
           problem: str = "", measured: str = "",
           rounds: int = ROUNDS,
           say: Optional[Callable[[str], None]] = None,
           should_stop: Optional[Callable[[], bool]] = None) -> Review:
    """The Skeptic's review of `script` (the Coder's copy of `original`),
    with `problem` the test's answer for it ('' when it passed) and
    `measured` what the test saw. A fix the Coder makes is run through
    `tester` and kept only when it is better."""
    say = say or (lambda _t: None)
    stop = should_stop or (lambda: False)
    result = Review(script=script, contract=pm.read(script, kind=kind),
                    problem=problem)
    if not script.strip() or not original.strip():
        result.note = "Nothing to review: no original or no copy."
        return result
    talk: List[Dict[str, str]] = [
        {"role": "system", "content": SYSTEM.format(
            what=_WHAT.get(kind, _WHAT[pm.POSTPROCESS]))},
        {"role": "user", "content": first_request(original, script, problem,
                                                  measured)}]
    for exchange in range(1, rounds + 1):
        if stop():
            result.note = "Stopped."
            return result
        say(f"Asking the Skeptic (a second model) to check the copy "
            f"({exchange} of {rounds})…")
        try:
            heard = str(skeptic(talk) or "")
        except Exception as exc:                          # noqa: BLE001
            result.note = f"The Skeptic could not be asked: {exc}"
            return result
        result.turns.append(Turn(SKEPTIC, heard))
        agree, problems, questions = parse(heard)
        say(f"Skeptic: {heard.strip()}")
        if agree:
            result.agreed, result.open = True, []
            return result
        if not problems and not questions:
            result.note = ("The Skeptic's answer held no PROBLEM, QUESTION "
                           "or AGREE line.")
            return result
        result.open = problems
        if stop():
            result.note = "Stopped."
            return result
        say("Asking the Coder to answer the Skeptic…")
        asked = [{"role": "system", "content": pm.system_prompt(kind)},
                 {"role": "user", "content": coder_request(
                     original, result.script, problems, questions)}]
        try:
            answer = str(coder(asked) or "")
        except Exception as exc:                          # noqa: BLE001
            result.note = f"The Coder could not be asked: {exc}"
            return result
        result.turns.append(Turn(CODER, _prose(answer)))
        say(f"Coder: {_prose(answer)}")
        outcome, refused = _try_fix(result, answer, kind, tester, say)
        if refused and not stop():
            # Its change was refused: once more, told why (a fix that
            # forgot an import is still a fix worth having).
            say("Asking the Coder to repair its change…")
            try:
                again = str(coder(asked + [
                    {"role": "assistant", "content": answer},
                    {"role": "user", "content": pm.fix_request(refused)}])
                    or "")
            except Exception as exc:                      # noqa: BLE001
                result.note = f"The Coder could not be asked: {exc}"
                return result
            result.turns.append(Turn(CODER, _prose(again)))
            second, _refused = _try_fix(result, again, kind, tester, say)
            if second != NO_CHANGE:
                outcome = second
        if exchange == rounds:
            break
        talk = talk[:1] + [{"role": "user", "content": skeptic_again(
            _prose(answer), outcome, result.script)}]
    return result


def _try_fix(result: Review, answer: str, kind: str,
             tester: Optional[Tester], say: Callable[[str], None]
             ) -> Tuple[str, str]:
    """Run the Coder's fix, if it gave one, and keep it when it is better.
    (What happened, in words for the Skeptic; why the change was refused,
    for the Coder, or '' when it was kept or there was none.)"""
    code, why = pm.code_from_reply(answer, result.script)
    if not code or code.strip() == result.script.strip():
        return NO_CHANGE, ""
    contract = pm.read(code, kind=kind)
    if why or not contract.ok:
        reason = why or "It does not follow the contract:\n- " + \
            "\n- ".join(contract.problems)
        say(f"The Coder's change was not kept: {reason}")
        return (f"It changed the copy, but the change was refused: "
                f"{reason}", reason)
    if tester is None:
        result.script, result.contract, result.changed = code, contract, True
        return "It changed the copy (not tested).", ""
    say("Testing the Coder's change…")
    got = tester(code, contract)
    before = result.problem
    better = not got or (
        before and getattr(got, "distance", None) is not None and
        getattr(before, "distance", None) is not None and
        got.distance < before.distance)
    if better:
        result.script, result.contract, result.problem = code, contract, got
        result.changed = True
        return ("It changed the copy, and the change passed the test." if
                not got else "It changed the copy; the test still finds: " +
                _short(got, 600)), ""
    say(f"The Coder's change was not kept: the test found {_short(got, 300)}")
    return ("It changed the copy, but the change failed the test, so the "
            "copy was not changed: " + _short(got, 600)), str(got)


def role_chat(role: str) -> Chat:
    """The Council's local model for `role` (Models tab; the main model when
    none is set), as the maker's chat."""
    def chat(messages, on_token=None, should_stop=None) -> str:
        import council_engine
        from council_core import token_budget
        return council_engine.local_chat(
            messages, role=role, temperature=0.2,
            num_predict=token_budget.reply("long", 1500), timeout=600,
            token_callback=on_token, should_stop=should_stop)
    return chat


def role_model(role: str) -> str:
    """The model set for `role` in Models ('' when unknown)."""
    import os
    try:
        from council_core import model_slots
        cfg = model_slots.current()
        slot = cfg.slots.get(model_slots.slot_for_role(role))
        path = str(getattr(slot, "path", "") or "") if slot else ""
    except Exception:                                     # noqa: BLE001
        path = ""
    return path or os.environ.get("COUNCIL_GGUF_PATH", "")


def same_model(role_a: str = "coder", role_b: str = "skeptic") -> bool:
    """Whether two roles answer from the same model (the review is then a
    second look by the same model, not a second opinion)."""
    return role_model(role_a) == role_model(role_b)
