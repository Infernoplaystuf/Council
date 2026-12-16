"""
tools/maker_bench.py — how reliably does the Council's coder model turn
trigger scripts into Typhon plugins? (Andy, 15 December 2026.)

Runs the Build tab's maker (council_core.postprocess_maker.convert, with
the shadow camera of council_core.trigger_shadow) on every script of
tests/maker_bench/ and reports, per script: passed (made, and it does what
the original does on the shadow camera), failed (and why), or not compared
(hardware with no stand-in yet: made or not is still said).

    python tools/maker_bench.py                       # the Coder model set
    python tools/maker_bench.py --model ollama:gpt-oss:20b
    python tools/maker_bench.py --only basler_timer serial_go
    python tools/maker_bench.py --out C:\\bench\\gpt-oss

Writes report.md and report.json, and each script's conversion, into
--out (default: a new folder under the system's temporary folder). Nothing
else is written; the models used must be US-made (CLAUDE.md).
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BENCH = ROOT / "tests" / "maker_bench"


def chat_for(model: str) -> Callable[..., str]:
    """The Build tab's chat (the coder model), or `model` ("ollama:<name>")
    in its place."""
    import council_engine
    from council_core import token_budget

    def chat(messages, on_token=None, should_stop=None) -> str:
        return council_engine.local_chat(
            messages, role="coder", temperature=0.2,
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


def run_one(folder: Path, chat: Callable[..., str], out: Path,
            say: Callable[[str], None] = print) -> Dict[str, Any]:
    from council_core import postprocess_maker as pm
    from council_core import trigger_shadow
    from typhon_plugin_api import trigger_script as ts
    spec = json.loads((folder / "bench.json").read_text(encoding="utf-8")) \
        if (folder / "bench.json").is_file() else {}
    source = (folder / "original.py").read_text(encoding="utf-8")
    began = time.monotonic()
    shadow = trigger_shadow.shadow_original(source,
                                            serial=spec.get("serial"))
    target = trigger_shadow.describe(shadow)

    def tester(code: str, contract: Any) -> str:
        problem, _said = pm.try_trigger(
            code, contract, shadow=shadow if shadow.comparable else None)
        return problem

    replies: List[str] = []

    def chat_kept(messages, **kw) -> str:
        text = chat(messages, **kw)
        replies.append(text or "")
        return text

    result = pm.convert(source, chat_kept, name="original.py",
                        kind=pm.TRIGGER, tester=tester, target=target,
                        say=say)
    # Every reply kept, to read why a round went wrong.
    (out / f"{folder.name}_replies.md").write_text(
        "".join(f"## Round {i}\n\n{text}\n\n"
                for i, text in enumerate(replies, 1)), encoding="utf-8")
    took = time.monotonic() - began
    # Whether the last copy fires when the original does, whatever else
    # (unused settings, a check() refusal) is still wrong with it.
    timeline = ""
    if shadow.comparable and result.script:
        contract = ts.read_trigger_contract(result.script)
        if contract.ok:
            got = trigger_shadow.compare(shadow, result.script,
                                         contract.defaults())
            timeline = "right" if got.ok else "wrong"
    if result.script:
        (out / f"{folder.name}.py").write_text(result.script,
                                               encoding="utf-8")
    if not shadow.comparable:
        verdict = "not compared"
    elif result.ok:
        verdict = "passed"
    else:
        verdict = "failed"
    # The first line that says what was wrong, not a heading before it.
    first = [line for line in (result.problem or "").strip().splitlines()
             if line.strip() and not line.rstrip().endswith(":")] or \
        (result.problem or "").strip().splitlines()
    return {"script": folder.name, "verdict": verdict,
            "made": bool(result.ok), "rounds": result.rounds,
            "seconds": round(took, 1), "timeline": timeline,
            "why_not_compared": "" if shadow.comparable else shadow.why,
            "problem": str(result.problem or "")[:2000],
            "problem_first_line": first[0] if first else ""}


def report(rows: List[Dict[str, Any]], model: str) -> str:
    compared = [r for r in rows if r["verdict"] != "not compared"]
    passed = [r for r in compared if r["verdict"] == "passed"]
    lines = [f"# Trigger-script maker benchmark", "",
             f"Coder model: {model or 'the Council coder model'}. "
             f"Passed {len(passed)} of {len(compared)} compared scripts "
             f"({len(rows) - len(compared)} not compared).", "",
             f"Fires when the original does (the last copy, even if "
             f"something else is still wrong): "
             f"{sum(r.get('timeline') == 'right' for r in compared)} of "
             f"{len(compared)}.", "",
             "| Script | Result | Fires right | Rounds | Minutes | Why |",
             "| --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        why = r["why_not_compared"] or r["problem_first_line"]
        lines.append(f"| {r['script']} | {r['verdict']}"
                     f"{' (made)' if r['verdict'] == 'not compared' and r['made'] else ''}"
                     f" | {r.get('timeline') or '-'}"
                     f" | {r['rounds']} | {r['seconds'] / 60:.1f} | "
                     f"{why.replace('|', '/')[:160]} |")
    return "\n".join(lines) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--model", default="",
                    help='"ollama:<name>" in place of the Coder model')
    ap.add_argument("--only", nargs="*", help="these scripts only")
    ap.add_argument("--out", default="", help="folder for the report")
    args = ap.parse_args(argv)
    out = Path(args.out) if args.out else Path(tempfile.mkdtemp(
        prefix="maker_bench_"))
    out.mkdir(parents=True, exist_ok=True)
    chat = chat_for(args.model)
    rows = []
    for folder in scripts(args.only):
        print(f"== {folder.name}", flush=True)
        row = run_one(folder, chat, out,
                      say=lambda t: print("  " + t, flush=True))
        print(f"   {row['verdict']} after {row['rounds']} round(s), "
              f"{row['seconds']:.0f} s {row['problem_first_line']}",
              flush=True)
        rows.append(row)
        (out / "report.json").write_text(json.dumps(
            {"model": args.model, "rows": rows}, indent=2), encoding="utf-8")
        (out / "report.md").write_text(report(rows, args.model),
                                       encoding="utf-8")
    print(report(rows, args.model))
    print(f"Report: {out / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
