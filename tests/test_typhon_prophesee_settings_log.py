"""
The EVK4 settings log (Andy, 9 December 2026): while a run records, the
Prophesee camera plugin writes `<run>_evk_settings_log.csv` beside the .raw
with every setting at Start, each change (old, new, asked, took / refused)
with the PC's time, the seconds into the run and into the .raw, and every
setting at Stop — with no change to Typhon's core (typhon_plugins/
prophesee/settings_log.py). A fake EVK4 HAL (tests/fake_rig) stands in for
the camera.
"""
from __future__ import annotations

import csv
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("COUNCIL_NO_DIALOGS", "1")

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from council_core import camera_rig, camera_settings, cameras  # noqa: E402
from council_core import plugin_host as ph  # noqa: E402
from council_core import plugin_lists as pl  # noqa: E402
from council_core import plugin_manifest as pm  # noqa: E402
from tests import fake_rig  # noqa: E402
from typhon_plugins.prophesee import settings_log  # noqa: E402

BUILTIN = ROOT / "typhon_plugins"
BUILTIN_IDS = [pid for pid, _folder in ph.BUILTIN_PLUGINS]
SERIAL = "00051234"


class Template:
    def __init__(self):
        self.device = None
        self.info = None
        self.folder = None

    def clear(self):
        self.device = None
        self.info = None
        self.folder = None


@pytest.fixture
def host(tmp_path, monkeypatch):
    home = tmp_path / "plugin_home"
    home.mkdir()
    monkeypatch.setenv(pl.HOME_ENV, str(home))
    monkeypatch.delenv("COUNCIL_SIM_CAMERAS", raising=False)
    project = tmp_path / "proj"
    project.mkdir()
    pl.make_project(project, pl.read_base_set(home, BUILTIN_IDS), home)
    made = ph.PluginHost(camera_rig.Rig(Template))
    made.open_project(project)
    yield made
    made.close()


@pytest.fixture
def evk(host):
    """An EVK4 opened through the plugin into slot cam1, as Connect does."""
    plugin = host.instance("typhon.prophesee")
    plugin.sdk = fake_rig.FakeHalModule([SERIAL])
    info = fake_rig.unit_info(SERIAL)
    device = host.open_camera(info, camera="cam1")
    slot = host.rig.slot("cam1")
    slot.device = device
    slot.info = info
    yield device
    device.close()


def rows_of(path):
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def a_bias(device):
    return next(s for s in device.settings_provider().describe()
                if s.group == "Biases" and not s.read_only)


def run(host, out, during):
    out.mkdir(parents=True, exist_ok=True)
    active = host.begin_run("run_0001", {"cam1": out})
    host.run_started(active)
    during()
    host.run_stopped(active)
    host.end_blocks(active)({"frames_saved": 0})
    return out / f"run_0001{settings_log.SUFFIX}"


# ----------------------------------------------------------------------
def test_the_manifest_declares_the_log_and_its_run_hooks():
    m = pm.read(BUILTIN / "prophesee", builtin=True)
    assert m.files == ("_events.raw", settings_log.SUFFIX)
    assert "run_hooks" in m.contributes


def test_the_display_names_match_the_cores():
    assert settings_log.DISPLAY_ATTRIBUTES == camera_settings.DISPLAY_ATTRIBUTES


def test_a_run_logs_start_each_change_and_end(host, evk, tmp_path):
    bias = a_bias(evk)
    target = bias.value + 1 if bias.value + 1 <= (bias.maximum or 1e9) \
        else bias.value - 1

    def during():
        time.sleep(0.05)
        evk.set_setting(bias.key, target)                 # one setting
        camera_settings.apply(evk, {bias.key: bias.value})  # a preset

    log = run(host, tmp_path / "run_0001" / "cam1", during)
    rows = rows_of(log)
    assert list(rows[0]) == list(settings_log.COLUMNS)
    events = [r["event"] for r in rows]
    assert events[0] == "start" and events[-1] == "end"
    started = {r["setting"]: r for r in rows if r["event"] == "start"}
    assert bias.key in started and "window_ms" in started
    changes = [r for r in rows if r["event"] == "change"]
    assert [(c["setting"], c["old"], c["new"], c["result"])
            for c in changes] == [
        (bias.key, settings_log.plain(bias.value), settings_log.plain(target),
         "took"),
        (bias.key, settings_log.plain(target), settings_log.plain(bias.value),
         "took")]
    assert changes[0]["group"] == "Biases"
    assert float(changes[0]["run_s"]) >= 0.04
    assert changes[0]["wall_time"][:4].isdigit()


def test_a_refused_change_is_logged_as_refused(host, evk, tmp_path):
    bias = a_bias(evk)

    def during():
        evk.set_setting(bias.key, (bias.maximum or 0) + 10_000)

    rows = rows_of(run(host, tmp_path / "out", during))
    change = next(r for r in rows if r["event"] == "change")
    assert change["result"] in ("refused", "adjusted")
    assert change["asked"] == settings_log.plain((bias.maximum or 0) + 10_000)


def test_the_area_and_a_display_attribute_set_directly_are_logged(
        host, evk, tmp_path):
    def during():
        evk.set_roi(cameras.Roi(0, 0, 64, 32))
        evk.accumulate_ms = 50.0                     # not through a provider
        time.sleep(settings_log.POLL_SECONDS * 3)

    rows = rows_of(run(host, tmp_path / "out", during))
    area = next(r for r in rows if r["event"] == "area")
    assert area["new"] == "0,0,64,32"
    window = [r for r in rows if r["event"] == "change"
              and r["setting"] == "window_ms"]
    assert len(window) == 1 and window[0]["new"] == "50"


def test_nothing_is_logged_between_runs_and_the_next_run_starts_fresh(
        host, evk, tmp_path):
    bias = a_bias(evk)
    first = run(host, tmp_path / "a", lambda: None)
    evk.set_setting(bias.key, bias.value - 1)       # between runs
    active = host.begin_run("run_0002", {"cam1": tmp_path / "a"})
    host.run_started(active)
    host.run_stopped(active)
    host.end_blocks(active)({})
    assert not [r for r in rows_of(first) if r["event"] == "change"]
    second = rows_of(tmp_path / "a" / f"run_0002{settings_log.SUFFIX}")
    start = {r["setting"]: r["new"] for r in second if r["event"] == "start"}
    assert start[bias.key] == settings_log.plain(bias.value - 1)


def test_the_raw_clock_follows_the_newest_window():
    class Dev:
        def settings_provider(self):
            raise RuntimeError("none")

        def read(self):
            return cameras.Frame(image=None, index=1,
                                 meta={"raw_t_us": 2_500_000})
    watch = settings_log.Watch(Dev()).attach()
    assert watch.raw_seconds() is None
    watch.device.read()
    assert 2.5 <= watch.raw_seconds() < 2.6


def test_a_camera_is_wrapped_once_and_answers_unchanged(evk):
    again = settings_log.Watch(evk).attach()
    assert again is getattr(evk, settings_log._MARK)
    bias = a_bias(evk)
    change = evk.set_setting(bias.key, bias.value)
    assert change.ok and change.value == bias.value
