"""The conformance check behind ``wlvsdk.py check``.

A plugin passes when the camera would load it without holding it for
review, every hook it implements runs without raising through the camera's
own dispatch, it stays inside the per-frame budget with room to spare on the
camera's slower CPU, it stops every thread it starts, and the install ZIP
it packages to is accepted by the camera's Updates page.

Every result is a Finding(level, area, message, detail):
  FAIL  the camera would refuse, hold, retire or misbehave with it
  WARN  it works, but breaks a rule of the SDK a photographer will notice
  PASS  a check that ran and passed
  INFO  what the run observed (no judgement)
"""
import ast
import io
import sys
import tempfile
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from . import harness
from . import wlv_zipcheck

CAMERA_PYTHON = (3, 11)                 # Raspberry Pi OS Bookworm
CAMERA_MODULES = {"numpy", "cv2", "PIL"}  # installed on the camera beside the stdlib
DEFAULT_PI_FACTOR = 4.0                 # camera CPU (capped Cortex-A76) vs a desktop core; an estimate

# API level each feature first appeared in (see docs/api-reference.md).
_LEVEL2_HOOKS = {"on_menu", "on_focus", "on_film", "on_grid", "on_shutter"}
_LEVEL3_UI = {"chrome", "chrome_names", "hide", "show", "rails", "buttons", "button",
              "remove_button", "set_active", "screen", "reset", "popup", "close_popup",
              "popup_open", "hud", "readout", "theme"}
_LEVEL4_STATE_KEYS = {"capture_pending", "capture_busy", "saves_pending", "shutter_idx", "iso_idx"}
_LEVEL5_UI = {"picture", "magnifier", "open_menu", "menu_names", "art", "ink", "image",
              "gestures", "gesture_names", "gesture_actions"}
_LEVEL5_SET = {"wb_key", "aspect_idx", "dynamic_range_key", "self_timer_key", "antibanding_key",
               "sensor_mode_key", "mono_filter_key"}
_LEVEL5_STATE_KEYS = {"wb_key", "dynamic_range_key", "self_timer_key", "antibanding_key",
                      "mono_filter_key", "self_timer_running", "on_charger"}
_LEVEL5_EVENTS = {"shutter_pressed", "photo_taken", "mode_changed", "sensor_mode_changed",
                  "preset_applied", "charger_connected", "charger_disconnected"}
_LEVEL5_TABLES = {"wb", "aspect", "dynamic_range", "self_timer", "antibanding", "sensor_mode",
                  "mono_filter"}


@dataclass
class Finding:
    level: str
    area: str
    message: str
    detail: str = ""


@dataclass
class Report:
    plugin_dir: str
    plugin_id: str = ""
    findings: list = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    def add(self, level, area, message, detail=""):
        self.findings.append(Finding(level, area, message, detail))

    @property
    def failed(self):
        return any(f.level == "FAIL" for f in self.findings)

    def count(self, level):
        return sum(1 for f in self.findings if f.level == level)

    def as_dict(self):
        return {"plugin_dir": self.plugin_dir, "plugin_id": self.plugin_id,
                "passed": not self.failed,
                "counts": {lvl: self.count(lvl) for lvl in ("FAIL", "WARN", "PASS", "INFO")},
                "findings": [f.__dict__ for f in self.findings], "stats": self.stats}


# -- static checks ---------------------------------------------------------------

