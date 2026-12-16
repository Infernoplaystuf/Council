"""New file trigger: its own tests. Run by `python -m
typhon_plugin_api.check <this folder>` or pytest, with a Council checkout
on PYTHONPATH."""
import threading
import time
from pathlib import Path

from typhon_plugin_api import trigger_script as ts

SCRIPT = Path(__file__).resolve().parents[1] / "script.py"


def test_the_script_follows_the_contract():
    contract = ts.read_trigger_contract_file(SCRIPT)
    assert contract.problems == ()
    assert contract.has_watch and contract.has_check
    assert contract.source == "New file in folder"


def test_it_fires_once_per_new_file(tmp_path):
    contract = ts.read_trigger_contract_file(SCRIPT)
    values = contract.values({"folder": str(tmp_path), "poll_ms": 10})
    (tmp_path / "old.txt").write_text("there before")

    def drop():
        time.sleep(1.0)
        for i in range(3):
            (tmp_path / f"new_{i}.txt").write_text("x")
            time.sleep(0.2)
    threading.Thread(target=drop, daemon=True).start()
    result = ts.run_test(SCRIPT.read_bytes(), contract, ts.pp.default_python(),
                         values, tmp_path / "work", seconds=2.5)
    assert result.ok, (result.error, result.lines)
    assert [f.note for f in result.fires] == ["new_0.txt", "new_1.txt",
                                              "new_2.txt"]
