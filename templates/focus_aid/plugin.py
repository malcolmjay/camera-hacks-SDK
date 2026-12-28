"""Focus aid: a mode in the camera's focus menu that paints the sharpest edges.

Start here for anything that analyses the preview. Shows: a focus menu
entry and on_focus, doing the analysis only on compute frames at reduced
size, and painting the cached result every frame.
"""
import cv2
import numpy as np

PLUGIN = {
    "id": "focus_aid",
    "name": "Edge glow",
    "version": "1.0",
    "api": 2,
    "description": "A focus mode that paints the sharpest edges in yellow.",
    "frame_skip": 2,
    "menus": [{"menu": "focus", "key": "edges", "label": "Edge glow", "osd": "EDGES"}],
    "settings": [
        {"key": "sensitivity", "type": "int", "default": 60, "min": 10, "max": 100,
         "unit": "%", "label": "Sensitivity"},
    ],
}

_COLOUR = (0, 230, 255)            # BGR


class FocusAid:
    def __init__(self, api):
        self.api = api
        self.mask = None           # uint8 0/255 at display size, from the last compute frame
        self.colour = None         # a frame-sized plane of the paint colour, built once

    def on_focus(self, frame, ctx):
        h, w = frame.shape[:2]
        if ctx.get("compute") or self.mask is None or self.mask.shape != (h, w):
            small = cv2.resize(frame, (w // 2, h // 2), interpolation=cv2.INTER_LINEAR)
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            edges = cv2.convertScaleAbs(cv2.Laplacian(gray, cv2.CV_16S, ksize=3))
            level = int(self.api.settings.get("sensitivity") or 60)
            _, m = cv2.threshold(edges, 255 - 2 * level, 255, cv2.THRESH_BINARY)
            self.mask = cv2.resize(m, (w, h), interpolation=cv2.INTER_NEAREST)
        if self.colour is None or self.colour.shape != frame.shape:
            self.colour = np.empty_like(frame)
            self.colour[:] = _COLOUR
        # One masked copy, in place: ~50x cheaper than frame[mask > 0] = colour,
        # whose cost grows with how much of the picture is in focus.
        cv2.copyTo(self.colour, self.mask, frame)
        return None                # drawn in place

    def on_menu(self, menu, key, active):
        if not active:
            self.mask = None       # forget the last picture when the mode is left
            self.colour = None


def setup(api):
    return FocusAid(api)
