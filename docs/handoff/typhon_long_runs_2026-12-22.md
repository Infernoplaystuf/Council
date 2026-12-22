# Typhon: six cameras for six hours (22 December 2026)

Andy asked for refinement passes looking for speed-ups and for bugs that
could break things, above all memory problems that could crash Typhon after
six hours of six different kinds of camera recording.

## How it was looked for

`tools/typhon_soak.py` runs frame_camera with no window (the functions the
Typhon window calls): it connects up to eight cameras, starts one run, does
the window timer's work, and samples resident memory, Python's own
allocations (tracemalloc), threads, open files and the object count. At the
end it prints the growth per hour and per million frames, and the lines
whose allocations grew most. With no hardware it uses pylon's emulated
Baslers (`PYLON_CAMEMU`), fake EVK4s opened by the real `cameras.EvkDevice`
(`tests/fake_rig.py`), and the simulated frame and event cameras. It deletes
saved pictures behind the run (`--keep` keeps them).

    python tools/typhon_soak.py --minutes 360 --cameras 6 --fps 60

Measured here (4-core cloud machine, 6 cameras, about 270-310 frames a
second in total):

| | before | after |
|---|---|---|
| Python memory growth | 462 MB per million frames | 47 MB per million frames (mostly the frame pool filling once) |
| Object count over 5 minutes | +80,000 and climbing | flat (37,800) |
| Threads, open files | flat | flat |

At that rate, six hours is about 6.5 million frames: about 3 GB would have
built up before; now about 50 MB for the saved-file list.

## What was fixed

1. **Six cameras could not connect.** `camera_rig.MAX_SLOTS` was 4; it is
   now 8. The Multicam grid already sizes itself (2 x 3 for six).
2. **The list of saved files grew by ~640 bytes a frame**
   (`FrameWriter.paths`, a `Path` per frame, kept all run). It is now
   `capture.SavedPaths`: one folder, run name and suffix kept once, 8 bytes
   per frame; reads still give Paths.
3. **A session kept every earlier run's writer** (and its file list) until
   the camera was disconnected. Finished writers of earlier runs are now let
   go when a new run starts (`CaptureSession._forget_finished_writers`).
4. **Plugin frame buffers had no overall limit.** Buffer and pick, the NIR
   helper and the PLC exposure each had a Memory limit *per camera* (4 GB,
   4 GB, 1 GB), so six cameras could ask for more RAM than the PC has, on
   top of the core's save queue. `council_core/frame_memory.py` adds one
   ceiling they share: 60 % of RAM less the core's save queue
   (`TYPHON_PLUGIN_RAM_GB` sets it). Under it, nothing changes; past it,
   each camera gets the same fraction of its own limit, and the Command
   Prompt says so once.
5. **Buffer and pick picks could pile up without bound** when serial
   messages came faster than the saver wrote them. Their frames now count
   against the memory limit like window frames; past it, the pick's row says
   "not saved: the saver was more than the memory limit behind".
6. **The PLC fan-blade lock re-read the whole frames CSV ten times a
   second** and kept a dict per picture. At hour six of a 30 fps run that is
   650,000 rows parsed per look. It now reads only the bytes added since it
   last looked and keeps the newest 2,000 log rows in memory (the rest are
   in the log file).
7. **The PLC exposure gate kept every exposure it ever took** in a list it
   scans for every frame. It keeps the newest 16 finished ones.
8. **Stopping a run could hang for ever** if the Optris video writer was
   stuck with its queue full (`RunVideos.stop` used a blocking `put`). It
   now waits at most its timeout and says `still_writing`.
9. Small speed-up: the frame-rate meter dropped old marks with `list.pop(0)`
   on every frame; it is a deque now.

## Checked and found bounded

The core save queue (byte budget, shared between cameras by frame size),
the display mailbox (one frame), plugin live feeds (two slots), the trigger
books' rows (flushed), plugin logs (deques with `maxlen`), the Optris video
queue (256 frames), the CXP layers queue (6 frames), the Basler frame pool
(2 GB a camera, reused) and pylon's buffers (1 GB a camera).

## Still worth knowing

- The slider keeps the shown camera's file names (about 150 bytes a frame:
  about 100 MB after six hours at 30 fps). Bounded per run, cleared when the
  folder changes.
- Each Basler keeps up to 2 GB of frame arrays for reuse (`POOL_BYTES`) and
  1 GB of pylon buffers. With several big Baslers that is real memory, held
  until Stop. `TYPHON_PYLON_BUFFER_GB` and `TYPHON_SAVE_QUEUE_GB` tune it.
- Real hardware has not run this: the soak uses emulated and fake cameras.
  Running `python tools/typhon_soak.py --real --minutes 360` on the lab PC
  with the real cameras plugged in (it connects what Typhon's scan finds)
  is the next step. Without `--keep` it deletes the saved pictures behind
  the run; the .raw files, CSVs and end records stay.

Tests: `tests/test_typhon_long_run.py` (with a short soak of four cameras),
`tests/test_typhon_frame_memory.py`; both are in the Typhon gate.
