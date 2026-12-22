# Buffer and pick (serial)

`typhon_plugins/buffer_pick/` is a built-in Typhon (plugins) feature, added
30 November 2026 at Andy's request. While a triggered run records, it keeps
the last frames of each camera in memory. When a message arrives on a
serial port, it saves the frames from before and after that message. It
can also save a **max frame** and a **sum frame** of those frames. Frames
that are never picked are let go.

Since 15 December 2026 it can also save **everything from a start to a
stop**: a window opens on a start and closes on a stop, and every frame in
between is saved. The start and stop are either **two serial messages**
or **one of a camera's input lines going on and then off** (see "Start to
stop" below).

It is a plugin only. Typhon's core is unchanged (see "How it works").

## Turning it on

1. In Typhon (plugins), open **Plugins…** and tick **Buffer and pick
   (serial)**. Its button appears on the plugin strip.
2. Open its window and set up the serial side (next section).
3. Tick **Use in runs**. It starts off, so ticking the plugin alone changes
   no run.
4. In **Triggering**, set Capture to **Triggered: snapshot** with Trigger
   from **Software**. Nothing else is saved unless you press Capture now
   (F9). Start refuses a Continuous capture while Use in runs is ticked,
   and says why.
5. Press Start. The port opens at Start and closes at the end of the run.
   If it cannot open, Start is refused with the reason.

The serial port needs `pyserial` (`pip install pyserial` in the Python that
Typhon runs under). The "(simulated)" port does not need it.

## Which cameras (several cameras in one window)

**Buffer these cameras** has one tick box per connected frame camera. All
ticked (the default) means every triggered frame camera is buffered,
including cameras connected later. An unticked camera runs exactly as it
would without the plugin. For example, with Basler 1 picked by serial,
Basler 2 on the PLC's trigger, and an EVK4 recording, tick only Basler 1.
Event cameras (an EVK4) are never buffered: they have no record gate and
keep recording their .raw as usual.

Start checks only the ticked cameras. It names a ticked camera left on
Continuous. If none of the ticked cameras is in a run, the plugin does
nothing in that run and does not open the port. The setting is kept as
`cameras`: "" for all, the slot names separated by commas
(`cam1,cam3`), or `(none)`.

Any frame camera with a camera plugin works, webcams included (the webcam
example in `examples/typhon_plugins/example_webcam/`): "Triggered:
snapshot" from Software needs no hardware trigger. A Raspberry Pi camera
works the same way once it is reachable as a camera: as a USB (UVC) webcam,
or through a camera plugin of its own (none exists yet).

## The serial side (set per machine)

The device that sends the messages, and its settings, differ between
machines, so the user enters them:

| Box | What it is |
|---|---|
| Port | COM3, /dev/ttyUSB0 …. Refresh lists the ports the PC has now. **(simulated)** is a pretend device that sends a message every few seconds. |
| Baud rate | An editable drop-down with the usual rates (1200 to 921600). Any other whole number can be typed, for example 250000. |
| Data bits, Parity, Stop bits | 8 or 7; None, Even or Odd; 1 or 2. |
| A message ends with | Newline, carriage return, both, or Custom. A custom ending can be characters or `\xHH` (ETX is `\x03`). |
| Pick on | **Any message**, or **Message contains** some text (case is ignored). |

**Listen to the port** opens the port for up to two minutes, outside a run,
and shows each message as it arrives. Nothing is picked. Use it to see what
the device really sends before choosing an ending or a text to match.

## Start to stop

Set **What a pick is → Save** to **Everything from a start to a stop**.
Then choose where the start and stop come from:

