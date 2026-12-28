"""Overlay: a guide drawn over the preview, a readout, settings and a toggle chip.

Start here for anything that draws on the screen. Shows: drawing on the
preview (on_preview) and on the screen (on_canvas), the rotated text
helpers, a tap target registered every frame, settings the photographer
changes on the camera's Plugins page, and caching work on compute frames.
"""

PLUGIN = {
    "id": "overlay",
    "name": "Level line",
    "version": "1.0",
    "api": 1,
    "description": "A horizon guide across the preview, toggled from a chip in the bottom bar.",
    "frame_skip": 2,
    "settings": [
        {"key": "height_pct", "type": "int", "default": 50, "min": 10, "max": 90,
         "unit": "%", "label": "Height of the line"},
        {"key": "thick", "type": "int", "default": 1, "min": 1, "max": 4,
         "label": "Thickness"},
        {"key": "show_label", "type": "bool", "default": True, "label": "Show the label"},
    ],
}


class Overlay:
    def __init__(self, api):
        self.api = api
        self.on = True
        self.row = None          # cached on compute frames, drawn every frame

    def on_preview(self, frame, ctx):
        # Runs every frame on the main loop: keep it cheap.  The expensive part
        # (here only reading settings) runs when ctx["compute"] is true.
        if not self.on:
            return None
        h, w = frame.shape[:2]
        if ctx.get("compute") or self.row is None:
            pct = int(self.api.settings.get("height_pct") or 50)
            self.row = (int(h * pct / 100), int(self.api.settings.get("thick") or 1))
        y, t = self.row
        frame[max(0, y - t // 2):min(h, y + (t + 1) // 2), :] = (255, 255, 255)
        return None              # drawn in place

    def on_canvas(self, canvas, ctx):
        ui = self.api.ui
        # A chip in the bottom bar, left of centre as the photographer sees it.
        # Register it EVERY frame: a tap target you stop drawing stops answering.
        ui.chip(canvas, ui.width // 2 + 150, ui.height - ui.bar_h + 13,
                "LEVEL", w=84, h=38, rect_id="toggle", active=self.on)
        if self.on and self.api.settings.get("show_label"):
            w, h = ui.measure("LEVEL", 16)
            # The screen's corners hold the camera's button rails: take x from a
            # 100 px margin (beside the rail) and y from the default (the top edge).
            x, _ = ui.anchor("top-left", w, h, margin=100)
            _, y = ui.anchor("top-left", w, h)
            ui.label(canvas, "LEVEL", x, y, 16, color=ui.colors["accent"])

    def on_tap(self, rect_id, x, y):
        # The touch thread: only change state here.
        if rect_id == "toggle":
            self.on = not self.on


def setup(api):
    return Overlay(api)