def _plugin_files(folder):
    """Files a ZIP of this folder would carry: everything but the junk the
    camera's Updates page ignores, and data/ (the plugin's own state)."""
    out = []
    for p in sorted(folder.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(folder).as_posix()
        if wlv_zipcheck.plugin_junk(rel) or rel.split("/")[0] == "data":
            continue
        out.append((p, rel))
    return out


def _required_level(tree, manifest):
    """(level, why) the source actually needs, from what it uses."""
    need, why = 1, "nothing beyond level 1"

    def bump(level, reason):
        nonlocal need, why
        if level > need:
            need, why = level, reason
    if manifest.get("menus"):
        bump(2, "PLUGIN['menus']")
    if manifest.get("ui"):
        bump(3, "PLUGIN['ui']")
        for key in ("picture", "magnifier", "gestures"):
            if manifest["ui"].get(key):
                bump(5, f"PLUGIN['ui'][{key!r}]")
    # Words a plugin may well use for something of its own: a camera field only
    # when looked up in something ("shooting_mode" is also a fine plugin id).
    looked_up = {"shooting_mode", "aspect_idx"}

    def lookup_key(node):
        arg = None
        if isinstance(node, ast.Subscript):
            arg = node.slice
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
              and node.func.attr == "get" and node.args):
            arg = node.args[0]
        return arg.value if isinstance(arg, ast.Constant) else None

    def is_options_call(node):
        return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "options")

    for node in ast.walk(tree):
        # "sleep" and "wake" are ordinary words, so they count as event names
        # only inside on_event.
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "on_event":
            for sub in ast.walk(node):
                if isinstance(sub, ast.Constant) and sub.value in ("sleep", "wake"):
                    bump(5, f"the {sub.value!r} event (line {sub.lineno})")
        key = lookup_key(node)
        if isinstance(key, str) and key in looked_up:
            bump(5, f"camera state {key!r} (line {node.lineno})")
        if (isinstance(node, ast.Subscript) and is_options_call(node.value)
                and isinstance(node.slice, ast.Constant) and node.slice.value in _LEVEL5_TABLES):
            bump(5, f"api.camera.options()[{node.slice.value!r}] (line {node.lineno})")
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in _LEVEL2_HOOKS:
            bump(2, f"the {node.name} hook (line {node.lineno})")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in ("on_drag", "on_gesture"):
            bump(5, f"the {node.name} hook (line {node.lineno})")
        elif isinstance(node, ast.Attribute):
            owner = node.value
            owner_name = owner.attr if isinstance(owner, ast.Attribute) else (
                owner.id if isinstance(owner, ast.Name) else "")
            if owner_name == "camera" and node.attr == "options":
                bump(4, f"api.camera.options() (line {node.lineno})")
            elif owner_name == "camera" and node.attr in ("presets", "apply_preset"):
                bump(5, f"api.camera.{node.attr}() (line {node.lineno})")
            elif owner_name == "camera" and node.attr == "capture":
                bump(2, f"api.camera.capture() (line {node.lineno})")
            elif owner_name == "ui" and node.attr in _LEVEL5_UI:
                bump(5, f"api.ui.{node.attr}() (line {node.lineno})")
            elif owner_name == "ui" and node.attr in _LEVEL3_UI:
                bump(3, f"api.ui.{node.attr} (line {node.lineno})")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in _LEVEL4_STATE_KEYS:
            bump(4, f"camera state key {node.value!r} (line {node.lineno})")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in _LEVEL5_EVENTS:
            bump(5, f"the {node.value!r} event (line {node.lineno})")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in _LEVEL5_STATE_KEYS:
            bump(5, f"camera state or setting {node.value!r} (line {node.lineno})")
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr == "set":
                for kw in node.keywords:
                    if kw.arg in _LEVEL5_SET:
                        bump(5, f"api.camera.set({kw.arg}=...) (line {node.lineno})")
                    if kw.arg == "exp_comp_idx":
                        bump(2, f"api.camera.set(exp_comp_idx=...) (line {node.lineno})")
    return need, why


