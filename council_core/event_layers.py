"""
One event recording cut into LAYERS (Andy, 14 December 2026: "Does Typhon
support turning on and off event based cameras to get videos for individual
layers"; he picked "EVK4 Trigger In, then split").

THE IDEA
The EVK4 records one .raw from Start to Stop, as it always has: it is never
stopped and started between layers (one connection cannot restart its
stream, and a reconnect would lose the first moments of each layer). A
layer signal from the printer or the PLC goes into the EVK4's Trigger In
(the Prophesee plugin switches it on: typhon_plugins/prophesee/layers.py),
so each edge of it is an event IN the .raw, stamped on the camera's own
clock beside the CD events. After the run this module reads those edges,
works out where each layer starts and ends, and writes, per layer, the
layer's events (a .raw of its own, or .npz) and a video; and one
layers.csv that the Event analysis Melt-Pool tab takes as its layer
trigger CSV (columns time_s, layer_id).

THE SIGNAL, TWO WAYS
  * "pulse": one pulse as each layer starts. A layer runs from its edge to
    the next layer's edge; the last one to the end of the recording.
  * "gate": the signal is on while a layer prints (laser on, say). A layer
    runs from the edge that turns it on to the edge that turns it off;
    what is recorded between layers (recoating) is in no layer — the
    camera "off" between layers, without stopping it.
"Starts on" says which edge starts a layer (rising or falling). The EVK4's
Trigger In circuit INVERTS the polarity (Prophesee's timing interfaces
page: a rising edge gives an OFF event, p=0, a falling edge an ON event,
p=1); `inverted=True`, the default, undoes that, so "rising" means a
rising edge on the wire. Edges closer than `debounce_us` to the last one
kept of the same direction are dropped (a relay contact bounces).

TIMES
Read as Event analysis reads a .raw (metavision_hal: no index file written
beside it, times shifted to start near zero), so a layer's time_s is on the
same timeline as its tabs' — the Melt-Pool tab takes layers.csv as is.

Nothing beside the recording is changed: the layers go into a NEW folder
(`<run>_layers`, numbered if it exists), each file written under a
temporary name and renamed when whole.
"""
from __future__ import annotations

import csv
import dataclasses
import math
import os
import time
from pathlib import Path
from typing import Any, Callable, Iterator, List, Optional, Sequence, Tuple

import numpy as np

SIGNALS = ("pulse", "gate")
EDGES = ("rising", "falling")
#: What a layer's events are saved as: a .raw of its own (OpenEB's
#: metavision_sdk_stream writer), numpy's .npz (x, y, p, t, width, height:
#: Event analysis opens it with no SDK), whichever works first, or none.
EVENT_FILES = ("auto", "raw", "npz", "none")
DEFAULT_DEBOUNCE_US = 2000
DEFAULT_WINDOW_MS = 10.0
DEFAULT_FPS = 30
#: The main Trigger In channel (I_TriggerIn::Channel::Main, 0 on the EVK4).
MAIN_CHANNEL = 0
CSV_NAME = "layers.csv"
CSV_FIELDS = ("layer_id", "time_s", "end_s", "length_s", "events",
              "events_file", "video_file")
#: Colours of the layer video (BGR): ON events white, OFF events blue, on
#: black.
ON_COLOUR = (255, 255, 255)
OFF_COLOUR = (230, 140, 40)

EXT_TRIGGER_DTYPE = np.dtype({"names": ["p", "t", "id"],
                              "formats": ["<i2", "<i8", "<i2"],
                              "offsets": [0, 8, 16], "itemsize": 24})


class LayerError(Exception):
    """A recording that cannot be cut into layers, in words for the user."""


