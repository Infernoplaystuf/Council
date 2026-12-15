"""
An EVK4 recording cut into layers by its Trigger In (Andy, 14 December
2026: "Does Typhon support turning on and off event based cameras to get
videos for individual layers"; he picked "EVK4 Trigger In, then split").

  * council_core/event_layers.py: the edges read (the EVK4's inverted
    polarity undone, bounces dropped, the main channel only), the layers
    they mark (a pulse per layer, or a gate on while each layer prints),
    a layer CSV instead, and the .raw cut into a file, a video and a row of
    layers.csv per layer, in a new folder, never over anything;
  * typhon_plugins/prophesee/layers.py: Trigger In switched on each EVK4
    the camera plugin opens, its edges counted live, the run's end record;
  * typhon_plugins/evk_layers: the optional window, its settings kept,
    each run cut when it stops.
A fake .raw reader and a fake EVK4 (tests/fake_rig) stand in for the SDK
and the camera; nothing here claims a camera was on.
"""
from __future__ import annotations

import csv
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("COUNCIL_NO_DIALOGS", "1")

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from council_core import event_layers as el  # noqa: E402
from council_core import plugin_manifest as pm  # noqa: E402
from tests import fake_rig  # noqa: E402
from typhon_plugins.prophesee import layers as trigger_in  # noqa: E402
from typhon_plugins.prophesee.plugin import PropheseePlugin  # noqa: E402

CD = np.dtype([("x", "<u2"), ("y", "<u2"), ("p", "<i2"), ("t", "<i8")])
W, H = 16, 8
SERIAL = "00051234"


def trig(*edges, channel=0):
    """Trigger events (t, p) as the EVK4 gives them."""
    out = np.zeros(len(edges), el.EXT_TRIGGER_DTYPE)
    for i, (t, p) in enumerate(edges):
        out[i] = (p, t, channel)
    return out


def wire(*edges):
    """Trigger events for edges ON THE WIRE (t, rising): the EVK4 inverts,
    so a rising edge is p=0."""
    return trig(*[(t, 0 if rising else 1) for t, rising in edges])


def cd(times, x=1, y=1):
    out = np.zeros(len(times), CD)
    out["t"] = times
    out["x"] = x
    out["y"] = y
    out["p"] = [i % 2 for i in range(len(times))]
    return out


class FakeRawHal:
    """metavision_hal's names event_layers uses, over buffers of
    (CD events, trigger events), opened any number of times."""

    def __init__(self, buffers, width=W, height=H):
        self.buffers = list(buffers)
        self.opened = 0
        self.configs = []
        hal = self

        class Config:
            build_index = True
            do_time_shifting = False

        class Geometry:
            def get_width(self):
                return width

            def get_height(self):
                return height

        class Device:
            def __init__(self):
                self.cd_fns, self.ext_fns = [], []
                self.left = list(hal.buffers)
                device = self

                class Stream:
                    def start(self):
                        pass

                    def stop(self):
                        pass

                    def poll_buffer(self):
                        return 1 if device.left else -1

                    def get_latest_raw_data(self):
                        return device.left.pop(0)

                class Decoder:
                    def decode(self, data):
                        cds, trigs = data
                        if len(trigs):
                            for fn in device.ext_fns:
                                fn(trigs)
                        if len(cds):
                            for fn in device.cd_fns:
                                fn(cds)

                class Cd:
                    def add_event_buffer_callback(self, fn):
                        device.cd_fns.append(fn)

                class Ext:
                    def add_event_buffer_callback(self, fn):
                        device.ext_fns.append(fn)

                self._stream, self._decoder = Stream(), Decoder()
                self._cd, self._ext = Cd(), Ext()

            def get_i_geometry(self):
                return Geometry()

            def get_i_events_stream(self):
                return self._stream

            def get_i_events_stream_decoder(self):
                return self._decoder

            def get_i_event_cd_decoder(self):
                return self._cd

            def get_i_event_ext_trigger_decoder(self):
                return self._ext

        class Discovery:
            @staticmethod
            def open_raw_file(path, config):
                hal.opened += 1
                hal.configs.append((config.build_index,
                                    config.do_time_shifting))
                return Device()

        self.RawFileConfig = Config
        self.DeviceDiscovery = Discovery


