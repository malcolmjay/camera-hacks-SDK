"""Menu pack — one entry in each of the four menus a plugin can extend.

    Focus popup     "Zebra"     stripes over pixels brighter than a threshold
    Film popup      "Bleach"    a bleach-bypass look, on the preview AND every save
    Grid section    "Crosshair" a centre cross with a small circle
    Shooting modes  "Bracket"   three stills at EV -1 / 0 / +1

Each entry is declared in PLUGIN["menus"] and shows up in the camera's own
popup beside the built-ins (and on the web Menus tab, where it can be
hidden like any other option).  The camera's setters own the selection;
the plugin is told about it through on_menu and does its work in the hook
for that menu.  API level 2.
"""
import time

import cv2
import numpy as np

PLUGIN = {
    "id": "menu_pack",
    "name": "Menu pack",
    "version": "1.0",
    "api": 2,
    "description": "Adds Zebra (focus), Bleach (film), Crosshair (grid) and Bracket (shooting mode).",
    "tick_interval": 0.25,
    "frame_skip": 3,
    "menus": [
        {"menu": "focus", "key": "zebra", "label": "Zebra", "osd": "ZEBRA"},
        {"menu": "film", "key": "bleach", "label": "Bleach", "short": "Bleach"},
        {"menu": "grid", "key": "crosshair", "label": "Cross"},
        {"menu": "multishot", "key": "bracket", "label": "Bracket", "group": "Capture"},
    ],
    "settings": [
        {"key": "zebra_level", "type": "int", "default": 235, "min": 128, "max": 254,
         "label": "Zebra threshold", "help": "Pixels at or above this luma get stripes."},
        {"key": "bracket_gap_s", "type": "float", "default": 1.5, "min": 0.5, "max": 10.0,
         "step": 0.5, "unit": "s", "label": "Bracket spacing"},
        {"key": "bracket_steps", "type": "int", "default": 2, "min": 1, "max": 4,
         "label": "Bracket EV steps", "help": "How many EV table steps each side of the current value."},
    ],
}


class MenuPack:
    def __init__(self, api):
        self.api = api
        self.zebra_mask = None
        self.stripes = None
        self.bracket = None      # None, or dict(plan=[ev_idx...], next_at, restore)

    # -- selection edges ---------------------------------------------------
    def on_menu(self, menu, key, active):
        self.api.log(f"{menu}/{key} {'selected' if active else 'deselected'}")
        if menu == "focus" and not active:
            self.zebra_mask = None
        if menu == "multishot" and not active and self.bracket:
            self._bracket_finish("cancelled")

    # -- focus: zebra stripes -------------------------------------------------
    def on_focus(self, frame, ctx):
        if ctx.get("compute") or self.zebra_mask is None or self.zebra_mask.shape != frame.shape[:2]:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            level = int(self.api.settings.get("zebra_level") or 235)
            self.zebra_mask = gray >= level
        h, w = frame.shape[:2]
        if self.stripes is None or self.stripes.shape != (h, w):
            yy, xx = np.mgrid[0:h, 0:w]
            self.stripes = ((xx + yy) // 6) % 2 == 0
        hit = self.zebra_mask & self.stripes
        if hit.any():
            frame[hit] = (40, 40, 40)
        return frame

    # -- film: bleach bypass ----------------------------------------------------
    def on_film(self, frame, key, ctx):
        # Pointwise, so it also survives the deferred 47 MP path's LUT bake.
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        gray3 = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
        out = cv2.addWeighted(frame, 0.35, gray3, 0.65, 0)
        # Contrast: stretch around mid-grey.
        out = cv2.convertScaleAbs(out, alpha=1.25, beta=-28)
        return out

    # -- grid: crosshair -----------------------------------------------------------
    def on_grid(self, frame, key, ctx):
        h, w = frame.shape[:2]
        cx, cy = w // 2, h // 2
        col = (255, 255, 255)
        t = max(1, min(w, h) // 400)
        cv2.line(frame, (cx - w // 10, cy), (cx + w // 10, cy), col, t, cv2.LINE_AA)
        cv2.line(frame, (cx, cy - h // 10), (cx, cy + h // 10), col, t, cv2.LINE_AA)
        cv2.circle(frame, (cx, cy), min(w, h) // 12, col, t, cv2.LINE_AA)

    # -- shooting mode: bracket ---------------------------------------------------
    def on_shutter(self, key):
        if self.bracket:
            self._bracket_finish("stopped")
            return True
        st = self.api.camera.state()
        idx, steps = st.get("ev_idx"), st.get("ev_steps") or 0
        if idx is None or steps < 3:
            self.api.toast("Bracket: no EV table", 2.0)
            return False            # fall through to a normal still
        span = int(self.api.settings.get("bracket_steps") or 2)
        plan = [max(0, idx - span), idx, min(steps - 1, idx + span)]
        self.bracket = {"plan": plan, "restore": idx, "next_at": 0.0, "taken": 0}
        self.api.toast("Bracket: 3 frames", 1.5)
        return True

    def on_tick(self, now):
        b = self.bracket
        if not b or now < b["next_at"]:
            return
        if not b["plan"]:
            self._bracket_finish("done")
            return
        ev = b["plan"].pop(0)
        ok, reason = self.api.camera.set(exp_comp_idx=ev)
        if ok:
            ok, reason = self.api.camera.capture()
        if not ok:
            self.api.log(f"bracket frame refused: {reason}")
            self._bracket_finish("refused")
            return
        b["taken"] += 1
        b["next_at"] = now + float(self.api.settings.get("bracket_gap_s") or 1.5)

    def _bracket_finish(self, why):
        b, self.bracket = self.bracket, None
        if b is not None:
            self.api.camera.set(exp_comp_idx=b["restore"])
            self.api.log(f"bracket {why} after {b['taken']} frame(s)")
            self.api.toast(f"Bracket {why} ({b['taken']})", 1.5)


def setup(api):
    return MenuPack(api)
