"""
typhon.plc for any setup (Andy, 11 December 2026: "it should not work
solely for bottles on a belt. Like for example my fan blade example").

  * Do-More coils (MC), discrete inputs (MI) and one bit of a register
    (MHR8:3) as addresses, read over Modbus TCP and RTU;
  * what counts as an event: a count going up, a bit turning on / off /
    either, a register changing or crossing a value, then every Nth;
  * the delay: none, a time, a distance at a speed (mm, inches, degrees
    at rpm), encoder counts;
  * older saved settings open with the old behaviour, and the check keeps
    its "bottles" key beside "events";
  * the network source on a bit, a value, a gated timer and an encoder
    delay against the simulated PLC;
  * wire mode writing the counts and every Nth for the ladder, the nudge
    buttons, Centre the object's refusals, and the window offscreen.

Offscreen; the PLC is the simulated one on 127.0.0.1.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("COUNCIL_NO_DIALOGS", "1")

import pytest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import frame_camera  # noqa: E402
from council_core import triggered as tg  # noqa: E402
from tests.test_typhon_plugins_trigger import (  # noqa: E402,F401
    connect_sim, home, host, plugin_project, restore, run_files, set_up,
    wait_for)
from tests.test_typhon_plugins_plc import (  # noqa: E402
    PLC, plc_on, with_a_trigger_delay)
from typhon_plugins.plc import timing  # noqa: E402
from typhon_plugins.plc.modbus import (  # noqa: E402
    COIL, DISCRETE, HOLDING, INPUT, ModbusClient, ModbusRtuClient,
    parse_address)
from typhon_plugins.plc.plugin import (  # noqa: E402
    SOURCE_NAME, PlcLink, PlcSource)
from typhon_plugins.plc.simulator import SimulatedPlc  # noqa: E402


@pytest.fixture
def sim():
    plc = SimulatedPlc(running=False).start()
    yield plc
    plc.stop()


# ======================================================================
# Addresses: coils, discrete inputs, a bit of a register
# ======================================================================
@pytest.mark.parametrize("text,table,offset,bit", [
    ("MC1", COIL, 0, None), ("mc 12", COIL, 11, None),
    ("00001", COIL, 0, None), ("000005", COIL, 4, None),
    ("MI3", DISCRETE, 2, None), ("10003", DISCRETE, 2, None),
    ("MHR8:3", HOLDING, 7, 3), ("mhr8.15", HOLDING, 7, 15),
    ("40008:0", HOLDING, 7, 0), ("MIR2:1", INPUT, 1, 1)])
def test_bits_and_coils_are_addresses(text, table, offset, bit):
    a = parse_address(text)
    assert (a.table, a.offset, a.bit) == (table, offset, bit)
    assert a.is_bit == (table in (COIL, DISCRETE) or bit is not None)
    assert not a.writable or (table == HOLDING and bit is None)


@pytest.mark.parametrize("text", ["MC1:2", "MHR8:16", "MI0", "MHR8:"])
def test_a_wrong_bit_is_refused_in_words(text):
    with pytest.raises(ValueError):
        parse_address(text)


def test_bits_are_read_over_tcp_and_serial(sim):
    sim.set_bit(0, True)                      # MC1
    sim.set_bit(9, True, table="discrete")    # MI10
    sim.set_register(7, 0b1000)               # MHR8 = 8: bit 3 on
    for client in (ModbusClient("127.0.0.1", sim.port),
                   ModbusRtuClient(sim.rtu_port, 1, "sim")):
        try:
            assert client.read_value(parse_address("MC1")) == 1
            assert client.read_value(parse_address("MC2")) == 0
            assert client.read_value(parse_address("MI10")) == 1
            assert client.read_value(parse_address("MHR8:3")) == 1
            assert client.read_value(parse_address("MHR8:2")) == 0
            assert client.read_value(parse_address("MHR8")) == 8
        finally:
            client.close()
    with pytest.raises(ValueError):
        ModbusClient("127.0.0.1", sim.port).read(parse_address("MC1"))


# ======================================================================
# What counts as an event
# ======================================================================
def events(settings, values):
    watch = timing.EventWatch(settings)
    return [watch.step(v) for v in values]


def test_a_count_going_up_is_the_old_trigger():
    s = timing.PlcSettings()
    assert s.trigger == timing.TRIG_COUNT
    assert events(s, [5, 5, 7, 65535, 1, 0]) == [0, 0, 2, 0, 2, 0], \
        "a jump past the limit and a reset are no events"


@pytest.mark.parametrize("edge,expected", [
    (timing.EDGE_ON, [0, 1, 0, 0, 1, 0]),
    (timing.EDGE_OFF, [0, 0, 1, 0, 0, 1]),
    (timing.EDGE_BOTH, [0, 1, 1, 0, 1, 1])])
def test_a_bit_turning_on_or_off(edge, expected):
    s = timing.PlcSettings(trigger=timing.TRIG_BIT, edge=edge)
    assert events(s, [0, 1, 0, 0, 1, 0]) == expected


@pytest.mark.parametrize("test,target,values,expected", [
    (timing.VALUE_CHANGES, 0, [3, 3, 4, 4, 9], [0, 0, 1, 0, 1]),
    (timing.VALUE_EQUALS, 5, [4, 5, 5, 6, 5], [0, 1, 0, 0, 1]),
    (timing.VALUE_ABOVE, 100, [90, 101, 120, 99, 150], [0, 1, 0, 0, 1]),
    (timing.VALUE_BELOW, 100, [120, 99, 50, 101, 10], [0, 1, 0, 0, 1])])
def test_a_register_changing_or_crossing_a_value(test, target, values,
                                                 expected):
    s = timing.PlcSettings(trigger=timing.TRIG_VALUE, value_test=test,
                           value_target=target)
    assert events(s, values) == expected


def test_only_every_nth_event_makes_a_picture():
    s = timing.PlcSettings(every_nth=3)
    assert events(s, [0, 1, 2, 3, 4, 10]) == [0, 0, 0, 1, 0, 2]
    bits = timing.PlcSettings(trigger=timing.TRIG_BIT, every_nth=2)
    assert sum(events(bits, [0, 1, 0, 1, 0, 1, 0, 1])) == 2


def test_the_trigger_is_said_in_words():
    assert timing.describe_trigger(timing.PlcSettings()) == "MHR1 goes up"
    assert timing.describe_trigger(timing.PlcSettings(
        trigger=timing.TRIG_BIT, bit_register="MI2",
        edge=timing.EDGE_OFF)) == "MI2 turns off"
    assert timing.describe_trigger(timing.PlcSettings(
        trigger=timing.TRIG_VALUE, value_test=timing.VALUE_ABOVE,
        value_target=7, every_nth=2)) == "MHR8 goes above 7 (every 2th)"
    assert "while MC1 is on" in timing.describe_trigger(timing.PlcSettings(
        trigger=timing.TRIG_TIMER))


# ======================================================================
# The delay
# ======================================================================
def test_each_kind_of_delay():
    base = dict(fixed_latency_ms=1.0, offset_ms=0.5)
    none = timing.PlcSettings(delay_kind=timing.DELAY_NONE, **base)
    assert timing.camera_delay_us(none, None) == pytest.approx(0.0), \
        "never below 0"
    none.fixed_latency_ms = 0.0
    assert timing.camera_delay_us(none, None) == pytest.approx(500.0)
    t = timing.PlcSettings(delay_kind=timing.DELAY_TIME, delay_ms=40.0,
                           **base)
    assert timing.camera_delay_us(t, None) == pytest.approx(39500.0), \
        "a time needs no speed"
    inches = timing.PlcSettings(units=timing.UNIT_INCH, distance_mm=10.0,
                                **base)
    assert timing.camera_delay_us(inches, 20.0) == pytest.approx(499500.0)
    # a fan at 1,200 rpm turns 7,200 degrees a second: 36 degrees = 5 ms
    fan = timing.PlcSettings(units=timing.UNIT_DEG, distance_mm=36.0)
    assert timing.camera_delay_us(fan, 1200.0) == pytest.approx(5000.0)
    assert fan.speed_unit == "rpm"
    counts = timing.PlcSettings(delay_kind=timing.DELAY_COUNTS,
                                delay_counts=50)
    assert timing.camera_delay_us(counts, None) == pytest.approx(0.0), \
        "the counts are waited for by the ladder"
    assert timing.fire_at(t, None, 10.0, 0.002, 0.002) == pytest.approx(
        10.0 - 0.002 + 0.040 - 0.001 + 0.0005)


def test_centring_corrects_encoder_counts():
    # 20 px late at 0.5 mm/px and 0.25 mm a count: 40 counts fewer
    assert timing.correction_counts(20.0, 0.5, 0.25) == pytest.approx(-40)
    assert timing.correction_counts(20.0, 0.5, 0.0) is None


# ======================================================================
# Older projects and the words
# ======================================================================
OLD_SAVED = {"link": timing.LINK_TCP, "host": "10.0.0.5", "port": 502,
             "mode": timing.MODE_NETWORK, "count_register": "MHR1",
             "speed_source": timing.SPEED_PLC, "speed_mm_s": 300.0,
             "speed_register": "MHR2", "speed_scale": 10.0,
             "distance_mm": 80.0, "fixed_latency_ms": 1.5, "offset_ms": -2.0,
             "view_mm": 120.0, "direction": timing.DIR_LEFT,
             "fire_register": "MHR3", "timer_register": "MHR5"}


def test_an_older_project_opens_with_the_old_behaviour():
    s = timing.PlcSettings.from_values(OLD_SAVED)
    for key, value in OLD_SAVED.items():
        assert getattr(s, key) == value, key
    assert s.trigger == timing.TRIG_COUNT
    assert s.delay_kind == timing.DELAY_DISTANCE
    assert s.units == timing.UNIT_MM and s.every_nth == 1
    assert s.watched() == "MHR1"
    assert timing.camera_delay_us(s, 400.0) == pytest.approx(
        (0.2 - 0.0015 - 0.002) * 1e6)
    again = timing.PlcSettings.from_values(s.values())
    assert again == s


def test_new_settings_are_kept_and_bad_ones_tidied():
    odd = timing.PlcSettings.from_values({
        "trigger": "?", "edge": "?", "value_test": "?", "delay_kind": "?",
        "units": "furlongs", "every_nth": 0, "timer_ms": 0,
        "value_target": 70000, "item": "   ", "delay_ms": -5})
    assert odd.trigger == timing.TRIG_COUNT and odd.edge == timing.EDGE_ON
    assert odd.value_test == timing.VALUE_CHANGES
    assert odd.delay_kind == timing.DELAY_DISTANCE
    assert odd.units == timing.UNIT_MM and odd.every_nth == 1
    assert odd.timer_ms == 1.0 and odd.value_target == 65535
    assert odd.item == "part" and odd.delay_ms == 0.0
    s = timing.PlcSettings(item="blade", trigger=timing.TRIG_TIMER,
                           delay_kind=timing.DELAY_COUNTS, delay_counts=12)
    assert timing.PlcSettings.from_values(s.values()) == s


def test_the_check_speaks_the_users_word_and_keeps_bottles():
    out = timing.event_check(3, 2, {"cam1": 1}, item="blade")
    assert out["events"] == out["bottles"] == 3 and out["item"] == "blade"
    assert "cam1: 2 frame(s) short of 3 blades" in out["words"]
    assert "Typhon fired 2 of 3 blades" in out["words"]
    assert timing.event_check(1, None, {"cam1": 1}, item="battery")[
        "words"] == "1 battery, every one pictured"
    assert timing.PlcSettings(item="box").items(2) == "2 boxes"
    assert timing.bottle_check(2, None, {"cam1": 2})["words"] == \
        "2 bottles, every one pictured", "the old check in bottles"


# ======================================================================
# The network source on the new triggers
# ======================================================================
def source_on(plc, **values):
    s = timing.PlcSettings(mode=timing.MODE_NETWORK, poll_ms=2.0, **values)
    source = PlcSource(SOURCE_NAME,
                       lambda: PlcLink(s, ModbusClient("127.0.0.1",
                                                       plc.port)), s)
    fired = []
    source.start(lambda e: fired.append(time.perf_counter()))
    return source, fired


def test_the_network_source_fires_when_a_bit_turns_on(sim):
    source, fired = source_on(sim, trigger=timing.TRIG_BIT,
                              bit_register="MI4",
                              delay_kind=timing.DELAY_TIME, delay_ms=30.0)
    try:
        time.sleep(0.05)
        for _ in range(3):
            sim.set_bit(3, True, table="discrete")
            on_at = time.perf_counter()
            assert wait_for(lambda n=len(fired): len(fired) > n, 2.0)
            assert 0.02 < fired[-1] - on_at < 0.09, fired[-1] - on_at
            sim.set_bit(3, False, table="discrete")
            time.sleep(0.03)
        assert len(fired) == 3, "turning off is no event"
        assert source.bottles == 3 and source.error == ""
    finally:
        source.stop()


def test_the_network_source_fires_when_a_step_register_reaches_a_value(sim):
    source, fired = source_on(sim, trigger=timing.TRIG_VALUE,
                              value_register="MHR8",
                              value_test=timing.VALUE_EQUALS,
                              value_target=4, delay_kind=timing.DELAY_NONE)
    try:
        for step in (1, 2, 3, 4, 5, 6, 4):
            sim.set_register(7, step)
            time.sleep(0.02)
        assert wait_for(lambda: len(fired) == 2, 2.0), fired
        time.sleep(0.05)
        assert len(fired) == 2
    finally:
        source.stop()


def test_the_gated_timer_fires_only_while_its_bit_is_on(sim):
    source, fired = source_on(sim, trigger=timing.TRIG_TIMER,
                              bit_register="MC2", timer_ms=20.0,
                              delay_kind=timing.DELAY_NONE)
    try:
        time.sleep(0.1)
        assert fired == [], "off: no pictures"
        sim.set_bit(1, True)
        time.sleep(0.2)
        sim.set_bit(1, False)
        time.sleep(0.05)
        n = len(fired)
        assert 6 <= n <= 14, n                # ~10 at 20 ms
        time.sleep(0.1)
        assert len(fired) == n, "stopped when the bit went off"
        gaps = [b - a for a, b in zip(fired, fired[1:])]
        assert all(0.005 < g < 0.05 for g in gaps), gaps
    finally:
        source.stop()


def test_the_network_source_waits_for_encoder_counts(sim):
    source, fired = source_on(sim, trigger=timing.TRIG_COUNT,
                              count_register="MHR1",
                              delay_kind=timing.DELAY_COUNTS,
                              delay_counts=100, encoder_register="MHR9")
    try:
        sim.set_register(8, 65500)            # the encoder, near its wrap
        time.sleep(0.05)
        sim.set_register(0, 1)                # an event
        time.sleep(0.05)
        for enc in (65550 - 65536, 30, 50):   # 50 .. 86 counts on
            sim.set_register(8, enc)
            time.sleep(0.03)
        assert fired == [], "not yet 100 counts"
        sim.set_register(8, 64)               # 100 counts on (wrapped)
        assert wait_for(lambda: len(fired) == 1, 1.0)
    finally:
        source.stop()


# ======================================================================
# In a "Typhon (plugins)" project
# ======================================================================
def test_wire_mode_writes_the_counts_and_every_nth_for_the_ladder(
        plugin_project, monkeypatch):
    plugin = plc_on(plugin_project, {
        "simulated": True, "mode": timing.MODE_WIRE,
        "delay_kind": timing.DELAY_COUNTS, "delay_counts": 250,
        "preset_register": "MHR10", "every_nth": 4,
        "nth_register": "MHR11", "follow_speed": False})
    try:
        with_a_trigger_delay(monkeypatch)
        assert wait_for(lambda: plugin.reading.get("connected"), 5.0)
        said = plugin.apply_delay()
        assert "Wrote 250 to MHR10, 4 to MHR11." in said, said
        assert plugin.sim.holding[9] == 250 and plugin.sim.holding[10] == 4
        assert "Trigger delay set to 0.000 ms" in said, said
        plugin.update_settings({"preset_register": "MIR3"})
        assert "must be a holding register" in plugin.apply_delay()
    finally:
        plugin.deactivate()


def test_the_nudge_buttons_move_the_picture(plugin_project, monkeypatch):
    plugin = plc_on(plugin_project, {
        "simulated": True, "mode": timing.MODE_WIRE,
        "delay_kind": timing.DELAY_TIME, "delay_ms": 10.0,
        "nudge_ms": 0.5, "follow_speed": False})
    try:
        with_a_trigger_delay(monkeypatch)
        said = plugin.nudge(later=True)
        assert plugin.settings.offset_ms == pytest.approx(0.5)
        assert "later by 0.5 ms" in said and "10.500 ms" in said, said
        plugin.nudge(later=False)
        plugin.nudge(later=False)
        assert plugin.settings.offset_ms == pytest.approx(-0.5)
        assert frame_camera._LIVE.device.capture.delay_us == \
            pytest.approx(9500.0)
        assert host().settings(PLC)["offset_ms"] == pytest.approx(-0.5)
    finally:
        plugin.deactivate()


def test_centre_the_object_says_when_it_cannot_help(plugin_project):
    plugin = plc_on(plugin_project, {"simulated": True,
                                     "delay_kind": timing.DELAY_TIME})
    try:
        assert "Earlier / Later" in plugin.calibrate()
        plugin.update_settings({"delay_kind": timing.DELAY_DISTANCE,
                                "units": timing.UNIT_DEG})
        assert "straight line" in plugin.calibrate()
        plugin.update_settings({"units": timing.UNIT_MM, "item": "blade"})
        said = plugin.calibrate()
        assert "blades" in said and "bottle" not in said, said
    finally:
        plugin.deactivate()


def test_a_network_run_on_a_bit_checks_every_event(plugin_project,
                                                    tmp_path):
    plugin = plc_on(plugin_project, {
        "simulated": True, "mode": timing.MODE_NETWORK,
        "trigger": timing.TRIG_BIT, "bit_register": "MC3",
        "delay_kind": timing.DELAY_NONE, "item": "blade",
        "count_register": "MHR2000"})
    try:
        plugin.sim.belt_running = False
        set_up(mode=tg.MODE_SNAPSHOT, source=SOURCE_NAME, per=1)
        folder = tmp_path / "frames"
        out = frame_camera.start(str(folder))
        assert out.get("ok", True), out
        session = frame_camera._LIVE.session
        time.sleep(0.1)
        for _ in range(3):
            plugin.sim.set_bit(2, True)
            time.sleep(0.05)
            plugin.sim.set_bit(2, False)
            time.sleep(0.05)
        assert wait_for(lambda: session.stats().recorded >= 3)
        time.sleep(0.2)
        frame_camera.stop()
        run = next(folder.glob("*_run_end.json")).name[:-len("_run_end.json")]
        block = run_files(folder, run)["end"]["plugins"][PLC]
        assert block["trigger"] == "MC3 turns on"
        assert block["item"] == "blade"
        # not MHR2000 (0 all along): the source's own events are counted
        assert block["events"] == block["bottles"] == 3, block
        assert block["network"]["triggers"] == 3
    finally:
        plugin.deactivate()


def test_the_general_window_is_built_offscreen(plugin_project):
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    plugin = plc_on(plugin_project, {"simulated": True})
    try:
        panel = host().build_panel(PLC)
        assert not panel.bit_row.isVisibleTo(panel)
        assert panel.distance.isVisibleTo(panel)
        panel.trigger.setCurrentText(timing.TRIG_BIT)
        assert plugin.settings.trigger == timing.TRIG_BIT
        assert panel.bit_row.isVisibleTo(panel)
        assert not panel.value_row.isVisibleTo(panel)
        panel.trigger.setCurrentText(timing.TRIG_VALUE)
        assert panel.value_row.isVisibleTo(panel)
        panel.delay_kind.setCurrentText(timing.DELAY_TIME)
        assert panel.delay_ms.isVisibleTo(panel)
        assert not panel.distance.isVisibleTo(panel)
        assert not panel.calibrate_button.isEnabled()
        panel.delay_kind.setCurrentText(timing.DELAY_DISTANCE)
        panel.units.setCurrentText(timing.UNIT_DEG)
        assert panel.speed.suffix() == " rpm"
        assert plugin.settings.units == timing.UNIT_DEG
        panel.item.setText("blade")
        panel.save()
        assert plugin.settings.item == "blade"
        panel.later_button.click()
        assert plugin.settings.offset_ms == pytest.approx(1.0)
        assert panel.offset.value() == pytest.approx(1.0)
        panel.test()
        assert "MHR8 = 0" in panel.said.text(), panel.said.text()
        panel.trigger.setCurrentText(timing.TRIG_COUNT)
        panel.test()
        assert "blade count" in panel.said.text(), panel.said.text()
        assert "rpm" in panel.said.text()
        panel.deleteLater()
        app.processEvents()
    finally:
        plugin.deactivate()
