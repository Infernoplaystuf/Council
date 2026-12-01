# Buffer and pick (serial)

`typhon_plugins/buffer_pick/` is a built-in Typhon (plugins) feature, added
30 November 2026 at Andy's request. While a triggered run records, it keeps
the last frames of each camera in memory. When a message arrives on a
serial port, it saves the frames from before and after that message. It
can also save a **max frame** and a **sum frame** of those frames. Frames
that are never picked are let go.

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
frames_saved, max_file, sum_file, sum_type, folder, status, note.
"ok, fewer before than asked" means the buffer did not yet hold that many,
for example right after Start. "cut short: the run ended" means the run
stopped before all the "after" frames came. That pick is still saved with
what it had.

Overlapping picks each get their own frames. A frame in two picks is saved
in both folders.

The run's end record (`<run>_run_end.json`, "plugins" -> "typhon.buffer_pick")
holds the settings, the number of picks and messages, any serial error,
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
- Tests: `tests/test_typhon_plugins_buffer_pick.py`. They cover the buffer,
  frames and seconds, the memory limit, max and sum, the files, the serial
  parsing, the simulated port, and a whole run in the real Typhon (plugins)
  window with a simulated camera.

## Not done yet

- Not yet tried with a real serial device or a real camera.
- The PC's own clock is used, not the camera's frame timestamps.
- Downsample is not applied to the picked frames. They are saved as the
  camera sent them.
