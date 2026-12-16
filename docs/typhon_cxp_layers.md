# CXP pulse layers: one folder of frames per layer, from pulses on the frame grabber

Andy, 16 December 2026: "Add this as a plugin", with his script
`cxp_db15_io_exemplar.py`. The plugin is `typhon_plugins/cxp_layers/`
(`typhon.cxp_layers`, "CXP pulse layers"). It does inside Typhon what the
script did on its own.

## What the script did, and what the plugin does

A Basler CoaXPress camera (the lab's boA9344-30cm) on a Basler CXP frame
grabber. A pulse cable goes into the grabber's DB15 I/O, FrontGPI2. Pulse 1
starts saving frames into `Layer0000`, pulse 2 stops, pulse 3 starts
`Layer0001`, and so on.

| | The script | The plugin |
|---|---|---|
| The grabber | `TriggerInStatisticsSource` and `TriggerInSource` = FrontGPI2, `AreaTriggerMode` = External, `TriggerState` = Active, `TriggerInDebounce` = 200 ms | The same, on the camera Typhon holds open (`GetTLNodeMap()`). Each old value is put back at Disarm. The area trigger pair is a tick box, on by default. The input is a drop-down of the grabber's own inputs. |
| Pulses | `TriggerInStatisticsPulseCount` read in the grab loop | The same count read every 5 ms on a thread of its own. A pulse is never missed: the grabber counts it. |
| Cooldown | 1.5 s | The same, editable ("Ignore pulses within"). |
| The camera | Opened by the script, free-run, `AcquisitionFrameRate` = 1 | Opened and run by Typhon (Triggered: Off, its Frame rate). The plugin never changes a camera setting. |
| Frames saved | Every frame grabbed (1 a second) | At most N a second (1 by default; 0 = every frame), so the live view can run faster than the saving. |
| Files | `<root>/LayerNNNN/frame_NNNNNN.png` | The same names, PNG or TIFF (TIFF is faster to write). Plus `<root>/layers.csv`: one row per layer with start and stop times, frames saved and dropped, and the grabber's pulse counts. |
| Starting again | Writes over `Layer0000` | Continues after the last `LayerNNNN` in the folder. Nothing is written over. |

## How to use it

1. Tick **CXP pulse layers** in Plugins… (it is off in a new project).
2. Connect the camera in Typhon, set Triggered: Off and the frame rate.
3. Open the **CXP pulse layers** window, choose the camera and the folder
   (for example `Y:\Duning Data\DemoCXPAcquisition`), and press **Arm**.
   The log shows each grabber setting as the script printed it.
4. Pulses now start and stop layers, whether or not Typhon is recording.
   **Pulse now** does what a pulse does, to try it without the cable.
5. **Disarm** stops an open layer, writes its row, and puts the grabber
   back. Switching the plugin off does the same.

A camera with no CXP grabber pulse counter (the simulated camera, a USB or
GigE Basler) can still be armed: only Pulse now starts and stops layers
then.

## How it sees the frames

Through the frame tap that the Basler and simulated camera plugins attach
(`typhon_plugins/homography/tap.py`), with `tap.watch()`. The plugin gets
the very frames Typhon shows, not copies. The grab thread only queues a
reference; a writer thread of its own writes the files. If more than 6
frames wait (a slow disk), new ones are dropped and counted in the window
and in `layers.csv`.

## Where things are

| What | Where |
|---|---|
| Settings, the grabber, the toggle, the writer (no Qt) | `typhon_plugins/cxp_layers/core.py` |
| Arm / disarm, the poll thread, the tap | `typhon_plugins/cxp_layers/plugin.py` |
| The window | `typhon_plugins/cxp_layers/panel.py` |
| Tests (a pretend CXP grabber; end to end with the simulated camera) | `tests/test_typhon_plugins_cxp_layers.py` |

Not yet tried on the real boA9344 and grabber.
