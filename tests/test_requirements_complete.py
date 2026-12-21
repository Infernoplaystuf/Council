"""
requirements.txt lists every package the app and its built-in plugins import.

Andy, 2026-12-16: "There should be no optional installs all packages needed
for plugins are required." A fresh `pip install -r requirements.txt` on a new
machine left the plugins without their packages (opencv-python, pyserial,
pypylon, napari, ...). This test reads every import in the app's code and
fails when one names a package that requirements.txt does not list, so a new
plugin cannot leave its package out again.
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: Import name -> the pip package that provides it, where they differ.
PIP_NAME = {
    "PIL": "Pillow", "yaml": "PyYAML", "docx": "python-docx",
    "bs4": "beautifulsoup4", "sklearn": "scikit-learn",
    "cv2": "opencv-python", "serial": "pyserial", "pynvml": "nvidia-ml-py",
    "bson": "pymongo", "pypdfium2": "pdfplumber", "mpl_toolkits": "matplotlib",
    "shiboken6": "PySide6", "qtpy": "napari", "pygments": "Pygments",
    "sqlalchemy": "SQLAlchemy", "faster_whisper": "faster-whisper",
    "sentence_transformers": "sentence-transformers",
    "huggingface_hub": "huggingface_hub", "psycopg2": "psycopg2-binary",
    "pymysql": "PyMySQL", "win32api": "pywin32", "win32con": "pywin32",
    "win32com": "pywin32", "win32clipboard": "pywin32", "win32job": "pywin32",
    "win32process": "pywin32", "pythoncom": "pywin32",
    "pywintypes": "pywin32", "optris_sdk": "optris-sdk",
}

#: Imported, but not installed from requirements.txt, and why.
NOT_FROM_REQUIREMENTS = {
    # GPU-matched builds from their own download sites (setup.bat /
    # installs.txt sections A-D); PyPI would give CPU-only builds.
    "torch", "llama_cpp",
    # Not on PyPI: Prophesee's installer (Typhon > Setup > Install OpenEB).
    "metavision_core", "metavision_hal", "metavision_sdk_stream",
    "metavision_sdk_core",
    # conda only (installs.txt SECTION E, Linux).
    "simplnx",
    # Only looked up when Council is already running inside IPython/Spyder.
    "IPython",
    # A file the Build tab wrote, imported from the bench's own folder.
    "handlers",
}

#: Developer scripts and examples, not part of the app.
SKIP_PARTS = {"tests", "tools", "examples", "assets", "docs", ".git",
              "build", "dist", "__pycache__"}
SKIP_FILES = {"coordinator.py", "build_analyst_corpus.py",
              "build_mfg_corpus.py"}


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _listed() -> set:
    names = set()
    for line in (ROOT / "requirements.txt").read_text(
            encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        m = re.match(r"[A-Za-z0-9_.\-]+", line)
        if m:
            names.add(_norm(m.group(0)))
    return names


def _app_files():
    for path in ROOT.rglob("*.py"):
        rel = path.relative_to(ROOT)
        if SKIP_PARTS & set(rel.parts) or rel.name in SKIP_FILES:
            continue
        yield path


def _imports():
    found = {}
    for path in _app_files():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8",
                                            errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module \
                    and node.level == 0:
                names = [node.module]
            else:
                continue
            for name in names:
                found.setdefault(name.split(".")[0], set()).add(
                    str(path.relative_to(ROOT)))
    return found


def _local_names() -> set:
    names = {p.stem for p in ROOT.rglob("*.py")}
    names |= {p.name for p in ROOT.rglob("*") if p.is_dir()}
    return names


def test_every_imported_package_is_in_requirements():
    listed = _listed()
    local = _local_names()
    std = set(sys.stdlib_module_names) | {"_tkinter", "tkinter"}
    missing = {}
    for name, files in sorted(_imports().items()):
        if name in std or name in local or name in NOT_FROM_REQUIREMENTS:
            continue
        pip = PIP_NAME.get(name, name)
        if _norm(pip) not in listed:
            missing[pip] = sorted(files)[:3]
    assert not missing, (
        "requirements.txt is missing packages the app imports "
        "(nothing is optional; add each one): "
        + "; ".join(f"{k} (used by {', '.join(v)})"
                    for k, v in missing.items()))


def test_requirements_say_nothing_is_optional():
    text = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    commented_out = [ln for ln in text.splitlines()
                     if re.match(r"#\s*[A-Za-z][\w.\-]*\s*(\[[^]]*\])?\s*"
                                 r"(>=|==|<=|~=)", ln)]
    assert not commented_out, (
        "packages commented out of requirements.txt (make them required): "
        + ", ".join(commented_out))