| Start and stop come from | How |
|---|---|
| **Serial: a start message, then a stop message** | A message containing **Start message contains** (default `START`) opens a window; one containing **Stop message contains** (default `STOP`) closes it. Case is ignored. A stop with no window open, or a start while one is open, does nothing. The same text for both makes each message toggle the window. The serial port boxes are as above. |
| **Camera input line: on, then off** | **Camera with the line** (blank: the first buffered camera; it need not be buffered itself), its **Input line** (Line1, Line3 …; the list is the camera's input lines), and **Window is open while the line is** **High** (opens when the line goes high, closes when it goes low) or **Low** (the other way round). No serial port is used. |

**Also keep before the start / after the stop** add frames (or seconds, in
the **Count in** unit) either side of the window. The ones before come
from the buffer, so the buffer holds only that much; 0 (the default) holds
none.

A window's frames are **written to disk as they come**, and added to the
max and sum one at a time, so a window can be as long as the disk allows;
only the max and sum are held. If the disk falls more than the **Memory
limit** behind, the frames that would pass it are not saved (nor added to
the max and sum), and the row counts them in `frames_lost`.

Each window is saved as `<run>_picked/window_0001/` with the same files as
a pick (frames, max.png, sum.tif, sum_preview.png) and a row of
`picks.csv`. **Start now** and **Stop now** (during a run) open and close a
window by hand. With the (simulated) port, **Send a test message** sends
the start and the stop in turn, and the simulated device does too.

With a line:

- Start checks that the camera's lines can be watched (a Basler's can)
  and that it has that input line. A line set to Output is not an input.
- The line is watched as Triggering's "Find my trigger line" watches it:
  by a free counter of the camera counting both edges where it has one
  (no edge is missed, however short), else by reading the line's level
  every 2 ms. Each edge turns the window on or off.
- If the line is already on when the run starts, a window opens at once.
- Every 0.1 s the line's level is read; if it disagrees with the window
  for 0.3 s (an edge missed), the window is put right and the log says so.
- A trigger through a CoaXPress frame grabber (CxpTrigger0) has no level to
  read: it is taken as off at Start and only its edges are used.
- The line need not be the camera's trigger. The camera stays in
  "Triggered: snapshot" from Software, as for any buffered run.

A window with no stop is closed by the end of the run and saved, with
status "no stop came: the run ended".

## Pulse codes on one wire (capture / start / end)

Added 21 December 2026 for an RTC (laser scanner) card that sends its layer
signals over **one wire** into a camera's input line. How long each pulse
lasts says what it means:

| Code | Default length | Default tolerance | What it does |
|---|---|---|---|
| **Capture now** | 5 ms | ±40% (3-7 ms) | A pick of the frames at the pulse, saved as `capture_NNNN/` |
| **Start acquisition** | 20 ms | ±25% (15-25 ms) | A window opens (as in Start to stop) |
| **End acquisition** | 50 ms | ±20% (40-60 ms) | The open window closes |

Set **What a pick is → Save** to **Pulse codes from a line (capture /
start / end)**. Then set:

