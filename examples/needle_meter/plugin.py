"""Needle meter: a swinging light meter, as on an old camera.

Shows two things a layout can do that the ready-made chips and labels cannot:

- ``api.ui.art``: any OpenCV drawing.  The dial's face, scale and needle are
  ordinary cv2 calls on a transparent picture that is the right way up; the
  camera turns it for the panel, blends it and keeps it.  The ``key`` says
  when to paint again: the face once, the needle once per angle.
- ``ui.gestures``: what the photographer's own gestures do while this is on.
  Swipe up and down change the brightness, a double tap hides the meter.
"""
import math

import cv2

PLUGIN = {
    "id": "needle_meter", "name": "Needle meter", "version": "1.0", "api": 5,
    "description": "A swinging needle shows how bright the picture is. Swipe up or down to change it, "
                   "double-tap to hide the meter.",
    "tick_interval": 0.5,
    "frame_skip": 2,
    "settings": [
        {"key": "corner", "type": "choice", "label": "Corner", "default": "bottom-left",
         "options": [["bottom-left", "Bottom left"], ["bottom-right", "Bottom right"]]},
        {"key": "look", "type": "choice", "label": "Look", "default": "glass",
         "options": [["glass", "Glass"], ["ivory", "Ivory"]]},
    ],
    "ui": {"gestures": {"swipe_up": "ev_up", "swipe_down": "ev_down", "double_tap": "plugin"}},
}

W, H = 168, 112
PIVOT, REACH = (W // 2, 100), 78
SWING = 52                                  # degrees either side of the middle
LOOKS = {                                   # face, its opacity, ink, needle (BGR)
    "glass": ((28, 26, 24), 0.62, (225, 230, 235), (60, 90, 245)),
    "ivory": ((205, 228, 240), 1.0, (45, 45, 50), (30, 40, 190)),
}


def at(stops, radius):
    """Where a value of -3..3 stops sits on the dial."""
    a = math.radians(stops / 3.0 * SWING - 90)
    return (int(round(PIVOT[0] + radius * math.cos(a))), int(round(PIVOT[1] + radius * math.sin(a))))


class NeedleMeter:
    def __init__(self, api):
        self.api = api
        self.shown = True
        self.target = self.needle = 0.0     # stops from a middle grey

    def on_gesture(self, name, data):
        if name == "double_tap":
            self.shown = not self.shown

    def on_preview(self, frame, ctx):
        if self.shown and ctx["compute"]:
            grey = float(frame[::16, ::16].mean()) / 255.0
            # Middle grey is about 0.46 on the display; 2.2 undoes its curve.
            self.target = max(-3.0, min(3.0, 2.2 * math.log2(max(grey, 0.01) / 0.46)))

    def face(self, img):
        """The part that never moves: a plate, a scale, a red end."""
        ui = self.api.ui
        plate, solid, ink, red = LOOKS[self.api.settings.get("look")]
        ui.panel(img, 0, 0, W - 1, H - 1, ui.ink(plate, solid), 12, ui.ink(ink, 0.35))
        cv2.ellipse(img, PIVOT, (REACH, REACH), -90, -SWING, SWING, ui.ink(ink), 1, cv2.LINE_AA)
        cv2.ellipse(img, PIVOT, (REACH - 4, REACH - 4), -90, SWING * 0.67, SWING, ui.ink(red), 6, cv2.LINE_AA)
        for half in range(-6, 7):
            stops = half / 2.0
            cv2.line(img, at(stops, REACH), at(stops, REACH - (6 if half % 2 else 11)), ui.ink(ink), 1, cv2.LINE_AA)
        for stops, text in ((-3, "-"), (0, "0"), (3, "+")):
            w, h = ui.measure(text, 13)
            x, y = at(stops, REACH + 11)
            ui.label(img, text, x - w // 2 - 2, y - h // 2 - 2, 13, ink, outline=False)

    def pointer(self, img):
        ui = self.api.ui
        _, _, ink, red = LOOKS[self.api.settings.get("look")]
        cv2.line(img, (PIVOT[0] + 2, PIVOT[1] + 2), at(self.step / 20.0, REACH - 14), ui.ink((0, 0, 0), 0.35), 3, cv2.LINE_AA)
        cv2.line(img, PIVOT, at(self.step / 20.0, REACH - 12), ui.ink(red), 2, cv2.LINE_AA)
        cv2.circle(img, PIVOT, 6, ui.ink(ink), -1, cv2.LINE_AA)

    def on_canvas(self, canvas, ctx):
        if not self.shown or ctx["minimal"]:
            return
        ui = self.api.ui
        self.needle += (self.target - self.needle) * min(1.0, ctx["dt"] * 6.0)     # it has weight
        self.step = int(round(self.needle * 20))
        corner, look = self.api.settings.get("corner"), self.api.settings.get("look")
        x, _ = ui.anchor(corner, W, H, margin=100)
        _, y = ui.anchor(corner, W, H)
        ui.art(canvas, x, y, W, H, self.face, key=look)
        ui.art(canvas, x, y, W, H, self.pointer, key=(look, self.step))


def setup(api):
    return NeedleMeter(api)
