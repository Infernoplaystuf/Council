# Setups: one click fills a job's settings

`typhon_plugins/setups/` is a built-in Typhon (plugins) feature, added
22 December 2026 at Andy's request ("a simple settings setup that we can
select like record video on Optris or the NIR settings auto fill"). You
pick a set-up, check what it will change, and press **Apply**. It fills
every camera setting and plugin setting that job needs and switches on the
plugins it uses. **Undo** puts back what it changed.

It is a plugin. Typhon's core gained only plugin API 1.3, the four calls a
set-up plugin uses (see "How it works").

## Turning it on

1. In Typhon (plugins), open **Plugins…** and tick **Setups**. Its button
   appears on the plugin strip.
2. Connect your cameras.
3. Open the Setups window.

## Using it

| Part of the window | What it does |
|---|---|
| **Set-up** | The starter set-ups first, then the ones you saved. Typhon remembers the last one you used. |
| **Cameras** | One list per camera the set-up needs ("Optris camera", "NIR camera" ...). Each list holds only the connected cameras that fit: an Optris for a thermal role, any frame camera for the others, with non-Optris cameras first. The cameras you pick are remembered for that set-up. |
| **What Apply will change** | Every setting, as `cam2 (…) · Capture: Continuous → Triggered: snapshot`. `(already)` means it is already set that way. "this camera has no such setting" means that key is left out for that camera. If a role has no camera, it says "Cannot apply" and Apply is greyed out. Under the list are the things the set-up leaves to you. |
| **Apply** | Writes the cameras one at a time, through the same Apply as the settings window (a change that needs the live view stopped restarts it once). Then it saves the plugins' settings and switches those plugins on. It stops at the first camera or plugin that refuses, says so, and keeps what it did for Undo. Nothing is changed while a run is in progress. |
| **Undo** | Puts back the values the last Apply changed, for this session. A plugin it switched on stays on, but its settings go back to what they were (so, for example, "Use in runs" is off again). |
| **Save current as setup** | Type a name and press it. It keeps each connected camera's capture set-up (Capture, Trigger from, frames per trigger, Timer, edge, delay, debounce, Downsample, Record for), an Optris's **Save a run as**, and the settings of **Buffer and pick** and the **NIR trigger helper** when "Use in runs" is ticked in them. The serial port is left out because it belongs to each PC. A saved set-up with the same name is replaced. The starters' names can't be reused. |
| **Delete** | Deletes a saved set-up. The starters can't be deleted. |

Saved set-ups and the cameras you picked are kept in this project's
settings of the Setups plugin (`typhon_plugins.json` in the project
folder), so a copied project brings them along. At most 40 set-ups can be
saved.

## The starter set-ups

### Optris: record video

| Camera | Setting | Value |
|---|---|---|
| Optris camera | Capture | Triggered: snapshot |
| | Trigger from | Software |
| | Save a run as | Exact video (.mkv) + one to watch (.mp4) |

Start and Stop then record the Optris as one lossless 16-bit
`<run>_optris_video.mkv` (every temperature kept) plus a colour `.mp4` to
watch, with no picture file per frame. Continuous would also write a PNG
for every frame (see `docs/typhon_optris.md`).

### NIR: sum + max between triggers

| Where | Setting | Value |
|---|---|---|
| NIR camera | Capture / Trigger from | Triggered: snapshot / Software |
| NIR trigger helper | Use in runs | on |
| | Links | NIR camera : trigger camera : trigger camera (each trigger toggles: X starts, O stops) |
| | Save | max and sum on, every frame off |

The trigger camera keeps whatever trigger you gave it in Triggering
(Software, Timer, the PLC, its line ...). The windows are saved in
`<run>_nir/` in the NIR camera's folder (`docs/typhon_nir_link.md`).

### RTC arm codes: Optris + NIR

| Where | Setting | Value |
|---|---|---|
| Optris, NIR and capture cameras | Capture / Trigger from | Triggered: snapshot / Software |
| Buffer and pick | Use in runs | on |
| | Save | Arm codes from a line (capture / record on the next pulse) |
| | Cameras buffered | the Optris, the NIR camera, the capture camera |
| | Camera with the line | the camera with the RTC wire (the NIR camera unless you pick another) |
| | Capture on | the capture camera (the NIR camera unless you pick another) |
| | Record on | the Optris and the NIR camera |
| | Save | every frame, max and sum on; the Optris summed picture beside its frames on |

The input line and the arm lengths (20 ms and 60 ms by default) are left as
they are. Check them in Buffer and pick, where **Learn** can measure them.
See "Arm codes on one wire" in `docs/typhon_buffer_pick.md`.

## How it works

Plugin API 1.3 (`docs/typhon_camera_plugins.md` section 11.3) gives a
plugin whose `plugin.json` contributes `"setups"` four context calls:
`camera_values` and `apply_camera_values` (the settings window's own Apply,
so Typhon keeps its safe order and stream restarts), and `plugin_settings`
and `set_plugin_settings` (this project's settings of another plugin,
which is switched on if needed, and told through its `settings_changed`
hook if it is running). Buffer and pick and the NIR trigger helper have
that hook, so their open windows show the new values at once.

- `core.py`: set-ups, the starters, roles and which camera fits, `{role}`
  filling (`"{thermal},{nir}"` becomes `cam2,cam1`, each camera once), the
  change list, the Undo plan, saved set-ups as JSON text, and "Save current
  as setup". No Qt and no camera.
- `plugin.py`: reads what is set now, applies, undoes, saves.
- `panel.py`: the window.

Tests: `tests/test_typhon_plugins_setups.py` (the starters against
Typhon's own names, roles, changes, Undo, saved set-ups, a plugin without
`"setups"` refused, and end to end through the fake host with a simulated
frame camera and a simulated Optris).

Not yet tried on Andy's PC or real cameras.
