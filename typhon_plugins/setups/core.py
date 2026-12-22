"""
typhon.setups' working parts, with no Qt and no camera: what a set-up is,
the starter set-ups, which camera fills each of a set-up's roles, the
changes a set-up makes (before it makes them, so the window can show
them), the set-ups a user saved, and "Save current as setup".

A SET-UP (Andy, 22 December 2026: "a simple settings setup that we can
select like record video on Optris or the NIR settings auto fill")
  name, about     what the list and the window show
  roles           the cameras it needs, by job ("Optris camera", "NIR
                  camera", "camera with the RTC wire"), each with what fits
                  it: a thermal (Optris) camera, any frame camera, any camera
  cameras         per role, the camera settings it writes ("capture.mode",
                  "capture.source", "RunVideo" ...: the settings window's
                  keys)
  plugins         per plugin id, the settings it saves in this project
                  (and the plugin is switched on)
  notes           what is left for the user (a line to wire, a trigger to
                  choose)

A value may name a role's camera as "{role}" ("{nir}:{trigger}:{trigger}",
"{thermal},{nir}"); it is filled with the slot picked for that role (cam1,
cam2 ...). A list of cameras that names one twice keeps it once.

Plain JSON values only, as every plugin setting (plugin_lists.check_settings).
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from ..buffer_pick import core as bp
from ..nir_link import core as nl

PLUGIN_ID = "typhon.setups"

#: The plugins whose settings a set-up may hold, and their names.
BUFFER_PICK = "typhon.buffer_pick"
NIR_LINK = "typhon.nir_link"
PLUGIN_NAMES: Dict[str, str] = {BUFFER_PICK: "Buffer and pick",
                                NIR_LINK: "NIR trigger helper"}
#: Each one's own defaults (what it uses for a key its project never set).
def plugin_defaults(pid: str) -> Dict[str, Any]:
    if pid == BUFFER_PICK:
        return bp.PickSettings().values()
    if pid == NIR_LINK:
        return nl.NirSettings().values()
    return {}


#: "Save current as setup" keeps these plugins' settings when "Use in
#: runs" is ticked in them.
SAVED_PLUGINS: Tuple[str, ...] = (BUFFER_PICK, NIR_LINK)
#: Settings that belong to one PC (the serial port), never put in a set-up.
MACHINE_KEYS = frozenset({"port"})
#: A plugin setting that lists camera slots (where "Save current" turns a
#: slot name into its role).
CAMERA_LIST_KEYS = frozenset({"cameras", "line_camera", "capture_cameras",
                              "record_cameras", "links"})

#: The camera settings a set-up reads and writes (the settings window's
#: keys: council_core.triggered.KEYS, and the Optris's own "Save a run as").
MODE_KEY = "capture.mode"
SOURCE_KEY = "capture.source"
CAPTURE_KEYS: Tuple[str, ...] = (
    "capture.mode", "capture.source", "capture.per_trigger",
    "capture.every_s", "capture.edge", "capture.delay_us",
    "capture.debounce_us", "save.downsample", "capture.record_s")
RUN_VIDEO_KEY = "RunVideo"
SAVED_CAMERA_KEYS: Tuple[str, ...] = CAPTURE_KEYS + (RUN_VIDEO_KEY,)

#: Their values (council_core.triggered and the Optris plugin; a test
#: checks they still match).
SNAPSHOT = "Triggered: snapshot"
SOFTWARE = "Software"
RUN_VIDEO_BOTH = "Exact video (.mkv) + one to watch (.mp4)"

#: What fits a role.
FITS_THERMAL = "thermal"
FITS_FRAME = "frame"
FITS_ANY = "any"
FITS = (FITS_THERMAL, FITS_FRAME, FITS_ANY)
#: The backend name of an Optris camera (typhon_plugins/optris BACKEND).
OPTRIS_BACKEND = "optris"

#: How the window names a setting.
LABELS: Dict[str, str] = {
    "capture.mode": "Capture", "capture.source": "Trigger from",
    "capture.per_trigger": "Frames per trigger",
    "capture.every_s": "Timer every", "capture.edge": "Edge",
    "capture.delay_us": "Delay", "capture.debounce_us": "Debounce",
    "save.downsample": "Downsample", "capture.record_s": "Record for",
    "RunVideo": "Save a run as",
    "enabled": "Use in runs", "mode": "Save", "cameras": "Cameras buffered",
    "line_camera": "Camera with the line", "line": "Input line",
    "capture_cameras": "Capture on", "record_cameras": "Record on",
    "links": "Links (NIR:start:stop)", "save_frames": "Save every frame",
    "save_max": "Save max frame", "save_sum": "Save sum frame",
    "recording_picture": "Optris summed picture beside its frames",
    "arm_capture_ms": "Arm capture (ms)", "arm_record_ms": "Arm record (ms)",
}

#: A set-up's name: what a person types, tidied.
MAX_NAME = 60
MAX_SETUPS = 40


class SetupError(ValueError):
    """A set-up that cannot be used or saved, and why."""


@dataclass(frozen=True)
class Role:
    """One camera a set-up needs. `default` names another role whose
    camera this one takes unless the user picks another ("the camera with
    the line" is the NIR camera unless said otherwise)."""
    key: str
    label: str
    fits: str = FITS_FRAME
    optional: bool = False
    default: str = ""


@dataclass(frozen=True)
class Setup:
    name: str
    about: str = ""
    roles: Tuple[Role, ...] = ()
    cameras: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    plugins: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    notes: Tuple[str, ...] = ()
    builtin: bool = False

    def role(self, key: str) -> Optional[Role]:
        return next((r for r in self.roles if r.key == key), None)


# ======================================================================
# The starters
# ======================================================================
STARTERS: Tuple[Setup, ...] = (
    Setup(
        name="Optris: record video",
        about=("Start / Stop records the Optris as one lossless 16-bit "
               "video (.mkv, every temperature kept) plus a colour .mp4 "
               "to watch, and no picture file per frame."),
        roles=(Role("thermal", "Optris camera", FITS_THERMAL),),
        cameras={"thermal": {MODE_KEY: SNAPSHOT, SOURCE_KEY: SOFTWARE,
                             RUN_VIDEO_KEY: RUN_VIDEO_BOTH}},
        notes=("Press Start, then Stop: <run>_optris_video.mkv and .mp4 "
               "are in the Optris's folder.",),
        builtin=True),
    Setup(
        name="NIR: sum + max between triggers",
        about=("Each trigger of the trigger camera starts the NIR "
               "camera's window and the next one stops it (X O X O); the "
               "NIR frames in between are added into a max frame and a "
               "32-bit sum frame (NIR trigger helper)."),
        roles=(Role("nir", "NIR camera", FITS_FRAME),
               Role("trigger", "Camera whose triggers start / stop it",
                    FITS_FRAME)),
        cameras={"nir": {MODE_KEY: SNAPSHOT, SOURCE_KEY: SOFTWARE}},
        plugins={NIR_LINK: {"enabled": True,
                            "links": "{nir}:{trigger}:{trigger}",
                            "save_frames": False, "save_max": True,
                            "save_sum": True}},
        notes=("Give the trigger camera its usual trigger in Triggering "
               "(Software, Timer, the PLC, its line ...): it is not "
               "changed here.",
               "The windows are in <run>_nir/ in the NIR camera's folder."),
        builtin=True),
    Setup(
        name="RTC arm codes: Optris + NIR",
        about=("The RTC card's one wire into a camera's input line: a "
               "20 ms pulse arms a capture, a 60 ms pulse arms a "
               "recording, and the next pulse does it. A recording saves "
               "the Optris as frames.mkv + video.mp4 + its summed picture "
               "and the NIR camera as max + sum (Buffer and pick)."),
        roles=(Role("thermal", "Optris camera", FITS_THERMAL),
               Role("nir", "NIR camera", FITS_FRAME),
               Role("line", "Camera with the RTC wire", FITS_FRAME,
                    default="nir"),
               Role("capture", "Camera to capture on", FITS_FRAME,
                    default="nir")),
        cameras={"thermal": {MODE_KEY: SNAPSHOT, SOURCE_KEY: SOFTWARE},
                 "nir": {MODE_KEY: SNAPSHOT, SOURCE_KEY: SOFTWARE},
                 "capture": {MODE_KEY: SNAPSHOT, SOURCE_KEY: SOFTWARE}},
        plugins={BUFFER_PICK: {"enabled": True, "mode": bp.MODE_ARM,
                               "cameras": "{thermal},{nir},{capture}",
                               "line_camera": "{line}",
                               "capture_cameras": "{capture}",
                               "record_cameras": "{thermal},{nir}",
                               "save_frames": True, "save_max": True,
                               "save_sum": True,
                               "recording_picture": True}},
        notes=("Check Input line and the arm lengths in Buffer and pick "
               "(Learn can measure them); they are not changed here.",),
        builtin=True),
)


# ======================================================================
# Cameras for the roles
# ======================================================================
@dataclass(frozen=True)
class Cam:
    """A camera slot as a set-up sees it: its name, what it is (for the
    list), "frame" or "event", and whether it is an Optris."""
    name: str
    label: str = ""
    kind: str = "frame"
    thermal: bool = False


def cams_from_handles(handles: Mapping[str, Any]) -> List[Cam]:
    """The connected camera slots (CameraHandle by name) as Cams."""
    out = []
    for name, h in dict(handles).items():
        info = getattr(h, "info", None)
        if info is None:
            continue
        backend = str(getattr(info, "backend", "") or "").lower()
        label = str(getattr(info, "label", "") or "")
        out.append(Cam(str(name), label, str(getattr(h, "kind", "") or
                                             getattr(info, "kind", "frame")),
                       OPTRIS_BACKEND in backend))
    return out


def fits(role: Role, cam: Cam) -> bool:
    if role.fits == FITS_THERMAL:
        return cam.thermal
    if role.fits == FITS_FRAME:
        return cam.kind != "event"
    return True


def candidates(role: Role, cams: Sequence[Cam]) -> List[str]:
    """The cameras that fit `role`, by slot name. For a frame role, the
    non-thermal cameras come first (a NIR camera is not the Optris)."""
    fit = [c for c in cams if fits(role, c)]
    if role.fits == FITS_FRAME:
        fit.sort(key=lambda c: c.thermal)
    return [c.name for c in fit]


def picks_for(setup: Setup, cams: Sequence[Cam],
              remembered: Optional[Mapping[str, str]] = None
              ) -> Dict[str, str]:
    """A camera for each role: the one remembered when it still fits, else
    the role's `default` role's camera when that fits, else the first that
    fits and no other role has yet, else the first that fits; "" when none
    does."""
    remembered = dict(remembered or {})
    out: Dict[str, str] = {}
    for role in setup.roles:
        names = candidates(role, cams)
        want = remembered.get(role.key, "")
        if want in names:
            out[role.key] = want
            continue
        if role.default and out.get(role.default) in names:
            out[role.key] = out[role.default]
            continue
        used = set(out.values())
        free = [n for n in names if n not in used]
        out[role.key] = (free or names or [""])[0]
    return out


def missing_roles(setup: Setup, picks: Mapping[str, str]) -> List[Role]:
    return [r for r in setup.roles
            if not r.optional and not str(picks.get(r.key) or "")]


# ======================================================================
# What a set-up changes
# ======================================================================
_ROLE_RE = re.compile(r"\{([A-Za-z0-9_]+)\}")


def fill(value: Any, picks: Mapping[str, str]) -> Any:
    """`value` with each "{role}" replaced by that role's camera; a
    comma list of cameras keeps each once and drops empty ones."""
    if not isinstance(value, str) or "{" not in value:
        return value
    text = _ROLE_RE.sub(lambda m: str(picks.get(m.group(1), "")), value)
    if "," in text and ":" not in text:
        names: List[str] = []
        for part in text.split(","):
            part = part.strip()
            if part and part not in names:
                names.append(part)
        text = ",".join(names)
    return text


@dataclass(frozen=True)
class Plan:
    """The camera settings and plugin settings a set-up writes once its
    roles have cameras: by camera slot, and by plugin id."""
    cameras: Mapping[str, Mapping[str, Any]]
    plugins: Mapping[str, Mapping[str, Any]]


def plan(setup: Setup, picks: Mapping[str, str]) -> Plan:
    """What `setup` writes with these cameras; SetupError naming the role
    with no camera. Two roles on one camera: their settings are merged (a
    later role's value wins)."""
    missing = missing_roles(setup, picks)
    if missing:
        raise SetupError("no camera for " + ", ".join(
            f"\"{r.label}\"" for r in missing))
    cams: Dict[str, Dict[str, Any]] = {}
    for role_key, values in setup.cameras.items():
        slot = str(picks.get(role_key) or "")
        if not slot:
            continue                     # an optional role left empty
        mine = cams.setdefault(slot, {})
        for key, value in values.items():
            mine[key] = fill(value, picks)
    plugins = {pid: {k: fill(v, picks) for k, v in values.items()}
               for pid, values in setup.plugins.items()}
    return Plan(cams, plugins)


@dataclass(frozen=True)
class Change:
    """One setting a set-up changes: where (a camera slot or a plugin's
    name), the key, its label, what it is now and what it becomes. `now`
    is None when it is not there to change (a camera without that
    setting); `same` when it already has that value."""
    where: str
    key: str
    label: str
    now: Any
    new: Any
    plugin: str = ""

    @property
    def same(self) -> bool:
        return same_value(self.now, self.new)

    @property
    def missing(self) -> bool:
        return self.now is None

    def words(self) -> str:
        if self.missing:
            return (f"{self.where} · {self.label}: {shown(self.new)} — "
                    f"this camera has no such setting, left out")
        if self.same:
            return f"{self.where} · {self.label}: {shown(self.new)} (already)"
        return (f"{self.where} · {self.label}: {shown(self.now)} → "
                f"{shown(self.new)}")


def same_value(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return _as_bool(a) == _as_bool(b)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-12)
    try:
        if isinstance(a, (int, float)) or isinstance(b, (int, float)):
            return math.isclose(float(a), float(b), rel_tol=1e-9,
                                abs_tol=1e-12)
    except (TypeError, ValueError):
        pass
    return str(a).strip() == str(b).strip()


def _as_bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def shown(value: Any) -> str:
    if isinstance(value, bool):
        return "on" if value else "off"
    if value is None or value == "":
        return "(none)"
    return str(value)


def label(key: str) -> str:
    return LABELS.get(key, key)


def changes(the_plan: Plan, camera_now: Mapping[str, Mapping[str, Any]],
            plugin_now: Mapping[str, Mapping[str, Any]],
            camera_labels: Optional[Mapping[str, str]] = None) -> List[Change]:
    """Every setting `the_plan` touches, with its value now: camera_now
    and plugin_now hold what was read (a key a camera did not give is not
    on it). `camera_labels` names each slot ("cam2 (Optris PI 450i)")."""
    names = dict(camera_labels or {})
    out: List[Change] = []
    for slot, values in the_plan.cameras.items():
        now = dict(camera_now.get(slot) or {})
        for key, new in values.items():
            out.append(Change(names.get(slot, slot), key, label(key),
                              now.get(key), new))
    for pid, values in the_plan.plugins.items():
        now = dict(plugin_now.get(pid) or {})
        where = PLUGIN_NAMES.get(pid, pid)
        for key, new in values.items():
            out.append(Change(where, key, label(key), now.get(key, ""), new,
                              plugin=pid))
    return out


def undo_plan(the_plan: Plan, camera_now: Mapping[str, Mapping[str, Any]],
              plugin_now: Mapping[str, Mapping[str, Any]]) -> Plan:
    """What puts back every value `the_plan` changes, from the values read
    before it was applied (a key that was not there is left out)."""
    cams = {}
    for slot, values in the_plan.cameras.items():
        now = dict(camera_now.get(slot) or {})
        back = {k: now[k] for k in values if k in now
                and not same_value(now[k], values[k])}
        if back:
            cams[slot] = back
    plugins = {}
    for pid, values in the_plan.plugins.items():
        now = dict(plugin_now.get(pid) or {})
        back = {k: now[k] for k in values if k in now
                and not same_value(now[k], values[k])}
        if back:
            plugins[pid] = back
    return Plan(cams, plugins)


# ======================================================================
# Saved set-ups (kept in this plugin's own settings, as JSON text)
# ======================================================================
SAVED_KEY = "saved_setups"
PICKS_KEY = "picks"
LAST_KEY = "last_setup"


def tidy_name(name: Any) -> str:
    text = " ".join(str(name or "").split())
    if not text:
        raise SetupError("type a name for the set-up")
    if len(text) > MAX_NAME:
        raise SetupError(f"a set-up's name is at most {MAX_NAME} "
                         f"characters")
    return text


def to_dict(setup: Setup) -> Dict[str, Any]:
    return {"name": setup.name, "about": setup.about,
            "roles": [{"key": r.key, "label": r.label, "fits": r.fits,
                       "optional": r.optional, "default": r.default}
                      for r in setup.roles],
            "cameras": {k: dict(v) for k, v in setup.cameras.items()},
            "plugins": {k: dict(v) for k, v in setup.plugins.items()},
            "notes": list(setup.notes)}


def _plain(value: Any) -> bool:
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return True
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value)