class FakeRawModule:
    """metavision_sdk_stream's RAW writer: what it was given, by path."""

    written = {}

    class RAWEvt2EventFileWriter:
        def __init__(self, width, height, path):
            self.path = path
            self.parts = []
            FakeRawModule.written[path] = self

        def add_cd_events(self, events):
            self.parts.append(np.array(events, copy=True))

        def flush(self):
            pass

        def close(self):
            Path(self.path).write_bytes(b"EVT2" + b"".join(
                p.tobytes() for p in self.parts))


def a_recording(tmp_path, buffers, name="run1_events.raw"):
    path = tmp_path / name
    path.write_bytes(b"raw")
    return path, FakeRawHal(buffers)


def no_video():
    return {"cv2": None}


# ======================================================================
# The edges and the layers
# ======================================================================
def test_the_evk4s_inverted_polarity_is_undone_and_bounces_dropped():
    s = el.LayerSettings(debounce_us=1000)
    got = el.edges_from(trig((100, 0), (400, 0), (5000, 1), (9000, 0)), s)
    assert got == [(100, True), (5000, False), (9000, True)], \
        "p=0 is a rising edge on the wire; a second rise 300 us on bounced"
    plain = el.edges_from(trig((100, 1)), el.LayerSettings(inverted=False))
    assert plain == [(100, True)]


def test_only_the_main_channel_is_read():
    both = np.concatenate([trig((10, 0)), trig((20, 0), channel=1)])
    assert el.edges_from(both, el.LayerSettings()) == [(10, True)]


def test_a_pulse_per_layer_makes_back_to_back_layers():
    edges = el.edges_from(wire((1000, True), (1500, False), (5000, True),
                               (5500, False), (9000, True), (9100, False)),
                          el.LayerSettings())
    layers = el.find_layers(edges, el.LayerSettings(), end_us=12000)
    assert [(l.label, l.start_us, l.end_us) for l in layers] == [
        ("1", 1000, 5000), ("2", 5000, 9000), ("3", 9000, 12000)]
    falling = el.find_layers(edges, el.LayerSettings(starts_on="falling"),
                             end_us=12000)
    assert [l.start_us for l in falling] == [1500, 5500, 9100]


def test_a_gate_leaves_the_time_between_layers_out():
    s = el.LayerSettings(signal="gate")
    edges = el.edges_from(wire((1000, True), (3000, False), (5000, True),
                               (8000, False), (9000, True)), s)
    layers = el.find_layers(edges, s, end_us=10000)
    assert [(l.start_us, l.end_us) for l in layers] == [
        (1000, 3000), (5000, 8000), (9000, 10000)], \
        "the last layer still printing at Stop ends with the recording"


def test_a_run_started_mid_layer_has_that_layer_from_its_start():
    s = el.LayerSettings(signal="gate")
    edges = el.edges_from(wire((2000, False), (4000, True), (6000, False)),
                          s)
    layers = el.find_layers(edges, s, end_us=9000, start_us=50)
    assert [(l.start_us, l.end_us) for l in layers] == [(50, 2000),
                                                        (4000, 6000)]


def test_short_layers_are_dropped_and_the_rest_numbered_in_order():
    s = el.LayerSettings(signal="gate", min_layer_us=1000)
    edges = el.edges_from(wire((0, True), (500, False), (2000, True),
                               (4000, False)), s)
    layers = el.find_layers(edges, s, end_us=5000)
    assert [(l.label, l.start_us) for l in layers] == [("1", 2000)]