def _imports(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name, 0
        elif isinstance(node, ast.ImportFrom):
            yield node.lineno, node.module or "", node.level


def static_checks(folder, host, report, allow_review=False):
    """Everything that can be judged from the files, with the camera's own
    validators.  Returns (manifest, tree) or (None, None) when loading is
    pointless."""
    src = folder / "plugin.py"
    if not folder.is_dir():
        report.add("FAIL", "layout", f"{folder} is not a folder")
        return None, None
    if not src.is_file():
        report.add("FAIL", "layout", "the folder has no plugin.py")
        return None, None
    raw = src.read_bytes()
    if len(raw) > wlv_zipcheck.PLUGIN_SOURCE_MAX:
        report.add("FAIL", "layout", f"plugin.py is {len(raw) // 1024} KB; the camera's limit is "
                                     f"{wlv_zipcheck.PLUGIN_SOURCE_MAX // 1024} KB")
    files = _plugin_files(folder)
    total = sum(p.stat().st_size for p, _ in files)
    if len(files) > wlv_zipcheck.PLUGIN_MAX_FILES:
        report.add("FAIL", "layout", f"{len(files)} files; a plugin may carry {wlv_zipcheck.PLUGIN_MAX_FILES}")
    if total > wlv_zipcheck.PLUGIN_MAX_BYTES:
        report.add("FAIL", "layout", f"{total // (1024 * 1024)} MB; a plugin may carry 64 MB")
    report.stats["files"] = len(files)
    report.stats["bytes"] = total
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        report.add("FAIL", "syntax", "plugin.py is not UTF-8 text")
        return None, None
    try:
        tree = ast.parse(text, filename="plugin.py", feature_version=CAMERA_PYTHON)
        compile(text, "plugin.py", "exec")
    except SyntaxError as exc:
        report.add("FAIL", "syntax", f"line {exc.lineno}: {exc.msg} "
                                     f"(the camera runs Python {CAMERA_PYTHON[0]}.{CAMERA_PYTHON[1]})")
        return None, None
    report.add("PASS", "syntax", f"parses as Python {CAMERA_PYTHON[0]}.{CAMERA_PYTHON[1]}")

    # The manifest, with the camera's own reader and validator.
    raw_manifest, reason = host["_plugin_manifest_from_source"](text)
    if raw_manifest is None:
        report.add("FAIL", "manifest", reason)
        return None, None
    manifest, reason = host["_plugin_validate_manifest"](raw_manifest, folder.name)
    if manifest is None:
        report.add("FAIL", "manifest", reason)
        return None, None
    report.plugin_id = manifest["id"]
    report.add("PASS", "manifest", f"valid: {manifest['name']} v{manifest['version'] or '?'} "
                                   f"(id {manifest['id']}, api {manifest['api']})")
    if not manifest["version"]:
        report.add("WARN", "manifest", "PLUGIN has no 'version'; the Plugins page and the Updates page show it")
    if not manifest["description"]:
        report.add("WARN", "manifest", "PLUGIN has no 'description'; the Plugins page shows it to the photographer")

    # The API level: declared explicitly, and high enough for what is used.
    host_level = host["_PLUGIN_API_VERSION"]
    if "api" not in raw_manifest:
        report.add("FAIL", "api level", "PLUGIN does not declare 'api'. Declare the level you need: "
                                        "a camera assumes its own level when it is missing")
    need, why = _required_level(tree, manifest)
    declared = manifest["api"]
    if "api" in raw_manifest and declared < need:
        report.add("FAIL", "api level", f"declares api {declared} but uses {why}, which needs api {need}. "
                                        f"Set \"api\": {need}")
    elif "api" in raw_manifest:
        report.add("PASS", "api level", f"api {declared} covers what the plugin uses (needs {need}; "
                                        f"this SDK provides {host_level})")
        if declared > need:
            report.add("INFO", "api level", f"declares api {declared}; api {need} would also cover it "
                                            "and run on older cameras")

    # Imports: only what the camera has.
    stdlib = set(getattr(sys, "stdlib_module_names", ()))
    bad = []
    for line, name, level in _imports(tree):
        top = (name or "").split(".")[0]
        if level:
            bad.append(f"line {line}: relative import (the plugin is not a package on the camera)")
        elif top in stdlib or top in CAMERA_MODULES or top == "__future__":
            continue
        elif (folder / f"{top}.py").exists() or (folder / top).is_dir():
            bad.append(f"line {line}: import {name} — a file beside plugin.py cannot be imported "
                       "on the camera (the plugin folder is not on the import path); put the code in plugin.py")
        else:
            bad.append(f"line {line}: import {name} — not installed on the camera "
                       "(available: the standard library, numpy, cv2)")
    for b in bad:
        report.add("FAIL", "imports", b)
    if not bad:
        report.add("PASS", "imports", "imports only the standard library, numpy and cv2")

    # The camera's pre-import review, exactly as it runs at install and load.
    review = host["_plugin_review_source"](raw)
    report.stats["sha256"] = review["sha256"]
    for f in review["findings"]:
        where = f"line {f['line']}: " if f.get("line") else ""
        if f["level"] == "block":
            report.add("FAIL", "review", f"{where}{f['message']} — the camera BLOCKS this plugin "
                                         "(it never runs without an explicit override)")
        elif f["level"] == "review":
            lvl = "WARN" if allow_review else "FAIL"
            report.add(lvl, "review", f"{where}{f['message']} — the camera HOLDS this plugin until "
                                      "the photographer approves it")
        else:
            report.add("INFO", "review", f"{where}{f['message']} (a note; it never holds the plugin)")
    if review["verdict"] == "ok":
        report.add("PASS", "review", "the camera's pre-import review finds nothing that holds it")

    # Text drawn with cv2.putText reads upside down on the panel (but the
    # right way up on an api.ui.art surface).
    on_art = any(isinstance(n, ast.Attribute) and n.attr == "art" for n in ast.walk(tree))
    for node in () if on_art else ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "putText"):
            report.add("WARN", "drawing", f"line {node.lineno}: cv2.putText draws text the wrong way up "
                                          "on the camera's panel (it shows the canvas turned 180°); "
                                          "use api.ui.label / chip / readout, or draw it on an api.ui.art surface")
            break
    return manifest, tree


