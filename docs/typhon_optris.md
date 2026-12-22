# Optris thermal cameras in Typhon

`typhon_plugins/optris/` is a built-in Typhon (plugins) camera plugin,
added on 21 December 2026 at Andy's request. It runs Optris PI and Xi
thermal cameras through Optris's own Python SDK. It also reads the
camera's **PIF** (process interface) inputs, so the RTC laser card's
signal, which goes into the PIF, can drive Typhon's features.

It is a plugin only. The core gained only what every built-in plugin with
numpy or an SDK gets: `council_core/optris_camera.py`, reached through
`typhon_plugin_api.builtin.optris()`, plus the plugin's line in the
built-in list and its run file in the built-in run files.

## Installing

The SDK is `optris-sdk` on PyPI (`import optris_sdk`), from Optris GmbH.
It is in `requirements.txt`, so `pip install -r requirements.txt` installs
it. The native library comes inside the wheel, so on Windows nothing else
is needed. It is proprietary (Optris EULA) and free to use with an Optris
camera. It is not the older `optris.otcsdk` package.

- **Calibration files.** Each camera needs its own. Typhon opens cameras
  with **calibration downloads off**, because the Council stays offline.
  The SDK searches its usual folders first. If it reports the calibration
  missing, set `TYPHON_OPTRIS_CALIBRATION` to the folder that holds the
  camera's files (they come with the camera, and PIX Connect keeps a copy).
- **PIX Connect** and Typhon can't hold the camera at the same time. Close
  PIX Connect first. The camera scan names the program holding a camera.
- **Network cameras.** Set `TYPHON_OPTRIS_NETWORK=1` to also search the
  local network (about 3 s per scan). USB cameras need nothing.

## Turning it on

1. In Typhon (plugins), open **Plugins…** and tick **Optris thermal
   cameras**. It starts off, so other projects see no change.
2. Press **Connect**. Every Optris camera on USB is listed as "Optris
   <model>".

To try it with no camera, set `TYPHON_OPTRIS_SIMULATED=1` before starting
Typhon. That lists the SDK's simulated PI 160 (32 Hz) with a simulated
standard PIF.

## What you get