def from_dict(doc: Any) -> Setup:
    """A saved set-up, checked: SetupError when it is not one."""
    if not isinstance(doc, Mapping):
        raise SetupError("a saved set-up is not a table of values")
    name = tidy_name(doc.get("name"))
    roles = []
    for r in doc.get("roles") or []:
        if not isinstance(r, Mapping) or not str(r.get("key") or ""):
            raise SetupError(f"{name}: a role has no key")
        fit = str(r.get("fits") or FITS_FRAME)
        roles.append(Role(str(r["key"]), str(r.get("label") or r["key"]),
                          fit if fit in FITS else FITS_ANY,
                          bool(r.get("optional", False)),
                          str(r.get("default") or "")))
    keys = {r.key for r in roles}

    def block(value: Any, what: str) -> Dict[str, Dict[str, Any]]:
        if not isinstance(value, Mapping):
            raise SetupError(f"{name}: {what} is not a table")
        out: Dict[str, Dict[str, Any]] = {}
        for owner, values in value.items():
            if not isinstance(values, Mapping):
                raise SetupError(f"{name}: {what} of {owner} is not a table")
            for k, v in values.items():
                if not _plain(v):
                    raise SetupError(f"{name}: {k} = {v!r} is not a plain "
                                     f"value")
            out[str(owner)] = dict(values)
        return out

    cameras = block(doc.get("cameras") or {}, "cameras")
    unknown = [k for k in cameras if k not in keys]
    if unknown:
        raise SetupError(f"{name}: camera settings for an unknown role "
                         f"{unknown[0]!r}")
    return Setup(name, str(doc.get("about") or ""), tuple(roles), cameras,
                 block(doc.get("plugins") or {}, "plugins"),
                 tuple(str(n) for n in doc.get("notes") or ()))


