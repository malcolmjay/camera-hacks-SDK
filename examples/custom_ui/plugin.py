"""Custom UI — reshape the camera's own interface from a plugin (API level 3).

What it changes, all declared in PLUGIN["ui"] and editable at runtime:

    * hides the Wi-Fi, Charge and Info buttons and the histogram
    * re-orders the right rail to ISO · Film · Aspect · Pro
    * adds a "Pro" button (the camera's own button look) that opens a popup
      of the camera's own kind with two sections: the readout style and
      the accent colour
    * "Big readout" hides the HUD's SS/ISO line and the zoom/IC status
      line and draws one large readout from the same strings (api.ui.hud)

Everything a plugin leaves hidden or re-ordered comes back the moment it
is disabled; the theme accent persists like a Theme-tab edit, so this
plugin restores it on_stop.
"""
import cv2

PLUGIN = {
    "id": "custom_ui",
    "name": "Custom UI",
    "version": "1.0",
    "api": 3,
    "description": "Hides buttons, re-orders the rails, adds a Pro button with a popup and a big readout.",
    "tick_interval": 1.0,
    "ui": {
        "hide": ["wifi", "charge", "info", "histogram"],
        "right": ["iso", "film", "aspect", "pro"],
        "buttons": [
            {"id": "pro", "label": "Pro", "glyph": "PRO", "accent": "creative"},
        ],
    },
    "settings": [
        {"key": "big_readout", "type": "bool", "default": False,
         "label": "Big readout", "help": "Replace the HUD with one large shutter / ISO line."},
        {"key": "accent", "type": "choice", "default": "default",
         "options": ["default", "warm", "cool"], "label": "Exposure accent"},
    ],
}

ACCENTS = {"warm": "#eba54b", "cool": "#7fb8d8", "default": None}


class CustomUi:
    def __init__(self, api):
        self.api = api
        self.big = bool(api.settings.get("big_readout"))

    def on_start(self):
        self._apply_readout()
        self.api.ui.theme.set_accent("exposure", ACCENTS.get(self.api.settings.get("accent")))

    def on_stop(self):
        # Chrome changes drop with the plugin; the accent is the user's theme
        # and would otherwise outlive it.
        self.api.ui.theme.set_accent("exposure", None)

    # A settings write (ours from the popup, or the web tab's) arrives here.
    def on_event(self, name, data):
        if name != "setting_changed":
            return
        key, value = data.get("key"), data.get("value")
        if key == "big_readout":
            self.big = bool(value)
            self._apply_readout()
        elif key == "accent":
            self.api.ui.theme.set_accent("exposure", ACCENTS.get(value))

    def _apply_readout(self):
        if self.big:
            self.api.ui.hide("hud", "status")
        else:
            self.api.ui.show("hud", "status")

    # The Pro button opens the popup; a chip tap applies and closes it.
    def on_tap(self, rect_id, x, y):
        if rect_id == "pro":
            accent = self.api.settings.get("accent")
            self.api.ui.popup([
                {"header": "Readout", "cols": 2, "chips": [
                    {"id": "readout_std", "label": "Standard", "active": not self.big},
                    {"id": "readout_big", "label": "Big", "active": self.big}]},
                {"header": "Accent", "cols": 3, "chips": [
                    {"id": "accent_" + k, "label": k.title(), "active": accent == k}
                    for k in ("default", "warm", "cool")]},
            ], anchor="pro")
        elif rect_id in ("readout_std", "readout_big"):
            self.api.settings.set("big_readout", rect_id == "readout_big")
        elif rect_id.startswith("accent_"):
            self.api.settings.set("accent", rect_id[len("accent_"):])

    def on_canvas(self, canvas, ctx):
        if not self.big:
            return
        hud = self.api.ui.hud()
        if not hud:
            return
        c = self.api.ui.colors
        segs = [{"text": "SS ", "font_scale": 1.2, "color": c["dim"]},
                {"text": str(hud.get("shutter") or "--") + "   ", "color": c["text"]},
                {"text": "ISO ", "font_scale": 1.2, "color": c["dim"]},
                {"text": str(hud.get("iso") or "--"), "color": c["accent"]}]
        if hud.get("ev") not in (None, "0"):
            segs.append({"text": "   EV " + str(hud["ev"]), "color": c["text"]})
        # Measure first, then centre it where the HUD's own line sits (the
        # canvas top edge; the panel's rotation puts it where the user
        # expects the readout).
        w, h = self.api.ui.readout(canvas, segs, 0, 0, scale=1.25, draw=False)
        x = (self.api.ui.width - w) // 2
        self.api.ui.readout(canvas, segs, x, 12, scale=1.25)


def setup(api):
    return CustomUi(api)