def test_a_layer_csv_gives_the_layers_instead(tmp_path):
    path = tmp_path / "t.csv"
    path.write_text("time_s,layer_id\n0.5,A\n0.002,first\n", "utf-8")
    layers = el.layers_from_csv(path, end_us=900_000)
    assert [(l.label, l.start_us, l.end_us) for l in layers] == [
        ("first", 2000, 500_000), ("A", 500_000, 900_000)]
    bad = tmp_path / "bad.csv"
    bad.write_text("t,layer\n1,2\n", "utf-8")
    with pytest.raises(el.LayerError, match="time_s and layer_id"):
        el.layers_from_csv(bad, 1)


def test_bad_settings_are_refused_in_words():
    with pytest.raises(el.LayerError, match="pulse"):
        el.LayerSettings(signal="square").checked()
    with pytest.raises(el.LayerError, match="rising or a falling"):
        el.LayerSettings(starts_on="up").checked()


# ======================================================================
# Cutting a .raw
# ======================================================================
def three_layers():
    """Events every 100 us from 0 to 12 ms; layer pulses at 1, 5 and 9 ms
    (each 200 us long), the triggers in the buffer they happen in."""
    buffers = []
    for start in range(0, 12000, 1000):
        events = cd(list(range(start, start + 1000, 100)))
        edges = [(t, rising) for t, rising in ((1000, True), (1200, False),
                                               (5000, True), (5200, False),
                                               (9000, True), (9200, False))
                 if start <= t < start + 1000]
        buffers.append((events, wire(*edges) if edges else trig()))
    return buffers


def test_a_recording_is_cut_into_a_file_and_a_row_per_layer(tmp_path):
    path, hal = a_recording(tmp_path, three_layers())
    result = el.split_recording(path, hal=hal, events="npz", **no_video())
    assert result.folder == tmp_path / "run1_layers"
    assert [l.events for l in result.layers] == [40, 40, 30]
    assert result.layers[-1].end_us == 11901, "the last ends with the file"
    assert result.outside == 10, "the first millisecond is before layer 1"
    assert hal.configs == [(False, True)] * 2, \
        "read as Event analysis reads it: no index written, times shifted"
    with np.load(result.folder / "layer_001.npz") as data:
        assert data["t"].min() == 1000 and data["t"].max() == 4900
        assert int(data["width"]) == W and int(data["height"]) == H
    rows = list(csv.DictReader(open(result.csv, encoding="utf-8")))
    assert [(r["layer_id"], r["time_s"], r["end_s"], r["events"],
             r["events_file"]) for r in rows] == [
        ("1", "0.001000", "0.005000", "40", "layer_001.npz"),
        ("2", "0.005000", "0.009000", "40", "layer_002.npz"),
        ("3", "0.009000", "0.011901", "30", "layer_003.npz")]
    assert not list(result.folder.glob("*.part*")), "no half-written file"
    assert path.read_bytes() == b"raw", "the .raw itself is never changed"


def test_the_layers_csv_is_the_melt_pool_tabs_trigger_csv(tmp_path):
    pytest.importorskip("cv2")
    from council_core import event_analysis as ea

    path, hal = a_recording(tmp_path, three_layers())
    result = el.split_recording(path, hal=hal, events="none", video=False)
    got = ea.load_layer_triggers(str(result.csv))
    assert got == [(0.0, "pre_trigger"), (0.001, "1"), (0.005, "2"),
                   (0.009, "3")]


def test_each_layer_gets_a_raw_of_its_own_with_the_sdks_writer(tmp_path):
    FakeRawModule.written = {}
    path, hal = a_recording(tmp_path, three_layers())
    result = el.split_recording(path, hal=hal, raw_module=FakeRawModule,
                                **no_video())
    assert [l.events_file for l in result.layers] == [
        "layer_001.raw", "layer_002.raw", "layer_003.raw"]
    writer = next(w for p, w in FakeRawModule.written.items()
                  if p.endswith("layer_002.part.raw"))
    times = np.concatenate(writer.parts)["t"]
    assert times.min() == 5000 and times.max() == 8900 and len(times) == 40
    assert (result.folder / "layer_002.raw").is_file()