def load_saved(settings: Mapping[str, Any]) -> Tuple[List[Setup], List[str]]:
    """The user's set-ups from this plugin's settings, and the problems of
    any that could not be read (skipped, never lost: they stay in the
    text until a save rewrites it)."""
    text = settings.get(SAVED_KEY) or "[]"
    try:
        docs = json.loads(text) if isinstance(text, str) else []
    except ValueError:
        return [], ["the saved set-ups could not be read (not JSON)"]
    out: List[Setup] = []
    problems: List[str] = []
    for doc in docs if isinstance(docs, list) else []:
        try:
            out.append(from_dict(doc))
        except SetupError as exc:
            problems.append(str(exc))
    return out, problems


def saved_text(setups: Sequence[Setup]) -> str:
    if len(setups) > MAX_SETUPS:
        raise SetupError(f"at most {MAX_SETUPS} saved set-ups")
    return json.dumps([to_dict(s) for s in setups], ensure_ascii=False,
                      separators=(",", ":"))


def with_saved(saved: Sequence[Setup], setup: Setup) -> List[Setup]:
    """`saved` with `setup` added, or put in place of one of its name.
    A starter's name is refused (pick another)."""
    key = setup.name.casefold()
    if any(s.name.casefold() == key for s in STARTERS):
        raise SetupError(f"\"{setup.name}\" is a starter set-up's name — "
                         f"pick another")
    out = [s for s in saved if s.name.casefold() != key]
    out.append(setup)
    return out