@dataclasses.dataclass
class LayerSettings:
    """How the layer signal is read (the EVK4 layers plugin's settings)."""

    signal: str = "pulse"
    starts_on: str = "rising"
    #: The EVK4's Trigger In inverts: p=0 is a rising edge on the wire.
    inverted: bool = True
    channel: int = MAIN_CHANNEL
    debounce_us: int = DEFAULT_DEBOUNCE_US
    #: Layers shorter than this are dropped (0 keeps every one).
    min_layer_us: int = 0

    def checked(self) -> "LayerSettings":
        if self.signal not in SIGNALS:
            raise LayerError(f"the signal is {SIGNALS[0]!r} or "
                             f"{SIGNALS[1]!r}, not {self.signal!r}")
        if self.starts_on not in EDGES:
            raise LayerError(f"a layer starts on a rising or a falling "
                             f"edge, not {self.starts_on!r}")
        self.debounce_us = max(0, int(self.debounce_us))
        self.min_layer_us = max(0, int(self.min_layer_us))
        self.channel = int(self.channel)
        return self


@dataclasses.dataclass
class Layer:
    """One layer: its label, its times on the recording's timeline (µs),
    and once cut, how many events it holds and its files."""

    label: str
    start_us: int
    end_us: int
    events: int = 0
    events_file: str = ""
    video_file: str = ""

    @property
    def length_us(self) -> int:
        return max(0, int(self.end_us) - int(self.start_us))


@dataclasses.dataclass
class SplitResult:
    folder: Optional[Path]
    layers: List[Layer]
    csv: Optional[Path]
    #: Events before the first layer, between layers (gate) and after.
    outside: int = 0
    edges: int = 0
    notes: List[str] = dataclasses.field(default_factory=list)
    stopped: bool = False

    def summary(self) -> str:
        if not self.layers:
            return "; ".join(self.notes) or "no layers"
        made = [f"{len(self.layers)} layer(s) from {self.edges} edge(s)"]
        if self.folder is not None:
            made.append(f"in {self.folder}")
        if self.stopped:
            made.append("STOPPED before the end")
        return ", ".join(made) + ("; " + "; ".join(self.notes)
                                  if self.notes else "")


# ======================================================================
# The edges and the layers they make
# ======================================================================
def edges_from(triggers: Any, settings: LayerSettings
               ) -> List[Tuple[int, bool]]:
    """(time µs, rising on the wire) of every edge on the settings'
    channel, in time order, bounced edges dropped."""
    settings.checked()
    trig = np.asarray(triggers)
    if trig.size == 0:
        return []
    if "id" in (trig.dtype.names or ()):
        trig = trig[trig["id"] == settings.channel]
    trig = trig[np.argsort(trig["t"], kind="stable")]
    out: List[Tuple[int, bool]] = []
    last = {True: None, False: None}
    for p, t in zip(trig["p"].tolist(), trig["t"].tolist()):
        rising = (int(p) <= 0) if settings.inverted else (int(p) > 0)
        before = last[rising]
        if before is not None and t - before < settings.debounce_us:
            continue
        last[rising] = int(t)
        out.append((int(t), rising))
    return out


def find_layers(edges: Sequence[Tuple[int, bool]], settings: LayerSettings,
                end_us: int, start_us: int = 0) -> List[Layer]:
    """The layers `edges` mark in a recording from `start_us` to `end_us`.
    Numbered 1, 2, ... in time order."""
    settings.checked()
    starts_rising = settings.starts_on == "rising"
    spans: List[Tuple[int, int]] = []
    if settings.signal == "pulse":
        begins = [t for t, rising in edges if rising == starts_rising]
        for i, t in enumerate(begins):
            end = begins[i + 1] if i + 1 < len(begins) else end_us
            spans.append((t, end))
    else:
        open_at: Optional[int] = None
        seen_any = False
        for t, rising in edges:
            if rising == starts_rising:
                if open_at is None:
                    open_at = t
            else:
                if open_at is not None:
                    spans.append((open_at, t))
                elif not seen_any:
                    # The run started while a layer was printing.
                    spans.append((start_us, t))
                open_at = None
            seen_any = True
        if open_at is not None:
            spans.append((open_at, end_us))
    layers = []
    for begin, end in spans:
        begin, end = int(begin), int(max(begin, end))
        if end - begin <= 0 or end - begin < settings.min_layer_us:
            continue
        layers.append(Layer(str(len(layers) + 1), begin, end))
    return layers