def test_without_the_writer_the_events_are_npz_and_it_is_said(tmp_path):
    path, hal = a_recording(tmp_path, three_layers())
    result = el.split_recording(path, hal=hal, raw_module=None, **no_video())
    assert result.layers[0].events_file == "layer_001.npz"
    assert any(".raw writer" in n for n in result.notes)


def test_a_video_per_layer(tmp_path):
    cv2 = pytest.importorskip("cv2")
    path, hal = a_recording(tmp_path, three_layers())
    result = el.split_recording(path, hal=hal, events="none", window_ms=0.5,
                                fps=30)
    assert [l.video_file for l in result.layers] == [
        "layer_001.mp4", "layer_002.mp4", "layer_003.mp4"]
    capture = cv2.VideoCapture(str(result.folder / "layer_001.mp4"))
    frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    ok, picture = capture.read()
    capture.release()
    assert frames == 8, "4 ms of layer at 0.5 ms a picture"
    assert ok and picture.shape == (H, W, 3)


def test_no_video_without_opencv_and_it_is_said(tmp_path):
    path, hal = a_recording(tmp_path, three_layers())
    result = el.split_recording(path, hal=hal, events="npz", cv2=None)
    assert all(not l.video_file for l in result.layers)
    assert any("OpenCV" in n for n in result.notes)


def test_a_recording_with_no_edges_says_why_and_writes_nothing(tmp_path):
    buffers = [(cd([10, 20, 30]), trig())]
    path, hal = a_recording(tmp_path, buffers)
    result = el.split_recording(path, hal=hal, **no_video())
    assert result.layers == [] and result.folder is None
    assert "Trigger In" in result.summary()
    assert not (tmp_path / "run1_layers").exists()


def test_a_layer_csv_cuts_a_recording_with_no_edges(tmp_path):
    buffers = [(cd(list(range(0, 3000, 100))), trig())]
    path, hal = a_recording(tmp_path, buffers)
    layer_csv = tmp_path / "layers_by_hand.csv"
    layer_csv.write_text("time_s,layer_id\n0.001,1\n0.002,2\n", "utf-8")
    result = el.split_recording(path, hal=hal, layer_csv=layer_csv,
                                events="npz", **no_video())
    assert [l.events for l in result.layers] == [10, 10]


def test_nothing_is_ever_written_over(tmp_path):
    path, hal = a_recording(tmp_path, three_layers())
    first = el.split_recording(path, hal=hal, events="npz", **no_video())
    second = el.split_recording(path, hal=hal, events="npz", **no_video())
    assert first.folder.name == "run1_layers"
    assert second.folder.name == "run1_layers_001"


def test_stopped_part_way_only_whole_layers_are_kept(tmp_path,
                                                    monkeypatch):
    path, hal = a_recording(tmp_path, three_layers())
    written = []
    original = el._NpzSink.close

    def close(self, keep=True):
        made = original(self, keep)
        if made is not None:
            written.append(made)
        return made
    monkeypatch.setattr(el._NpzSink, "close", close)
    result = el.split_recording(path, hal=hal, events="npz",
                                stop=lambda: len(written) >= 2,
                                **no_video())
    assert result.stopped
    assert [l.label for l in result.layers] == ["1", "2"]
    rows = list(csv.DictReader(open(result.csv, encoding="utf-8")))
    assert [r["layer_id"] for r in rows] == ["1", "2"]
    assert not (result.folder / "layer_003.npz").exists()
    assert not list(result.folder.glob("*.part*"))


# ======================================================================
# Trigger In on the camera (the Prophesee plugin)
# ======================================================================
@pytest.fixture
def evk():
    plugin = PropheseePlugin()
    plugin.sdk = fake_rig.FakeHalModule([SERIAL])
    trigger_in.STATE.on = False
    device = plugin.open(fake_rig.unit_info(SERIAL))
    yield plugin, device, plugin.sdk.units[SERIAL]
    device.close()
    trigger_in.STATE.on = False