def without(saved: Sequence[Setup], name: str) -> List[Setup]:
    key = str(name).casefold()
    return [s for s in saved if s.name.casefold() != key]


def picks_text(all_picks: Mapping[str, Mapping[str, str]]) -> str:
    return json.dumps({k: dict(v) for k, v in all_picks.items()},
                      ensure_ascii=False, separators=(",", ":"))


def load_picks(settings: Mapping[str, Any]) -> Dict[str, Dict[str, str]]:
    try:
        doc = json.loads(settings.get(PICKS_KEY) or "{}")
    except (TypeError, ValueError):
        return {}
    if not isinstance(doc, dict):
        return {}
    return {str(k): {str(a): str(b) for a, b in v.items()}
            for k, v in doc.items() if isinstance(v, dict)}


# ======================================================================
# "Save current as setup"
# ======================================================================
def _role_key(slot: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", slot) or "cam"


def _to_roles(value: Any, slots: Mapping[str, str]) -> Any:
    """A camera-list setting with each slot name turned into "{role}"."""
    if not isinstance(value, str) or not value:
        return value
    return re.sub(r"[^,:\s]+", lambda m: ("{" + slots[m.group(0)] + "}"
                                          if m.group(0) in slots
                                          else m.group(0)), value)


def capture_current(name: str, cams: Sequence[Cam],
                    camera_values: Mapping[str, Mapping[str, Any]],
                    plugin_values: Mapping[str, Mapping[str, Any]]
                    ) -> Setup:
    """A set-up of what is set now: one role per connected camera (named
    after its slot, fitting cameras of its kind), the capture set-up of
    each (and an Optris's "Save a run as") as read, and the settings of
    each plugin in SAVED_PLUGINS that is in use ("Use in runs" ticked),
    its camera lists by role. The serial port stays this PC's."""
    name = tidy_name(name)
    slots = {c.name: _role_key(c.name) for c in cams}
    roles = []
    cameras: Dict[str, Dict[str, Any]] = {}
    for cam in cams:
        fit = (FITS_THERMAL if cam.thermal else
               FITS_ANY if cam.kind == "event" else FITS_FRAME)
        what = f" ({cam.label})" if cam.label else ""
        roles.append(Role(slots[cam.name], f"Camera that was {cam.name}"
                          f"{what}", fit))
        values = {k: v for k, v in dict(camera_values.get(cam.name)
                                        or {}).items()
                  if k in SAVED_CAMERA_KEYS and _plain(v)}
        if values:
            cameras[slots[cam.name]] = values
    plugins: Dict[str, Dict[str, Any]] = {}
    for pid in SAVED_PLUGINS:
        values = dict(plugin_values.get(pid) or {})
        if not values or not _as_bool(values.get("enabled", False)):
            continue
        plugins[pid] = {k: (_to_roles(v, slots) if k in CAMERA_LIST_KEYS
                            else v)
                        for k, v in values.items()
                        if k not in MACHINE_KEYS and _plain(v)}
    if not cameras and not plugins:
        raise SetupError("nothing to save: no camera is connected and no "
                         "Buffer and pick or NIR trigger helper is in use")
    used = sorted(plugins)
    about = "Saved from the rig: " + ", ".join(
        [f"{len(cameras)} camera(s)"] + [PLUGIN_NAMES.get(p, p) for p in used])
    return Setup(name, about, tuple(roles), cameras, plugins)


def picks_for_saved(setup: Setup, cams: Sequence[Cam],
                    remembered: Optional[Mapping[str, str]] = None
                    ) -> Dict[str, str]:
    """As picks_for, but a role named after a slot takes that slot first
    when it still fits (a set-up saved from this rig fills itself)."""
    remembered = dict(remembered or {})
    by_name = {c.name: c for c in cams}
    for role in setup.roles:
        if role.key not in remembered:
            slot = next((n for n, c in by_name.items()
                         if _role_key(n) == role.key and fits(role, c)), "")
            if slot:
                remembered[role.key] = slot
    return picks_for(setup, cams, remembered)
