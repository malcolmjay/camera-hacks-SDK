"""Film roll counter: frames left on a 12, 24 or 36 exposure roll.

A small plate beside the camera's buttons counts down once per saved photo,
says when the roll is finished, and starts a new roll on a double tap.  The
count is kept in api.data_dir, so it survives switching the camera off.
"""
import json
import os
import threading
import time

PLUGIN = {
    "id": "roll_counter",
    "name": "Film roll counter",
    "version": "1.0",
    "api": 1,
    "description": "Counts down the frames left on a roll of film. Tap the counter twice for a new roll.",
    "tick_interval": 0.25,
    "frame_skip": 5,
    "settings": [
        {"key": "roll", "type": "choice", "default": "36", "label": "Roll length",
         "help": "Changing this keeps the frames you have already shot.",
         "options": [("12", "12 frames"), ("24", "24 frames"), ("36", "36 frames")]},
        {"key": "corner", "type": "choice", "default": "top-right", "label": "Corner of the screen",
         "options": [("top-left", "Top left"), ("top-right", "Top right"),
                     ("bottom-left", "Bottom left"), ("bottom-right", "Bottom right")]},
    ],
}

PHOTO_KINDS = ("jpg", "jpeg", "dng")   # not video
SECOND_TAP_S = 1.5                     # the second tap must come within this
BOUNCE_S = 0.06                        # two touches closer than this are one tap
RECENT = 32                            # photos remembered, to pair a JPG with its raw file


class RollCounter:
    def __init__(self, api):
        self.api = api
        self.lock = threading.Lock()   # events and taps arrive on other threads
        self.used = 0                  # photos taken on this roll
        self.told = False              # "roll finished" was already said
        self.recent = []               # names of the last photos counted
        self.seq = 0                   # number of the last save of the count
        self.dirty = False
        self.save_after = 0.0
        self.new_roll = False
        self.first_tap = None
        self.size = 36
        self.corner = "top-right"

    # ---- life cycle ----

    def on_start(self):
        self.read_settings()
        self.load()

    def on_stop(self):
        self.save()

    def read_settings(self):
        self.size = int(self.api.settings.get("roll") or 36)
        self.corner = self.api.settings.get("corner") or "top-right"

    # ---- the count, kept in two files written in turn, so that losing power
    # ---- half way through a write still leaves the previous count readable

    def path(self, seq):
        return self.api.data_dir / ("roll_%d.json" % (seq % 2))

    def load(self):
        best = None
        for n in (0, 1):
            try:
                d = json.loads(self.path(n).read_text(encoding="utf-8"))
                found = (int(d["seq"]), max(0, int(d["used"])), bool(d["told"]),
                         [str(s) for s in d["recent"]][-RECENT:])
            except FileNotFoundError:
                continue
            except (OSError, ValueError, KeyError, TypeError) as exc:
                self.api.log("ignoring an unreadable count:", exc)
                continue
            if best is None or found[0] > best[0]:
                best = found
        if best is not None:
            with self.lock:
                self.seq, self.used, self.told, self.recent = best

    def save(self):
        with self.lock:
            if not self.dirty:
                return True
            self.dirty = False
            seq = self.seq + 1
            data = {"seq": seq, "used": self.used, "told": self.told, "recent": list(self.recent)}
        try:
            with open(self.path(seq), "w", encoding="utf-8") as f:
                f.write(json.dumps(data))
            self.seq = seq
            return True
        except OSError as exc:
            self.api.log("could not save the count:", exc)
            with self.lock:
                self.dirty = True      # on_tick tries again later
            return False

    # ---- what happens on the camera ----

    def on_event(self, name, data):
        if name == "setting_changed":
            self.read_settings()
        elif name == "file_saved" and str(data.get("kind")).lower() in PHOTO_KINDS:
            # A photo saved as raw + JPG arrives as two files with one name.
            stem = os.path.splitext(os.path.basename(str(data.get("path"))))[0]
            with self.lock:
                if stem in self.recent:
                    return
                self.recent = (self.recent + [stem])[-RECENT:]
                self.used += 1
                self.dirty = True

    def on_tap(self, rect_id, x, y):
        if rect_id != "counter":
            return
        now = time.monotonic()
        with self.lock:
            gap = None if self.first_tap is None else now - self.first_tap
            if gap is not None and gap < BOUNCE_S:
                return
            if gap is None or gap > SECOND_TAP_S:
                self.first_tap = now
                return
            self.first_tap = None
            self.used = 0
            self.told = False
            self.new_roll = True
            self.dirty = True

    def on_tick(self, now):
        size, message = self.size, None
        with self.lock:
            if self.new_roll:
                self.new_roll = False
                message = "New roll: %d frames" % size
            if self.used >= size and not self.told:
                self.told = self.dirty = True
                message = "Roll finished"
            elif self.used < size and self.told:
                self.told = False      # a longer roll was chosen
                self.dirty = True
        if message:
            self.api.toast(message, 3.0)
        if self.dirty and now >= self.save_after:
            self.save_after = 0.0 if self.save() else now + 5.0

    # ---- drawing ----

    def on_canvas(self, canvas, ctx):
        ui, colors = self.api.ui, self.api.ui.colors
        left = max(0, self.size - self.used)
        first_tap = self.first_tap
        if first_tap is not None and time.monotonic() - first_tap <= SECOND_TAP_S:
            big, small, color = "Tap again", "for a new roll", colors["accent"]
        elif left == 0:
            big, small, color = "Roll finished", "tap twice for new", colors["danger"]
        else:
            big, small, color = str(left), "of %d left" % self.size, colors["text"]
        big_size = 34 if big.isdigit() else 20
        bw, bh = ui.measure(big, big_size)
        sw, sh = ui.measure(small, 15)
        w, h = max(96, bw + 24, sw + 24), max(64, bh + sh + 22)
        # Beside the camera's button rail (x), at the edge of the picture (y).
        x, _ = ui.anchor(self.corner, w, h, margin=100)
        _, y = ui.anchor(self.corner, w, h)
        ui.panel(canvas, x, y, x + w, y + h, (30, 30, 30), 10,
                 border=None if color == colors["text"] else color)
        # The panel is turned 180 degrees: the upper line has the larger y.
        gap = (h - bh - sh) // 3
        ui.label(canvas, small, x + (w - sw) // 2, y + gap, 15)
        ui.label(canvas, big, x + (w - bw) // 2, y + 2 * gap + sh, big_size, color=color)
        ui.touch_rect("counter", (x, y, x + w, y + h))


def setup(api):
    return RollCounter(api)
