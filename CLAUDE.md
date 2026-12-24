# The Council — notes for Claude Code

## The Tk shell is retired

The Qt app (`council_qt/`, with `council_core/` behind it) is the only app. The
old Tk shell was deleted on 2026-10-23: `council_gui_engine.py`,
`council_modules.py`, `onboarding.py`, the Tk-only modules beside them and
`Version_History/` (`tests/test_retired_tests.py` lists them and fails if a
merge brings one back). The Tk windows that sat in otherwise shared modules
(`vault_agent.py`, `sage_agent.py`, `apothecary_engine.py`, `gui_wizard.py`,
`system_panel.py`, `crash_reporter.py`, `branding.py`) were cut out; their pure
parts stay. The saved-model helpers the Qt app used from `onboarding.py` are
now `council_core/backend_settings.py`. The launchers' `--tk` /
`COUNCIL_UI=tk` only print that Tk was retired, and `council.spec` builds
`council_qt.py`. Git history has the deleted code.

- Don't bring any of it back, and don't write new code that imports `tkinter`.
- When something useful only existed there, rebuild it in `council_core/` (no
  tkinter) and use it from the Qt app.
- Don't write tests that need tkinter or compare the Qt app with the Tk shell.
- The GUI Designer's Tk *target* (it can generate a tkinter app for the user:
  `gui_emit.py`, `python_envs.py`) is a feature, not the shell, and stays.
- Still to clean up: `tests/smoke_test.py` has checks that import
  `council_gui_engine` and now skip themselves.

## Running the tests

`python tests/run_all.py` runs the whole suite one file per process, four at
a time (about 7 minutes; serially in one process it stalls for hours). The
Tests workflow (`.github/workflows/tests.yml`) runs exactly that on Windows
with Python 3.11 for every pull request into `qt-migration` and every push to
it. Keep it green: a failing file there is a failing file on the user's PC.

## Retired tests

These were deleted on purpose. If a merge from another branch brings one back,
delete it again, unless deleting it breaks something (then keep it, and say why
here). `tests/test_retired_tests.py` fails while one is present and holds the
same list.

- `test_the_standalone_host_matches_the_tk_contract`
  (`tests/test_council_qt_foundation.py`): compared the Qt `StandaloneHost` with
  the Tk one and needed tkinter. Its Qt-only checks are now
  `test_the_standalone_host_surface`.
- `test_connect_accepts_a_listbox_selection` (`tests/test_barbie_v4.py`), retired on
  branch `typhon-plugins`, where a failing Barbie test is retired rather than fixed
  (`docs/typhon_plugins_design.md` 7.2): it hard-coded row 1 of the camera list as
  the simulated event camera and failed whenever `PYLON_CAMEMU` lists pylon's
  emulated Baslers first (the `pylon` env), on `qt-migration` too.
- `test_the_tk_console_applies_them` and
  `test_the_tk_console_applies_them_through_the_same_function`
  (`tests/test_launch.py`): ran, and read the source of, the Tk console's
  engine-settings loader. The Qt launch's own engine-settings tests stay.
