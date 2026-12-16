# Trigger-script maker benchmark

Eight plain trigger scripts as users write them, for `tools/maker_bench.py`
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