def layers_from_csv(path: Any, end_us: int, offset_s: float = 0.0
                    ) -> List[Layer]:
    """Layers from a CSV with time_s and layer_id (the Melt-Pool tab's
    layer trigger CSV, or a layers.csv written here): each row starts a
    layer, which ends at the next row, or at its end_s when there is one."""
    rows: List[Tuple[float, str, Optional[float]]] = []
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        names = set(reader.fieldnames or ())
        if not {"time_s", "layer_id"} <= names:
            raise LayerError("the layer CSV needs the columns time_s and "
                             "layer_id")
        for row in reader:
            try:
                t = float(row["time_s"]) + float(offset_s)
            except (TypeError, ValueError):
                raise LayerError(f"not a time: {row.get('time_s')!r}")
            label = str(row.get("layer_id") or "").strip()
            if not math.isfinite(t) or not label:
                raise LayerError("every row needs a time and a layer_id")
            end = None
            if row.get("end_s") not in (None, ""):
                try:
                    end = float(row["end_s"]) + float(offset_s)
                except (TypeError, ValueError):
                    end = None
            rows.append((t, label, end))
    if not rows:
        raise LayerError("the layer CSV has no rows")
    rows.sort(key=lambda r: r[0])
    out = []
    for i, (t, label, end) in enumerate(rows):
        nxt = rows[i + 1][0] if i + 1 < len(rows) else end_us / 1e6
        stop = min(end, nxt) if end is not None else nxt
        begin_us, stop_us = int(round(t * 1e6)), int(round(stop * 1e6))
        if stop_us > begin_us:
            out.append(Layer(label, begin_us, stop_us))
    return out


# ======================================================================
# Reading a .raw (as event_analysis._hal_events does)
# ======================================================================
def _hal() -> Any:
    try:
        import metavision_hal as hal                      # the SDK
    except ImportError as exc:
        raise LayerError("reading a .raw needs the Metavision SDK "
                         "(metavision_hal from OpenEB), which is not "
                         "installed for this Python") from exc
    return hal


def _open(path: Any, hal: Any) -> Tuple[Any, int, int]:
    config = hal.RawFileConfig()
    config.build_index = False
    config.do_time_shifting = True
    device = hal.DeviceDiscovery.open_raw_file(str(path), config)
    if device is None:
        raise LayerError(f"cannot open {os.path.basename(str(path))}")
    geometry = device.get_i_geometry()
    return device, int(geometry.get_width()), int(geometry.get_height())


def _pump(device: Any, stop: Callable[[], bool]) -> Iterator[None]:
    """Decode the whole file, yielding after each buffer (the callbacks
    have run). Stops early when `stop()` says so."""
    stream = device.get_i_events_stream()
    decoder = device.get_i_events_stream_decoder()
    stream.start()
    try:
        while not stop():
            ready = stream.poll_buffer()
            if ready < 0:
                break
            if ready == 0:
                time.sleep(0.0005)
                continue
            decoder.decode(stream.get_latest_raw_data())
            yield None
    finally:
        try:
            stream.stop()
        except Exception:                                 # noqa: BLE001
            pass


def _never() -> bool:
    return False


def read_triggers(path: Any, hal: Any = None,
                  stop: Callable[[], bool] = _never
                  ) -> Tuple[Any, int, int, int, int]:
    """(trigger events, first event µs, last event µs, width, height) of a
    .raw: one pass, only the trigger events kept."""
    hal = hal or _hal()
    device, width, height = _open(path, hal)
    got: List[Any] = []
    span = [None, 0]

    def on_cd(buffer: Any) -> None:
        if len(buffer):
            ts = np.asarray(buffer)["t"]
            if span[0] is None:
                span[0] = int(ts[0])
            span[1] = max(span[1], int(ts[-1]))

    def on_trigger(buffer: Any) -> None:
        if len(buffer):
            got.append(np.array(buffer, copy=True))

    device.get_i_event_cd_decoder().add_event_buffer_callback(on_cd)
    ext = getattr(device, "get_i_event_ext_trigger_decoder", None)
    ext = ext() if ext is not None else None
    if ext is not None:
        ext.add_event_buffer_callback(on_trigger)
    for _ in _pump(device, stop):
        pass
    del device
    if got:
        triggers = np.concatenate(got)
        last = max(span[1], int(triggers["t"].max()))
    else:
        triggers = np.zeros(0, EXT_TRIGGER_DTYPE)
        last = span[1]
    return triggers, int(span[0] or 0), int(last), width, height