- Retired with the Tk shell (2026-10-23), each needing a deleted Tk module
  (the reasons are in `tests/test_retired_tests.py`):
  - whole files `tests/test_gui_canvas.py`, `tests/test_gui_tab.py`;
  - `test_the_tk_entry_applies_it_before_council_engine_is_imported`
    (`test_saved_model_path.py`); `test_the_cog_is_point_for_point_the_tk_one`,
    `test_the_flame_is_point_for_point_the_tk_one` (`test_splash.py`);
    `test_gui_canvas_still_exports_the_table` (`test_designer_canvas_qt.py`);
    `test_importing_the_tk_module_after_the_pin_keeps_qt_memory`
    (`test_memory_scope.py`); `test_the_close_work_is_shared_with_the_tk_shell`
    (`test_council_qt_foundation.py`, now
    `test_the_qt_entry_does_the_close_work`);
    `test_the_tk_writer_uses_the_max_path_safe_name_and_the_stamp`
    (`test_nx_containment.py`);
  - `test_council_core.py`: `test_both_front_ends_call_the_same_function`,
    `test_every_extracted_operation_is_used_by_both_front_ends`,
    `test_the_data_operations_are_used_by_both_front_ends`,
    `test_both_front_ends_search_through_the_shared_module`,
    `test_the_jobs_are_used_by_both_front_ends` (their Qt halves are now the
    `test_the_qt_tab_*` tests), and
    `test_the_engine_no_longer_carries_its_own_clone_implementation`,
    `test_the_engine_no_longer_carries_the_import_helpers`,
    `test_the_import_workers_no_longer_touch_tk_variables`,
    `test_the_engine_keeps_the_names_the_smoke_suite_uses`;
  - `test_transcript.py`: `test_the_tk_shell_renders_through_the_shared_module`,
    `test_every_policy_decision_is_made_in_one_place`,
    `test_the_tk_shell_no_longer_repaints_an_error_after_writing_it`,
    `test_both_transcripts_are_configured_from_the_same_description`,
    `test_the_tk_helpers_apply_segments_without_reinterpreting_them`,
    `test_the_engine_builds_no_widget_at_import`,
    `test_the_tk_shell_writes_exactly_what_render_says`,
    `test_the_two_transcripts_receive_identical_writes`,
    `test_the_widget_is_left_read_only`,
    `test_the_deferred_turn_is_still_captured`,
    `test_phases_and_tokens_stay_out_of_the_stored_conversation`,
    `test_every_speaker_the_engine_actually_uses_has_a_colour`;
  - `test_vault_setup.py`: `test_the_tk_engine_calls_the_same_functions`,
    `test_tk_moves_an_upgraders_files`, `test_tk_sets_up_the_data_folders`;
  - `test_graph_export.py`: `test_every_export_call_site_handles_the_refusal`,
    `test_the_tick_is_guarded_by_the_refusal_handler`;
  - `test_script_takeover.py`: the eight `test_tk_*` door tests;
  - `smoke_test.py`: `test_db_wizard_url_assembly`, `test_no_bare_re_in_gui`,
    `test_plots_pane_core`; and (2026-10-26, they failed instead of skipping)
    `test_dream3d_convert_to_python_routing`, `test_dream3d_tab_wiring`,
    `test_ui_pump_survives_a_bad_item`,
    `test_known_field_names_harvests_real_labels`,
    `test_an_adjective_does_not_break_a_field_search`,
    `test_rag_recall_and_coverage`. `test_plain_english_is_not_a_file_path`
    now checks `council_core.turn_context`, where that code moved.
- Retired with the Code and IDE tabs (2026-10-30; the Build tab replaced
  both, and `council_qt/tabs/code.py` and `ide.py` are gone):
  - whole files `tests/test_code_tab.py` (its checks are in
    `test_build_agent.py`) and `tests/test_ide.py` (its core half is
    `test_ide_jobs.py`);
  - `test_the_tab_is_registered_beside_code` (`test_build_tab.py`, now
    `test_the_tab_replaces_the_code_and_ide_tabs`) and
    `test_an_ide_snapshot_is_reported_in_the_council_transcript`
    (`test_append_transcript.py`, now
    `test_a_build_snapshot_is_reported_in_the_council_transcript`).

## Standing rules (all branches)

- Offline by design: localhost only, no telemetry, no cloud LLM calls; nothing leaves
  the PC unless the user opts in. Keep everything local — a networked/server Council is
  only a possible future path; don't build server pieces now.
- Never delete or overwrite user data; never modify existing vault files. Test against
  temporary vaults (`COUNCIL_VAULT_ROOT`) or copies.
- No pickle. Atomic writes. Python 3.11+ compatible.
- Only US-origin models may be recommended (Llama, Muse, Phi, Gemma, Granite, OLMo, gpt-oss);
  a US fine-tune of a foreign base model (Qwen, DeepSeek, Mistral...) does not count.
  The Council never downloads models itself.
