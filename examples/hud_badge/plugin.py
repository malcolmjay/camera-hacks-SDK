"""HUD badge — the smallest useful WLV-01 plugin.

Draws a one-line readout (shutter · ISO · battery, or your own text) in a
corner of the live view, and a chip in the bottom bar that hides/shows it.
Everything it touches goes through the ``api`` object it is handed; it
imports nothing from the firmware.

Copy this folder to /home/pi/plugins/hud_badge (or upload plugin.py from the
web Plugins tab) and it appears on the next boot or after "Rescan".
"""

PLUGIN = {
    "id": "hud_badge",
    "name": "HUD badge",
    "version": "1.0",
    "api": 1,
    "description": "A one-line readout in a corner of the preview, with a chip to hide it.",
    # The camera's state is read on compute frames only (every 4th frame,
    # widened by the thermal governor); drawing from the cached line is cheap.
    "frame_skip": 4,
    "settings": [
        {"key": "text", "type": "text", "default": "",
         "label": "Custom text", "help": "Shown instead of the readout when set."},
        {"key": "corner", "type": "choice", "default": "top-left",
         "label": "Corner",
         "options": [("top-left", "Top left"), ("top-right", "Top right"),
                     ("bottom-left", "Bottom left"), ("bottom-right", "Bottom right")]},
        {"key": "show_battery", "type": "bool", "default": True, "label": "Show battery"},
        {"key": "size", "type": "int", "default": 18, "min": 12, "max": 32,
         "label": "Text size", "unit": "px"},
    ],
}


class HudBadge:
    def __init__(self, api):
        self.api = api
        self.visible = True
        self.line = ""

    def on_start(self):
        self.api.log("started")

    def on_canvas(self, canvas, ctx):
        ui = self.api.ui
        # Compute frames: refresh the text from the camera's state.  Other
        # frames: draw the cached line.  (ctx["compute"] is the host's hint.)
        if ctx.get("compute") or not self.line:
            custom = self.api.settings.get("text")
            if custom:
                self.line = custom
            else:
                st = self.api.camera.state()
                parts = [st.get("shutter") or "", st.get("iso") or ""]
                if self.api.settings.get("show_battery"):
                    pct = st.get("battery_pct")
                    if isinstance(pct, (int, float)):
                        parts.append(f"{pct:.0f}%")
                self.line = "  ·  ".join(p for p in parts if p)
        # The chip lives in the bottom bar (canvas rows H-bar_h..H) next to
        # the centre, where the firmware leaves room; tapping it toggles.
        label = "BADGE" if self.visible else "badge"
        ui.chip(canvas, ui.width // 2 + 150, ui.height - ui.bar_h + 13, label,
                w=84, h=38, rect_id="toggle", active=self.visible)
        if not self.visible or not self.line:
            return
        size = int(self.api.settings.get("size") or 18)
        tw, th = ui.measure(self.line, size)
        pad = 8
        # Beside the camera's button rail (x), at the edge of the screen (y).
        corner = self.api.settings.get("corner")
        x, _ = ui.anchor(corner, tw + 2 * pad, th + 2 * pad, margin=100)
        _, y = ui.anchor(corner, tw + 2 * pad, th + 2 * pad)
        ui.panel(canvas, x, y, x + tw + 2 * pad, y + th + 2 * pad, (30, 30, 30), 8)
        ui.label(canvas, self.line, x + pad - 2, y + pad - 2, size)

    def on_tap(self, rect_id, x, y):
        if rect_id == "toggle":
            self.visible = not self.visible
            self.api.toast("Badge on" if self.visible else "Badge off", 1.5)

    def on_event(self, name, data):
        # A settings change from the web tab: rebuild the line next frame.
        if name == "setting_changed":
            self.line = ""


def setup(api):
    return HudBadge(api)