- **Camera with the line** and **Input line**: the camera the RTC's wire
  goes into (Line1 is the ace's opto-coupled input). It need not be the
  camera that is buffered: an ace can read the line while the NIR ace is
  buffered and saved.
- **The line is on (a pulse) when it is**: High, or Low for a signal that
  pulls the line down.
- The three codes' **lengths (ms)** and **tolerances (±%)**. Any code may be
  the shortest. Each length must be at least 5 ms, no range may reach
  below 2 ms, lengths must be at least 3 ms apart, and the ranges must not
  overlap: Start refuses settings that break these, and the window says
  why.
- **Least gap between pulses** (default 10 ms): a pulse that starts sooner
  than this after the last one ended is ignored (0: no limit).
- **Capture keeps before / from the pulse on** (default 0 and 1, in the
  **Count in** unit): the frames handed over before the capture pulse
  started, and from its start on. 1 frame after is the first frame after
  the pulse started.
- **Also keep before the start / after the stop**: as for Start to stop.
- **What is saved**: the frames, max and sum, for captures and windows
  alike.

**Learn (20 s)** (between runs) reads the line for 20 seconds. Send each
kind of pulse a few times. The lengths seen are grouped. With exactly
three groups, **Use learned lengths** sets the codes: the shortest group
becomes capture, then start, then end. Each length is the group's middle,
and each tolerance covers what was seen plus half again (at least 10%),
cut back so that neighbours never overlap. If the card's order is
different, change the lengths by hand afterwards.

### How a pulse is timed, and what the delay is

- The line's **level** is read about every millisecond on a thread of its
  own (`LinePoller`). Each change is timed halfway between the last read
  that saw the old level and the first that saw the new one. Reading the
  level, not counting edges, means a rising edge is never taken for a
  falling one.
- A line with no level to read (a CoaXPress grabber's CxpTrigger) falls
  back to the camera's edge watch: the edges are taken as on, off, on …
  from off, and the log says so.
- A pulse is known only when it **ends**. Its code then acts **from the
  moment it started**: a capture takes the frames from the pulse's start,
  a start opens its window at the start of its pulse, and an end closes
  the window at the start of its pulse (so the end pulse's own frames are
  not in the window). To make that possible, in this mode every frame
  waits in the buffer for the longest code's longest length plus 50 ms
  (110 ms with the defaults: `BufferGate.lag`) before captures and
  windows see it. The pulse's length therefore adds no error to what is
  saved; only the window's files are written that much later.
- The timing error is the line read. Over USB3 one read takes a fraction
  of a millisecond to a couple of milliseconds, so expect each start time
  and length to be within about ±2 to 4 ms (an estimate: not yet measured
  on a real ace). The end record's `line_error`, and the log, say if reads
  failed.
- The buffer keeps every frame from the last two lags, so a pulse read
  late (the PC was busy) still gets its frames.
- A pulse that was already on when the run started, one matching no code,
  and one closer than the least gap are ignored and logged. A start while
  a window is open and an end with none open do nothing and say so.

### What it saves

As Start to stop for windows (`window_NNNN/`), and `capture_NNNN/` for
captures (kind `capture` in `picks.csv`). Captures and windows share one
number series. Every pulse is also a row of `<run>_picked/pulses.csv`:

| Column | Meaning |
|---|---|
| pulse | The pulse's number in the run |
| started | This PC's time at the pulse's start |
| length_ms | How long it was, in ms |
| taken_as | Capture now / Start acquisition / End acquisition, or blank |
| did | "capture 1", "window 2 started", "window 2 stopped", or why nothing |
| ignored | Why it was ignored, or blank |
| line | The camera and line |

**Capture now** (the Pick now button in this mode), **Start now** and
**Stop now** act by hand during a run. The window lists the last pulses,
and the end record has `pulses`: seen, ignored, and how many of each
code.

## Arm codes on one wire (capture / record on the next pulse)

Added 21 December 2026 for the RTC card's one wire, after Andy found that
the Optris's PIF cannot time short pulses (see `docs/typhon_optris.md`).
The wire is Y-split into a **Basler's input line**. A pulse whose length
is an **arm code** does nothing yet; the **next** pulse does it:

| Arm code | Default length | Default tolerance | The next pulse |
|---|---|---|---|
| **Arm capture** | 20 ms | ±30% (14-26 ms) | Its **rising edge** is a capture on the **Capture on** cameras (`capture_NNNN/`) |
| **Arm record** | 60 ms | ±20% (48-72 ms) | Its **rising edge** starts a recording on the **Record on** cameras and its **falling edge** ends it (`window_NNNN/`) |

Andy's card first sent 2 ms and 4 ms. Those are too short and too close to
time from Python (each edge is known to about ±2-4 ms), so the card's
codes must be made longer: about 20 and 60 ms, or any two lengths that
meet the rules of Pulse codes above (at least 5 ms each, 3 ms apart, the
ranges not overlapping). The pulse that acts can be any length: a capture
pulse can be 1 ms, a recording pulse as long as the layer.

Set **Save** to **Arm codes from a line (capture / record on the next
pulse)**, then:

- **Camera with the line** and **Input line**: the Basler the wire goes
  into (it need not be buffered). **The line is on when it is**: High or
  Low.
- **Arm capture** and **Arm record**: lengths (ms) and tolerances (±%).
  **Learn (20 s)** works as for pulse codes. Send only the two arm codes
  while it listens, and with exactly two groups **Use learned lengths**
  sets them (the shorter arms a capture).
- **An arm waits at most** (default 10 s): an arm with no pulse after it
  is dropped and logged, and the next pulse is timed as a code again.
- **Capture on** and **Record on**: camera slots, comma separated (`cam1`,
  `cam2,cam3`); empty means every buffered camera. Start refuses a name
  that is not a buffered camera of the run. For Andy's rig: Capture on =
  the camera to photograph, Record on = the Optris and the NIR camera.
- **Capture keeps before / from the pulse on**: as for pulse codes; 0 and
  1 frame saves the first frame after the rising edge.
- **Put each Optris recording's summed picture beside its frames** (on by
  default): see below.
- Tick the cameras to buffer and set them to Triggered: snapshot from
  Software, as for every mode.

**Capture now**, **Start now** and **Stop now** act by hand (on the
Capture on / Record on cameras).

What each recording saves, per camera, in `<run>_picked/window_NNNN/`:

- **A NIR (or any) camera**: its frames if ticked, `max.png`, `sum.tif`
  and `sum_preview.png`, as Start to stop.
- **An Optris** (frames whose meta carries the thermal view): its frames,
  if ticked, as **one lossless 16-bit video, `frames.mkv`**, not a PNG
  each (22 December 2026; every code kept exactly, about half the size;
  `council_core.optris_camera.read_codes()` or `python -m
  council_core.optris_camera frames frames.mkv` gives them back), and
  `video.mp4`, every frame in colour as the live view shows it (the
  frame's own palette and scale; the frame rate measured from the first
  frames), and `picture.png`, **the sum of the recording** in colour (the
  sum divided by the frames is the mean temperature, scaled from the
  coolest to the hottest pixel; a pixel never read is black). `sum.tif`
  holds the raw summed codes and `max.png` the hottest code each pixel
  reached (`°C = code / 10 - 100`). The same picture is copied beside the
  Optris's own frames as `<run>_recording_NNNN.png`, so the slider, the
  filmstrip and Multicam show one picture per recording. Untick the box
  to leave it out. `picks.csv` names the files in `video_file`,
  `picture_file` and `frames_file`.

`pulses.csv` has a row for each arm (taken as Arm capture / Arm record),
each capture (at its rising edge), each recording's end (with the
recording's length) and each pulse ignored. The end record has
`arm_codes`: pulses, ignored, arms dropped, captures, recordings and how
many of each arm.

Timing is the same as for pulse codes: the line is read about every
millisecond, frames wait in the buffer for the longer arm code plus 50 ms
(122 ms with the defaults), and a capture or a recording acts from the
edge's time, not from when it was read.

## What a pick saves

| Box | Meaning |
|---|---|
| Count in | **Frames** or **Seconds**. |
| Before / After the message | How many frames, or how many seconds, either side of the message. A frame exactly that many seconds before is included. |
| Save | **The frames**, **Max frame** and **Sum frame**, in any combination. |
| Memory limit | At most this much is held per camera. The oldest frames go first, and the end record says so when it happened. |

Each pick is saved under the camera's run folder:

```
<capture folder>/<run>/<camera>/<run>_picked/
    picks.csv                one row per pick
    pick_0001/
        frame_<n>.png        the frames as captured (n: the camera's frame number)
        max.png              each pixel's brightest value, at the camera's bit depth
        sum.tif              each pixel's values added up (see below)
        sum_preview.png      the sum stretched to 16 bits, to look at
```

- **Max** keeps the frames' type (8-bit or 16-bit), so no value is changed.
- **Sum** is added up in 64 bits and saved as **unsigned 32-bit** TIFF, so
  nothing overflows. For example, 300 full-scale 16-bit frames make
  19,660,500, which fits. If a sum ever passes 32 bits, it is saved as a
  64-bit float TIFF, and the row says so. The TIFF is uncompressed and opens
  in ImageJ / Fiji, Python's tifffile and most viewers. **sum_preview.png**
  is only for looking at: the largest sum becomes 65535.
- Frames of another size or type than the first frame of a pick are left
  out of max and sum, and counted in the row's note.
- Nothing is ever written over. A folder that already exists gets "_2",
  "_3" and so on.

`picks.csv` columns: pick, camera, received (this PC's time), message, unit,
before_asked, before_got, after_asked, after_got, first_frame, last_frame,
frames_saved, max_file, sum_file, sum_type, folder, status, note, kind,
between_got, stop_message, stopped, window_s, frames_lost. `kind` is
`around` for a pick around one message and `window` for a start-to-stop
window; the last five are a window's (frames between start and stop, the
stop message or line edge, when it came, the window's length in seconds,
and frames not saved because the disk was behind).
"ok, fewer before than asked" means the buffer did not yet hold that many,
for example right after Start. "cut short: the run ended" means the run
stopped before all the "after" frames came. That pick is still saved with
what it had.

Overlapping picks each get their own frames. A frame in two picks is saved
in both folders.

The run's end record (`<run>_run_end.json`, "plugins" -> "typhon.buffer_pick")
holds the settings, the number of picks, windows, messages and line edges,
any serial or line error,
picks cut short, frames let go because of the memory limit, and the
folders.

**Pick now** (during a run) makes a pick as if a message had arrived.
**Send a test message** sends one message through the simulated port.

## Timing

"Before" means the frames Typhon handed over up to the moment the
message's last byte was read. "After" means those handed over after it.
Both times are this PC's clock. The serial line's own delay is not taken
off: a 10-character message takes about 1 ms at 115200 baud and about 10 ms
at 9600 baud.

## How it works (for whoever changes it)

- Typhon asks a triggered run's **record gate** about every frame. That
  gate is the run's books (`TriggerRun`). Triggering
  (`typhon_plugins/trigger/plugin.py`, `RunTriggers.gate`) passes the books
  through `typhon_plugins/trigger/gate_wraps.py`. Buffer and pick registers
  a wrapper there when it is activated.
- Its `BufferGate` (`core.py`) keeps each frame, then returns whatever the
  books' `tag` returns, and passes every other call on to the books. So
  the run's own saving, counts and triggers CSV are exactly what they would
  be without it. A wrapper that raises is skipped, and the books are the
  gate.
- The buffer holds references, not copies. The camera's `FramePool` reuses
  an array only when nothing else refers to it, so a held frame's pixels
  never change.
- Picks are saved one after another on a saver thread, so the camera never
  waits. Seconds picks finish on time from a 0.1 s ticker, even if no frame
  arrives after them.
- The plugin's folder imports only the standard library and
  `typhon_plugin_api`, as every built-in must. Arrays are used through
  their own methods, and PNG and TIFF are written with `zlib` and `struct`.
- Typhon's core is touched only to register the plugin as built-in and
  optional (`council_core/plugin_host.py`).
- Pulse codes: `PickSettings.code_ranges()`, `classify()`,
  `codes_problem()` and `decision_lag()`; `PulseDecoder` (levels into
  pulses); `learn_groups()` and `learned_settings()`; `BufferGate.lag`
  with its `_pending` frames (`_release`, `_offer`): picks and windows may
  start or stop at a time in the past. The plugin's `LinePoller` reads the
  level through the `hardware_trigger` facet's `states()`.
- The NIR trigger helper (`typhon_plugins/nir_link/`,
  `docs/typhon_nir_link.md`) reuses `BufferGate`'s windows for its NIR
  cameras: `BufferGate.csv_name` and `picked_folder()` name its CSV and
  folder.
- Tests: `tests/test_typhon_plugins_buffer_pick_pulses.py` for the pulse
  codes, and `tests/test_typhon_plugins_buffer_pick.py`. They cover the buffer,
  frames and seconds, the memory limit, max and sum, the files, the serial
  parsing, the simulated port, and a whole run in the real Typhon (plugins)
  window with a simulated camera.

## Not done yet

- Not yet tried with a real serial device or a real camera, nor a real
  start/stop line, nor a real RTC card's pulse or arm codes (the ±2 to 4
  ms timing is an estimate), nor a real Optris recording's video.
- The PC's own clock is used, not the camera's frame timestamps.
- Downsample is not applied to the picked frames. They are saved as the
  camera sent them.