- Verify offscreen (`QT_QPA_PLATFORM=offscreen`, `COUNCIL_NO_DIALOGS=1`); don't open
  windows on the user's screen unless asked.
- Never push to `main` or `Work-Build`.
- Tests that fail before and pass after; report results faithfully, failures included.

## Where things are described

- The knowledge graph (Connections tab), agent profiles (Agent Creator tab) and the
  "Set up a Pi" wizard: `docs/handoff/knowledge_graph_desktop.md` (decisions, plan and
  progress; it was written for the desktop's `knowledge-graph` branch).
- The graph's Excel / Ledger sources, inspector initials and outside folders:
  `docs/handoff/kg_excel_2026-10-16.md`.
- Typhon (plugins) in the Council's own Designer since 2026-11-24 (made by itself
  once per vault, `designer_examples.ensure_auto_project`; classifiers in
  `<vault>/classifiers_typhon_plugins`; every plugin a tick box in Plugins… and in
  Export app…): `docs/typhon_camera_plugins.md` section 10.
- The plugin Typhon on branch `typhon-plugins` (design: `docs/typhon_plugins_design.md`):
  `docs/typhon_plugins_branch.md` says how "Typhon (plugins)" runs beside today's Typhon
  (`run-typhon-plugins.bat`, its side vault), its traps, and the branch gate every commit
  passes (`python tools/typhon_plugins_gate.py`). The plugin host and the plugin API as
  they stand: `docs/typhon_plugin_api_notes.md` (API 1.0 since stage P5).
- Writing a Typhon plugin, above all a camera plugin (plugin API 1.0; plugins from
  others load once approved; the webcam example; `python -m typhon_plugin_api.check`):
  `docs/typhon_camera_plugins.md`. **Any change to Typhon's camera or plugin code
  (typhon_plugin_api/, typhon_plugins/, council_core/plugin_*.py, cameras.py's Device,
  camera_settings.py's Provider/Setting, the Plugins window) updates that guide and
  `examples/typhon_plugins/example_webcam/` in the same change** (Andy, 2026-11-09).
- The Ledger for table templates (one row per record, highlights, lookups, the
  model per header layout): `docs/handoff/ledger_records_2026-10-21.md`.
- The Connections tab working like Morphik (any entity type, a model reading every
  passage, named graphs, Ask, the picture, the graph in the Council's answers; which
  earlier decisions it supersedes): `docs/handoff/kg_morphik_2026-10-21.md`.
- Skipping files that stall the app (Ledger, Connections, Vault; the skip list,
  the time limit, "Retry skipped files"): `docs/handoff/skipped_files_2026-10-22.md`.
  A new bulk reader goes through `council_core.file_guard.read`.
- The Ledger's "Review by clicking…" window (each value beside its highlighted
  template and source cells, answers saved into the review workbook):
  `docs/handoff/ledger_review_2026-10-22.md`. "Diagnose a file…" is in
  `docs/handoff/skipped_files_2026-10-22.md`.
- Saved Ledgers (runs kept, named and grouped by template and/or project) and
  "Update with new files" (only new or changed files; what the Ledger holds is
  accepted again, a value that differs is flagged):
  `docs/handoff/ledger_saved_2026-10-23.md`.
- Ledger groups (parts by part name, date or source folder; fields tracked, not
  tracked or Yes/No) and the full and per-group workbooks, a sheet per part:
  `docs/handoff/ledger_groups_2026-10-26.md`.
- The Ledger's pictures (every kind in an .xlsx, placed in a cell too) and the
  clipboard a protected workbook's pictures go through (what the user had is
  kept and put back, whose copy it is told by its owner):
  `docs/handoff/ledger_pictures_2026-10-26.md`.
