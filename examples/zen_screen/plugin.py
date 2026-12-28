"""Zen screen — a plugin that takes the whole screen (API level 3).

With ``"screen": True`` the camera draws the preview and nothing else:
no rails, no HUD, no histogram, no battery.  Every tap that no plugin rect
claims arrives as on_tap("screen", x, y).  This one draws a single
readout in the bottom bar and treats a tap anywhere on the preview as the
shutter — the simplest possible camera.  Gestures (swipes, the shutter
hold), the modals and the disk / battery warnings keep working.
"""

PLUGIN = {
    "id": "zen_screen",
    "name": "Zen screen",
    "version": "1.0",
    "api": 3,
    "description": "Takes the screen: preview, one readout, tap anywhere to shoot.",
    "ui": {"screen": True},
    "settings": [
        {"key": "tap_shoots", "type": "bool", "default": True,
         "label": "Tap to shoot", "help": "A tap on the preview takes a picture."},
    ],
}


class Zen:
    def __init__(self, api):
        self.api = api
        self.flash_until = 0.0

    def on_tap(self, rect_id, x, y):
        if rect_id == "screen" and self.api.settings.get("tap_shoots"):
            ok, reason = self.api.camera.shutter()
            if not ok:
                self.api.toast(reason, 2.0)

    def on_canvas(self, canvas, ctx):
        hud = self.api.ui.hud()
        c = self.api.ui.colors
        st = self.api.camera.state()
        segs = [{"text": str(hud.get("shutter") or st.get("shutter") or "--"), "color": c["text"]},
                {"text": "   ", "color": c["text"]},
                {"text": "ISO " + str(hud.get("iso") or st.get("iso") or "--"), "color": c["accent"]}]
        batt = self.api.battery_pct()
        if batt is not None:
            segs.append({"text": f"   {batt:.0f}%", "font_scale": 1.0, "color": c["dim"]})
        # Centred in the bottom bar (canvas rows height-bar_h .. height).
        w, h = self.api.ui.readout(canvas, segs, 0, 0, scale=1.0, plate=False, draw=False)
        x = (self.api.ui.width - w) // 2
        y = self.api.ui.height - self.api.ui.bar_h + (self.api.ui.bar_h - h) // 2
        self.api.ui.readout(canvas, segs, x, y, scale=1.0, plate=False)


def setup(api):
    return Zen(api)