| | |
|---|---|
| Live view | In colour. The **Palette** (Iron, Rainbow, Grey, Hot) and **Colour scale** (Auto: each frame's coldest to hottest pixel, or Fixed: Scale low to Scale high) only change what you see. |
| Saved pictures | 16-bit PNGs of **temperatures**: `°C = value / 10 - 100`, to 0.1 °C (from -99.9 to 6453.5 °C). 0 means the camera could not measure that pixel. The review slider shows them in grey. `council_core.optris_camera.decode()` turns a picture back into °C. |
| `<run>_optris_video.mkv` | **Every frame of the run in one file, exactly** (Andy, 22 December 2026: "single frames take up way more space than a video"; keep as much data as possible). A lossless 16-bit video (FFV1 in Matroska): each frame reads back code for code, `°C = value / 10 - 100`. About half the size of the same frames as 16-bit PNGs on a real, noisy scene (640x480: 2.0 MB against 3.8 MB for 20 frames at 0.1 °C noise, 4.0 against 5.9 MB at 0.8 °C). `council_core.optris_camera.read_codes(path)` gives the frames back one at a time; `python -m council_core.optris_camera frames <file> [folder]` writes them out as 16-bit PNGs (never over a file). Written on a thread of its own; if it falls 256 frames behind, a frame is left out and counted in the end record (`frames_left_out_busy`). |
| `<run>_optris_video.mp4` | The run in colour to **watch** (the live view's palette and scale per frame; the frame rate measured from the first 10 frames). Small, but the temperatures are gone: use the `.mkv` for numbers. |
| `<run>_optris_log.csv` | One row per frame the camera sent while the run recorded: Typhon's frame number, the camera's time (µs), the SDK's frame number, `reliable` (0 during the camera's start-up calibration, about the first 20 s), `flag_open` (0 while the shutter flag is shut), min / max / mean °C, and the PIF inputs ("PIF DI1 high, PIF DI2 low"). |
| Settings | **Save a run as** (Exact video (.mkv) + one to watch (.mp4), the default; Exact video only; Off), **Operation mode** (temperature range, picture size and frame rate, as the camera offers them together; changed only while stopped), **Emissivity**, the frame rate (read only), the PIF's kind and its inputs now (read only). |
| Camera record | The model, serial, operation mode, emissivity, frame rate, SDK version, the PIF and how to read the 16-bit values. |
| Area (crop) | Cut by Typhon from the whole picture, while stopped. Downsample averages as for any camera. |

An Optris camera can't be triggered frame by frame, because its frames run
free. Use **Continuous**, or **Triggered: snapshot** from Software or the
Timer. An exact run is refused, with the reason.

**Only the video, no PNG per frame.** The run's videos hold every frame
the camera sends while the run records, whatever the capture mode.
Typhon's own saving still writes a PNG per frame in **Continuous**
(Typhon's core is not changed for a plugin). To keep just the videos, set
the Optris to **Triggered: snapshot** from **Software** and don't press
Capture now: Typhon then saves no frame files, and the videos and the log
still hold the whole run.

## The PIF inputs: the RTC card's signal

The SDK reads the PIF's digital inputs, and the plugin offers them as the
camera's input lines, **PIF DI1** and **PIF DI2** (a standard PIF has one
or two, depending on the model). Typhon never changes the PIF's own
configuration. If PIX Connect set the input to **flag control**, the
camera's shutter follows it. Check that in PIX Connect if the picture
freezes on each pulse.

How to use the signal:

| To | Do this |
|---|---|
| **Record while the PIF input is on** (what the old script did) | Tick **Buffer and pick**. In its window, set **Save** to **Everything from a start to a stop**, start and stop from **Camera input line: on, then off**, **Camera with the line** = the Optris, **Input line** = PIF DI1, open while **High**. Set the Optris (and any other camera to record) to Triggered: snapshot from Software. Every frame while the input is on is saved per window. |
| **Drive a Basler / NIR camera from the RTC signal** | The same, but tick only the Basler under **Buffer these cameras** and keep the Optris as **Camera with the line**. The line camera need not be buffered. |
| **Pulse codes** (capture now / start / end on one wire, PR 117) | Buffer and pick's **Pulse codes from a line**, with the Optris as the line camera and PIF DI1 as the line. Make the pulses **longer than a few thermal frames**: about 50 / 150 / 300 ms rather than 5 / 20 / 50 ms. **Learn** measures what the card really sends. |
| **Arm codes: capture / record on the next pulse** (Andy's rig, 21 December 2026) | Y-split the wire into a **Basler's** input line, not the PIF. Buffer and pick's **Arm codes from a line**: a ~20 ms pulse arms a capture (the next rising edge captures on the camera you pick), a ~60 ms pulse arms a recording (the next pulse's rising edge starts the Optris and the NIR, its falling edge ends them). Each Optris recording is saved as `video.mp4` with its summed picture (`picture.png`, also `<run>_recording_NNNN.png` beside the frames for the filmstrip and Multicam); the NIR's as max and sum. See `docs/typhon_buffer_pick.md`. |

**Timing.** The plugin reads the PIF through the SDK about every
millisecond. Optris documents that the PIF refreshes its inputs at most
once per thermal frame: about 12 ms at 80 Hz, about 30 ms at 32 Hz. So an
edge is known to about one frame, and a pulse shorter than a frame can be
missed. Buffer and pick's ring buffer hides that delay for the camera it
saves. None of this has been measured on a real camera yet. If one frame
is too coarse, split the RTC wire with a Y cable into the PIF and a
Basler's input line (or the CXP grabber's input) for microsecond timing.
Check the voltage levels first.

**The PIF cannot tell 2 ms from 4 ms.** Andy's card first sent a 2 ms and
a 4 ms pulse (21 December 2026). One sample per thermal frame misses most
such pulses and cannot measure the ones it catches, so those codes go into
a Basler's line with Buffer and pick's arm codes, made longer (about 20
and 60 ms): the Basler's level is read about every millisecond, which
still cannot part 2 ms from 4 ms reliably.

## Code

- `typhon_plugins/optris/plugin.py`: the plugin (discovery, open), the
  device (frames, the crop, the run log) and its settings.
- `typhon_plugins/optris/pif_lines.py`: the PIF inputs as lines (the
  `hardware_trigger` facet, not confirmed as a capability) and their
  watcher.
- `council_core/optris_camera.py`: the 16-bit codes, the palettes, the view
  stage, the videos (`LosslessVideo` for the exact .mkv, `ThermalVideo`
  for the .mp4, `RunVideos` writing both on their own thread, `read_codes`
  and `video_frames` back to frames) and the SDK import (numpy and the SDK, which the plugin's folder
  may not import).
- Tests: `tests/test_typhon_plugins_optris.py` (the SDK's simulated camera
  and PIF; the exact video reading back every code, smaller than PNGs of a
  noisy scene), and the camera contract's case `optris-sdk-simulated`
  (`tests/contracts/test_camera_plugins.py`).

Not tried on a real Optris camera yet.