- The Ledger's Extract reading and matching several files at once in helper
  processes (JSON over a local pipe, half the cores up to 4, Excel's files
  and the model's question in the Ledger's own process; the skip list's lock
  file; COUNCIL_LEDGER_WORKERS): `docs/handoff/ledger_workers_2026-10-30.md`.
- The Build tab (files, editor, and the chat beside the code being built in five
  steps; the agreed design and what each step does; it replaced the Code and
  IDE tabs): `docs/handoff/build_tab_2026-10-29.md`.
- The Connections tab's Contents layer (every value of every spreadsheet, text
  document, PDF, Word and JSON file under its header or label, whatever the field rules; search over it; the Contents tab):
  `docs/handoff/kg_contents_2026-10-26.md`.
- Fixes from the synthetic Ledger / Connections test (no 500-row limit,
  off-template sheets held back, edited filled templates read, PDF tables and
  scans, CSV sources, parts in sheet titles, Q&A part ranking, proposed people
  rules, unrelated sheets skipped) and what is still open:
  `docs/handoff/synthetic_test_fixes_2026-10-27.md`.
- Tables as their own nodes in Connections (LISTS, SHARES_*, REFERENCES), links
  between documents and tables related by meaning (a local embedding model,
  suggested), and a model reading each table to propose column rules:
  `docs/handoff/kg_tables_related_2026-10-27.md`.
- The example Qt apps the models read when they write Qt code (ten at most;
  each passes the generated-app gate; the Build tab's Agent mode "Qt app builder" gets
  the best match whole): `examples/qt_apps/README.md`, read by
  `gui_reference.py`. Wireframe examples for Describe stay in `examples/gui/`
  (`gui_examples.py`).
- The Ledger's "Merge filled copies…" (a folder of hand-filled copies of a
  template merged into one workbook, a sheet per copy plus All data and Not
  merged, kept as a Ledger for Analyze; the same label on two pages kept as
  'Page 2: Date'): `docs/handoff/ledger_merge_2026-11-11.md`.
- Several PCs as Council machines: Machines & roles' "Add a PC…" (a setup
  .bat for the other PC: Ollama on the network, a firewall rule for this PC
  only), Test selected, Models on selected… (list, download on press, remove
  after a yes), the "Model for shared work" Connections and the Ledger
  (`council_core/ledger_spread.py`: part and header questions on several
  machines, the review unchanged) read with:
  `docs/handoff/multi_pc_nodes_2026-11-13.md`.
- Ideas from Andy's LMM Analysis Studio script in the Ledger: the merge
  following moved rows / columns, .xls and protected copies through Excel, the
  Check sheet and page, parts-based correlation, repeated tables as one field,
  the Plots page and the Equations page (`council_core/ledger_equations.py`):
  `docs/handoff/ledger_lmm_script_2026-11-13.md`.
- Council's own plugins (plugin.json shared with Typhon, kind "tab", all off
  until ticked in the Settings tab, guarded tab build, plugin data folder):
  `docs/handoff/app_plugins_2026-11-05.md`.
- The Finance plugin (`council_plugins/finance`: paycheck after federal,
  FICA, state and Ohio city / JEDD / school district tax; the tax tables it
  ships; the projection of accounts over the years; what is not modeled;
  next steps):
  `docs/handoff/finance_plugin_2026-11-06.md`.
- The LPBF / Dyndrite plugin (`council_plugins/lpbf`: limits profiles,
  designs of experiments, deterministic checks, approval with an append-only
  audit, manifests, results; the Dyndrite MCP page) and MCP server tokens
  (`council_core/secret_source.py`: env var or Windows Credential Manager,
  Council sends them, never saved or shown to a model):
  `docs/handoff/lpbf_plugin_2026-11-16.md`.
- The classifier as an optional pop-out plugin, the plugin toolbar strip
  and "Plugins…", and datasets of picked frames (references, sent to
  plugins; branch `typhon-plugins`):
  `docs/handoff/typhon_classifier_datasets_2026-11-02.md`.
