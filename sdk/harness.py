"""Run a WLV-01 plugin on a computer against the camera's own plugin host.

The host (loader, pre-import review, manifest and UI validation, hook
dispatch, per-frame budget, menu entries, chrome, the ``api`` object) is the
camera firmware's own code, carried in ``wlv_host.py`` and exec'd here into
a namespace that supplies the standard library, numpy, cv2 and a small
FakeCamera standing in for the hardware.  A plugin is therefore loaded,
reviewed, dispatched and budgeted exactly as the camera does it; only the
camera's reactions (a photo taken, a setting changed, a toast shown) are
recorded instead of performed.

Used by ``wlvsdk.py`` (run / check / package / selftest).  Nothing here is
part of the plugin API: plugins never import this module.
"""
import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import traceback
from collections import deque
from pathlib import Path

HERE = Path(__file__).resolve().parent
KIT = HERE.parent
VENDORED_HOST = HERE / "wlv_host.py"

# The camera's canvas: 800 x 480, a 64-pixel bottom bar.  The preview
# rectangle below is what the 4:3 binned sensor mode presents.
W, H, BAR = 800, 480, 64
VIEW_W, VIEW_H = 640, 416
VIEW_X, VIEW_Y = (W - VIEW_W) // 2, 0
STOCK_LEFT = ("flip", "shutter", "multishot", "focus", "info")
STOCK_RIGHT = ("aspect", "film", "wifi", "charge", "iso")
# Where the camera draws its two button rails (canvas coordinates): the
# left rail's buttons end at x = 96, the right rail's at x = 782; 72-pixel
# buttons every 84 pixels from y = 18.
RAIL_SIZE, RAIL_PITCH, RAIL_TOP = 72, 84, 18
LEFT_RAIL = (24 + RAIL_SIZE, 24)        # (right_edge, margin)
RIGHT_RAIL = (W - 18, 16)


def kit_version():
    """The kit's VERSION file as a dict (plugin_api_level, sdk_revision...)."""
    out = {}
    try:
        for line in (KIT / "VERSION").read_text().splitlines():
            key, _, val = line.partition("=")
            if key.strip():
                out[key.strip()] = val.strip()
    except OSError:
        pass
    return out


def vendored_source():
    return VENDORED_HOST.read_text(encoding="utf-8"), str(VENDORED_HOST)


