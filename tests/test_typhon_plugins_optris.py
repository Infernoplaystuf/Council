"""
The Optris thermal camera plugin (typhon_plugins/optris/, 21 December 2026,
Andy: the RTC card's one cable goes into an Optris camera's PIF as its
trigger; "We should also create an optris plugin").

Run against Optris's own SDK (optris_sdk, in requirements.txt) and its
simulated camera: a PI 160 at 32 Hz with a simulated standard PIF whose two
digital inputs the tests set high and low. The camera contract
(tests/contracts/test_camera_plugins.py, case optris-sdk-simulated) checks
the rest every camera plugin owes.

  * temperatures as 16-bit codes (°C = code / 10 - 100), NaN as 0, and the
    live view's palettes, drawn only for an Optris frame;
  * discovery: the simulated camera only when asked for, a held camera said;
  * frames: codes that decode to the camera's own temperatures, the frame's
    own array, its camera clock, the view key;
  * the PIF's inputs as lines PIF DI1 / PIF DI2: levels, a watcher calling
    fire per edge, the hardware_trigger facet refusing an exact run;
  * settings: emissivity reaching the camera, the palette and scale;
  * through Typhon (the fake host): a snapshot run saves 16-bit PNGs and
    <run>_optris_log.csv; Buffer and pick sees the PIF inputs as lines.
"""
from __future__ import annotations

import csv
import sys
import time
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import typhon_plugin_api as api  # noqa: E402
from council_core import optris_camera as thermal  # noqa: E402
from typhon_plugins.optris import pif_lines  # noqa: E402
from typhon_plugins.optris import plugin as op  # noqa: E402

PID = "typhon.optris"

try:
    import optris_sdk  # noqa: F401
    NO_SDK = ""
except Exception as exc:                                    # noqa: BLE001
    NO_SDK = f"optris_sdk is not importable here ({exc})"

needs_sdk = pytest.mark.skipif(bool(NO_SDK), reason=NO_SDK or "x")


class SimulatedOnly:
    """optris_sdk with one simulated camera listed and no real one looked
    for (as the camera contract's case)."""

    simulated_cameras = 1

    def __init__(self):
        import optris_sdk
        self._sdk = optris_sdk

    def __getattr__(self, name):
        return getattr(self._sdk, name)

    def enumerate_devices(self, options=None):
        return []