# ======================================================================
# Where a layer's events and video go
# ======================================================================
def _part(path: Path) -> Path:
    return path.with_name(f"{path.stem}.part{path.suffix}")


class _RawSink:
    """A layer's events as a .raw of its own (OpenEB's EVT2 writer)."""

    def __init__(self, path: Path, width: int, height: int,
                 module: Any) -> None:
        self.path = path
        self.tmp = _part(path)
        self.writer = module.RAWEvt2EventFileWriter(int(width), int(height),
                                                    str(self.tmp))

    def add(self, events: Any) -> None:
        self.writer.add_cd_events(events)

    def close(self, keep: bool = True) -> Optional[Path]:
        try:
            self.writer.flush()
            self.writer.close()
        finally:
            self.writer = None
        if not keep:
            _unlink(self.tmp)
            return None
        os.replace(self.tmp, self.path)
        return self.path


class _NpzSink:
    """A layer's events as .npz (x, y, p, t, width, height), held in memory
    until the layer ends: one layer at a time."""

    def __init__(self, path: Path, width: int, height: int) -> None:
        self.path, self.width, self.height = path, width, height
        self.parts: List[Any] = []

    def add(self, events: Any) -> None:
        self.parts.append(np.array(events, copy=True))

    def close(self, keep: bool = True) -> Optional[Path]:
        if not keep:
            self.parts = []
            return None
        events = (np.concatenate(self.parts) if self.parts else None)
        self.parts = []
        tmp = _part(self.path)
        with open(tmp, "wb") as handle:
            if events is None:
                empty = np.zeros(0, np.int64)
                np.savez(handle, x=empty.astype(np.uint16),
                         y=empty.astype(np.uint16),
                         p=empty.astype(np.int16), t=empty,
                         width=self.width, height=self.height)
            else:
                np.savez(handle, x=events["x"], y=events["y"],
                         p=events["p"], t=events["t"].astype(np.int64),
                         width=self.width, height=self.height)
        os.replace(tmp, self.path)
        return self.path


class _VideoSink:
    """A layer's video: one picture per `window_us` of its events, ON white
    and OFF blue on black, its label and time written in a corner."""

    def __init__(self, path: Path, layer: Layer, width: int, height: int,
                 window_us: int, fps: float, cv2: Any) -> None:
        self.path, self.tmp = path, _part(path)
        self.cv2 = cv2
        self.layer = layer
        self.width, self.height = int(width), int(height)
        self.window_us = max(1, int(window_us))
        self.frames = max(1, math.ceil(layer.length_us / self.window_us))
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        self.writer = cv2.VideoWriter(str(self.tmp), fourcc, float(fps),
                                      (self.width, self.height))
        if not self.writer.isOpened():
            raise LayerError("OpenCV could not open an MP4 writer")
        self.k = 0
        self.image = np.zeros((self.height, self.width, 3), np.uint8)

    def _emit(self) -> None:
        t = (self.layer.start_us + self.k * self.window_us) / 1e6
        self.cv2.putText(self.image, f"Layer {self.layer.label}  {t:.3f} s",
                         (10, 28), self.cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                         (0, 220, 255), 2, self.cv2.LINE_AA)
        self.writer.write(self.image)
        self.image[:] = 0
        self.k += 1

    def add(self, events: Any) -> None:
        if not len(events):
            return
        ks = (np.asarray(events["t"], np.int64) - self.layer.start_us) \
            // self.window_us
        np.clip(ks, 0, self.frames - 1, out=ks)
        xs = np.asarray(events["x"], np.int64)
        ys = np.asarray(events["y"], np.int64)
        on = np.asarray(events["p"]) > 0
        keep = (xs >= 0) & (xs < self.width) & (ys >= 0) & (ys < self.height)
        for k in np.unique(ks).tolist():
            while self.k < k:
                self._emit()
            here = keep & (ks == k)
            self.image[ys[here & ~on], xs[here & ~on]] = OFF_COLOUR
            self.image[ys[here & on], xs[here & on]] = ON_COLOUR

    def close(self, keep: bool = True) -> Optional[Path]:
        if keep:
            while self.k < self.frames:
                self._emit()
        self.writer.release()
        if not keep:
            _unlink(self.tmp)
            return None
        os.replace(self.tmp, self.path)
        return self.path


