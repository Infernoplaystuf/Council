# NIR trigger helper

`typhon_plugins/nir_link/` is a built-in Typhon (plugins) feature, added
17 December 2026 at Andy's request. It **links the triggers of the rig's
cameras to a NIR camera**:

- a trigger of one camera **starts** the NIR camera's window;
- a trigger of another camera **stops** it;
- or, with the same camera for both, **each trigger toggles** the window:
  the first starts it, the next stops it, and so on (X O X O X O). X and O
  are the same kind of trigger.

Every NIR frame from the start to the stop is added into a **max** frame
and a **sum** frame, saved when the window closes. The other cameras'
triggers stay ordinary triggers: those cameras save exactly what they
would without this plugin.

It is a plugin only. Typhon's core is unchanged (see "How it works").

## Turning it on

1. In Typhon (plugins), open **Plugins…** and tick **NIR trigger helper**.
   Its button appears on the plugin strip.
2. Open its window and fill in a **link** (next section).
3. Tick **Use in runs**. It starts off, so ticking the plugin alone changes
   no run.
4. In **Triggering**:
   - set the **NIR camera** to **Triggered: snapshot** from **Software**.
     It keeps streaming; nothing of it is saved but its windows (and any
     Capture now you press for it);
   - give each **start / stop camera** its usual trigger: Software, Timer,
     the PLC, a trigger script, a camera line, Triggered: exact or record.
5. Press Start.

Start is refused, with the reason, when a linked camera is not connected,
is an event camera (an EVK4 has no trigger count), or is on Continuous
(a start / stop camera on Continuous makes no triggers).

## Links

Up to four rows, one per NIR camera:

| NIR camera | Start on triggers of | Stop on triggers of |
|---|---|---|
| cam2 | cam1 | cam3 |
| cam4 | cam1 | *(blank, or cam1)* |

- Row 1: each trigger of cam1 starts cam2's window, each trigger of cam3
  stops it.
- Row 2: each trigger of cam1 starts or stops cam4's window in turn.
- A start while the window is already open, or a stop while it is shut,
  does nothing. It shows in the log and is counted in the end record.
- The boxes list the connected frame cameras; any slot name can be typed.
- A camera may be the NIR camera and its own trigger camera.

**Start now** and **Stop now** (during a run) open and close every NIR
window by hand.

## Which triggers count

Every trigger the camera's run counts, whatever fired it: Capture now,
the Timer, the PLC, a trigger-script plugin, the camera's line in a
snapshot or record run, and in an exact run each trigger of the camera's
own line. A trigger the camera was too busy for ("missed") still counts:
it was a trigger.

Typhon's own triggers (Software, Timer, PLC, scripts) are seen within
about **1 ms** of being fired. A trigger that the camera takes from its own
cable in **Triggered: exact** is only known to Typhon when that trigger's
frame arrives, so it is seen then (about one exposure plus readout later).

## What a window saves

| Box | Meaning |
|---|---|
| Save | **Every frame** (PNGs, if the disk keeps up), **Max frame**, **Sum frame (32-bit)**, in any combination. Max and sum are ticked by default, every frame is not. |
| Count in | **Frames** or **Seconds**, for the two boxes below. |
| Also keep before the start / after the stop | NIR frames either side of the window, 0 by default. The ones before come from memory, so only that much is held. |
| Memory limit | At most this much waits to be written per NIR camera. Frames past it are not saved (nor added) and are counted in `frames_lost`. |

Each window is saved under the NIR camera's run folder:

```
<capture folder>/<run>/<NIR camera>/<run>_nir/
    windows.csv              one row per window
    window_0001/
        max.png              each pixel's brightest value, at the camera's bit depth
        sum.tif              each pixel's values added up, unsigned 32-bit
        sum_preview.png      the sum stretched to 16 bits, to look at
        frame_<n>.png        every frame, only if ticked
```

These are Buffer and pick's files (see `docs/typhon_buffer_pick.md`,
"What a pick saves"): a sum past 32 bits is saved as 64-bit float and the
row says so; frames of another size or type are left out and counted.

`windows.csv` has Buffer and pick's columns. For a window, `message` is
the trigger that started it (`cam1 trigger 3`), `stop_message` the one that
stopped it (`cam3 trigger 2`), `stopped` when, `window_s` its length,
`between_got` the frames in it, `frames_lost` the frames the disk could not
take. A window still open when the run ends is saved with status "no stop
came: the run ended".

The run's end record (`<run>_run_end.json`, "plugins" ->
"typhon.nir_link") holds the settings, the links, the windows per NIR
camera, the triggers seen per camera, the triggers that did nothing, any
window still open at the end, and the folders.

## How it works (for whoever changes it)

- Triggering (`typhon_plugins/trigger/plugin.py`, `RunTriggers.gate`)
  passes each triggered camera's books (`council_core/triggered.TriggerRun`)
  through `typhon_plugins/trigger/gate_wraps.py`. This plugin registers a
  wrapper there when activated.
- A **start / stop camera's** books are returned unchanged and kept.
  `core.Watch` reads their `counts["triggers"]` every millisecond on a
  thread of its own and tells each new trigger once, in order (two in one
  millisecond are two triggers). The grab thread does no extra work.
- A **NIR camera's** gate is `core.NirGate`, Buffer and pick's
  `BufferGate` with its folder `<run>_nir` and its CSV `windows.csv`. Its
  `tag` returns what the books' tag returns, so the run saves exactly what
  it would have. Frames go to Buffer and pick's saver thread as they come
  (`WindowJob`): only the max and the sum are held.
- The plugin's folder imports only the standard library,
  `typhon_plugin_api` and its fellow built-ins (Buffer and pick's core,
  Triggering's gate wraps), as every built-in must.
- Typhon's core is touched only to register the plugin as built-in and
  optional (`council_core/plugin_host.py`).
- Tests: `tests/test_typhon_plugins_nir_link.py`: the links, the Watch,
  windows from another camera and from toggling, frames before / after,
  Start's checks, the window's rows, and a whole run in the real Typhon
  (plugins) window with a simulated camera toggling its own window by
  Capture now.

## Not done yet

- Not yet tried with real cameras. In the cloud tests only one simulated
  frame camera exists, so start / stop from a *different* camera is tested
  with stand-in books, not in a full run.
- The NIR camera's stream is never started or stopped: its frames between
  windows are let go. Starting and stopping the camera itself would need a
  change to Typhon's core.
- No mean frame and no dark-frame subtraction yet.
- Times are this PC's clock, not the cameras' timestamps. A NIR frame whose
  exposure began just before the start trigger is counted in the window if
  it arrived after the trigger was seen.