class FakeCamera:
    """Stands in for the camera: records what a plugin asked it to do, and
    moves its own selections when ``api.camera.set`` changes them so a
    plugin reads back what it set."""

    def __init__(self):
        self.toasts = []
        self.settings_applied = []
        self.shutter_presses = 0
        self.presets_applied = []    # api.camera.apply_preset
        self.menus_opened = []       # api.ui.open_menu(): names, as the camera opened them
        self.actions = []            # camera actions a gesture ran (ui.gestures)
        self.captures = 0            # api.camera.capture(): the plain still path
        self.logs = []               # every journal line the host wrote for a plugin
        harness = self

        class _ShootEvent:
            # The camera's main loop takes the shot on its next iteration;
            # here it is counted at once, so a request is never left pending.
            def set(self):
                harness.captures += 1

            def is_set(self):
                return False
        self.shoot_event = _ShootEvent()
        self.ns = None                # the host namespace, bound by build_host
        self.state = {
            "SHUTTER_LABELS": ["AUTO", "1/30", "1/60", "1/125", "1/250", "1/500", "1/1000"],
            "SHUTTER_OPTIONS_US": [0, 33333, 16667, 8000, 4000, 2000, 1000],
            "current_shutter_idx": 3,
            "ISO_OPTIONS": [{"label": "AUTO", "gain": None}, {"label": "100", "gain": 1.0},
                            {"label": "200", "gain": 2.0}, {"label": "400", "gain": 4.0},
                            {"label": "800", "gain": 8.0}, {"label": "1600", "gain": 16.0},
                            {"label": "3200", "gain": 32.0}],
            "_iso_idx": 0,
            "EXP_COMP_OPTIONS": [{"label": lab, "value": val} for lab, val in (
                ("-2", -2.0), ("-1.5", -1.5), ("-1", -1.0), ("-0.5", -0.5), ("0", 0.0),
                ("+0.5", 0.5), ("+1", 1.0), ("+1.5", 1.5), ("+2", 2.0))],
            "_exp_comp_idx": 4,
            "FILM_OPTIONS": [{"label": "None", "key": "none"}, {"label": "Ilford HP5", "key": "hp5"},
                             {"label": "Kodak Tri-X 400", "key": "trix400"}],
            "_film_idx": 0,
            "WB_OPTIONS": [{"label": "Auto", "key": "auto", "mode": 0},
                           {"label": "Daylight", "key": "daylight", "mode": 5},
                           {"label": "Tungsten", "key": "tungsten", "mode": 2},
                           {"label": "Custom", "key": "custom", "mode": None}],
            "_wb_mode_idx": 0, "_wb_custom_gains": None,
            "ASPECT_OPTIONS": [{"label": "3:2", "ratio": 1.5}, {"label": "16:9", "ratio": 16 / 9},
                               {"label": "1:1", "ratio": 1.0}, {"label": "Full", "ratio": 0.0}],
            "_aspect_idx": 0,
            "DYNAMIC_RANGE_OPTIONS": [{"key": f"dr{n}", "label": f"DR{n}"} for n in (100, 200, 400)],
            "_dr_idx": 0,
            "SELF_TIMER_OPTIONS": [{"key": "off", "label": "Off", "seconds": 0},
                                   {"key": "2s", "label": "2 s", "seconds": 2},
                                   {"key": "10s", "label": "10 s", "seconds": 10}],
            "_self_timer_idx": 0, "_self_timer_deadline": None,
            "ANTIBANDING_OPTIONS": [{"key": "off", "label": "Off"}, {"key": "50hz", "label": "50 Hz"},
                                    {"key": "60hz", "label": "60 Hz"}],
            "_antibanding_idx": 0,
            "SENSOR_MODE_OPTIONS": [{"key": "3792x2824@12", "label": "10.7 MP"},
                                    {"key": "3792x2824@12-monoraw", "label": "10.7 MP \u00b7 Mono Raw"}],
            "_sensor_mode_idx": 0,
            "_PAN_MONO_FILTERS": (("pan", "None (panchromatic)"), ("yellow", "Yellow (Wratten 8)"),
                                  ("red", "Red (Wratten 25)")),
            "_mono_raw_filter_key": "pan",
            "MULTISHOT_OPTIONS": [], "sleep_mode_active": False,
            # Two saved setups, so a plugin that offers them has some to show.
            "_user_presets": [{"name": "Street", "settings": {"film_key": "trix400", "wb_mode_key": "daylight"}},
                              {"name": "Portrait", "settings": {"film_key": "none", "wb_mode_key": "auto"}}],
            "_preset_active_name": "",
            "_captures_in_flight": 0,
            "batt_percent_cached": 73.0,
            "_thermal_temp": 51.5,
            "image_count": 12,
            "_meta": {"ExposureTime": 8000, "AnalogueGain": 2.0, "Lux": 240.0},
        }

    # The camera menus api.ui.open_menu can open (no lens adapter fitted).
    MENUS = ("shutter", "iso", "film", "aspect", "focus", "multishot", "wifi", "charge", "help")

    def toast(self, text, seconds=4.0):
        self.toasts.append((text, seconds))

    def apply_setting(self, payload):
        self.settings_applied.append(payload)
        ns = self.ns
        if ns is not None and len(payload) == 1:
            (key, val), = payload.items()
            table = {"shutter_idx": ("current_shutter_idx", "SHUTTER_OPTIONS_US"),
                     "iso_idx": ("_iso_idx", "ISO_OPTIONS"),
                     "exp_comp_idx": ("_exp_comp_idx", "EXP_COMP_OPTIONS"),
                     "film_idx": ("_film_idx", "FILM_OPTIONS")}.get(key)
            if table is not None:
                if not isinstance(val, int) or isinstance(val, bool) or not 0 <= val < len(ns[table[1]]):
                    return False, "Index out of range"
                ns[table[0]] = val
            elif key == "film_key":
                keys = [o["key"] for o in ns["FILM_OPTIONS"]]
                if val not in keys:
                    return False, "Unknown film profile"
                ns["_film_idx"] = keys.index(val)
            else:
                return False, "Nothing to change"
        return True, "ok"

    # -- API level 5: the rest of the setup, and the saved presets ----------
    def appliers(self):
        """Stands in for the web Settings tab's appliers, which is where the
        host sends a level-5 ``api.camera.set``."""
        ns = self.ns

        def by_key(idx_name, table):
            def apply(value):
                ns[idx_name] = [o["key"] for o in ns[table]].index(value)
                self.settings_applied.append({idx_name.strip("_"): value})
                return True, "ok"
            return apply

        def direct(name):
            def apply(value):
                ns[name] = value
                self.settings_applied.append({name.strip("_"): value})
                return True, "ok"
            return apply
        return {"wb_mode_key": by_key("_wb_mode_idx", "WB_OPTIONS"),
                "dynamic_range_key": by_key("_dr_idx", "DYNAMIC_RANGE_OPTIONS"),
                "antibanding_key": by_key("_antibanding_idx", "ANTIBANDING_OPTIONS"),
                "sensor_mode_key": by_key("_sensor_mode_idx", "SENSOR_MODE_OPTIONS"),
                "aspect_idx": direct("_aspect_idx"), "self_timer_idx": direct("_self_timer_idx"),
                "mono_raw_filter": direct("_mono_raw_filter_key")}

    def preset_changed(self, name=None):
        ns = self.ns
        want = next((p["settings"] for p in ns["_user_presets"] if p["name"] == name), {})
        live = {"film_key": ns["FILM_OPTIONS"][ns["_film_idx"]]["key"],
                "wb_mode_key": ns["WB_OPTIONS"][ns["_wb_mode_idx"]]["key"]}
        return [k for k, v in want.items() if live.get(k) != v]

    def recall_preset(self, name):
        ns = self.ns
        found = next((p for p in ns["_user_presets"] if p["name"] == name), None)
        if found is None:
            return False, "No such preset"
        self.presets_applied.append(name)
        want = found["settings"]
        ns["_film_idx"] = [o["key"] for o in ns["FILM_OPTIONS"]].index(want["film_key"])
        ns["_wb_mode_idx"] = [o["key"] for o in ns["WB_OPTIONS"]].index(want["wb_mode_key"])
        ns["_preset_active_name"] = name
        ns["_plugin_post_event"]("preset_applied", name=name, ok=True, reason="", skipped=[])
        return True, f"Applying {name}"

    def shutter(self):
        self.shutter_presses += 1
        return True, "ok"

    def selections(self):
        ns = self.ns or {}
        return {"shutter": ns.get("current_shutter_idx"), "iso": ns.get("_iso_idx"),
                "ev": ns.get("_exp_comp_idx"), "film": ns.get("_film_idx"),
                "white balance": ns.get("_wb_mode_idx"), "aspect": ns.get("_aspect_idx"),
                "dynamic range": ns.get("_dr_idx"), "self-timer": ns.get("_self_timer_idx"),
                "anti-flicker": ns.get("_antibanding_idx"), "sensor mode": ns.get("_sensor_mode_idx"),
                "mono filter": ns.get("_mono_raw_filter_key")}


