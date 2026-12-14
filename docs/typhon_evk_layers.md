# EVK4 layers: one event file and one video per layer

Andy, 14 December 2026: *"Does Typhon support turning on and off event
based cameras to get videos for individual layers?"* It did not. He picked
"EVK4 Trigger In, then split" from three options. The other two were a PLC
layer log followed by a split, and a real stop and start per layer, which
would need a core change.

## How it works

1. **The wire.** A layer signal from the printer or the PLC goes into the
   EVK4's Trigger In. This is pins 5 (+) and 6 (-) of its 10-pin Hirose IX
   connector, which is opto-coupled. A high level is 2.5 to 5.5 V, and
   pulses must be at least 500 ns long, according to Prophesee's EVK4 camera
   manual and its timing interfaces page. **A PLC's 24 V output must not go
   straight in.** Use a 5 V output, a divider or an optocoupler.
2. **Recording.** Tick *Record the layer signal* in the **EVK4 layers**
   window. This is an optional built-in, so tick it first in Plugins…. Every
   open EVK4 then has its Trigger In switched on, on the main channel, and
   is switched again at each Start. Each edge becomes an event in the .raw,
   stamped on the camera's own microsecond clock. The window shows each
   EVK4's Trigger In state and the edges it has seen live, so the wiring
   can be checked before a build. The camera is never stopped between
   layers: one EVK4 connection cannot restart its stream, and a plugin
   cannot start or stop a run. The run's end record gets a `layer_signal`
   block from the Prophesee plugin, with Trigger In on or off and the edges
   seen during the run for each camera.
3. **Cutting.** With *Cut each run into layers when it stops* ticked, each
   EVK4's `<run>_events.raw` is cut on the plugin's own thread once the file
   stops growing. *Cut the latest recording*, *Cut a recording…* and *Cut by
   a layer CSV…* do the same on demand. The CSV needs `time_s` and
   `layer_id` columns: the Melt-Pool tab's trigger CSV, or one written by
   hand or by a PLC log.

## What a layer is

- **A pulse as each layer starts.** A layer runs from its edge to the next
  layer's edge. The last layer runs to the end of the recording.
- **On while each layer prints (gate).** A layer runs from the edge that
  turns the signal on to the edge that turns it off. What is recorded
  between layers, such as recoating, is in no layer, so the camera is in
  effect "off" between layers. A run started mid-layer has that layer from
  its first event, and a layer still printing at Stop ends with the file.
- **A layer starts on a** rising or a falling edge *on the wire*. The
  EVK4's Trigger In circuit inverts the polarity: a rising edge gives an
  OFF event (p=0). `event_layers` undoes this (`inverted=True`).
- **Ignore bounces within** N ms (default 2). An edge closer than this to
  the last kept edge in the same direction is dropped.
- **Drop layers shorter than** N s.

## What is written

Everything goes in `<run>_layers/` beside the .raw. If that folder exists,
the new one is numbered `_001`, `_002` and so on. Nothing is written over,
and the .raw is never changed. Each file is written under a `.part` name
and renamed once it is whole.

- `layer_001.raw`, ...: the layer's events as an EVT2 .raw, written by
  OpenEB's `metavision_sdk_stream.RAWEvt2EventFileWriter`. Without that
  module, `layer_001.npz` (x, y, p, t, width, height) is written instead,
  which Event analysis opens with no SDK. The window can also choose .npz
  or no event files. Times stay on the recording's timeline.
- `layer_001.mp4`, ...: one picture per window of events (default 10 ms),
  at the chosen frames a second (default 30, so 3.3 times slower than real
  time). ON events are white and OFF events blue, on black, with the layer
  label and its time in a corner. This needs OpenCV.
- `layers.csv`: `layer_id, time_s, end_s, length_s, events, events_file,
  video_file`. The .raw is read as Event analysis reads it (no index
  written, times shifted to start near zero), so `time_s` is on its
  timeline and the **Melt-Pool tab takes `layers.csv` as its layer trigger
  CSV** as it is.

If the run is stopped part way, only the layers written whole are kept and
listed.

## Where the code is

| Part | File |
| --- | --- |
| Trigger In on each opened EVK4, edge counter, end-record block | `typhon_plugins/prophesee/layers.py`, `plugin.py` |
| The window, its settings, cutting after a run (queue, own thread) | `typhon_plugins/evk_layers/` |
| Reading edges, finding layers, cutting, the video, `layers.csv` | `council_core/event_layers.py` (through `typhon_plugin_api.builtin.event_layers()`) |
| Tests (fake .raw reader, fake EVK4 with Trigger In) | `tests/test_typhon_evk_layers.py` |

The feature is plugin-only, per Andy's rule. The core changes are additive:
the plugin list and optional list in `plugin_host.py`, the new
`council_core/event_layers.py`, and one entry in `builtin.py`.

## Not yet tried

None of this has run on a real EVK4 or a real .raw with trigger events. The
SDK's `get_i_event_ext_trigger_decoder` on a .raw opened with
`open_raw_file`, and the EVT2 writer, follow OpenEB 5.2's bindings as
`tests/fake_rig.py` models them.