def test_trigger_in_stays_off_until_the_layer_signal_is_ticked(evk):
    _plugin, device, unit = evk
    main = fake_rig.TriggerIn.Channel.MAIN
    assert not unit.trigger_in.is_enabled(main)
    trigger_in.STATE.on = True
    assert trigger_in.apply_all() == []
    assert unit.trigger_in.is_enabled(main)
    assert trigger_in.WATCHES[device].enabled is True
    trigger_in.STATE.on = False
    trigger_in.apply_all()
    assert not unit.trigger_in.is_enabled(main)


def test_edges_are_counted_live(evk):
    _plugin, device, unit = evk
    trigger_in.STATE.on = True
    trigger_in.apply_all()
    device.start()
    try:
        line = fake_rig.TriggerLine().connect(unit)
        for _ in range(3):
            line.pulse()
            deadline = time.monotonic() + 0.2
            while time.monotonic() < deadline:
                device.read(20)
    finally:
        device.stop()
    watch = trigger_in.WATCHES[device]
    assert watch.edges == 6, "a rising and a falling edge per pulse"
    text = next(x for x in trigger_in.lines({}) if "edge(s) seen" in x
                and "unknown" not in x)
    assert "Trigger In on" in text and "6 edge(s) seen" in text


def test_a_camera_without_trigger_in_still_opens_and_says_so():
    class Bare:
        _dev = object()
        info = None
    watch = trigger_in.TriggerIn(Bare())
    trigger_in.STATE.on = True
    try:
        assert watch.apply() is False
        assert "no Trigger In" in watch.problem
    finally:
        trigger_in.STATE.on = False


def test_the_run_end_record_has_the_layer_signal(evk):
    plugin, device, unit = evk
    from typhon_plugin_api import RunInfo

    class Handle:
        def __init__(self, info):
            self.info = info

    class Ctx:
        def cameras(self):
            return {"Camera 1": Handle(device.info)}

        def say(self, text):
            pass

        def create_file(self, folder, name):
            return open(Path(folder) / name, "x", encoding="utf-8")
    plugin.ctx = Ctx()
    trigger_in.STATE.on = True
    run = RunInfo(run="run1", folders={"Camera 1": Path(".")})
    plugin._start_layer_signal(run)
    trigger_in.WATCHES[device].on_edges(trig((1, 0), (2, 1)))
    block = plugin.on_run_finished(run)
    assert block == {"layer_signal": {"Camera 1": {"trigger_in": True,
                                                   "edges": 2}}}
    assert plugin.on_run_finished(run) is None


# ======================================================================
# The EVK4 layers plugin
# ======================================================================
class Ctx:
    def __init__(self, folder=None):
        self.saved = {}
        self.said = []
        self.folder = folder

    def settings(self):
        return dict(self.saved)

    def save_settings(self, values):
        self.saved.update(values)

    def cameras(self):
        return {}

    def say(self, text):
        self.said.append(text)

    def active_camera(self):
        return "Camera 1"

    def capture_folder(self, camera=None):
        return self.folder


def test_it_is_an_optional_feature_plugin_with_a_window_and_run_hooks():
    from council_core import plugin_host as ph

    m = pm.read(ROOT / "typhon_plugins" / "evk_layers", builtin=True)
    assert m.kind == "feature" and m.contributes == ("panel", "run_hooks")
    assert "typhon.evk_layers" in ph.OPTIONAL_BUILTINS
    assert ("typhon.evk_layers", "evk_layers") in ph.BUILTIN_PLUGINS


def test_bad_settings_fall_back_to_their_defaults():
    from typhon_plugins.evk_layers.plugin import DEFAULTS, clean

    got = clean({"signal": "square", "fps": "999", "window_ms": "x",
                 "record_signal": 1})
    assert got["signal"] == "pulse" and got["fps"] == 240
    assert got["window_ms"] == DEFAULTS["window_ms"]
    assert got["record_signal"] is True


