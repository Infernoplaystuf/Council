"""
tools/maker_bench.py — how reliably does the Council turn plain Python
scripts into Typhon plugins? (Andy, 15 and 16 December 2026.)

Runs the Build tab's maker (council_core.postprocess_maker.convert) on every
script of tests/maker_bench/ and reports, per script: passed (made, and it
does what the original does), failed (and why), or not compared (hardware
with no stand-in yet: made or not is still said). What "does what the
original does" means:

  * a trigger script: it fires when the original triggers, on the shadow
    camera (council_core.trigger_shadow);
  * a post-processing script (bench.json "kind": "postprocess"): run on the
    same recording, it writes the CSV rows and pictures the original writes
    (council_core.postprocess_compare).

With --reviewer, a second model (the Council's Skeptic) then checks each
copy and asks the coder model questions, as in the maker window
(council_core.maker_council); a fix it leads to is kept only when it tests
better, and the report says what it found.

    python tools/maker_bench.py                       # the Coder model set
    python tools/maker_bench.py --model ollama:gpt-oss:20b
    python tools/maker_bench.py --model ollama:granite4.2:8b \\
        --reviewer ollama:phi4-mini
    python tools/maker_bench.py --only basler_timer pp_track_bar
    python tools/maker_bench.py --out C:\\bench\\gpt-oss

Writes report.md and report.json, and each script's conversion, the
model's replies and the review, into --out (default: a new folder under the
system's temporary folder). Nothing else is written; the models used must
be US-made (CLAUDE.md).
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BENCH = ROOT / "tests" / "maker_bench"


def chat_for(model: str, role: str = "coder") -> Callable[..., str]:
    """The Council's chat for `role` (the coder model), or `model`
    ("ollama:<name>") in its place."""
    import council_engine
    from council_core import token_budget

    def chat(messages, on_token=None, should_stop=None) -> str:
        return council_engine.local_chat(
            messages, role=role, temperature=0.2,
            num_predict=token_budget.reply("long", 1500), timeout=600,
            model=model or None, token_callback=on_token,
            should_stop=should_stop)
    return chat


def scripts(only: Optional[List[str]] = None) -> List[Path]:
    found = sorted(p for p in BENCH.iterdir()
                   if p.is_dir() and (p / "original.py").is_file())
    if only:
        found = [p for p in found if p.name in only]
    return found


def _kept(chat: Callable[..., str], replies: List[str]
          ) -> Callable[..., str]:
    def kept(messages, **kw) -> str:
        text = chat(messages, **kw)
        replies.append(text or "")
        return text
    return kept


def _trigger_setup(source: str, spec: Dict[str, Any], work: Path
                   ) -> Tuple[Any, str, str, Callable, Callable]:
    """(comparable?, why not, target, tester, final check) for a trigger
    script: the shadow camera."""
    from council_core import postprocess_maker as pm
    from council_core import trigger_shadow
    from typhon_plugin_api import trigger_script as ts
    shadow = trigger_shadow.shadow_original(source, serial=spec.get("serial"))

    def tester(code: str, contract: Any) -> str:
        return pm.try_trigger(
            code, contract,
            shadow=shadow if shadow.comparable else None)[0]

    def right(code: str) -> str:
        contract = ts.read_trigger_contract(code)
        if not (shadow.comparable and contract.ok):
            return ""
        got = trigger_shadow.compare(shadow, code, contract.defaults())
        return "right" if got.ok else "wrong"
    return (shadow.comparable, shadow.why, trigger_shadow.describe(shadow),
            tester, right)


def _postprocess_setup(source: str, spec: Dict[str, Any], work: Path
                       ) -> Tuple[Any, str, str, Callable, Callable]:
    """The same for a post-processing script: both run on one recording."""
    from council_core import postprocess_compare as pc
    from council_core import postprocess_maker as pm
    recording = pc.sample_recording(work / "recording")
    original = pc.run_original(source, spec, recording, work / "original")
    if not original.ok:
        return (False, f"the original did not run here: "
                f"{original.printed[-300:]}", "", None, lambda _c: "")
    runs = [0]

    def run_copy(code: str, contract: Any) -> Tuple[str, Any]:
        runs[0] += 1
        out = work / f"copy_{runs[0]}"
        problem, _said = pm.try_script(code, contract, recording=recording,
                                       keep_output=out)
        if problem:
            return problem, None
        return "", pc.compare(original.output, out)

    def tester(code: str, contract: Any) -> str:
        problem, got = run_copy(code, contract)
        if problem:
            return problem
        return "" if got.ok else pm.Mismatch(got.text, got.distance)

    def right(code: str) -> str:
        contract = pm.read(code, kind=pm.POSTPROCESS)
        if not contract.ok:
            return ""
        problem, got = run_copy(code, contract)
        return "" if problem else ("right" if got.ok else "wrong")
    return (True, "", pc.describe_output(original.output), tester, right)


def run_one(folder: Path, chat: Callable[..., str], out: Path,
            say: Callable[[str], None] = print,
            reviewer: Optional[Callable[..., str]] = None) -> Dict[str, Any]:
    from council_core import maker_council as mc
    from council_core import postprocess_maker as pm
    spec = json.loads((folder / "bench.json").read_text(encoding="utf-8")) \
        if (folder / "bench.json").is_file() else {}
    kind = pm.POSTPROCESS if spec.get("kind") == "postprocess" \
        else pm.TRIGGER
    source = (folder / "original.py").read_text(encoding="utf-8")
    began = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="maker_bench_") as tmp:
        setup = _postprocess_setup if kind == pm.POSTPROCESS \
            else _trigger_setup
        comparable, why_not, target, tester, right = setup(source, spec,
                                                           Path(tmp))
        if tester is None:          # the original did not run here
            tester = (lambda code, contract: pm.try_script(
                code, contract)[0]) if kind == pm.POSTPROCESS else \
                (lambda code, contract: pm.try_trigger(code, contract)[0])
        replies: List[str] = []
        coder = _kept(chat, replies)
        result = pm.convert(source, coder, name="original.py", kind=kind,
                            tester=tester, target=target, say=say)
        before = ("passed" if result.ok else "failed") if comparable \
            else "not compared"
        review = None
        if reviewer is not None and result.script and not result.untested:
            review = mc.review(
                source, result.script, kind, coder, reviewer,
                tester=tester, problem=result.problem,
                measured=("the copy does what the original does" if
                          comparable and result.ok else ""), say=say)
            if review.changed:
                result.script, result.contract = review.script, \
                    review.contract
                result.problem = review.problem
            (out / f"{folder.name}_review.md").write_text(
                review.markdown(), encoding="utf-8")
        timeline = right(result.script) if result.script else ""
    took = time.monotonic() - began
    (out / f"{folder.name}_replies.md").write_text(
        "".join(f"## Coder {i}\n\n{text}\n\n"
                for i, text in enumerate(replies, 1)), encoding="utf-8")
    if result.script:
        (out / f"{folder.name}.py").write_text(result.script,
                                               encoding="utf-8")
    if not comparable:
        verdict = "not compared"
    elif result.untested:
        # The packages it needs are not installed in this Python: neither
        # the model's fault nor a pass.
        verdict = "not tested"
    elif result.ok:
        verdict = "passed"
    else:
        verdict = "failed"
    # The first line that says what was wrong, not a heading before it.
    first = [line for line in (result.problem or "").strip().splitlines()
             if line.strip() and not line.rstrip().endswith(":")] or \
        (result.problem or "").strip().splitlines()
    row = {"script": folder.name, "kind": kind, "verdict": verdict,
           "before_review": before, "made": bool(result.ok),
           "rounds": result.rounds, "seconds": round(took, 1),
           "timeline": timeline,
           "why_not_compared": "" if comparable else why_not,
           "problem": str(result.problem or "")[:2000],
           "problem_first_line": first[0] if first else ""}
    if review is not None:
        row["review"] = {"agreed": review.agreed, "open": review.open,
                         "changed": review.changed, "note": review.note,
                         "exchanges": sum(t.who == mc.SKEPTIC
                                          for t in review.turns)}
    return row


def _review_words(r: Dict[str, Any]) -> str:
    rv = r.get("review")
    if not rv:
        return "-"
    if rv["changed"]:
        return "fixed it" + (", agreed" if rv["agreed"] else "")
    if rv["agreed"]:
        return "agreed"
    if rv["open"]:
        return f"{len(rv['open'])} concern(s)"
    return rv["note"][:40] or "-"


def report(rows: List[Dict[str, Any]], model: str,
           reviewer: str = "") -> str:
    compared = [r for r in rows
                if r["verdict"] not in ("not compared", "not tested")]
    passed = [r for r in compared if r["verdict"] == "passed"]
    lines = ["# Script-to-plugin maker benchmark", "",
             f"Coder model: {model or 'the Council coder model'}."
             + (f" Skeptic (second opinion): {reviewer}." if reviewer
                else ""),
             f"Passed {len(passed)} of {len(compared)} compared scripts "
             f"({len(rows) - len(compared)} not compared or not tested "
             f"here)."]
    if reviewer:
        before = sum(r.get("before_review") == "passed" for r in compared)
        lines.append(f"Before the Skeptic's review: {before} of "
                     f"{len(compared)}.")
    lines += ["", "Right output (the last copy does what the original "
              "does: fires when it fires, or writes the same rows; even "
              f"if something else is still wrong): "
              f"{sum(r.get('timeline') == 'right' for r in compared)} of "
              f"{len(compared)}.", "",
              "| Script | Kind | Result | Right output | Skeptic | Rounds "
              "| Minutes | Why |",
              "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        why = r["why_not_compared"] or r["problem_first_line"]
        made = (" (made)" if r["verdict"] == "not compared" and r["made"]
                else "")
        lines.append(
            f"| {r['script']} | {r.get('kind', 'trigger')} | "
            f"{r['verdict']}{made} | {r.get('timeline') or '-'} | "
            f"{_review_words(r)} | {r['rounds']} | "
            f"{r['seconds'] / 60:.1f} | {why.replace('|', '/')[:160]} |")
    return "\n".join(lines) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--model", default="",
                    help='"ollama:<name>" in place of the Coder model')
    ap.add_argument("--reviewer", default="",
                    help='"ollama:<name>" as the Skeptic, who checks each '
                    'copy ("skeptic" for the Council\'s own Skeptic model)')
    ap.add_argument("--only", nargs="*", help="these scripts only")
    ap.add_argument("--out", default="", help="folder for the report")
    args = ap.parse_args(argv)
    out = Path(args.out) if args.out else Path(tempfile.mkdtemp(
        prefix="maker_bench_"))
    out.mkdir(parents=True, exist_ok=True)
    chat = chat_for(args.model)
    reviewer = None
    if args.reviewer:
        reviewer = chat_for("" if args.reviewer == "skeptic"
                            else args.reviewer, role="skeptic")
    rows = []
    for folder in scripts(args.only):
        print(f"== {folder.name}", flush=True)
        row = run_one(folder, chat, out,
                      say=lambda t: print("  " + t, flush=True),
                      reviewer=reviewer)
        print(f"   {row['verdict']} after {row['rounds']} round(s), "
              f"{row['seconds']:.0f} s {row['problem_first_line']}",
              flush=True)
        rows.append(row)
        (out / "report.json").write_text(json.dumps(
            {"model": args.model, "reviewer": args.reviewer, "rows": rows},
            indent=2), encoding="utf-8")
        (out / "report.md").write_text(report(rows, args.model,
                                              args.reviewer),
                                       encoding="utf-8")
    print(report(rows, args.model, args.reviewer))
    print(f"Report: {out / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