# -- dynamic checks ----------------------------------------------------------------

def _drawn_mask(before, after):
    import numpy as np
    return np.any(before != after, axis=2)


def _layout_check(s, rec, report):
    """Where on_canvas drew on the last frame: the middle of the picture
    and the camera's own buttons should stay clear.  Reported once each."""
    if s.canvas is None or ("on_canvas" not in rec.hooks and not s.button_rects):
        return
    chrome = s.host["_plugin_chrome"]
    screen = chrome is not None and chrome.screen
    mask = _drawn_mask(s.canvas_before, s.canvas)
    vx, vy, vw, vh = s.view
    x0, x1 = vx + vw // 4, vx + 3 * vw // 4
    y0, y1 = vy + vh // 4, vy + 3 * vh // 4
    centre = float(mask[y0:y1, x0:x1].mean())
    report.stats["canvas_centre_drawn_pct"] = max(report.stats.get("canvas_centre_drawn_pct", 0.0),
                                                  round(centre * 100, 2))
    seen = {f.message[:40] for f in report.findings if f.area == "layout"}
    if centre > 0.02 and not screen:
        msg = (f"on_canvas draws over {centre * 100:.0f}% of the middle of the picture; keep controls "
               "and readouts at the edges")
        if msg[:40] not in seen:
            report.add("WARN", "layout", msg)
    low = [bid for _pid, bid, r in s.button_rects if r[3] > harness.H]
    if low:
        msg = ("rail button " + ", ".join(low) + " runs off the end of its column: a column holds five "
               "buttons. Move it with \"column\", or make room by hiding one of the camera's, e.g. "
               "PLUGIN['ui']['hide'] = ['flip']")
        if msg[:40] not in seen:
            report.add("WARN", "layout", msg)
    covered = [name for name, (bx1, by1, bx2, by2) in s.stock_rects
               if int(mask[by1:by2, bx1:bx2].sum()) > 40]
    if covered:
        msg = ("on_canvas draws over the camera's own " + ", ".join(covered)
               + ". The camera keeps its own controls in front, so that part is hidden: "
               "use api.ui.anchor(corner, w, h, margin=100) to sit beside the buttons, the bar "
               "between x 290 and 640, or hide those elements with PLUGIN['ui']")
        if msg[:40] not in seen:
            report.add("WARN", "layout", msg)


def _sample_values(spec):
    t = spec["type"]
    if t == "bool":
        return [True, False]
    if t in ("int", "float"):
        vals = [spec["default"]]
        for k in ("min", "max"):
            if spec.get(k) is not None:
                vals.append(spec[k])
        return vals
    if t == "choice":
        return [o[0] if isinstance(o, (list, tuple)) else (o.get("value") if isinstance(o, dict) else o)
                for o in spec.get("options", [])][:6]
    return ["", "Test ✓ text", "x" * 200]