- The Triggering window, trigger-source plugins (manifest kind "source")
  and Triggered: record runs (branch `typhon-plugins`):
  `docs/handoff/typhon_triggering_2026-11-02.md`.
- A Basler's I/O cable as a trigger for snapshot and record runs (every
  model: a counter on the line, else its level), the Triggering window's
  line check and "Find my trigger line", `tools/basler_line_test.py`
  (branch `typhon-plugins`): `docs/handoff/typhon_basler_lines_2026-11-05.md`.
- Exporting a Designer-built app (Typhon …) to a folder of its own to run on
  another machine without the Council (the GUI Designer's "Export app…",
  `tools/export_app.py`, `council_core/app_export.py`, the check that it
  stands alone): `docs/handoff/app_export_2026-11-06.md`.
- Typhon saving big frames faster and counting what is lost (the save
  folder timed before a run, the saving meter, TYPHON_SAVE_QUEUE_GB /
  TYPHON_PYLON_BUFFER_GB / TYPHON_SAVE_THREADS, gaps in the camera's frame
  numbers, raw recording to one .tyraw file per run and converting it to
  PNGs; what is next): `docs/handoff/typhon_saving_2026-11-13.md`.
- Several cameras in one Typhon window (a second Connect into its own slot,
  each camera's own capture set-up, one Start / Stop into
  `<folder>/<run>/<camera>/` with rig records, the Camera N / Multicam
  dropdown above the slider, Capture now for every triggered camera):
  `docs/handoff/typhon_multicamera_2026-11-16.md`.
- Today's Typhon ticking several camera kinds (Basler and EVK4) in Camera
  setup, and the EVK4's OpenEB installer (`install_openeb.bat`,
  `council_core/openeb_install.py`, `openeb_env.py` finding the build):
  `docs/handoff/typhon_camera_kinds_openeb_2026-11-16.md`.
