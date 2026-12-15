"""
council_core.layer_defects_worker — typhon.layer_defects' worker: Train and Find defects in a child process
of their own, below normal priority, so Typhon's window and cameras never
wait for them.

    python -I -u layer_defects_worker.py <job.json>

job.json: {"root": <the Council folder>, "store": <the plugin's data
folder>, "do": "train" | "find", ...}. Each line it prints for Typhon
starts with MARK and is JSON: {"progress": f, "text": t}, {"say": t},
{"result": {...}} at the end, or {"error": t, "traceback": t}.
"""
from __future__ import annotations

import json
import os
import sys
import traceback

MARK = "\x1eLD "          # council_core.layer_defects.WORKER_MARK


def emit(doc):
    try:
        sys.stdout.write(MARK + json.dumps(doc, default=str) + "\n")
        sys.stdout.flush()
    except (OSError, ValueError):
        pass


def lower_priority():
    try:
        if sys.platform == "win32":
            import ctypes
            k32 = ctypes.windll.kernel32
            k32.SetPriorityClass(k32.GetCurrentProcess(), 0x00004000)
        else:
            os.nice(5)
    except Exception:                                     # noqa: BLE001
        pass


def run(job):
    root = job.get("root")
    if root and root not in sys.path:
        sys.path.insert(0, root)
    from council_core import layer_defects as core
    from council_core import layer_defects_model as model

    store = core.Store(job["store"])

    def progress(f, text):
        emit({"progress": round(float(f), 4), "text": text})

    if job["do"] == "train":
        done = model.train(store, job["name"], job.get("sets") or
                           [core.DEFAULT_SET], int(job.get("scale", 1)),
                           progress)
        return {"words": done.words, "model": done.name,
                "samples": done.samples, "pictures": done.pictures}
    if job["do"] == "find":
        progress(0.0, "getting the model ready")
        m = model.Model(store.model_dir(job["model"]))
        return model.find_defects(m, job.get("pictures", []), progress)
    raise ValueError(f"unknown job {job.get('do')!r}")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        sys.stderr.write("usage: layer_defects_worker.py <job.json>\n")
        return 64
    with open(argv[0], encoding="utf-8") as handle:
        job = json.load(handle)
    if job.get("low_priority", True):
        lower_priority()
    try:
        emit({"result": run(job)})
        return 0
    except Exception as exc:                              # noqa: BLE001
        emit({"error": str(exc) or type(exc).__name__,
              "traceback": traceback.format_exc()})
        return 2


if __name__ == "__main__":
    sys.exit(main())
