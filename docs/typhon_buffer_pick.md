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
- The NIR trigger helper (`typhon_plugins/nir_link/`,
  `docs/typhon_nir_link.md`) reuses `BufferGate`'s windows for its NIR
  cameras: `BufferGate.csv_name` and `picked_folder()` name its CSV and
  folder.
- Tests: `tests/test_typhon_plugins_buffer_pick.py`. They cover the buffer,
  frames and seconds, the memory limit, max and sum, the files, the serial
  parsing, the simulated port, and a whole run in the real Typhon (plugins)
  window with a simulated camera.

## Not done yet

- Not yet tried with a real serial device or a real camera, nor a real
  start/stop line.
- The PC's own clock is used, not the camera's frame timestamps.
- Downsample is not applied to the picked frames. They are saved as the
  camera sent them.
