"""Look: a film look and a composition grid in the camera's own menus.

Start here for a colour or tone look, or a grid. Shows: menu entries
(PLUGIN["menus"]), on_film as a pure per-frame transform that also runs on
every saved JPG at full size on another thread, and on_grid.
"""
import cv2
import numpy as np

PLUGIN = {
    "id": "look",
    "name": "Warm fade",
    "version": "1.0",
    "api": 2,
    "description": "Adds a Warm fade film look and a Centre dot grid to the camera's menus.",
    "menus": [
        {"menu": "film", "key": "warm", "label": "Warm fade", "short": "Warm"},
        {"menu": "grid", "key": "dot", "label": "Centre dot"},
    ],
}

# Built once at import: a 256-entry lookup table per channel (B, G, R).
_X = np.arange(256, dtype=np.float32)
_LUT = np.stack([
    np.clip(_X * 0.90 + 18, 0, 255),      # blue: shadows lifted, top cut
    np.clip(_X * 0.96 + 10, 0, 255),
    np.clip(_X * 1.02 + 8, 0, 255),       # red a touch stronger
], axis=1).astype(np.uint8).reshape(256, 1, 3)


class Look:
    def __init__(self, api):
        self.api = api

    def on_film(self, frame, key, ctx):
        # A PURE transform: the same call develops the preview (main loop,
        # display size) and every saved JPG (save worker, full size, where
        # ctx["save"] is True).  Keep no state between calls; return a frame
        # of the same shape and dtype.
        return cv2.LUT(frame, _LUT)

    def on_grid(self, frame, key, ctx):
        h, w = frame.shape[:2]
        cv2.circle(frame, (w // 2, h // 2), max(2, min(w, h) // 120),
                   (255, 255, 255), -1, cv2.LINE_AA)


def setup(api):
    return Look(api)