def test_its_settings_switch_trigger_in_and_are_kept(evk):
    from typhon_plugins.evk_layers.plugin import EvkLayersPlugin

    _camera, _device, unit = evk
    plugin = EvkLayersPlugin()
    ctx = Ctx()
    plugin.activate(ctx)
    assert not trigger_in.STATE.on
    plugin.set_values({"record_signal": True, "signal": "gate"})
    assert ctx.saved["record_signal"] is True and ctx.saved["signal"] == \
        "gate"
    assert unit.trigger_in.is_enabled(fake_rig.TriggerIn.Channel.MAIN)
    plugin.deactivate()
    assert not unit.trigger_in.is_enabled(fake_rig.TriggerIn.Channel.MAIN), \
        "switched off, Trigger In goes off"
    again = EvkLayersPlugin()
    again.activate(Ctx())
    again_ctx = Ctx()
    again_ctx.saved = dict(ctx.saved)
    again.activate(again_ctx)
    assert trigger_in.STATE.on and again.values["signal"] == "gate"
    again.deactivate()


def test_each_run_is_cut_when_it_stops_on_its_own_thread(tmp_path,
                                                         monkeypatch):
    from typhon_plugin_api import RunInfo
    from typhon_plugins.evk_layers import plugin as layers_plugin

    monkeypatch.setattr(layers_plugin, "SETTLE_SECONDS", 0.01)
    folder = tmp_path / "Camera 1"
    folder.mkdir()
    path, hal = a_recording(folder, three_layers())
    plugin = layers_plugin.EvkLayersPlugin()
    plugin.split_options = {"hal": hal, "cv2": None, "raw_module": None}
    ctx = Ctx(tmp_path)
    plugin.activate(ctx)
    plugin.set_values({"record_signal": True, "auto_split": True})
    run = RunInfo(run="run1", folders={"Camera 1": folder})
    started = time.monotonic()
    block = plugin.on_run_finished(run)
    assert time.monotonic() - started < 0.5, "the hook returns at once"
    assert block == {"cut_into_layers": ["Camera 1"]}
    deadline = time.monotonic() + 10
    while plugin.busy() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert (folder / "run1_layers" / "layers.csv").is_file()
    assert (folder / "run1_layers" / "layer_003.npz").is_file()
    assert any("3 layer(s)" in s for s in ctx.said)
    plugin.set_values({"auto_split": False})
    assert plugin.on_run_finished(run) is None
    plugin.deactivate()


def test_the_latest_recording_skips_cut_layers(tmp_path):
    from typhon_plugins.evk_layers.plugin import EvkLayersPlugin

    (tmp_path / "a").mkdir()
    old = tmp_path / "a" / "run1_events.raw"
    old.write_bytes(b"1")
    (tmp_path / "run1_layers").mkdir()
    (tmp_path / "run1_layers" / "x_events.raw").write_bytes(b"1")
    plugin = EvkLayersPlugin()
    plugin.ctx = Ctx(tmp_path)
    assert plugin.latest_raw() == old


def test_the_window(evk):
    from PySide6.QtWidgets import QApplication

    from typhon_plugins.evk_layers.panel import EvkLayersPanel
    from typhon_plugins.evk_layers.plugin import EvkLayersPlugin

    QApplication.instance() or QApplication([])
    _camera, _device, unit = evk
    plugin = EvkLayersPlugin()
    ctx = Ctx()
    plugin.activate(ctx)
    panel = EvkLayersPanel(plugin)
    panel.record.setChecked(True)
    panel.signal.setCurrentIndex(1)
    panel.window_ms.setValue(10.0)
    panel.fps.setValue(25)
    assert ctx.saved["record_signal"] is True
    assert ctx.saved["signal"] == "gate" and ctx.saved["fps"] == 25
    assert unit.trigger_in.is_enabled(fake_rig.TriggerIn.Channel.MAIN)
    assert "4.0× slower" in panel.speed.text()
    panel.refresh()
    assert "Trigger In on" in panel.cameras.text()
    plugin.deactivate()