def wait_for(fn, seconds=3.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if fn():
            return True
        time.sleep(0.005)
    return bool(fn())


@pytest.fixture
def plugin():
    made = op.OptrisPlugin()
    made.sdk = SimulatedOnly()
    return made


@pytest.fixture
def device(plugin):
    info = plugin.discover()[0]
    made = plugin.open(info)
    yield made
    made.close()


def read_some(device, n=1, seconds=5.0):
    out = []
    deadline = time.monotonic() + seconds
    while len(out) < n and time.monotonic() < deadline:
        frame = device.read(500)
        if frame is not None:
            out.append(frame)
    return out


# ======================================================================
# Temperatures as 16-bit codes, and the palettes (no SDK)
# ======================================================================
def test_a_temperature_round_trips_through_its_code_to_a_tenth():
    temps = np.array([[-99.9, -20.05, 0.0], [21.37, 1500.0, np.nan]],
                     dtype=np.float32)
    codes = thermal.encode(temps)
    assert codes.dtype == np.uint16 and codes.flags["C_CONTIGUOUS"]
    assert codes[0, 2] == 1000 and codes[1, 0] == 1214
    assert codes[1, 2] == thermal.NO_READING, "no reading is code 0"
    back = thermal.decode(codes)
    good = np.isfinite(temps)
    assert np.allclose(back[good], temps[good], atol=0.051)
    assert np.isnan(back[1, 2])


def test_codes_are_clipped_not_wrapped():
    codes = thermal.encode(np.array([-500.0, 7000.0], dtype=np.float32))
    assert codes.tolist() == [1, 65535], "0 is kept for no reading"


def test_each_palette_is_a_256_colour_table_from_dark_to_light():
    for name in thermal.PALETTES:
        table = thermal.lut(name)
        assert table.shape == (256, 3) and table.dtype == np.uint8
    iron = thermal.lut("Iron")
    assert iron[0].tolist() == [0, 0, 0]
    assert iron[255].tolist() == [255, 255, 255]
    assert thermal.lut("no such").tolist() == iron.tolist()


def test_the_view_stage_colours_only_an_optris_frame():
    codes = thermal.encode(np.linspace(20, 40, 12, dtype=np.float32)
                           .reshape(3, 4))
    lo, hi = thermal.to_code(20), thermal.to_code(40)
    meta = {thermal.VIEW_KEY: ("Grey", lo, hi)}
    shown = thermal.view_stage(codes, meta)
    assert shown.shape == (3, 4, 3) and shown.dtype == np.uint8
    assert shown[0, 0].tolist() == [0, 0, 0]
    assert shown[-1, -1].tolist() == [255, 255, 255]
    assert thermal.view_stage(codes, {}) is None
    assert thermal.view_stage(codes, {"format": "Mono16"}) is None
    assert thermal.view_stage(codes.astype(np.uint8), meta) is None


def test_auto_scale_follows_the_frame_and_fixed_follows_the_settings():
    auto = thermal.scale_codes(thermal.SCALE_AUTO, 0, 100, 21.0, 35.0)
    assert auto == (thermal.to_code(21.0), thermal.to_code(35.0))
    fixed = thermal.scale_codes(thermal.SCALE_FIXED, 50, 10, 21.0, 35.0)
    assert fixed == (thermal.to_code(10), thermal.to_code(50))
    flat = thermal.scale_codes(thermal.SCALE_AUTO, 0, 100, 25.0, 25.0)
    assert flat[1] == flat[0] + 1


def test_pif_line_names():
    assert pif_lines.line_name(0) == "PIF DI1"
    assert pif_lines.line_index("PIF DI2") == 1
    assert pif_lines.line_index("Line1") is None
    assert pif_lines.line_index("PIF DI0") is None


# ======================================================================
# Discovery and the frames (the SDK's simulated camera)
# ======================================================================
@needs_sdk
def test_the_simulated_camera_is_listed_only_when_asked_for(monkeypatch):
    made = op.OptrisPlugin()
    sdk = SimulatedOnly()
    sdk.simulated_cameras = 0
    made.sdk = sdk
    monkeypatch.delenv(op.SIM_ENV, raising=False)
    assert made.discover() == []
    monkeypatch.setenv(op.SIM_ENV, "2")
    infos = made.discover()
    assert [i.key for i in infos] == ["optris-sim-1", "optris-sim-2"]
    assert all(i.backend == "optris" and i.kind == "frame" for i in infos)


def test_a_camera_another_program_holds_is_said_in_the_scan():
    class Held:
        serial = "21074191"
        model = "PI 450i"
        is_claimed = True
        claimed_by_this_process = False
        claimed_by = "PIX Connect"

    class Sdk:
        simulated_cameras = 0

        @staticmethod
        def enumerate_devices(options=None):
            return [Held()]

    made = op.OptrisPlugin()
    made.sdk = Sdk()
    (info,) = made.discover()
    assert info.key == "optris-21074191" and info.serial == "21074191"
    assert "PI 450i" in info.model and "PIX Connect" in info.model


def test_a_real_camera_is_opened_with_calibration_downloads_off(monkeypatch):
    seen = {}

    class Options:
        def __init__(self, allow_calibration_download=None):
            seen["download"] = allow_calibration_download
            self.calibration_directory = None

    class Camera:
        @staticmethod
        def open(serial=None, options=None):
            seen["serial"] = serial
            seen["folder"] = options.calibration_directory
            raise RuntimeError("no such camera")

    class Sdk:
        CameraOptions = Options

    monkeypatch.setenv(op.CALIBRATION_ENV, r"C:\cali")
    Sdk.Camera = Camera
    made = op.OptrisPlugin()
    made.sdk = Sdk()
    info = api.CameraInfo("optris", "optris-123", "Optris PI 450i", "123",
                          "Optris", "frame")
    with pytest.raises(api.CameraError) as said:
        made.open(info)
    assert seen == {"download": False, "serial": "123",
                    "folder": r"C:\cali"}
    assert "PIX Connect" in str(said.value)


@needs_sdk
def test_frames_are_codes_of_the_cameras_own_temperatures(device):
    device.start()
    try:
        frames = read_some(device, 3)
    finally:
        device.stop()
    assert len(frames) == 3
    first = frames[0]
    assert first.image.dtype == np.uint16
    assert first.image.shape == (device.sensor_size[1],
                                 device.sensor_size[0])
    assert first.image.base is None or isinstance(first.image.base,
                                                  np.ndarray)
    temps = thermal.decode(first.image)
    # The SDK's simulated camera shows 20..40 °C.
    assert 19.5 <= float(np.nanmin(temps)) <= float(np.nanmax(temps)) <= 40.5
    assert [f.index for f in frames] == [1, 2, 3]
    assert frames[1].timestamp_us > frames[0].timestamp_us, "camera clock"
    palette, lo, hi = first.meta[thermal.VIEW_KEY]
    assert palette == "Iron" and hi > lo
    assert first.meta["format"] == "Mono16"
    assert first.meta["min_c"] <= first.meta["max_c"]


@needs_sdk
def test_a_crop_crops_the_temperatures(device):
    got = device.set_roi(api.Roi(10, 20, 40, 30))
    assert got == api.Roi(10, 20, 40, 30)
    device.start()
    try:
        (frame,) = read_some(device, 1)
    finally:
        device.stop()
    assert frame.image.shape == (30, 40)
    assert frame.meta["aoi"] == (10, 20, 40, 30)


@needs_sdk
def test_its_record_says_how_to_read_the_codes(plugin, device):
    record = plugin.record_fields(device)
    assert record["temperature_encoding"] == thermal.ENCODING
    assert record["pif"] == "standard"
    assert record["pif_inputs"] == ["PIF DI1", "PIF DI2"]
    assert record["simulated"] is True
    assert "Hz" in record["operation_mode"]


# ======================================================================
# The PIF's inputs as lines
# ======================================================================
@needs_sdk
def test_the_pif_inputs_are_lines_with_levels(plugin, device):
    facet = plugin.facet(device, "hardware_trigger")
    assert isinstance(facet, api.HardwareTrigger)
    assert facet.lines() == ("PIF DI1", "PIF DI2")
    assert facet.can_watch()
    assert facet.states() == {"PIF DI1": False, "PIF DI2": False}
    device.simulate_pif_input("PIF DI1", True)
    assert facet.states(["PIF DI1"]) == {"PIF DI1": True}
    device.simulate_pif_input("PIF DI1", False)
    assert facet.states(["PIF DI1"]) == {"PIF DI1": False}
    assert "hardware_trigger" not in plugin.capabilities(device), \
        "the camera cannot be armed: the lines alone are offered"


@needs_sdk
def test_a_watcher_fires_once_per_edge(plugin, device):
    facet = plugin.facet(device, "hardware_trigger")
    fired = []
    watcher = facet.watch(["PIF DI1"], fired.append, "AnyEdge")
    try:
        for level in (True, False, True, False):
            device.simulate_pif_input("PIF DI1", level)
            n = len(fired) + 1
            assert wait_for(lambda: len(fired) >= n), (level, fired)
    finally:
        watcher.stop()
    assert fired == ["PIF DI1"] * 4
    assert watcher.counts == {"PIF DI1": 4}
    assert "PIF" in watcher.note and not watcher.running


@needs_sdk
def test_a_rising_edge_watcher_ignores_the_falling_edge(plugin, device):
    facet = plugin.facet(device, "hardware_trigger")
    fired = []
    watcher = facet.watch(["PIF DI2"], fired.append, "RisingEdge")
    try:
        device.simulate_pif_input("PIF DI2", True)
        assert wait_for(lambda: len(fired) == 1)
        device.simulate_pif_input("PIF DI2", False)
        time.sleep(0.05)
    finally:
        watcher.stop()
    assert fired == ["PIF DI2"]


@needs_sdk
def test_watching_a_line_it_has_not_is_refused(plugin, device):
    facet = plugin.facet(device, "hardware_trigger")
    with pytest.raises(api.CameraError):
        facet.watch(["Line1"], None)


@needs_sdk
def test_an_exact_run_is_refused_and_a_snapshot_from_software_is_not(
        plugin, device):
    facet = plugin.facet(device, "hardware_trigger")
    exact = api.CaptureSetup(mode=api.MODE_EXACT, source=api.SOFTWARE)
    snapshot = api.CaptureSetup(mode=api.MODE_SNAPSHOT, source=api.SOFTWARE)
    assert "cannot be triggered" in facet.problem(exact)
    assert facet.problem(snapshot) == ""
    assert facet.problem(api.CaptureSetup()) == ""
    with pytest.raises(api.CameraError):
        facet.arm(exact)
    assert facet.count_edges(None)[0] is None


@needs_sdk
def test_a_camera_with_no_pif_has_no_lines(plugin):
    info = plugin.discover()[0]
    device = plugin.open(info)
    try:
        device._cam.detach_simulated_pif()
        device._pif = None
        facet = plugin.facet(device, "hardware_trigger")
        assert facet.lines() == () and not facet.can_watch()
        assert facet.states(["PIF DI1"]) == {"PIF DI1": None}
    finally:
        device.close()


# ======================================================================
# Settings
# ======================================================================
@needs_sdk
def test_emissivity_reaches_the_camera(device):
    change = device.set_setting("Emissivity", 0.85)
    assert change.ok, change
    assert abs(device._cam.emissivity - 0.85) < 1e-6
    assert abs(device.settings_provider().read("Emissivity") - 0.85) < 1e-6


@needs_sdk
def test_the_palette_and_fixed_scale_reach_the_frames(device):
    assert device.set_setting("Palette", "Rainbow").ok
    assert device.set_setting("ColourScale", thermal.SCALE_FIXED).ok
    assert device.set_setting("ScaleLow", 10.0).ok
    assert device.set_setting("ScaleHigh", 60.0).ok
    device.start()
    try:
        (frame,) = read_some(device, 1)
    finally:
        device.stop()
    assert frame.meta[thermal.VIEW_KEY] == (
        "Rainbow", thermal.to_code(10.0), thermal.to_code(60.0))


@needs_sdk
def test_its_settings_say_the_pif(device):
    rows = {s.key: s for s in device.settings()}
    assert rows["PifKind"].value == "standard"
    assert rows["PifInputs"].value == "PIF DI1 low, PIF DI2 low"
    assert rows["OperationMode"].value.endswith("Hz") or \
        "Hz" in rows["OperationMode"].value
    assert rows["FrameRate"].read_only


# ======================================================================
# Through Typhon (the fake host)
# ======================================================================
@pytest.fixture
def fake(tmp_path):
    from typhon_plugin_api.fake_host import FakeHost

    made = FakeHost(tmp_path / "fake")
    made.host.switch_on(PID)
    made.instance(PID).sdk = SimulatedOnly()
    yield made
    made.close()


@needs_sdk
def test_a_snapshot_run_saves_16_bit_temperatures_and_its_log(fake):
    from council_core import triggered

    fake.connect("frame", label="Optris simulated")
    assert type(fake.host.instance(PID)).__name__ == "OptrisPlugin"
    fake.set("capture.mode", triggered.MODE_SNAPSHOT)
    run = fake.capture(frames=2, during=lambda: (
        fake.capture_now(), time.sleep(0.3), fake.capture_now()))
    assert run.problems() == []
    pngs = run.pngs()
    assert pngs, "pictures saved"
    from PIL import Image

    with Image.open(pngs[0]) as picture:
        data = np.asarray(picture)
    assert data.dtype in (np.uint16, np.int32) and data.max() > 1000
    temps = thermal.decode(data.astype(np.uint16))
    assert 19.5 <= float(np.nanmin(temps)) <= 40.5
    log = run.file(op.FRAMES_SUFFIX)
    with open(log, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert rows, "a row per frame the camera sent while the run recorded"
    assert list(rows[0]) == list(op.FRAMES_HEADER)
    assert rows[0]["pif"] == "PIF DI1 low, PIF DI2 low"
    assert run.end["plugins"][PID]["optris_frames"]
    # every frame of the run as one exact video and one to watch
    exact = run.file(op.VIDEO_SUFFIX)
    assert run.file(op.WATCH_SUFFIX).stat().st_size > 0
    frames = list(thermal.read_codes(exact))
    assert frames and frames[0].dtype == np.uint16
    video = run.end["plugins"][PID]["optris_frames"]
    (made,) = video.values()
    assert made["video"]["exact"]["frames"] == len(frames)
    assert made["video"]["exact"]["error"] == ""
    assert 19.5 <= float(np.nanmin(thermal.decode(frames[0]))) <= 40.5


@needs_sdk
def test_run_video_off_saves_no_video(fake):
    from council_core import triggered

    fake.connect("frame", label="Optris simulated")
    fake.set("RunVideo", op.RUN_VIDEO_OFF)
    fake.set("capture.mode", triggered.MODE_SNAPSHOT)
    run = fake.capture(frames=1, during=lambda: fake.capture_now())
    assert run.problems() == []
    assert not list(run.folder.rglob("*" + op.VIDEO_SUFFIX))
    assert not list(run.folder.rglob("*" + op.WATCH_SUFFIX))


def test_the_exact_video_gives_back_every_code(tmp_path):
    rng = np.random.default_rng(3)
    frames = [rng.integers(0, 65536, (48, 64), dtype=np.uint16)
              for _ in range(14)]
    frames[0][:] = 0                        # no reading
    frames[1][0, 0] = 65535
    video = thermal.LosslessVideo(tmp_path / "a.mkv")
    for k, codes in enumerate(frames):
        video.add(codes, {}, k / 25)
    assert video.close() == 14 and video.error == ""
    back = list(thermal.read_codes(tmp_path / "a.mkv"))
    assert len(back) == 14
    assert all(np.array_equal(a, b) for a, b in zip(frames, back))
    assert abs(video.fps - 25) < 0.5
    out = tmp_path / "frames"
    assert thermal.video_frames(tmp_path / "a.mkv", out) == 14
    from PIL import Image

    with Image.open(out / "frame_000002.png") as picture:
        assert np.array_equal(np.asarray(picture).astype(np.uint16),
                              frames[1])
    with pytest.raises(FileExistsError):
        thermal.video_frames(tmp_path / "a.mkv", out)   # never over a file


def test_the_exact_video_is_smaller_than_pngs_of_a_noisy_scene(tmp_path):
    import cv2

    rng = np.random.default_rng(5)
    y, x = np.mgrid[0:120, 0:160]
    base = 1200 + 3 * x + 2 * y
    video = thermal.LosslessVideo(tmp_path / "b.mkv")
    png = 0
    for k in range(12):
        codes = (base + rng.normal(0, 3, base.shape)).astype(np.uint16)
        video.add(codes, {}, k / 30)
        png += len(cv2.imencode(".png", codes)[1])
    video.close()
    assert (tmp_path / "b.mkv").stat().st_size < png


def test_run_videos_write_on_their_own_thread(tmp_path):
    videos = thermal.RunVideos(tmp_path / "r.mkv", tmp_path / "r.mp4")
    meta = {thermal.VIEW_KEY: ("Iron", 1000, 1600)}
    for k in range(12):
        videos.put(np.full((30, 40), 1200 + k, np.uint16), meta, k / 30)
    out = videos.stop()
    assert out["exact"]["frames"] == 12 and out["watch"]["frames"] == 12
    assert out["frames_left_out_busy"] == 0
    back = list(thermal.read_codes(tmp_path / "r.mkv"))
    assert [int(f[0, 0]) for f in back] == [1200 + k for k in range(12)]


@needs_sdk
def test_buffer_and_pick_sees_the_pif_inputs_as_lines(fake):
    fake.connect("frame", label="Optris simulated")
    fake.host.switch_on("typhon.buffer_pick")
    buffer_pick = fake.instance("typhon.buffer_pick")
    assert buffer_pick.camera_lines(fake.camera) == ["PIF DI1", "PIF DI2"]


# ======================================================================
# Buffer and pick's pulse codes from the PIF (once PR 117's mode is in)
# ======================================================================
def _pulse_mode():
    try:
        from typhon_plugins.buffer_pick import core
    except Exception:                                       # noqa: BLE001
        return None
    return core if hasattr(core, "MODE_PULSES") else None


@needs_sdk
@pytest.mark.skipif(_pulse_mode() is None,
                    reason="Buffer and pick has no pulse codes here yet")
def test_pulse_codes_on_the_pif_input_are_told_apart(plugin, device,
                                                     tmp_path):
    """The RTC card's one wire into the PIF: capture / start / end told
    apart by length, read through the SDK by Buffer and pick's own line
    reader (lengths as the guide suggests for a thermal camera)."""
    from types import SimpleNamespace

    from typhon_plugins.buffer_pick.plugin import BufferPickPlugin
    from typhon_plugins.trigger import gate_wraps

    core = _pulse_mode()
    facet = plugin.facet(device, "hardware_trigger")
    picker = BufferPickPlugin()
    handles = {"cam1": SimpleNamespace(kind="frame", connected=True,
                                       facet=lambda n: facet
                                       if n == "hardware_trigger" else None)}
    picker.activate(SimpleNamespace(settings=lambda: {},
                                    save_settings=lambda v: None,
                                    say=lambda t: None,
                                    cameras=lambda: handles))

    class Books:
        summary = {"triggers": 0}

        def tag(self, frame):
            return None

    try:
        picker.update_settings({
            "enabled": True, "mode": core.MODE_PULSES, "line": "PIF DI1",
            "line_camera": "cam1", "capture_ms": 60, "start_ms": 150,
            "end_ms": 300, "min_gap_ms": 40})
        gate_wraps.wrap("cam1", Books(), "runO", tmp_path, 30.0)
        plan = api.RunPlan(base="runO", cameras={
            "cam1": api.RunCamera(name="cam1", kind="frame", capture={
                "mode": api.MODE_SNAPSHOT})})
        assert picker.check_start(plan) == ""
        picker.on_run_started(api.RunInfo(run="runO",
                                          folders={"cam1": tmp_path}))
        assert picker.poller is not None, "the PIF input's level is read"
        for width in (0.060, 0.150, 0.300):
            device.simulate_pif_input("PIF DI1", True)
            time.sleep(width)
            device.simulate_pif_input("PIF DI1", False)
            time.sleep(0.12)
        assert wait_for(lambda: picker.pulses >= 3, 3.0), picker.pulse_log
        log = "\n".join(picker.pulse_log)
        assert "Capture now" in log and "Start acquisition" in log and \
            "End acquisition" in log, log
    finally:
        picker.deactivate()