- The EVK4 recording its .raw alone (no PNGs while recording, "Save
  pictures while recording", the slider's raw view, "Make pictures from
  .raw…" by right-click, `council_core/raw_pictures.py`):
  `docs/handoff/typhon_evk_raw_only_2026-11-17.md`.
- The PLC trigger plugin (`typhon_plugins/plc/`: a Do-More PLC over Modbus
  TCP or Modbus RTU on a serial port (`council_core/serial_port.py`,
  pyserial optional), for any setup since 2026-12-11: triggers (a count, a
  bit of a coil / input / register, a register's value, a timer while a bit
  is on; every Nth), delays (none, a time, a distance at a speed in mm,
  inches or degrees at rpm, encoder counts), the user's own word for what
  is pictured; wire mode setting the camera's TriggerDelay, network mode
  firing from what it watches, Centre the object, the missed-event check
  (old settings and the `bottles` key kept), the simulated PLC; the
  Do-More Designer set-up;
  the fan-blade strobe lock with no sensor, `council_core/blade_phase.py`,
  the PLC timer switch MHR5, and exposure from the PLC per camera: one
  picture per pulse, TriggerWidth (A) or start / stop counts MHR6 / MHR7
  with the frames added up (B), `typhon_plugins/plc/exposure.py`):
  `docs/typhon_plc_trigger.md`.
- The Event analysis plugin (`typhon_plugins/event_analysis/`: Andy's
  Prophesee six-tab script, covering homography, rectify, velocity arrows,
  melt-pool paths, raindrops, smoke plumes and the laser proxy; its analyses
  are in `council_core/event_analysis.py`; it reads .raw with the HAL alone,
  and .npz events with no SDK): `docs/typhon_event_analysis.md`.
- The EVK4 settings log (`<run>_evk_settings_log.csv` beside the .raw:
  every setting at Start and Stop, each change with old / new and the PC,
  run and .raw clocks; the Prophesee camera plugin's run hooks, the device's
  own methods wrapped, no core change) and the event analysis's
  `<name>_settings.json`; and (2026-12-10) the EVK4 density live view, its
  optional "EVK4 view" plugin (`typhon_plugins/evk_view/`) and the settings
  check `check_evk.bat` / `python -m typhon_plugins.prophesee.evk_check`:
  `docs/handoff/typhon_evk_settings_log_2026-12-09.md`.
- An EVK4 recording cut into layers (2026-12-14): the EVK4's Trigger In
  switched on by the Prophesee plugin (`typhon_plugins/prophesee/layers.py`,
  edges counted live, a `layer_signal` end-record block), the optional
  "EVK4 layers" plugin (`typhon_plugins/evk_layers/`: pulse or gate signal,
  the EVK4's inverted polarity, cut each run when it stops), and the cutter
  `council_core/event_layers.py` (a .raw or .npz, an MP4 and a row of
  `layers.csv` per layer in `<run>_layers/`; the Melt-Pool tab takes
  `layers.csv`): `docs/typhon_evk_layers.md`.
- Post-processing plugins made from a plain Python script (`SETTINGS`,
  `NEEDS`, `INPUT`, `process(recording, output, settings, report)`; the
  kit `typhon_plugin_api/postprocess.py`, its window and its child
  process; plugin API 1.1; the example
  `examples/typhon_plugins/example_postprocess/`; `python -m
  typhon_plugin_api.postprocess`; the Build tab's "Typhon plugin from
  script…", `council_core/postprocess_maker.py`, converting a script with
  the coder model, testing, packaging, checking and installing it; an
  approved one a tick box in Export app…, `app_export.dropin_plugins`):
  `docs/typhon_camera_plugins.md` section 11.1.
- Trigger-source plugins made from a plain Python script (15 December
  2026: `watch(settings, fire, stopping)` for an outside signal,
  `look(picture, settings)` for live pictures through the frame tap's
  watchers, optional `check(settings)`, `SOURCE`, `PICTURE_SIZE`,
  `PICTURE_RATE`; the kit `typhon_plugin_api/trigger_script.py`, its
  child process and window; plugin API 1.2; the example
  `examples/typhon_plugins/example_trigger/`; `python -m
  typhon_plugin_api.trigger_script`; the same Build tab maker with its
  Kind drop-down; the shadow camera comparing a converted trigger script
  with the original on stand-in pypylon / cv2 / serial, `council_core/trigger_shadow.py`,
  Make anyway, the Skeptic's second opinion `council_core/maker_council.py`
  (REVIEW.md), and the maker benchmark `tools/maker_bench.py` over
  `tests/maker_bench/`, post-processing scripts compared by
  `council_core/postprocess_compare.py`): `docs/typhon_camera_plugins.md`
  section 11.2.
- The Basler homography plugin (`typhon_plugins/homography/`: a dot-grid
  homography per camera, the corrected picture in its own window and, ticked,
  in the main view / pop-outs / Multicam tiles through the display-only view
  stage of `council_core/live_display.py`, raw pictures saved, each Start
  writing `<build>/homography/<camera>_homography.json` for the saved
  pictures plus `index.csv`; the frame tap the Basler and simulated plugins
  attach, `typhon_plugins/homography/tap.py`; the maths and the batch
  command `python -m council_core.homography`; the DREAM3D-NX filter
  `tools/dream3d/TyphonHomography/`): `docs/typhon_homography.md`.
- The Buffer and pick plugin (`typhon_plugins/buffer_pick/`: the last frames
  of a triggered run kept in memory, and the ones around each serial
  message saved, with a max frame and a 32-bit sum frame; or every frame
  from a start to a stop, from two serial messages or a camera input line
  going on then off, streamed to disk; or pulse codes on one line, told
  apart by length: capture now, start and end acquisition, acting from the
  pulse's start through the buffer's lag, Learn, pulses.csv; or arm codes
  (21 December 2026): a pulse arms a capture or a recording and the next
  pulse's edges do it on chosen cameras, an Optris recording saved as
  video.mp4 plus its summed picture; the serial port
  set per machine, the baud rate an editable drop-down; Triggering's gate
  wrappers, `typhon_plugins/trigger/gate_wraps.py`, through which it sees
  every frame): `docs/typhon_buffer_pick.md`.
- The NIR trigger helper plugin (`typhon_plugins/nir_link/`: triggers of
  the rig's cameras linked to a NIR camera, a trigger of one starting its
  window and one of another (or the same, toggling XOXO) stopping it, the
  NIR frames in between added into a max and a 32-bit sum in
  `<run>_nir/window_NNNN/` with `windows.csv`; trigger counts read from
  each camera's books every millisecond through Triggering's gate
  wrappers; Buffer and pick's window code reused):
  `docs/typhon_nir_link.md`.
- The Layer defects plugin (`typhon_plugins/layer_defects/`: Peregrine-style
  pixel annotation of print-layer pictures in napari, run as its own
  program; classes, sets of masks, a random-forest pixel model trained
  without pickle, Find defects with results beside each picture and
  defects.csv, after each run, Check results, 3-D view; linked cameras
  painting once on the build plate through each camera's homography;
  `council_core/layer_defects*.py`): `docs/typhon_layer_defects.md`.
- The Optris thermal camera plugin (`typhon_plugins/optris/`, 21 December
  2026, optional: Optris's `optris-sdk` from PyPI; temperatures saved as
  16-bit codes, °C = code / 10 - 100, shown in colour by a view stage;
  `<run>_optris_log.csv`; the PIF's digital inputs as camera lines
  PIF DI1 … for Buffer and pick, the RTC card's one wire; since 22 December
  each run as `<run>_optris_video.mkv`, lossless 16-bit FFV1, plus an .mp4 to
  watch, and Buffer and pick's Optris windows as `frames.mkv`; numpy and the
  SDK in `council_core/optris_camera.py`): `docs/typhon_optris.md`.
- The Setups plugin (`typhon_plugins/setups/`, 22 December 2026,
  optional: pick a set-up, see every change, Apply fills camera and plugin
  settings and switches plugins on, Undo, Save current as setup; starters
  "Optris: record video", "NIR: sum + max between triggers", "RTC arm
  codes: Optris + NIR") and plugin API 1.3 (the "setups" contribution:
  `camera_values`, `apply_camera_values`, `plugin_settings`,
  `set_plugin_settings`, the `settings_changed` hook):
  `docs/typhon_setups.md`, guide section 11.3.
- The CXP pulse layers plugin (`typhon_plugins/cxp_layers/`: Andy's
  `cxp_db15_io_exemplar.py` script; pulses into a Basler CXP frame
  grabber's DB15 I/O, counted by the grabber's TriggerInStatisticsPulseCount,
  start and stop saving the tapped camera's frames into
  `<root>/LayerNNNN/frame_NNNNNN.png` plus `layers.csv`; the grabber set
  through the camera's TL node map and put back at Disarm; Pulse now):
  `docs/typhon_cxp_layers.md`.
- The Speech tab transcribing a video or audio file to Markdown or text
  (faster-whisper in a child process, GPU then CPU, saved beside the file,
  Download model on press): `docs/handoff/speech_transcribe_files_2026-11-20.md`.
- Typhon's Layout dropdown (Classic plus calmer layouts A-D and modern dark
  ones E, G, I, J, L, O, S of the same wireframe widgets, ROI and crop box
  as one Region, plugins in a grid / Ctrl+K palette / dock tabs / chips /
  cards with their panels lent to the window, the choice and pins in
  `typhon_layout.json`; `council_qt/widgets/typhon_layouts.py`,
  `typhon_plugin_hub.py`):
  `docs/handoff/typhon_layouts_2026-12-16.md`.
- The Council rebuilding Typhon (layout, wiring and the hand-built widgets,
  each graded apart; `run_typhon_recreate.py`, the oracle stub, the report):
  `docs/handoff/typhon_recreate_2026-10-22.md`.
