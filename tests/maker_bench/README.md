# Script-to-plugin maker benchmark

Eight plain trigger scripts and three post-processing scripts (`pp_*`) as
users write them, for `tools/maker_bench.py`
(the Build tab's "Typhon plugin from script…" maker, council_core.
postprocess_maker, with the shadow camera of council_core.trigger_shadow).

Each folder has `original.py` (the user's script, which drives the camera
itself) and `bench.json` (`serial`: what a serial port sends, for the
shadow camera). The five the shadow camera can run also have
`reference.py`, a correct conversion written by hand: the tests
(`tests/test_typhon_plugins_trigger_shadow.py`) check that the shadow
camera passes it and fails the wrong ones. The other three use hardware with
no stand-in yet (GPIO, a DAQ, Modbus) and are reported "not compared".

A script passes the benchmark when the maker's conversion is made (its
contract, its run test, no unused settings) and does what the original does
on the shadow camera.

The post-processing scripts' bench.json says `"kind": "postprocess"` and
how to run the original: `argv` (its command line) or `replace` (its
hard-coded paths), with `{recording}` and `{output}`. Both it and the copy
run on Typhon's simulated recording (12 frames); a copy passes when it
writes the same CSV rows (numbers within 0.0015) and as many pictures
(council_core/postprocess_compare.py). `basler_motion/granite_12bit_wrong.py`
is a real wrong copy (Granite 4.2 8B) the tests use.

`--reviewer ollama:<name>` adds a second model, the Skeptic, that checks
each copy and questions the coder model (council_core/maker_council.py).
