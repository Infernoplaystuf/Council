"""The example post-processing plugin's own tests: the script on a small
simulated recording, run the way Typhon runs it (a child process), and on
its own. Run by `python -m typhon_plugin_api.check <this folder>` or
pytest, with a Council checkout on PYTHONPATH."""
import csv
import json
import subprocess
import sys
from pathlib import Path

from typhon_plugin_api import postprocess as pp

PLUGIN = Path(__file__).resolve().parents[1]
SCRIPT = PLUGIN / "script.py"


def test_the_script_follows_the_contract():
    contract = pp.read_contract_file(SCRIPT)
    assert contract.problems == ()
    assert contract.name == "Brightness over time"
    assert contract.field("statistic").choices == ("mean", "median", "max")
    assert contract.field("dark_frame").kind == "path"


def test_it_runs_as_typhon_runs_it(tmp_path):
    rec = pp.make_sample(tmp_path / "runs", frames=4)
    assert pp.main(["run", str(SCRIPT), str(rec), "--set",
                    "statistic=max"]) == 0
    out = rec / "sample_run_script"
    rows = list(csv.DictReader(open(out / "brightness.csv")))
    assert len(rows) == 4
    assert all(float(r["brightness"]) == 220 for r in rows)
    result = json.loads((out / "result.json").read_text())
    assert result["state"] == "done" and result["result"]["pictures"] == 4


def test_it_runs_on_its_own(tmp_path):
    rec = pp.make_sample(tmp_path / "runs", frames=3)
    out = tmp_path / "out"
    out.mkdir()
    subprocess.run([sys.executable, str(SCRIPT), str(rec), str(out)],
                   check=True, capture_output=True)
    assert len(list(csv.DictReader(open(out / "brightness.csv")))) == 3
