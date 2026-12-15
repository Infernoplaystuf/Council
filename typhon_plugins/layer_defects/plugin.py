"""
typhon.layer_defects — Layer defects (Andy, 15 December 2026): paint
defect classes over print-layer pictures in napari, train a pixel model on
the paint, and mark defects on new layers, by hand or after each run; and
linked cameras that share one paint, drawn once on the build plate.

OPTIONAL
Built in, off in a new project (council_core/plugin_host.OPTIONAL_BUILTINS):
tick "Layer defects" in Plugins… and its button opens its window. Plugin
only: nothing in Typhon's core changed for it.

WHAT RUNS WHERE
  * napari (council_core/layer_defects_napari.py) is a program of its own, started with the
    Python set in the window (Typhon's own by default): its Qt binding is
    not Typhon's, and Typhon's window and cameras never wait for it.
  * Train and Find defects run in a worker process (council_core/layer_defects_worker.py) below
    normal priority, one job at a time; a job asked for while one runs
    waits its turn.
  * on_run_finished, when "Find defects after each run" is ticked, queues
    a Find defects job for the run's pictures and returns at once.

WHERE THINGS ARE KEPT
The classes, sets of masks, links and models: this plugin's data folder in
the project (core.Store). Find defects' results: beside each picture, in
`layer_defects_<model>/` (a class mask, a colour picture, defects.csv).
Pictures are only read.
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Sequence

import typhon_plugin_api as api
from typhon_plugin_api import builtin

#: council_core.layer_defects (numpy, scipy, Pillow): a built-in plugin's
#: folder imports only the standard library and the plugin API.
core = builtin.layer_defects()

PLUGIN_ID = "typhon.layer_defects"
ROOT = Path(__file__).resolve().parent.parent.parent
COUNCIL_CORE = ROOT / "council_core"
LOG_LINES = 200

DEFAULTS: Dict[str, Any] = {
    "set": core.DEFAULT_SET,
    "model": "",
    "scale": 1,
    "after_run": False,
    "python": "",
    "plate_side": core.PLATE_SIDE,
    "link": "",
}

#: Where the pictures come from (the window's "Pictures" list).
SOURCE_FRAME = "frame"
SOURCE_FOLDER = "folder"
SOURCE_DATASET = "dataset:"


class Job:
    """One child process: napari, Train or Find defects."""

    def __init__(self, kind: str, argv: List[str], words: str,
                 on_done: Any = None) -> None:
        self.id = uuid.uuid4().hex[:8]
        self.kind = kind
        self.argv = argv
        self.words = words
        self.on_done = on_done
        self.state = "queued"
        self.progress: Optional[float] = None
        self.text = ""
        self.result: Any = None
        self.error = ""
        self.stop = threading.Event()
        self.done = threading.Event()
        self.started: Optional[float] = None
        self.ended: Optional[float] = None

    def feed(self, line: str) -> None:
        MARK = core.WORKER_MARK
        if not line.startswith(MARK):
            return
        try:
            doc = json.loads(line[len(MARK):])
        except ValueError:
            return
        if "progress" in doc:
            self.progress = doc["progress"]
        if doc.get("text"):
            self.text = str(doc["text"])
        if "result" in doc:
            self.result = doc["result"]
        if "error" in doc:
            self.error = str(doc["error"])

    def summary(self) -> str:
        if self.state == "queued":
            return f"{self.words}: waiting its turn"
        if self.state == "running":
            pct = (f" {100 * self.progress:.0f}%" if self.progress
                   is not None else "")
            return f"{self.words}{pct} {self.text}".rstrip()
        if self.state == "done":
            words = ""
            if isinstance(self.result, dict):
                words = str(self.result.get("words", ""))
            return words or f"{self.words}: done"
        if self.state == "stopped":
            return f"{self.words}: stopped"
        return f"{self.words}: failed - {self.error}"


class LayerDefectsPlugin:
    """Layer defects (feature plugin, rig scope, a window, run hooks,
    datasets)."""

    def __init__(self) -> None:
        self.ctx: Optional[api.PluginContext] = None
        self.settings: Dict[str, Any] = dict(DEFAULTS)
        self.store: Optional[core.Store] = None
        self.panel_widget: Any = None
        self.jobs: Deque[Job] = deque(maxlen=20)
        self.napari: Optional[Job] = None
        self._queue: Deque[Job] = deque()
        self._lock = threading.Lock()
        self._worker: Optional[threading.Thread] = None
        self.log: Deque[str] = deque(maxlen=LOG_LINES)
        self.last_said = ""
        self.dataset = ""

    # -- life ---------------------------------------------------------------
    def activate(self, ctx: api.PluginContext) -> None:
        self.ctx = ctx
        try:
            saved = dict(ctx.settings() or {})
        except Exception:                                 # noqa: BLE001
            saved = {}
        self.settings = {k: saved.get(k, v) for k, v in DEFAULTS.items()}
        self.store = core.Store(ctx.data_dir())

    def deactivate(self) -> None:
        for job in list(self._queue) + list(self.jobs):
            job.stop.set()
        if self.napari is not None:
            self.napari.stop.set()
        self._queue.clear()
        self.ctx = None

    def update_settings(self, values: Dict[str, Any]) -> str:
        """New settings from the window, kept in the project. What went
        wrong, or ""."""
        for k, v in values.items():
            if k in DEFAULTS:
                self.settings[k] = v
        if self.ctx is None:
            return ""
        try:
            self.ctx.save_settings(dict(self.settings))
        except Exception as exc:                          # noqa: BLE001
            return str(exc)
        return ""

    def python(self) -> str:
        return str(self.settings.get("python") or "") or sys.executable

    # -- which pictures ------------------------------------------------------
    def sources(self) -> List[str]:
        out = [SOURCE_FRAME, SOURCE_FOLDER]
        if self.ctx is not None:
            try:
                out += [SOURCE_DATASET + n for n in self.ctx.datasets()]
            except Exception:                             # noqa: BLE001
                pass
        return out

    @staticmethod
    def source_words(source: str) -> str:
        if source == SOURCE_FRAME:
            return "The picture on the slider"
        if source == SOURCE_FOLDER:
            return "Every picture in the Image folder"
        if source.startswith(SOURCE_DATASET):
            return f"Dataset: {source[len(SOURCE_DATASET):]}"
        return source

    def pictures(self, source: str) -> List[Path]:
        """The pictures `source` names now (raises DefectsError saying why
        there are none)."""
        ctx = self.ctx
        if ctx is None:
            raise core.DefectsError("the plugin is not running")
        if source == SOURCE_FRAME:
            frame = ctx.current_frame()
            if not frame or not core.is_picture(frame):
                raise core.DefectsError("no saved picture on the slider")
            return [Path(frame)]
        if source == SOURCE_FOLDER:
            folder = ctx.image_folder()
            found = core.pictures_in(folder) if folder else []
            if not found:
                raise core.DefectsError("no pictures in the Image folder")
            return found
        if source.startswith(SOURCE_DATASET):
            name = source[len(SOURCE_DATASET):]
            try:
                ds = ctx.dataset(name)
            except Exception as exc:                      # noqa: BLE001
                raise core.DefectsError(f"dataset '{name}': {exc}")
            found = [Path(p) for p in ds.paths if core.is_picture(p)]
            if not found:
                raise core.DefectsError(f"dataset '{name}' has no pictures "
                                        f"on disk")
            return found
        raise core.DefectsError(f"unknown source {source!r}")

    # -- napari ----------------------------------------------------------------
    def _job_file(self, doc: Dict[str, Any]) -> Path:
        base = self.ctx.temp_dir() if self.ctx is not None else \
            Path(tempfile.gettempdir())
        path = Path(base) / f"layer_defects_{uuid.uuid4().hex[:8]}.json"
        core.write_json(path, doc)
        return path

    def _napari_job(self, doc: Dict[str, Any], words: str) -> str:
        if self.napari is not None and not self.napari.done.is_set():
            return self._said("napari is already open: close it first")
        assert self.store is not None
        doc.update({"root": str(ROOT), "store": str(self.store.root),
                    "set": self.settings.get("set") or core.DEFAULT_SET,
                    "classes": [c.as_dict() for c in self.store.classes()],
                    "plate_side": int(self.settings.get("plate_side") or
                                      core.PLATE_SIDE)})
        path = self._job_file(doc)
        job = Job("napari", [self.python(), "-u",
                             str(COUNCIL_CORE / "layer_defects_napari.py"), str(path)],
                  words)
        self.napari = job
        threading.Thread(target=self._run_child, args=(job, True),
                         daemon=True, name="layer-defects-napari").start()
        return self._said(f"{words}: napari is opening")

    def annotate(self, source: str, link: str = "") -> str:
        """Open napari on `source`'s pictures (linked: the link group's
        cameras of each layer, on the plate)."""
        try:
            pics = self.pictures(source)
        except core.DefectsError as exc:
            return self._said(str(exc))
        if link:
            assert self.store is not None
            cams = self.store.links().get(link)
            if not cams:
                return self._said(f"no link named '{link}'")
            try:
                layers = core.linked_layers(pics[:1], cams)
            except core.DefectsError as exc:
                return self._said(str(exc))
            if layers and not layers[0].views:
                return self._said(f"none of {', '.join(cams)} has a picture "
                                  f"of this layer beside "
                                  f"{pics[0].parent}")
            return self._napari_job(
                {"mode": "linked", "pictures": [str(p) for p in pics],
                 "cameras": cams, "link": link,
                 "title": f"Layer defects - linked '{link}'"},
                f"annotating {len(pics)} layer(s) on '{link}'")
        return self._napari_job(
            {"mode": "single",
             "items": [{"picture": str(p)} for p in pics],
             "title": "Layer defects - annotate"},
            f"annotating {len(pics)} picture(s)")

    def check_results(self, source: str) -> str:
        """Open napari on `source`'s pictures with the model's results as
        the starting paint, to correct and save into the set."""
        model = str(self.settings.get("model") or "")
        if not model:
            return self._said("pick a model first")
        try:
            pics = self.pictures(source)
        except core.DefectsError as exc:
            return self._said(str(exc))
        items = []
        for p in pics:
            mask, _colour = core.result_paths(p, model)
            items.append({"picture": str(p),
                          "start": str(mask) if mask.exists() else ""})
        if not any(i["start"] for i in items):
            return self._said(f"no results of '{model}' for these pictures: "
                              f"press Find defects first")
        return self._napari_job(
            {"mode": "single", "items": items,
             "title": f"Layer defects - check '{model}'"},
            f"checking {len(items)} result(s) of '{model}'")

    def show_3d(self, source: str) -> str:
        model = str(self.settings.get("model") or "")
        try:
            pics = self.pictures(source)
        except core.DefectsError as exc:
            return self._said(str(exc))
        items = []
        for p in pics:
            mask, _c = core.result_paths(p, model) if model else (None, None)
            if mask is not None and mask.exists():
                items.append({"mask": str(mask)})
            elif self.store is not None:
                own = self.store.mask_path(
                    self.settings.get("set") or core.DEFAULT_SET, p)
                if own.exists():
                    items.append({"mask": str(own)})
        if len(items) < 2:
            return self._said("3-D needs two layers or more with results "
                              "(or paint)")
        return self._napari_job({"mode": "stack", "items": items,
                                 "title": "Layer defects - 3-D"},
                                f"stacking {len(items)} layer(s)")

    # -- train and find --------------------------------------------------------
    def _worker_job(self, doc: Dict[str, Any], words: str,
                    kind: str) -> Job:
        assert self.store is not None
        doc.update({"root": str(ROOT), "store": str(self.store.root)})
        path = self._job_file(doc)
        job = Job(kind, [sys.executable, "-I", "-u", str(COUNCIL_CORE / "layer_defects_worker.py"),
                         str(path)], words)
        with self._lock:
            self._queue.append(job)
            self.jobs.append(job)
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(
                    target=self._drain, daemon=True,
                    name="layer-defects-worker")
                self._worker.start()
        return job

    def train(self, name: str, scale: Optional[int] = None) -> str:
        try:
            name = core.safe(core.check_name(name, "model name"))
        except core.DefectsError as exc:
            return self._said(str(exc))
        s = int(scale if scale is not None else self.settings.get("scale")
                or 1)
        self.update_settings({"model": name, "scale": s})
        self._worker_job({"do": "train", "name": name, "scale": s,
                          "sets": [self.settings.get("set") or
                                   core.DEFAULT_SET]},
                         f"training '{name}'", "train")
        return self._said(f"training '{name}'")

    def find(self, source: str = "", pictures: Optional[Sequence[Any]] = None,
             why: str = "") -> str:
        model = str(self.settings.get("model") or "")
        if not model or self.store is None or model not in \
                self.store.models():
            return self._said("train a model (or pick one) first")
        if pictures is None:
            try:
                pictures = self.pictures(source)
            except core.DefectsError as exc:
                return self._said(str(exc))
        pics = [str(p) for p in pictures]
        self._worker_job({"do": "find", "model": model, "pictures": pics},
                         f"finding defects on {len(pics)} picture(s)"
                         + (f" ({why})" if why else ""), "find")
        return self._said(f"finding defects with '{model}' on "
                          f"{len(pics)} picture(s)")

    def stop(self) -> None:
        with self._lock:
            for job in list(self._queue):
                job.stop.set()
            for job in self.jobs:
                if job.state == "running":
                    job.stop.set()

    def _drain(self) -> None:
        while True:
            with self._lock:
                if not self._queue:
                    return
                job = self._queue.popleft()
            if job.stop.is_set():
                job.state = "stopped"
                job.done.set()
                continue
            self._run_child(job, False)

    def _run_child(self, job: Job, interactive: bool) -> None:
        child_proc = builtin.child_proc()
        job.state = "running"
        job.started = time.time()
        done = child_proc.run(
            job.argv, cwd=str(ROOT),
            env=child_proc.child_env({"PYTHONIOENCODING": "utf-8"}),
            timeout=0, retries=0, should_stop=job.stop.is_set,
            on_line=job.feed, max_output=256 * 1024)
        job.ended = time.time()
        tail = (done.stderr or "").strip().splitlines()[-6:]
        if done.stopped or job.stop.is_set():
            job.state = "stopped"
        elif done.returncode == 0 and (interactive or job.result is not None):
            job.state = "done"
            job.progress = 1.0
        else:
            job.state = "failed"
            if not job.error:
                if done.returncode == 3 and interactive:
                    job.error = (f"napari is not installed in {job.argv[0]}: "
                                 f"pip install \"napari[all]\" there, or set "
                                 f"'Python for napari' to one that has it")
                else:
                    job.error = (tail[-1] if tail else done.error or
                                 f"ended with code {done.returncode}")
        for line in tail:
            self.log.append(line)
        self._said(job.summary())
        job.done.set()
        if job.on_done is not None:
            try:
                job.on_done(job)
            except Exception:                             # noqa: BLE001
                pass

    # -- run hooks ---------------------------------------------------------------
    def check_start(self, plan: Any) -> str:
        """Never refuses a Start: the plugin works after runs."""
        return ""

    def on_run_started(self, run: api.RunInfo) -> None:
        return None

    def on_run_finished(self, run: api.RunInfo) -> Optional[Dict[str, Any]]:
        """Queue Find defects on the run's pictures when asked to; returns
        at once (the work is the worker's)."""
        if not self.settings.get("after_run") or not self.settings.get(
                "model"):
            return None
        pics: List[Path] = []
        for _camera, folder in dict(run.folders).items():
            for p in core.pictures_in(folder):
                if core.run_and_frame(p)[0] in ("", run.run):
                    pics.append(p)
        if not pics:
            return {"queued": 0}
        self.find(pictures=pics, why=f"after run {run.run}")
        return {"queued": len(pics), "model": self.settings.get("model")}

    # -- datasets -----------------------------------------------------------------
    def take_dataset(self, dataset: api.Dataset) -> str:
        ctx = self.ctx
        self.dataset = dataset.name
        if ctx is None or not ctx.show_panel() or self.panel_widget is None:
            return "Layer defects could not open its window"
        self.panel_widget.use_source(SOURCE_DATASET + dataset.name)
        return (f"'{dataset.name}' is in Layer defects: "
                f"{len(dataset.paths)} picture(s). Press Annotate in napari, "
                f"or Find defects.")

    # -- the window ------------------------------------------------------------------
    def status(self) -> Dict[str, Any]:
        with self._lock:
            jobs = list(self.jobs)
        running = [j for j in jobs if j.state in ("running", "queued")]
        return {"napari_open": self.napari is not None
                and not self.napari.done.is_set(),
                "busy": bool(running),
                "lines": [j.summary() for j in jobs[-4:]],
                "said": self.last_said}

    def _said(self, text: str) -> str:
        self.last_said = text
        if self.ctx is not None:
            try:
                self.ctx.say(f"Layer defects: {text}")
            except Exception:                             # noqa: BLE001
                pass
        return text

    def panel(self, parent: Any = None) -> Any:
        from .panel import LayerDefectsPanel
        self.panel_widget = LayerDefectsPanel(self, parent)
        return self.panel_widget
