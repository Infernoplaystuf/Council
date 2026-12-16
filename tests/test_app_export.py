"""
Export an app built in the GUI Designer to a folder of its own (Andy, 6
November 2026: "the Council is the development suite for Typhon but I can
export it to other machines").

  * the folder: the app as generated, main.py pointing at _council beside
    it, exactly the Council files the app's imports reach (Typhon: the
    camera code, never the engine, the Ledger or the models), run.bat /
    run.sh with a data folder of its own, requirements, README, export.json;
  * it stands alone: started in a separate Python that cannot see the
    Council (check), it imports every copied file and builds its window —
    today's Typhon and "Typhon (plugins)";
  * refusals: an existing folder, a folder in the Council, a project never
    generated; nothing written;
  * the Designer's "Export app…" does the same and says it was checked;
  * a generated main.py finds a moved Council again (its root marker is a
    file the Council still has).

Temporary vaults, plugin homes and folders only; offscreen.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("COUNCIL_NO_DIALOGS", "1")

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import gui_emit  # noqa: E402
import run_example_gui as rex  # noqa: E402
from council_core import app_export as ae  # noqa: E402
from council_core import camera_record  # noqa: E402

pytest.importorskip("PySide6")


@pytest.fixture(scope="module")
def typhon(tmp_path_factory):
    vault = tmp_path_factory.mktemp("export_vault")
    return Path(rex.build("typhon", project="typhon_x", vault_dir=vault,
                          target="qt"))


@pytest.fixture(scope="module")
def exported(typhon, tmp_path_factory):
    dest = tmp_path_factory.mktemp("exports")
    return ae.export_app(typhon, dest, name="Typhon")


def test_the_folder_holds_the_app_and_only_what_it_uses(exported, typhon):
    folder = exported.folder
    assert exported.ok and folder.name == "Typhon"
    for name in ("main.py", "app.py", "handlers.py", "project.gspec",
                 "manifest.json", "run.bat", "run.sh", "requirements.txt",
                 "README.txt", "export.json"):
        assert (folder / name).is_file(), name
    assert (folder / "data").is_dir()
    lib = folder / ae.LIB_DIR
    for wanted in ("frame_camera.py", "frame_classes.py",
                   "council_core/cameras.py", "council_core/capture.py",
                   "council_qt/widgets/capture_review.py"):
        assert (lib / wanted).is_file(), wanted
    for never in ("council_engine.py", "council_qt.py",
                  "council_core/ledger_workers.py", "council_qt/window.py"):
        assert not (lib / never).exists(), never
    assert "frame_camera" in exported.modules
    assert (typhon / "main.py").read_text(encoding="utf-8") != \
        (folder / "main.py").read_text(encoding="utf-8"), "only the copy"


def test_main_points_at_its_own_council_files(exported):
    text = (exported.folder / "main.py").read_text(encoding="utf-8")
    assert "parent / '_council'" in text
    assert "for _p in Path(__file__).resolve().parents" not in text
    standalone = "import sys\nfrom app import main\n"
    assert ae.exported_main(standalone) == standalone


def test_it_runs_with_a_data_folder_of_its_own(exported):
    bat = (exported.folder / "run.bat").read_text(encoding="utf-8")
    for var in ("COUNCIL_VAULT_ROOT=%HERE%data\\vault",
                "TYPHON_PLUGIN_HOME=%HERE%data\\plugin_home",
                "FRAME_CLASSES_STORE=%HERE%data\\classifiers"):
        assert var in bat, var
    sh = (exported.folder / "run.sh").read_text(encoding="utf-8")
    assert 'COUNCIL_VAULT_ROOT="$HERE/data/vault"' in sh


def test_requirements_and_record(exported):
    req = (exported.folder / "requirements.txt").read_text(encoding="utf-8")
    lines = [l for l in req.splitlines() if l and not l.startswith("#")]
    assert lines[0] == "PySide6" and "numpy" in lines
    assert "# pypylon" in req, "a camera SDK is optional"
    record = json.loads((exported.folder / "export.json").read_text(
        encoding="utf-8"))
    assert record["format"] == ae.EXPORT_FORMAT and record["app"] == "Typhon"
    assert record["council_commit"] == camera_record.source_commit(ROOT)
    stamp = exported.folder / ae.LIB_DIR / ae.COMMIT_FILE
    assert camera_record.source_commit(stamp.parent) == \
        record["council_commit"], "a run record names the export's commit"


def test_it_starts_with_no_council_present(exported):
    checked = ae.check(exported.folder)
    assert checked.ok, checked.output[-2000:]
    assert "WINDOW built" in checked.output
    assert "CAMERAS 2" in checked.output, "the simulated cameras listed"


def test_typhon_plugins_exports_and_starts(tmp_path, monkeypatch):
    home = tmp_path / "plugin_home"
    home.mkdir()
    monkeypatch.setenv("TYPHON_PLUGIN_HOME", str(home))
    project = Path(rex.build("typhon_plugins", project="tp_x",
                             vault_dir=tmp_path / "vault", target="qt"))
    # A tick box per plugin (Andy, 24 November 2026), all of them listed,
    # ticked as the project runs them; the ticks go into the COPY.
    from council_core import plugin_host as ph
    from council_core import plugin_lists as pl
    choices = ae.plugin_choices(project)
    assert [p for p, _n, _o in choices] == [p for p, _f in ph.BUILTIN_PLUGINS]
    ticked = {p: on for p, _n, on in choices}
    assert ticked["typhon.plc"] is False and ticked["typhon.trigger"] is True
    before = (project / pl.PROJECT_FILE).read_text(encoding="utf-8")
    result = ae.export_app(project, tmp_path / "out",
                           plugins={"typhon.plc": True,
                                    "typhon.classify": False})
    copy = pl.read_project(result.folder)
    assert "typhon.plc" in copy.runs() and "typhon.classify" not in \
        copy.runs()
    assert (project / pl.PROJECT_FILE).read_text(encoding="utf-8") == \
        before, "the project itself is unchanged"
    assert ae.plugin_choices(tmp_path) == [], "no plugin list, no boxes"
    lib = result.folder / ae.LIB_DIR
    assert (lib / "typhon_plugins/plc/fan.py").is_file()
    assert (lib / "council_core/plugin_host.py").is_file()
    assert (lib / "typhon_plugins/trigger/plugin.json").is_file()
    assert (lib / "typhon_plugins/send_trigger/panel.py").is_file()
    # The post-processing kit a drop-in plugin made from a script imports.
    for kit in ("postprocess.py", "postprocess_panel.py",
                "postprocess_child.py", "trigger_script.py",
                "trigger_panel.py", "trigger_child.py"):
        assert (lib / "typhon_plugin_api" / kit).is_file(), kit
    checked = ae.check(result.folder)
    assert checked.ok, checked.output[-2000:]


def test_an_approved_postprocess_plugin_travels_when_ticked(tmp_path,
                                                            monkeypatch):
    """Step 3 of the post-processing plugins (Andy, 11 December 2026): an
    approved plugin of the user's own (here the example made from a
    script) is a tick box in Export app…; ticked, it is copied into the
    export's own plugin home and approved there. One not approved is never
    offered."""
    import shutil
    from council_core import plugin_lists as pl
    from council_core import plugin_loader
    home = tmp_path / "plugin_home"
    plugins = pl.plugins_folder(home)
    plugins.mkdir(parents=True)
    example = ROOT / "examples" / "typhon_plugins" / "example_postprocess"
    shutil.copytree(example, plugins / "brightness",
                    ignore=shutil.ignore_patterns("__pycache__"))
    (plugins / "brightness" / "__pycache__").mkdir()
    (plugins / "brightness" / "__pycache__" / "x.pyc").write_bytes(b"x")
    held = plugin_loader.read_folder(plugins / "brightness",
                                     "example.brightness")
    pl.approve(home, "example.brightness", "1.0.0", held.hashes())
    shutil.copytree(example, plugins / "not_approved",
                    ignore=shutil.ignore_patterns("__pycache__"))
    doc = json.loads((plugins / "not_approved" / "plugin.json").read_text(
        encoding="utf-8"))
    doc["id"], doc["short"] = "example.other", "other"
    (plugins / "not_approved" / "plugin.json").write_text(
        json.dumps(doc), encoding="utf-8")
    monkeypatch.setenv("TYPHON_PLUGIN_HOME", str(home))
    project = Path(rex.build("typhon_plugins", project="tp_pp",
                             vault_dir=tmp_path / "vault", target="qt"))

    drops = ae.dropin_plugins(project)
    assert [d.id for d in drops] == ["example.brightness"]
    assert drops[0].postprocess and "numpy" in drops[0].needs
    choices = {pid: (name, on) for pid, name, on in ae.plugin_choices(project)}
    assert "example.other" not in choices
    name, on = choices["example.brightness"]
    assert "(post-processing)" in name and on is False

    left = ae.export_app(project, tmp_path / "out1",
                         plugins={"example.brightness": False})
    assert not (left.folder / "data" / "plugin_home").exists()

    result = ae.export_app(project, tmp_path / "out2",
                           plugins={"example.brightness": True})
    there = result.folder / "data" / "plugin_home"
    copied = pl.plugins_folder(there) / "brightness"
    assert (copied / "script.py").is_file()
    assert not (copied / "__pycache__").exists(), "no compiled code"
    assert not (pl.plugins_folder(there) / "not_approved").exists()
    approved = pl.read_approvals(there)
    assert approved["example.brightness"].files == \
        plugin_loader.read_folder(copied, "example.brightness").hashes()
    assert "example.brightness" in pl.read_project(result.folder).runs()
    from council_core import plugin_host as ph
    reg = ph.discover(there, approvals=approved)
    record = reg.records["example.brightness"]
    assert not record.problem and not record.approval, \
        (record.problem, record.approval)
    req = (result.folder / "requirements.txt").read_text(encoding="utf-8")
    assert "Post-processing plugins" in req and "# numpy" in req
    record = json.loads((result.folder / ae.EXPORT_FILE).read_text(
        encoding="utf-8"))
    assert record["dropin_plugins"] == ["example.brightness"]
    # The plugin home here is untouched.
    assert set(pl.read_approvals(home)) == {"example.brightness"}


def test_an_approved_trigger_script_plugin_travels_when_ticked(
        tmp_path, monkeypatch):
    """A trigger-script plugin (15 December 2026, section 11.2) is offered
    the same way, named as one."""
    import shutil
    from council_core import plugin_lists as pl
    from council_core import plugin_loader
    home = tmp_path / "plugin_home"
    plugins = pl.plugins_folder(home)
    plugins.mkdir(parents=True)
    example = ROOT / "examples" / "typhon_plugins" / "example_trigger"
    shutil.copytree(example, plugins / "newfile",
                    ignore=shutil.ignore_patterns("__pycache__"))
    held = plugin_loader.read_folder(plugins / "newfile", "example.newfile")
    pl.approve(home, "example.newfile", "1.0.0", held.hashes())
    monkeypatch.setenv("TYPHON_PLUGIN_HOME", str(home))
    project = Path(rex.build("typhon_plugins", project="tp_ts",
                             vault_dir=tmp_path / "vault", target="qt"))
    drops = ae.dropin_plugins(project)
    assert [d.id for d in drops] == ["example.newfile"]
    assert drops[0].trigger and not drops[0].postprocess
    choices = {pid: name for pid, name, _on in ae.plugin_choices(project)}
    assert "(trigger script)" in choices["example.newfile"]
    result = ae.export_app(project, tmp_path / "out",
                           plugins={"example.newfile": True})
    there = result.folder / "data" / "plugin_home"
    assert (pl.plugins_folder(there) / "newfile" / "script.py").is_file()
    assert "example.newfile" in pl.read_approvals(there)
    lib = result.folder / ae.LIB_DIR
    assert (lib / "typhon_plugin_api" / "trigger_script.py").is_file()
    assert (lib / "typhon_plugins" / "homography" / "tap.py").is_file()


def test_refusals_write_nothing(typhon, tmp_path):
    taken = tmp_path / "Typhon"
    taken.mkdir()
    (taken / "keep.txt").write_text("mine", encoding="utf-8")
    with pytest.raises(ae.ExportError, match="already exists"):
        ae.export_app(typhon, tmp_path, name="Typhon")
    assert [p.name for p in taken.iterdir()] == ["keep.txt"]
    with pytest.raises(ae.ExportError, match="Council's own folder"):
        ae.export_app(typhon, ROOT / "tests")
    bare = tmp_path / "bare"
    bare.mkdir()
    with pytest.raises(ae.ExportError, match="not a generated app"):
        ae.export_app(bare, tmp_path / "out")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["Typhon", "bare"]


def test_a_generated_app_finds_a_moved_council_again():
    assert (ROOT / gui_emit._ROOT_MARKER).is_file(), \
        "the marker a generated main.py looks for is still in the Council"


# ======================================================================
# The Designer's "Export app…"
# ======================================================================
def test_the_designer_exports_and_checks(typhon, tmp_path):
    from PySide6.QtWidgets import QApplication
    from council_qt.tabs.designer import DesignerActions, DesignerTab
    qapp = QApplication.instance() or QApplication([])
    vault = typhon.parent.parent
    tab = DesignerTab(actions=DesignerActions(vault),
                      confirm=lambda *a, **k: False)
    try:
        tab.ask_folder = lambda *a: str(tmp_path)
        tab.project = "typhon_x"
        tab.on_export_app()
        deadline = time.time() + 240
        while tab._busy and time.time() < deadline:
            qapp.processEvents()
            time.sleep(0.02)
        qapp.processEvents()
        text = tab.log_view.toPlainText()
        assert "Exported typhon_x" in text and "Checked:" in text, text
        assert (tmp_path / "typhon_x" / "run.bat").is_file()
    finally:
        tab.deleteLater()
        qapp.processEvents()


# ----------------------------------------------------------------------
# The README sets up a new machine, and check.bat says what is missing
# (Andy, 6 November 2026: the README should hold everything needed to
# set up and launch Typhon).
# ----------------------------------------------------------------------
def test_the_readme_covers_setting_up_a_new_machine(exported):
    readme = (exported.folder / "README.txt").read_text(encoding="utf-8")
    for wanted in ("SET UP A NEW MACHINE", "Add python.exe to",
                   "pip install -r requirements.txt",
                   "NO INTERNET ON THAT MACHINE", "pip download",
                   "--no-index --find-links wheels",
                   "IF SOMETHING GOES WRONG", "pylon Viewer", "check.bat"):
        assert wanted in readme, wanted
    for name in ("check.bat", "check.sh", ae.CHECK_SCRIPT):
        assert (exported.folder / name).is_file(), name


def test_a_camera_app_brings_the_openeb_installer(exported):
    """Andy, 16 November 2026: the EVK4's OpenEB install in the export, so
    the needed packages are easy to add on the other PC."""
    folder = exported.folder
    bat = (folder / "install_openeb.bat").read_text(encoding="utf-8")
    assert '"%PYTHON%" "%HERE%_council\\council_core\\openeb_install.py" %*' \
        in bat
    assert (folder / ae.LIB_DIR / "council_core" / "openeb_install.py"
            ).is_file()
    assert (folder / ae.LIB_DIR / "council_core" / "openeb_env.py"
            ).is_file(), "Typhon finds the build by itself"
    readme = (folder / "README.txt").read_text(encoding="utf-8")
    assert "EVK4 CAMERAS" in readme and "install_openeb.bat" in readme


def test_run_bat_finds_python_or_says_how_to_get_it(exported):
    for name in ("run.bat", "check.bat"):
        bat = (exported.folder / name).read_text(encoding="utf-8")
        assert "python -c" in bat and "py -3 -c" in bat, name
        assert 'if exist "%PYTHON%\\python.exe"' in bat, name
        assert "No Python found" in bat and "pause" in bat, name
    assert "check.bat" in (exported.folder / "run.bat").read_text(
        encoding="utf-8"), "an error points at the check"


def _setup_check(folder):
    import subprocess
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("COUNCIL_", "TYPHON_", "FRAME_CLASSES"))}
    return subprocess.run(
        [sys.executable, "-I", "-B", str(folder / ae.CHECK_SCRIPT)],
        cwd=str(folder), env=env, capture_output=True, text=True,
        timeout=180)


def test_the_setup_check_passes_and_changes_nothing(exported):
    done = _setup_check(exported.folder)
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
    assert "All set" in done.stdout
    assert "The app's window: builds" in done.stdout
    assert "The app's camera list: 2" in done.stdout
    assert not any((exported.folder / ae.DATA_DIR).iterdir()), \
        "the real data folder is untouched"
    assert not list(exported.folder.rglob("__pycache__"))


def test_the_setup_check_names_a_missing_package(exported, tmp_path):
    import shutil
    copy = tmp_path / "Typhon"
    shutil.copytree(exported.folder, copy)
    record = json.loads((copy / "export.json").read_text(encoding="utf-8"))
    record["requires"].append("no_such_package_xyz")
    (copy / "export.json").write_text(json.dumps(record), encoding="utf-8")
    done = _setup_check(copy)
    assert done.returncode == 1
    assert "no_such_package_xyz: MISSING" in done.stdout
    assert "PROBLEM: no_such_package_xyz is not installed" in done.stdout


@pytest.mark.skipif(sys.platform != "win32", reason="runs check.bat")
@pytest.mark.parametrize("setting", ["folder", "nonsense", "exe"])
def test_check_bat_copes_with_a_python_setting_that_is_a_folder(
        exported, setting):
    """A lab PC had PYTHON set to the Python313 FOLDER; run.bat ran it and
    cmd said "...\\Python313 is not recognized as an internal or external
    command" (Andy, 13 November 2026). A folder is followed to its
    python.exe, a PYTHON that does not run is passed over."""
    import subprocess
    exe = Path(sys.executable)
    value = {"folder": str(exe.parent), "nonsense": r"C:\no\such\python",
             "exe": str(exe)}[setting]
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("COUNCIL_", "TYPHON_", "FRAME_CLASSES"))}
    env["PYTHON"] = value
    if setting == "nonsense":
        env["PATH"] = str(exe.parent) + os.pathsep + env.get("PATH", "")
    done = subprocess.run(["cmd", "/c", str(exported.folder / "check.bat")],
                          cwd=str(exported.folder), env=env, input="\r\n",
                          capture_output=True, text=True, timeout=300)
    out = done.stdout + done.stderr
    assert "is not recognized" not in out, out[-2000:]
    assert "All set" in out, out[-2000:]
    assert done.returncode == 0, out[-2000:]


def test_an_activated_environment_s_python_is_used(exported, tmp_path):
    """Started from inside an activated venv (or conda env), run.bat /
    check.bat (run.sh / check.sh) use THAT environment's Python, whatever
    PYTHON or PATH say (Andy, 13 November 2026)."""
    import subprocess
    venv = tmp_path / "env"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip",
                    "--system-site-packages", str(venv)], check=True,
                   timeout=120)
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("COUNCIL_", "TYPHON_", "FRAME_CLASSES",
                                "CONDA_"))}
    env["VIRTUAL_ENV"] = str(venv)
    env["PYTHON"] = str(tmp_path / "no_such_python")
    if sys.platform == "win32":
        argv = ["cmd", "/c", str(exported.folder / "check.bat")]
        want = venv / "Scripts" / "python.exe"
    else:
        argv = ["sh", str(exported.folder / "check.sh")]
        want = venv / "bin" / "python"
    done = subprocess.run(argv, cwd=str(exported.folder), env=env,
                          input="\r\n", capture_output=True, text=True,
                          timeout=300)
    out = done.stdout + done.stderr
    assert f"at {want}" in out, out[-2000:]
    assert done.returncode == 0 and "All set" in out, out[-2000:]


def test_the_export_plugin_tick_boxes_offscreen():
    from PySide6.QtWidgets import QApplication
    from council_qt.widgets import plugin_choice as pc
    qapp = QApplication.instance() or QApplication([])
    choices = [("typhon.plc", "PLC trigger (Do-More)", False),
               ("typhon.trigger", "Triggering", True)]
    dlg = pc.PluginChoiceDialog(choices)
    assert dlg.chosen() == {"typhon.plc": False, "typhon.trigger": True}
    dlg.boxes["typhon.plc"].setChecked(True)
    assert dlg.chosen()["typhon.plc"] is True
    # unattended: as the project runs them, no dialog
    assert pc.ask_plugins(choices) == {"typhon.plc": False,
                                       "typhon.trigger": True}
    dlg.deleteLater()
    qapp.processEvents()