def _rotated_text(canvas, text, rect, color=(235, 235, 235), scale=0.5):
    """Centre ``text`` in ``rect`` rotated 180 degrees, the way the camera's
    panel shows the canvas (the harness's stand-in for the camera's own
    text renderer, used only for the fake popup and rail placeholders)."""
    import cv2
    import numpy as np
    x1, y1, x2, y2 = rect
    w, h = max(1, x2 - x1), max(1, y2 - y1)
    tile = np.zeros((h, w, 3), np.uint8)
    (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, 1)
    cv2.putText(tile, text, ((w - tw) // 2, (h + th) // 2), cv2.FONT_HERSHEY_SIMPLEX,
                scale, color, 1, cv2.LINE_AA)
    tile = cv2.rotate(tile, cv2.ROTATE_180)
    mask = tile.any(axis=2)
    view = canvas[y1:y1 + h, x1:x1 + w]
    view[mask[:view.shape[0], :view.shape[1]]] = tile[:view.shape[0], :view.shape[1]][mask[:view.shape[0], :view.shape[1]]]


def _fake_render_sectioned_popup(canvas, rect, sections, fade, visible, cols=2, font_size=18,
                                 position="left", margin=16, section_stride=1000):
    """A plain stand-in for the camera's popup renderer: same inputs, same
    outputs (chip rects keyed by packed id, and the panel bounds), so a
    plugin popup can be opened, drawn and tapped through the real host."""
    import cv2
    chip_w, chip_h, gap, head_h = 116, 44, 8, 26
    width = max(s["cols"] for s in sections) * (chip_w + gap) + gap
    height = gap
    for s in sections:
        rows = -(-len(s["labels"]) // s["cols"])
        height += (head_h if s.get("header") else 0) + rows * (chip_h + gap)
    ax1, ay1, ax2, ay2 = rect
    if position == "right":
        px1 = ax2 + margin
    elif position == "center":
        px1 = (W - width) // 2
    else:
        px1 = ax1 - margin - width
    px1 = max(4, min(W - width - 4, px1))
    py1 = max(4, min(H - BAR - height - 4, ay1))
    px2, py2 = px1 + width, py1 + height
    cv2.rectangle(canvas, (px1, py1), (px2, py2), (40, 40, 40), -1)
    cv2.rectangle(canvas, (px1, py1), (px2, py2), (90, 90, 90), 1)
    rects = []
    # The canvas is shown turned 180 degrees, so the user's first row is the
    # canvas's last: lay sections out from the bottom of the panel upwards.
    y = py2 - gap
    for si, s in enumerate(sections):
        if s.get("header"):
            _rotated_text(canvas, s["header"], (px1, y - head_h, px2, y), (170, 170, 170), 0.45)
            y -= head_h
        for li, label in enumerate(s["labels"]):
            r, c = divmod(li, s["cols"])
            x2 = px2 - gap - c * (chip_w + gap)
            y2 = y - r * (chip_h + gap)
            box = (x2 - chip_w, y2 - chip_h, x2, y2)
            active = li == s.get("active_idx", -1)
            cv2.rectangle(canvas, box[:2], box[2:], (90, 150, 220) if active else (70, 70, 70), -1)
            _rotated_text(canvas, label, box, (20, 20, 20) if active else (235, 235, 235), 0.45)
            rects.append((si * section_stride + li, box))
        rows = -(-len(s["labels"]) // s["cols"])
        y -= rows * (chip_h + gap)
    return rects, (px1, py1, px2, py2)


def build_host(fake=None, source=None, filename=None):
    """Exec the camera's plugin host into a fresh namespace wired to
    ``fake``.  ``source`` defaults to the copy carried in this kit."""
    import cv2
    import numpy as np
    fake = fake or FakeCamera()
    if source is None:
        source, filename = vendored_source()
    filename = filename or "<wlv_host>"
    scratch = Path(tempfile.mkdtemp(prefix="wlv-host-"))
    ns = {
        "__file__": str(scratch / "wlf8.py"), "__name__": "wlv_plugin_host",
        "os": os, "re": re, "sys": sys, "json": json, "time": time,
        "threading": threading, "tempfile": tempfile,
        "shutil": shutil, "traceback": traceback,
        "deque": deque, "Path": Path, "np": np, "cv2": cv2,
        # Camera helpers the host resolves lazily through globals():
        "_persist_settings_soon": lambda: None,
        "_post_save_warning": fake.toast,
        "_post_info_toast": fake.toast,
        "_camera_apply_setting": fake.apply_setting,
        "_preview_trigger_shutter": fake.shutter,
        "_start_capture_sequence": lambda: None,
        "shoot_event": fake.shoot_event,
        "_record_activity": lambda wake=False: None,
        "_camera_menu_names": lambda: fake.MENUS,
        "_camera_menu_refusal": lambda name: "" if name in fake.MENUS else f"no such menu: {name}",
        "_camera_menu_open": fake.menus_opened.append,
        "_gpio_run_action": fake.actions.append,
        "_render_sectioned_popup": _fake_render_sectioned_popup,
        "SCREEN_W": W, "SCREEN_H": H, "BAR_H": BAR,
        "LOCAL_PICTURES_DIR": str(scratch / "Pictures"),
        "_high_res_capture_busy": threading.Event(),
        "_settings_editor_appliers": fake.appliers,
        "_preset_lock": threading.Lock(),
        "_preset_request_recall": fake.recall_preset,
        "_preset_recall_blocked": lambda: "",
        "_preset_summary": lambda st: " \u00b7 ".join(str(v) for v in st.values()),
        "_preset_changed": fake.preset_changed,
        "_read_pld_state": lambda: 0,             # on battery
        "_current_iso_label": lambda: ns["ISO_OPTIONS"][ns["_iso_idx"]]["label"],
        "_current_exp_comp_value": lambda: ns["EXP_COMP_OPTIONS"][ns["_exp_comp_idx"]]["value"],
        "_current_film_key": lambda: ns["FILM_OPTIONS"][ns["_film_idx"]]["key"],
        "_current_film_label": lambda: ns["FILM_OPTIONS"][ns["_film_idx"]]["label"],
    }
    ns.update(fake.state)
    fake.ns = ns
    exec(compile(source, filename, "exec"), ns)
    ns["_PLUGIN_OP_WAIT_S"] = 0.0     # no main loop here: ops land on the next tick
    ns["_PLUGIN_DIR"] = scratch / "plugins"
    ns["_fake"] = fake
    ns["_harness_scratch"] = scratch

    # Keep every journal line the host writes about a plugin.
    host_log = ns["_plugin_log"]

    def _log(pid, msg):
        fake.logs.append((pid, msg))
        host_log(pid, msg)
    ns["_plugin_log"] = _log

    # On the camera a hook stuck past 8 s on the main loop makes the
    # watchdog restart the camera.  Here, say so plainly before exiting.
    def _watchdog_exit():
        sys.__stdout__.write(
            "\n[wlvsdk] FAIL: a plugin hook did not return for 8 s on the main loop.\n"
            "[wlvsdk] On the camera this freezes the preview, restarts the camera and\n"
            "[wlvsdk] switches the plugin off.  Never wait or loop inside a hook.\n")
        sys.__stdout__.flush()
        os._exit(3)
    ns["_plugin_watchdog_exit"] = _watchdog_exit
    return ns


def _shrunk(img, w, h):
    import cv2
    return cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA)


def _base_preview():
    import numpy as np
    yy, xx = np.mgrid[0:VIEW_H, 0:VIEW_W]
    img = np.dstack([(xx * 255 // VIEW_W), (yy * 255 // VIEW_H),
                     ((xx + yy) * 127 // (VIEW_W + VIEW_H))]).astype(np.uint8)
    # Some structure for plugins that look for edges or detail.
    img[::40, :] = 220
    img[:, ::40] = 220
    return img


class Session:
    """One plugin loaded into a fresh host, with a frame loop around it.

    ``with Session(dir) as s: s.frames(100); s.tap_everything()`` ..."""

    def __init__(self, plugin_dir, overrides=None, approve=False, source=None,
                 filename=None, capture_output=True, keep_data=False):
        self.keep_data = keep_data   # start from, and write back, the plugin's data/ folder
        self.plugin_dir = Path(plugin_dir).resolve()
        self.fake = FakeCamera()
        self.out = io.StringIO()
        self.capture_output = capture_output
        self.errors = []             # (hook, exc_text, traceback) for every hook exception
        self.canvas = None
        self.preview = None
        self.canvas_before = None
        self.focus_key = None
        self.film_key = None
        self.grid_key = None
        self.button_rects = []
        self.stock_rects = []
        self.phase = "start"
        self.frame_bills = []        # (phase, ms): every frame the host billed to the plugin
        self._base = None
        self.staging = None
        self.rec = None
        self.threads_before = set(threading.enumerate())
        with self.quiet():
            self.host = build_host(self.fake, source, filename)
        settle = self.host["_plugin_settle_frame"]

        def _settle(rec, _settle=settle):
            self.frame_bills.append((self.phase, rec.frame_ms))
            _settle(rec)
        self.host["_plugin_settle_frame"] = _settle
        self._load(overrides or {}, approve)

    # -- plumbing ----------------------------------------------------------
    def quiet(self):
        if not self.capture_output:
            return contextlib.nullcontext()
        return contextlib.redirect_stdout(self.out)

    def journal(self):
        return self.out.getvalue()

    def _load(self, overrides, approve):
        h = self.host
        src = self.plugin_dir / "plugin.py"
        if not src.is_file():
            raise FileNotFoundError(f"{self.plugin_dir} has no plugin.py")
        manifest, reason = h["_plugin_manifest_from_source"](src.read_text(encoding="utf-8", errors="replace"))
        if manifest is None:
            raise ValueError(reason)
        pid = manifest.get("id")
        if not isinstance(pid, str) or not pid:
            raise ValueError("PLUGIN has no id")
        # Stage the plugin under a scratch plugins/ root so the folder is named
        # the way the camera names it, without touching the author's tree.
        self.staging = Path(tempfile.mkdtemp(prefix="wlv-plugin-"))
        dest = self.staging / pid
        skip = ["__pycache__", "*.pyc"] + ([] if self.keep_data else ["data"])
        shutil.copytree(self.plugin_dir, dest, ignore=shutil.ignore_patterns(*skip))
        h["_PLUGIN_DIR"] = self.staging
        prefs = h["_plugin_prefs"].setdefault(pid, {"enabled": True, "settings": {}})
        for key, val in overrides.items():
            prefs["settings"][key] = val
        if approve:
            report = h["_plugin_review_source"](src.read_bytes())
            prefs["approved"] = report["sha256"]
        with self.quiet():
            recs = h["_plugin_load_all"](self.staging)
        self.rec = recs[0] if recs else None
        if self.rec is not None and self.rec.status == "loaded":
            self._instrument()

    def _instrument(self):
        """Wrap every hook so an exception is recorded before the host's
        error contract swallows it (it re-raises: behaviour is unchanged)."""
        handler = self.rec.handler
        for hook in sorted(self.rec.hooks):
            fn = getattr(handler, hook, None)
            if not callable(fn):
                continue

            def wrapped(*args, _fn=fn, _hook=hook, **kw):
                try:
                    return _fn(*args, **kw)
                except BaseException as exc:
                    self.errors.append((_hook, f"{type(exc).__name__}: {exc}", traceback.format_exc()))
                    raise
            try:
                setattr(handler, hook, wrapped)
            except Exception:
                pass

    @property
    def loaded(self):
        return self.rec is not None and self.rec.status == "loaded"

    def global_key(self, entry):
        return self.host["_plugin_menu_key"](self.rec.id, entry)

    # -- the frame loop ------------------------------------------------------
    def _draw_rails(self, canvas):
        """Draw the two button rails as the camera composes them: grey
        placeholders for the camera's own buttons, the plugin's buttons with
        the camera's button renderer.  Publishes the plugin button rects."""
        import cv2
        h = self.host
        chrome = h["_plugin_chrome"]
        if chrome is not None and chrome.screen:
            h["_plugin_button_snapshot"] = ()
            self.button_rects = []
            self.stock_rects = []
            return
        hidden = chrome.hidden if chrome is not None else frozenset()
        left = chrome.left if chrome is not None else STOCK_LEFT
        right = chrome.right if chrome is not None else STOCK_RIGHT
        rects = []
        # The camera's bar readouts, where the firmware draws them.
        self.stock_rects = [(n, r) for n, r in (("histogram", (18, 401, 274, 465)),
                                                ("battery", (749, 439, 782, 456))) if n not in hidden]
        for rail, (right_edge, margin) in ((left, LEFT_RAIL), (right, RIGHT_RAIL)):
            top = RAIL_TOP
            for tok in rail:
                if isinstance(tok, tuple):
                    r = h["_plugin_draw_button"](canvas, tok, chrome.buttons[tok], top, right_edge,
                                                 margin, RAIL_SIZE)
                    if r:
                        rects.append((tok[0], tok[1], tuple(r)))
                elif tok not in hidden:
                    self.stock_rects.append((tok, (right_edge - RAIL_SIZE, top, right_edge, top + RAIL_SIZE)))
                    cx, cy = right_edge - RAIL_SIZE // 2, top + RAIL_SIZE // 2
                    cv2.circle(canvas, (cx, cy), RAIL_SIZE // 2 - 2, (55, 55, 55), -1, cv2.LINE_AA)
                    cv2.circle(canvas, (cx, cy), RAIL_SIZE // 2 - 2, (110, 110, 110), 1, cv2.LINE_AA)
                    _rotated_text(canvas, tok[:4], (cx - 30, cy - 10, cx + 30, cy + 10), (150, 150, 150), 0.4)
                else:
                    continue
                top += RAIL_PITCH
        h["_plugin_button_snapshot"] = tuple(rects)
        self.button_rects = rects

    def frame(self, tick=False, compute=True, dimmed=False, shed=0):
        """One main-loop iteration: tick, film / focus / grid entries,
        on_preview, compose, rails, popup, on_canvas."""
        import numpy as np
        h = self.host
        if self._base is None:
            self._base = _base_preview()
        with self.quiet():
            if tick and self.rec is not None:
                self.rec.next_tick = 0.0
            h["_plugin_tick"]()
            chrome = h["_plugin_chrome"]
            w, ht, x, y = VIEW_W, VIEW_H, VIEW_X, VIEW_Y
            if chrome is not None and chrome.picture is not None:
                pic = chrome.picture
                w, ht, x, y = h["_picture_geometry"](
                    (VIEW_W, VIEW_H), (pic["size"], pic["x"], pic["y"],
                                       not chrome.left, not chrome.right), panel_h=H)
            self.view = (x, y, w, ht)
            ctx = {"view": self.view, "zoom": 1.0, "shed": shed,
                   "dimmed": dimmed, "minimal": False, "viewfinder": False, "dt": 0.05,
                   "compute": compute}
            disp = self._base.copy() if (w, ht) == (VIEW_W, VIEW_H) else _shrunk(self._base, w, ht)
            if self.film_key:
                disp = h["_plugin_apply_film"](disp, self.film_key, save=False)
            if self.focus_key:
                disp = h["_plugin_apply_focus"](disp, ctx)
            if self.grid_key:
                h["_plugin_apply_grid"](disp, self.grid_key, ctx)
            disp = h["_plugin_preview"](disp, ctx)
            self.preview = disp
            canvas = np.zeros((H, W, 3), np.uint8)
            canvas[H - BAR:, :] = (24, 24, 24)
            if y + ht > H - BAR:
                disp = disp.copy()
                disp[H - BAR - y - ht:] = (24, 24, 24)      # the kit's bar strip
            canvas[y:y + ht, x:x + w] = disp
            self._draw_rails(canvas)
            h["_plugin_popup_render"](canvas, 0.05)
            self.canvas_before = canvas.copy()
            h["_plugin_canvas"](canvas, ctx)
            self.canvas = canvas
        return canvas

    def frames(self, n, tick_every=5, **kw):
        for i in range(n):
            self.frame(tick=(tick_every and i % tick_every == 0), **kw)

    def run_for(self, seconds, fps=20):
        """Real time: frames at ``fps`` for ``seconds`` (on_tick at its own
        interval, as on the camera)."""
        end = time.monotonic() + seconds
        period = 1.0 / fps
        while time.monotonic() < end:
            t0 = time.monotonic()
            self.frame()
            time.sleep(max(0.0, period - (time.monotonic() - t0)))

    # -- input -----------------------------------------------------------------
    def tap(self, x, y):
        with self.quiet():
            return self.host["_plugin_touch"](int(x), int(y))

    def slide(self, points, tick=True):
        """A finger down at the first canvas point, along the others, and up
        at the last, one frame apart.  True when a plugin's control took it
        (a rect registered with drag=True)."""
        points = [(int(x), int(y)) for x, y in points]
        with self.quiet():
            took = self.host["_plugin_drag_begin"](*points[0])
        if not took:
            return False
        for x, y in points[1:]:
            with self.quiet():
                self.host["_plugin_drag_move"](x, y)
                self.host["_plugin_drag_tick"]()
            self.frame(tick=tick)
        with self.quiet():
            self.host["_plugin_drag_end"](*points[-1])
        self.frame(tick=tick)
        return True

    def gesture(self, slot, x=W // 2, y=(H - BAR) // 2, **data):
        """The photographer makes a gesture ("swipe_up", "double_tap", ...).
        True when a plugin's binding took it."""
        if slot.startswith("swipe_"):
            dx, dy = {"up": (0, -1), "down": (0, 1), "left": (1, 0), "right": (-1, 0)}[slot[6:]]
            data = dict({"from_x": x + 180 * dx, "from_y": y + 180 * dy, "seconds": 0.25}, **data)
        took = self.host["_plugin_gesture_ask"](slot, x, y, **data)
        with self.quiet():
            self.host["_plugin_tick"]()
        self.frame()
        return took

    def bound_gestures(self):
        chrome = self.host["_plugin_chrome"]
        return dict(chrome.gestures) if chrome is not None else {}

    def drag_rects(self):
        ids = self.host["_plugin_drag_ids"]
        return [(rid, rect) for pid, rid, rect in self.host["_plugin_touch_snapshot"]
                if (pid, rid) in ids]

    def touch_rects(self):
        return [(rid, rect) for _, rid, rect in self.host["_plugin_touch_snapshot"]]

    def popup_chips(self):
        rects = self.host["_plugin_popup_rects"]
        if not rects:
            return []
        packed_rects, _, _, ids = rects
        return [(ids.get(packed), rect) for packed, rect in packed_rects]

    def tap_everything(self):
        """Tap every rect on_canvas registered, slide along the ones that
        take a finger, tap every rail button, every chip of every popup a
        button or rect opens, and the screen when it is owned.  Returns the
        ids touched, by kind."""
        done = {"rects": [], "buttons": [], "chips": [], "screen": False, "slides": []}
        self.frame()
        sliding = {rid for rid, _ in self.drag_rects()} if "on_drag" in self.rec.hooks else set()
        for rid, (x1, y1, x2, y2) in self.touch_rects():
            if rid in done["rects"] or rid in done["slides"]:
                continue
            if rid in sliding:
                # Down the middle, across it, and off its edge.
                cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
                self.slide([(cx, y1), (cx, cy), (cx, y2 - 1), (x1, cy), (x2 - 1, cy), (x2 + 40, y2 + 40)])
                done["slides"].append(rid)
                self.frame()
                continue
            done["rects"].append(rid)
            self.tap((x1 + x2) // 2, (y1 + y2) // 2)
            self.frame()
            for i in range(min(len(self.popup_chips()), 24)):
                current = self.popup_chips()
                if len(current) <= i:
                    self.tap((x1 + x2) // 2, (y1 + y2) // 2)     # the last chip closed it
                    self.frame()
                    current = self.popup_chips()
                    if len(current) <= i:
                        break
                cid, (cx1, cy1, cx2, cy2) = current[i]
                done["chips"].append(cid)
                self.tap((cx1 + cx2) // 2, (cy1 + cy2) // 2)
                self.frame()
            self._close_popup()
        self.frame()
        for _, bid, (x1, y1, x2, y2) in list(self.button_rects):
            done["buttons"].append(bid)
            self.tap((x1 + x2) // 2, (y1 + y2) // 2)
            self.frame()
            chips = self.popup_chips()
            for i in range(min(len(chips), 24)):
                current = self.popup_chips()
                if len(current) <= i:
                    # The previous chip closed it: open it again from the button.
                    self.tap((x1 + x2) // 2, (y1 + y2) // 2)
                    self.frame()
                    current = self.popup_chips()
                    if len(current) <= i:
                        break
                cid, (cx1, cy1, cx2, cy2) = current[i]
                done["chips"].append(cid)
                self.tap((cx1 + cx2) // 2, (cy1 + cy2) // 2)
                self.frame()
            self._close_popup()
            self.frame()
        chrome = self.host["_plugin_chrome"]
        if chrome is not None and chrome.screen:
            self.tap(W // 2, (H - BAR) // 2)
            done["screen"] = True
            self.frame()
        return done

    def _close_popup(self):
        with self.quiet():
            self.host["_plugin_popup_close"]()

    # -- other entry points ------------------------------------------------------
    def photo(self, name):
        """What the camera tells a level-5 plugin about one photograph
        before its files are saved: the press, then the picture."""
        self.event("shutter_pressed", mode="single")
        self.event("photo_taken", name=name, folder="/home/pi/Pictures", mode="single")

    def event(self, name, /, **data):
        with self.quiet():
            self.host["_plugin_event"](name, **data)

    def set_setting(self, key, value):
        with self.quiet():
            return self.host["_plugin_set_setting"](self.rec.id, key, value)

    def web(self, method, subpath="", query=None, payload=None):
        with self.quiet():
            return self.host["_plugin_web"](method, self.rec.id, subpath, query or {}, payload or {})

    def select_menu(self, menu, entry):
        """Select (entry) or leave (None) one of the plugin's menu entries
        the way the camera's own setters do."""
        h = self.host
        key = self.global_key(entry) if entry else None
        with self.quiet():
            if menu == "focus":
                h["_plugin_focus_key"] = key
                self.focus_key = key
                h["_plugin_menu_notify"]("focus", key)
            elif menu == "film":
                self.film_key = key
                h["_plugin_menu_notify"]("film", key)
            elif menu == "grid":
                self.grid_key = key
                h["_plugin_menu_notify"]("grid", key)
            elif menu == "multishot":
                if key:
                    h["_plugin_multishot_select"](key)
                else:
                    h["_plugin_multishot_clear"]()

    def shutter_press(self):
        with self.quiet():
            return self.host["_plugin_shutter_press"]()

    def film_save(self, frame, entry):
        with self.quiet():
            return self.host["_plugin_apply_film"](frame, self.global_key(entry), save=True)

    def call_hook(self, hook, *args):
        with self.quiet():
            return self.host["_plugin_call"](self.rec, hook, *args)

    def stop(self):
        """on_stop, as disable / reload / shutdown deliver it."""
        if self.rec is None:
            return
        with self.quiet():
            if self.rec.status == "loaded":
                self.host["_plugin_call_stop"](self.rec)
            self.host["_plugin_publish"]([])

    def cost_by_phase(self, skip=5):
        """{phase: (mean_ms, max_ms, frames)} of the frames the host billed,
        dropping the first ``skip`` of each phase (cold caches)."""
        groups = {}
        for phase, ms in self.frame_bills:
            groups.setdefault(phase, []).append(ms)
        out = {}
        for phase, vals in groups.items():
            vals = vals[skip:] if len(vals) > skip * 2 else vals
            out[phase] = (sum(vals) / len(vals), max(vals), len(vals))
        return out

    def leftover_threads(self, wait_s=1.5):
        """Threads the plugin started that are still alive after on_stop."""
        deadline = time.monotonic() + wait_s
        while True:
            extra = [t for t in threading.enumerate()
                     if t not in self.threads_before and t.is_alive()
                     and t.name != "plugin-watchdog"]
            if not extra or time.monotonic() >= deadline:
                return extra
            time.sleep(0.05)

    def write_png(self, path):
        """The last canvas as the photographer sees it (turned 180 degrees)."""
        import cv2
        if self.canvas is None:
            return False
        return bool(cv2.imwrite(str(path), cv2.rotate(self.canvas, cv2.ROTATE_180)))

    def close(self):
        self.stop()
        if self.staging is not None:
            data = self.staging / (self.rec.id if self.rec is not None else self.plugin_dir.name) / "data"
            if self.keep_data and data.is_dir():
                shutil.copytree(data, self.plugin_dir / "data", dirs_exist_ok=True)
            shutil.rmtree(self.staging, ignore_errors=True)
        scratch = self.host.get("_harness_scratch")
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def run(plugin_dir, frames=120, out=None, overrides=None, quiet=False, source=None,
        filename=None, seconds=None, photos=None, taps=True, keep_data=False):
    """The ``run`` command: load, drive, tap everything, print a report.
    ``photos``: this many saved photos (a jpg and a dng each) instead of one
    jpg.  ``taps=False`` leaves the plugin alone.  ``keep_data``: state saved
    in data/ carries over to the next run, as it does across a power cycle.
    Returns (record, canvas, fake)."""
    say = (lambda *a: None) if quiet else print
    s = Session(plugin_dir, overrides=overrides, source=source, filename=filename,
                capture_output=quiet, keep_data=keep_data)
    try:
        rec = s.rec
        if rec is None:
            say("[harness] the plugin was not found by the loader")
            return None, None, s.fake
        say(f"[harness] {rec.id}: status={rec.status}"
            + (f" error={rec.error}" if rec.error else "")
            + f" hooks={sorted(rec.hooks)}")
        if rec.status != "loaded":
            return rec, None, s.fake
        say(f"[harness] settings: {json.dumps(s.host['_plugin_setting_values'](rec))}")
        t0 = time.perf_counter()
        if seconds:
            s.run_for(seconds)
            n = max(1, rec.frames)
        else:
            s.frames(max(1, frames // 2))
            n = max(1, frames // 2)
        tapped = taps
        taps = (s.tap_everything() if tapped else
                {"rects": [rid for rid, _ in s.touch_rects()], "buttons": [], "chips": [], "screen": False, "slides": []})
        if photos is None:
            s.photo("IMG_0001")
            s.event("file_saved", path="/home/pi/Pictures/IMG_0001.jpg", kind="jpg")
        else:
            stamp = time.strftime("%Y%m%d_%H%M%S")
            for i in range(photos):
                s.photo(f"{stamp}_{i + 1:04d}")
                for kind in ("dng", "jpg"):
                    s.event("file_saved", path=f"/home/pi/Pictures/{stamp}_{i + 1:04d}.{kind}", kind=kind)
                s.frames(5)
        if not seconds or not tapped or photos is not None:
            s.frames(max(1, frames - frames // 2))
        dt = time.perf_counter() - t0
        say(f"[harness] {n if seconds else frames} frames in {dt:.2f} s; host per-frame cost "
            f"{rec.cost_ms:.2f} ms (camera budget {s.host['_PLUGIN_FRAME_BUDGET_MS']:.0f} ms)"
            f" — status now {rec.status}")
        if rec.error:
            say(f"[harness] error: {rec.error}")
        say(f"[harness] rects registered: {taps['rects'] or 'none'}"
            + ("; tapped each once" if tapped else "; nothing was tapped"))
        if taps["slides"]:
            say(f"[harness] slid a finger along: {', '.join(taps['slides'])}")
        for slot, (action, _) in s.bound_gestures().items():
            say(f"[harness] gesture {slot}: {action}")
        if s.host["_fake"].menus_opened:
            say(f"[harness] camera menus opened: {', '.join(s.host['_fake'].menus_opened)}")
        if taps["buttons"]:
            say(f"[harness] rail buttons: {', '.join(taps['buttons'])}; tapped each once")
        if taps["chips"]:
            say(f"[harness] popup chips tapped: {', '.join(str(c) for c in taps['chips'])}")
        if taps["screen"]:
            say("[harness] screen tap delivered as on_tap('screen')")
        chrome = s.host["_plugin_chrome"]
        if chrome is not None:
            say("[harness] chrome: hidden=" + (", ".join(sorted(chrome.hidden)) or "none")
                + " | left=" + " ".join(t[1] if isinstance(t, tuple) else t for t in chrome.left)
                + " | right=" + " ".join(t[1] if isinstance(t, tuple) else t for t in chrome.right)
                + (" | SCREEN" if chrome.screen else ""))
        for method in ("GET", "POST"):
            hook = "web_get" if method == "GET" else "web_post"
            if hook in rec.hooks:
                code, body, ctype = s.web(method)
                say(f"[harness] {method} /api/plugin/{rec.id}/ -> {code} {ctype}: {body[:200]}")
        menus = rec.manifest.get("menus") or []
        if menus:
            say("[harness] menu entries: " + ", ".join(f"{e['menu']}/{e['entry']} ({e['label']})" for e in menus))
        f = s.fake
        if f.toasts:
            say(f"[harness] toasts: {f.toasts}")
        if f.presets_applied:
            say(f"[harness] presets applied: {f.presets_applied}")
        if f.settings_applied:
            say(f"[harness] camera.set calls: {f.settings_applied}")
        if f.shutter_presses:
            say(f"[harness] shutter pressed {f.shutter_presses} time(s)")
        if f.captures:
            say(f"[harness] plain captures taken: {f.captures}")
        if s.errors:
            for hook, msg, _ in s.errors[:5]:
                say(f"[harness] {hook} raised: {msg}")
        if out:
            Path(out).parent.mkdir(parents=True, exist_ok=True)
            s.write_png(out)
            say(f"[harness] wrote {out} (as the photographer sees it)")
        return rec, s.canvas, s.fake
    finally:
        s.close()