def _unlink(path: Path) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def raw_writer_module() -> Any:
    """OpenEB's metavision_sdk_stream (its RAW writer), or None."""
    try:
        import metavision_sdk_stream as module
    except Exception:                                     # noqa: BLE001
        return None
    return module if hasattr(module, "RAWEvt2EventFileWriter") else None


def opencv() -> Any:
    try:
        import cv2
    except Exception:                                     # noqa: BLE001
        return None
    return cv2


def new_folder(path: Any) -> Path:
    """`<run>_layers` beside the recording `path` (`<run>_events.raw` gives
    `<run>_layers`), numbered _001, _002 ... when one is there already:
    nothing is ever written over."""
    path = Path(path)
    stem = path.stem
    if stem.endswith("_events"):
        stem = stem[: -len("_events")]
    base = path.parent / f"{stem}_layers"
    candidate, n = base, 0
    while True:
        try:
            candidate.mkdir(parents=True)
            return candidate
        except FileExistsError:
            n += 1
            candidate = base.with_name(f"{base.name}_{n:03d}")


# ======================================================================
# The whole job
# ======================================================================
def split_recording(path: Any, settings: Optional[LayerSettings] = None, *,
                    layer_csv: Any = None, csv_offset_s: float = 0.0,
                    folder: Any = None, events: str = "auto",
                    video: bool = True,
                    window_ms: float = DEFAULT_WINDOW_MS,
                    fps: float = DEFAULT_FPS,
                    hal: Any = None, raw_module: Any = "find",
                    cv2: Any = "find",
                    stop: Callable[[], bool] = _never,
                    log: Callable[[str], None] = lambda text: None
                    ) -> SplitResult:
    """Cut the .raw `path` into layers: from its Trigger In edges (the
    settings say how they are read), or from `layer_csv` when one is
    given. Two passes over the file: the edges, then the events."""
    settings = (settings or LayerSettings()).checked()
    if events not in EVENT_FILES:
        raise LayerError(f"events are saved as one of {EVENT_FILES}")
    path = Path(path)
    if not path.is_file():
        raise LayerError(f"{path} does not exist")
    hal = hal or _hal()
    notes: List[str] = []
    log(f"Reading the layer signal in {path.name}…")
    triggers, first_us, last_us, width, height = read_triggers(
        path, hal=hal, stop=stop)
    edges = edges_from(triggers, settings)
    end_us = last_us + 1
    if layer_csv:
        layers = layers_from_csv(layer_csv, end_us, csv_offset_s)
        notes.append(f"layer times from {Path(layer_csv).name}")
    else:
        layers = find_layers(edges, settings, end_us, start_us=first_us)
        if not len(triggers):
            notes.append("the .raw holds no Trigger In edges: was the "
                         "layer signal wired to the EVK4's Trigger In and "
                         "'Record the layer signal' ticked before Start?")
        elif not layers:
            notes.append(f"{len(edges)} edge(s) found but no layer: check "
                         f"the signal kind and which edge starts a layer")
    result = SplitResult(None, layers, None, edges=len(edges), notes=notes)
    if stop():
        result.stopped = True
        return result
    if not layers:
        return result

    if raw_module == "find":
        raw_module = raw_writer_module()
    if cv2 == "find":
        cv2 = opencv()
    kind = "raw" if events == "auto" else events
    if kind == "raw" and raw_module is None:
        notes.append("no .raw writer (OpenEB's metavision_sdk_stream): "
                     "events saved as .npz")
        kind = "npz"
    if video and cv2 is None:
        notes.append("no OpenCV for this Python: no videos made")
        video = False
    window_us = max(1, int(round(float(window_ms) * 1000)))

    out = Path(folder) if folder else new_folder(path)
    out.mkdir(parents=True, exist_ok=True)
    result.folder = out
    log(f"{len(layers)} layer(s); writing them to {out}…")

    device, width, height = _open(path, hal)
    width_digits = max(3, len(str(len(layers))))
    state = {"i": 0, "sinks": None}

    def name_of(layer: Layer, n: int) -> str:
        safe = "".join(c if c.isalnum() or c in "-_" else "_"
                       for c in layer.label) or str(n)
        if safe == str(n):
            return f"layer_{n:0{width_digits}d}"
        return f"layer_{n:0{width_digits}d}_{safe}"

    def open_layer(i: int) -> List[Any]:
        layer, stem = layers[i], name_of(layers[i], i + 1)
        sinks: List[Any] = []
        if kind == "raw":
            sinks.append(("events", _RawSink(out / f"{stem}.raw", width,
                                             height, raw_module)))
        elif kind == "npz":
            sinks.append(("events", _NpzSink(out / f"{stem}.npz", width,
                                             height)))
        if video:
            try:
                sinks.append(("video", _VideoSink(
                    out / f"{stem}.mp4", layer, width, height, window_us,
                    fps, cv2)))
            except LayerError as exc:
                notes.append(f"layer {layer.label}: {exc}")
        return sinks

    def close_layer(i: int, keep: bool = True) -> None:
        sinks, state["sinks"] = state["sinks"] or [], None
        for what, sink in sinks:
            made = sink.close(keep)
            if made is not None:
                if what == "events":
                    layers[i].events_file = made.name
                else:
                    layers[i].video_file = made.name
        if keep:
            log(f"Layer {layers[i].label}: {layers[i].events:,} events")

    def take(buffer: Any) -> None:
        if not len(buffer):
            return
        ev = np.asarray(buffer)
        ts = ev["t"]
        if len(ts) > 1 and np.any(ts[1:] < ts[:-1]):
            ev = ev[np.argsort(ts, kind="stable")]
            ts = ev["t"]
        used = 0
        while state["i"] < len(layers):
            i = state["i"]
            layer = layers[i]
            if int(ts[-1]) < layer.start_us:
                break
            lo = int(np.searchsorted(ts, layer.start_us, "left"))
            hi = int(np.searchsorted(ts, layer.end_us, "left"))
            if hi > lo:
                if state["sinks"] is None:
                    state["sinks"] = open_layer(i)
                part = ev[lo:hi]
                for _what, sink in state["sinks"]:
                    sink.add(part)
                layer.events += hi - lo
                used += hi - lo
            if int(ts[-1]) >= layer.end_us:
                if state["sinks"] is None:
                    state["sinks"] = open_layer(i)
                close_layer(i)
                state["i"] += 1
                continue
            break
        result.outside += len(ev) - used

    device.get_i_event_cd_decoder().add_event_buffer_callback(take)
    try:
        for _ in _pump(device, stop):
            pass
        result.stopped = stop()
        # The file has ended: the layers still open end with it.
        while not result.stopped and state["i"] < len(layers):
            if state["sinks"] is None:
                state["sinks"] = open_layer(state["i"])
            close_layer(state["i"])
            state["i"] += 1
    finally:
        if state["sinks"] is not None:
            close_layer(state["i"], keep=False)
        del device
    if result.stopped:
        # Only the layers written whole are listed.
        del layers[state["i"]:]
    result.csv = write_csv(out / CSV_NAME, layers)
    if result.stopped:
        notes.append("stopped before the end: the layers after the last "
                     "one listed were not written")
    log(result.summary())
    return result


def write_csv(path: Path, layers: Sequence[Layer]) -> Path:
    """layers.csv: a row per layer. Its time_s and layer_id columns are the
    Melt-Pool tab's layer trigger CSV."""
    tmp = _part(path)
    with open(tmp, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(CSV_FIELDS)
        for layer in layers:
            writer.writerow([layer.label, f"{layer.start_us / 1e6:.6f}",
                             f"{layer.end_us / 1e6:.6f}",
                             f"{layer.length_us / 1e6:.6f}", layer.events,
                             layer.events_file, layer.video_file])
    os.replace(tmp, path)
    return path