def dynamic_checks(folder, manifest, report, frames=200, allow_review=False,
                   pi_factor=DEFAULT_PI_FACTOR, out=None, source=None, filename=None):
    import numpy as np
    try:
        s = harness.Session(folder, approve=allow_review, source=source, filename=filename)
    except Exception as exc:
        report.add("FAIL", "load", f"the harness could not stage the plugin: {exc}")
        return
    try:
        rec = s.rec
        if rec is None:
            report.add("FAIL", "load", "the camera's loader did not find the plugin "
                                       "(the folder must be named after PLUGIN['id'])")
            return
        if rec.status != "loaded":
            report.add("FAIL", "load", f"status {rec.status}: {rec.error}", _tail(s.journal()))
            return
        report.add("PASS", "load", f"loaded by the camera's loader; hooks: {', '.join(sorted(rec.hooks)) or 'none'}")
        report.stats["hooks"] = sorted(rec.hooks)
        sel_before = s.fake.selections()

        # Warm-up, then measure steady per-frame cost.
        s.phase = "warm-up"
        s.frames(40)
        s.phase = "steady"

        t0 = time.perf_counter()
        s.frames(frames)
        wall = (time.perf_counter() - t0) / max(1, frames)

        _layout_check(s, rec, report)
        # The picture is the plugin at rest: after the taps below it would
        # show whatever they left behind (a prompt, an open popup).
        if out:
            Path(out).parent.mkdir(parents=True, exist_ok=True)
            if s.write_png(out):
                report.stats["png"] = str(out)

        # A slide redraws on every frame, so it is judged against the frame
        # budget on its own: there and back along each control, a step a frame.
        if "on_drag" in rec.hooks:
            for _, (x1, y1, x2, y2) in s.drag_rects():
                s.phase = "sliding"
                n = 40
                path = [(x1 + (x2 - 1 - x1) * i // n, y1 + (y2 - 1 - y1) * i // n) for i in range(n + 1)]
                s.slide(path + path[::-1])

        # Every tap target, rail button, popup chip and the screen.
        s.phase = "taps"
        taps = s.tap_everything()
        report.stats["taps"] = taps
        tapped = len(taps["rects"]) + len(taps["buttons"]) + len(taps["chips"]) + int(taps["screen"])
        if taps["slides"]:
            report.add("PASS", "touch", f"slid a finger along {', '.join(taps['slides'])}")
        elif "on_drag" in rec.hooks:
            report.add("WARN", "touch", "on_drag is implemented but no control takes a sliding finger "
                                        "(register it with touch_rect(id, rect, drag=True) every frame)")
        dead = [rid for rid, _ in s.drag_rects()] if "on_drag" not in rec.hooks else []
        if dead:
            report.add("WARN", "touch", f"{dead[0]!r} is registered with drag=True but the plugin has "
                                        "no on_drag hook: the camera treats it as a plain tap")
        if tapped:
            report.add("PASS", "touch", f"tapped {tapped} target(s): "
                       + ", ".join(taps["rects"] + taps["buttons"] + [str(c) for c in taps["chips"]]
                                   + (["screen"] if taps["screen"] else [])))
        elif "on_tap" in rec.hooks:
            report.add("WARN", "touch", "on_tap is implemented but nothing tappable was drawn "
                                        "(register rects in on_canvas every frame)")
        for rid, (x1, y1, x2, y2) in s.touch_rects():
            if min(x2 - x1, y2 - y1) < 36:
                report.add("WARN", "touch", f"tap target {rid!r} is {x2 - x1}x{y2 - y1} px; the camera's own "
                                            "chips are 38 px tall: make targets at least that, and 64 px "
                                            "where there is room (a thumb on a 4-inch panel)")
                break

        # Gestures: each one it binds, made twice.
        bound = s.bound_gestures()
        if bound:
            s.phase = "gestures"
            for slot in bound:
                s.gesture(slot)
                s.gesture(slot)
            report.add("PASS", "gestures", "made " + ", ".join(f"{g} ({a})" for g, (a, _) in bound.items()))
            if "on_gesture" not in rec.hooks and any(a == "plugin" for a, _ in bound.values()):
                report.add("FAIL", "gestures", "a gesture is bound to \"plugin\" but there is no on_gesture hook: "
                                               "it would do nothing")
        elif "on_gesture" in rec.hooks:
            report.add("WARN", "gestures", "on_gesture is implemented but nothing is bound to \"plugin\" at rest "
                                           "(PLUGIN['ui']['gestures'] or api.ui.gestures)")

        # Events.
        s.phase = "events"
        s.photo("IMG_0001")
        s.event("file_saved", path="/home/pi/Pictures/IMG_0001.jpg", kind="jpg")
        s.event("file_saved", path="/home/pi/Pictures/IMG_0001.dng", kind="dng")
        s.event("file_saved", path="/home/pi/Pictures/VID_0002.mp4", kind="mp4")
        s.event("hardware_button", id="b1", label="Test", gesture="press", action="plugin")
        s.event("hardware_button", id="b1", label="Test", gesture="hold", action="plugin")
        s.event("hardware_button", id="b2", label="Zoom", gesture="press", action="zoom_step")
        s.event("mode_changed", mode="long_exposure", previous="single")
        s.event("mode_changed", mode="single", previous="long_exposure")
        s.event("sensor_mode_changed", key="3792x2824@12", previous=None)
        s.event("preset_applied", name="Street", ok=True, reason="", skipped=["film look"])
        s.event("preset_applied", name="Street", ok=False, reason="Capture in progress", skipped=[])
        for name in ("charger_connected", "charger_disconnected", "sleep", "wake"):
            s.event(name)
        s.event("future_event_name", value=1)
        s.frames(10)

        # Settings: every declared setting at its edges, then back.
        specs = manifest.get("settings") or []
        s.phase = "settings"
        bad_settings = []
        for spec in specs:
            for val in _sample_values(spec):
                ok, why = s.set_setting(spec["key"], val)
                if not ok:
                    bad_settings.append(f"{spec['key']}={val!r}: {why}")
                s.frames(3)
            s.set_setting(spec["key"], spec["default"])
        if specs:
            if bad_settings:
                report.add("FAIL", "settings", "the camera refused a value its own spec allows: "
                                               + "; ".join(bad_settings[:3]))
            else:
                report.add("PASS", "settings", f"{len(specs)} setting(s) exercised at their limits "
                                               "and every option")

        # Menu entries.
        for ent in manifest.get("menus") or []:
            menu, entry = ent["menu"], ent["entry"]
            hook = {"focus": "on_focus", "film": "on_film", "grid": "on_grid",
                    "multishot": "on_shutter"}[menu]
            if hook not in rec.hooks:
                report.add("FAIL", "menus", f"{menu} entry {entry!r} is declared but the handler has no "
                                            f"{hook}; selecting it would do nothing")
                continue
            s.select_menu(menu, entry)
            s.phase = f"{menu} entry {entry!r}"
            if menu == "film":
                probe = np.full((48, 64, 3), 128, np.uint8)
                got = s.call_hook("on_film", probe, entry, {"save": False})
                if got is None or not hasattr(got, "shape") or got.shape != probe.shape or got.dtype != probe.dtype:
                    report.add("FAIL", "menus", f"film entry {entry!r}: on_film must return the frame "
                                                "(same shape and uint8); the camera ignores anything else")
                s.frames(80)
                big = np.full((2824, 3792, 3), 120, np.uint8)
                big[::50] = 200
                t1 = time.perf_counter()
                res = s.film_save(big, entry)
                save_s = time.perf_counter() - t1
                report.stats[f"film_save_s:{entry}"] = round(save_s, 3)
                if res is None or res.shape != big.shape:
                    report.add("FAIL", "menus", f"film entry {entry!r} returned no frame for a 10.7 MP save")
                elif save_s * pi_factor > 10:
                    report.add("WARN", "menus", f"film entry {entry!r} takes {save_s:.2f} s on a 10.7 MP save "
                                                f"here (≈{save_s * pi_factor:.0f} s on the camera, more at 47 MP)")
                else:
                    report.add("PASS", "menus", f"film entry {entry!r}: preview and a 10.7 MP save "
                                                f"({save_s:.2f} s here)")
            elif menu == "multishot":
                handled = s.shutter_press()
                s.frames(40)
                s.shutter_press()
                s.frames(40)
                report.add("PASS", "menus", f"shooting mode {entry!r}: on_shutter returned "
                                            f"{bool(handled)} ({'it took the press' if handled else 'the camera takes a normal still'}); "
                                            f"{s.fake.captures} plain capture(s) so far")
            else:
                s.frames(80)
                report.add("PASS", "menus", f"{menu} entry {entry!r} drawn for 80 frames")
            s.select_menu(menu, None)
            s.phase = "steady"
            s.frames(3)

        # Web endpoints.
        for method, hook in (("GET", "web_get"), ("POST", "web_post")):
            if hook not in rec.hooks:
                continue
            code, body, ctype = s.web(method)
            if code >= 500:
                report.add("FAIL", "web", f"{method} /api/plugin/{rec.id}/ answered {code}: {body[:160]}")
            else:
                report.add("PASS", "web", f"{method} /api/plugin/{rec.id}/ answered {code} ({ctype.split(';')[0]})")

        # More frames after everything above, at the camera's other cadences.
        s.phase = "dimmed"
        s.frames(30, dimmed=True)
        s.phase = "hot (thermal shed 2)"
        s.frames(30, shed=2)

        # Exceptions, retirement, budget.
        if s.errors:
            seen = set()
            for hook, msg, tb in s.errors:
                if hook in seen:
                    continue
                seen.add(hook)
                report.add("FAIL", "errors", f"{hook} raised {msg}", tb)
            report.stats["exceptions"] = len(s.errors)
        else:
            report.add("PASS", "errors", "no hook raised")
        # The host's own budget retirement already ran during the frames: on a
        # computer faster than the camera that is decisive, and the phase
        # costs after it are empty (a retired plugin is no longer billed).
        retired_budget = rec.status == "retired" and "budget" in (rec.error or "")
        if rec.status != "loaded" and not retired_budget:
            report.add("FAIL", "load", f"the camera {rec.status} the plugin during the run: {rec.error}")
        phases = s.cost_by_phase()
        judged = {p: v for p, v in phases.items() if p not in ("warm-up", "taps", "gestures", "events", "settings")}
        worst = max(judged.items(), key=lambda kv: kv[1][0]) if judged else ("steady", (0.0, 0.0, 0))
        phase, (cost, peak, n) = worst
        report.stats["frame_cost_ms"] = round(cost, 3)
        report.stats["frame_cost_peak_ms"] = round(peak, 3)
        report.stats["frame_cost_by_phase_ms"] = {p: round(v[0], 3) for p, v in phases.items()}
        report.stats["frame_wall_ms"] = round(wall * 1000, 3)
        est = cost * pi_factor
        budget = s.host["_PLUGIN_FRAME_BUDGET_MS"]
        where = "" if phase == "steady" else f" (while {phase})"
        if retired_budget:
            report.add("FAIL", "budget", f"the camera's own budget check retired it here, on a computer faster "
                                         f"than the camera: {rec.error}. Compute only when ctx['compute'] is "
                                         "true, analyse a smaller copy, and cache")
        elif est > budget:
            report.add("FAIL", "budget", f"{cost:.2f} ms per frame here{where} ≈ {est:.1f} ms on the camera "
                                         f"(×{pi_factor:g}), over the {budget:.0f} ms budget: the camera would "
                                         "retire it. Compute only when ctx['compute'] is true and cache")
        elif est > budget / 3:
            report.add("WARN", "budget", f"{cost:.2f} ms per frame here{where} ≈ {est:.1f} ms on the camera; that is "
                                         "battery. Aim under 1 ms on the camera")
        else:
            report.add("PASS", "budget", f"{cost:.3f} ms per frame here{where} ≈ {est:.2f} ms on the camera "
                                         f"(budget {budget:.0f} ms)")

        toasts = len(s.fake.toasts)
        report.stats["toasts"] = toasts
        if toasts > 6:
            report.add("WARN", "feedback", f"{toasts} toasts during the check; toasts cover the picture, "
                                           "keep them for things the photographer must know")
        report.stats["camera_calls"] = {"set": len(s.fake.settings_applied),
                                        "shutter": s.fake.shutter_presses, "capture": s.fake.captures}

        s.frame()
        _layout_check(s, rec, report)

        # on_stop: threads stopped, settings put back.
        s.stop()
        leftover = s.leftover_threads()
        if leftover:
            report.add("FAIL", "threads", "still running after on_stop: "
                                          + ", ".join(t.name for t in leftover)
                                          + ". Stop every thread and timer you start in on_stop")
        elif "on_stop" in rec.hooks or any("thread" in f.message.lower() for f in report.findings):
            report.add("PASS", "threads", "nothing left running after on_stop")
        after = s.fake.selections()
        changed = {k: (sel_before[k], after[k]) for k in after if after[k] != sel_before[k]}
        if changed:
            report.add("INFO", "camera", "camera settings differ after on_stop: "
                       + ", ".join(f"{k} {a}→{b}" for k, (a, b) in changed.items())
                       + ". Fine when the photographer chose them by tapping your controls; a "
                         "plugin that changes settings by itself must put them back")
    finally:
        s.close()


def _tail(text, n=25):
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return "\n".join(lines[-n:])


# -- packaging --------------------------------------------------------------------

def build_zip(folders, out_path, with_data=False):
    """Write the install ZIP the camera's Updates page takes: plugins/<id>/...
    Returns the list of (id, files)."""
    done = []
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for folder in folders:
            folder = Path(folder).resolve()
            pid = folder.name
            files = _plugin_files(folder)
            if with_data and (folder / "data").is_dir():
                files += [(p, p.relative_to(folder).as_posix()) for p in sorted((folder / "data").rglob("*"))
                          if p.is_file() and not wlv_zipcheck.plugin_junk(p.relative_to(folder).as_posix())]
            for path, rel in files:
                zf.write(path, f"plugins/{pid}/{rel}")
            done.append((pid, len(files)))
    return done


def zip_checks(folder, report):
    """Package the plugin and run the Updates page's own checks on the ZIP."""
    with tempfile.TemporaryDirectory(prefix="wlvsdk-zip-") as tmp:
        out = Path(tmp) / "plugin.zip"
        build_zip([folder], out)
        try:
            info = wlv_zipcheck.inspect_zip(out)
        except ValueError as exc:
            report.add("FAIL", "package", f"the camera's Updates page would refuse the ZIP: {exc}")
            return
        size = out.stat().st_size
        if size > wlv_zipcheck.MAX_ZIP:
            report.add("FAIL", "package", f"the ZIP is {size // (1024 * 1024)} MB; the Updates page takes "
                                          f"{wlv_zipcheck.MAX_ZIP // (1024 * 1024)} MB")
            return
        names = ", ".join(f"{p['id']} v{p['version']}" for p in info["plugins"])
        report.add("PASS", "package", f"the Updates page accepts the ZIP ({names}, {size // 1024 or 1} KB)")


def check(folder, frames=200, allow_review=False, pi_factor=DEFAULT_PI_FACTOR, out=None,
          source=None, filename=None):
    folder = Path(folder).resolve()
    report = Report(str(folder))
    buf = io.StringIO()
    import contextlib
    with contextlib.redirect_stdout(buf):
        host = harness.build_host(None, source, filename)
    manifest, _ = static_checks(folder, host, report, allow_review)
    holds = any(f.level == "FAIL" and f.area in ("review", "manifest", "syntax", "layout")
                for f in report.findings)
    if manifest is not None and not (holds and not allow_review):
        dynamic_checks(folder, manifest, report, frames=frames, allow_review=allow_review,
                       pi_factor=pi_factor, out=out, source=source, filename=filename)
        zip_checks(folder, report)
    elif manifest is not None:
        report.add("INFO", "load", "not loaded: fix the FAIL lines above first "
                                   "(or pass --allow-review to run a plugin the photographer will approve)")
    return report


def format_report(report, verbose=False):
    marks = {"FAIL": "✘ FAIL", "WARN": "! WARN", "PASS": "✔ PASS", "INFO": "· INFO"}
    lines = [f"Plugin check: {report.plugin_id or report.plugin_dir}"]
    for f in report.findings:
        if f.level == "INFO" and not verbose and f.area == "review":
            continue
        lines.append(f"  {marks[f.level]}  [{f.area}] {f.message}")
        if f.detail and (verbose or f.level == "FAIL"):
            lines.extend("            " + ln for ln in f.detail.rstrip().splitlines()[-12:])
    st = report.stats
    if "frame_cost_ms" in st:
        lines.append(f"  per-frame cost here {st['frame_cost_ms']} ms; files {st.get('files')}; "
                     f"camera calls {st.get('camera_calls')}")
    verdict = "FAILED" if report.failed else "PASSED"
    lines.append(f"Result: {verdict} — {report.count('FAIL')} fail, {report.count('WARN')} warn, "
                 f"{report.count('PASS')} pass")
    return "\n".join(lines)
