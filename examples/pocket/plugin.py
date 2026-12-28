"""Pocket: the camera laid out like a phone's camera app (API level 5).

    * nothing to touch and nothing to set lies on the picture, so a viewfinder
      or a loupe can sit over it: it all happens in the slim dock beside it
    * the dock holds the battery, four quick settings, the shooting mode, the
      last photo and Controls
    * a tap on shutter speed, ISO, exposure or look turns the dock into a dial
      to slide up and down, with AUTO under it; a slide up or down on the
      setting itself moves it at once
    * Controls turns the dock into a list for the rest; only what the camera
      has a page of its own for opens on the picture (api.ui.open_menu)
    * the camera's own shutter button takes the picture, as always; a dial
      stays open meanwhile, to shoot, adjust and shoot again

How it stays inside the frame budget: whatever is slow to draw (text, icons,
a list, a dial's whole strip) is drawn in on_tick, once, and kept.
on_canvas only copies and blends finished pictures.

Everything is laid out as the PHOTOGRAPHER sees the screen, 800 x 480 with
0, 0 at their top left, and turned when it lands on the canvas.
"""
import math
import os
import threading
import time

import cv2
import numpy as np

PLUGIN = {
    "id": "pocket",
    "name": "Pocket",
    "version": "1.1.0",
    "api": 5,
    "description": "A clean screen that works like a phone: a large picture with nothing on it, and every "
                   "setting on a dial or in a list beside it.",
    "tick_interval": 0.1,
    "frame_skip": 3,
    "ui": {
        "hide": ["flip", "shutter", "multishot", "focus", "info", "aspect", "film", "wifi",
                 "charge", "iso", "hud", "status", "histogram", "battery"],
        "picture": {"size": 100, "x": 0, "y": 50},
        "gestures": {"swipe_up": "plugin", "swipe_left": "plugin", "swipe_right": "plugin"},
    },
    "settings": [
        {"key": "hand", "type": "choice", "default": "right", "label": "Controls side",
         "options": [["right", "Right"], ["left", "Left"]]},
        {"key": "accent", "type": "choice", "default": "amber", "label": "Accent colour",
         "options": [["amber", "Amber"], ["white", "White"], ["theme", "From the Theme page"]]},
        {"key": "swipe_looks", "type": "bool", "default": True, "label": "Swipe left or right for film looks",
         "help": "Off: those swipes do what you chose for them in Settings."},
        {"key": "histogram", "type": "bool", "default": False, "label": "Show the histogram"},
    ],
}
HIDDEN = PLUGIN["ui"]["hide"]

W, H, DOCK = 800, 480, 160
PIC = W - DOCK                                       # the picture's side: 640 x 480
CELL_Y, CELL_H, CELL_GAP = 48, 62, 66                # the four quick settings in the dock
MODE_Y, FOOT_Y, FOOT = 340, 382, 60                  # shooting mode; last photo and Controls
DIAL_Y, DIAL_H, STEP = 44, 328, 46                   # a dial's window, and from one value to the next
LIST_Y, LIST_H, ROW, HEADING = 44, 328, 58, 34       # a list's window, its rows
WHITE, GREY, DIM = (255, 255, 255), (170, 166, 164), (112, 108, 106)      # BGR
DOCK_BG, INK, RED = (0, 0, 0), (22, 20, 20), (64, 66, 240)
AMBER = (66, 190, 255)
FADE_S, IDLE_S = 0.14, 20.0

TITLES = {"shutter": "Shutter", "iso": "ISO", "ev": "Exposure", "look": "Look",
          "wb": "White balance", "shape": "Shape", "range": "Dynamic range", "timer": "Self-timer",
          "flicker": "Flicker-free", "filter": "Mono filter"}

# id: options() table, state() key, set() argument, the row's own key,
#     what the reset key says, whether the values are a scale
LISTS = {
    "shutter": ("shutter", "shutter_idx", "shutter_idx", "idx", "AUTO", True),
    "iso": ("iso", "iso_idx", "iso_idx", "idx", "AUTO", True),
    "ev": ("ev", "ev_idx", "exp_comp_idx", "idx", "0", True),
    "look": ("film", "film", "film_key", "key", "NONE", False),
    "wb": ("wb", "wb_key", "wb_key", "key", "AUTO", False),
    "shape": ("aspect", "aspect_idx", "aspect_idx", "idx", "FULL", False),
    "range": ("dynamic_range", "dynamic_range_key", "dynamic_range_key", "key", "", False),
    "timer": ("self_timer", "self_timer_key", "self_timer_key", "key", "", False),
    "flicker": ("antibanding", "antibanding_key", "antibanding_key", "key", "", False),
    "filter": ("mono_filter", "mono_filter_key", "mono_filter_key", "key", "NONE", False),
}
QUICK = ("shutter", "iso", "ev", "look")
MODES = {"single": "PHOTO", "double_exposure": "DOUBLE", "video_1080p": "VIDEO", "video_4k": "VIDEO 4K",
         "burst_sr": "BURST SR", "flash_sync": "FLASH SYNC"}


def flip(x, y, w, h):
    """A box as seen -> its corners on the canvas."""
    return W - x - w, H - y - h, W - x, H - y


# -- drawing on upright, see-through (BGRA, premultiplied) surfaces ----------

def over(dst, src, x, y):
    """Lay one surface on another."""
    h, w = src.shape[:2]
    x1, y1, x2, y2 = max(0, x), max(0, y), min(dst.shape[1], x + w), min(dst.shape[0], y + h)
    if x2 <= x1 or y2 <= y1:
        return
    src = src[y1 - y:y2 - y, x1 - x:x2 - x]
    keep = cv2.merge([255 - src[:, :, 3]] * dst.shape[2])
    roi = dst[y1:y2, x1:x2]
    roi[:] = cv2.add(cv2.multiply(roi, keep, scale=1 / 255.0), src[:, :, :dst.shape[2]])


def smooth(w, h, draw):
    """draw(surface, 4) at four times the size, then reduced: clean edges."""
    big = np.zeros((h * 4, w * 4, 4), np.uint8)
    draw(big, 4)
    return cv2.resize(big, (w, h), interpolation=cv2.INTER_AREA)


def tone(colour, opacity=1.0):
    return tuple(int(c * opacity) for c in colour) + (int(255 * opacity),)


def rounded(img, x, y, w, h, r, colour):
    r = min(r, w // 2, h // 2)
    cv2.rectangle(img, (x + r, y), (x + w - r - 1, y + h - 1), colour, -1)
    cv2.rectangle(img, (x, y + r), (x + w - 1, y + h - r - 1), colour, -1)
    for cx in (x + r, x + w - r - 1):
        for cy in (y + r, y + h - r - 1):
            cv2.circle(img, (cx, cy), r, colour, -1)


def plate(w, h, r, colour, opacity=1.0):
    return smooth(w, h, lambda s, k: rounded(s, 0, 0, w * k, h * k, r * k, tone(colour, opacity)))


def icon(name, size, colour):
    """Line icons on a 24 x 24 grid."""
    def draw(s, k):
        u = size * k / 24.0
        ink, t = tone(colour), max(1, int(round(1.7 * u)))

        def p(x, y):
            return int(round(x * u)), int(round(y * u))

        def line(*pts, closed=False):
            cv2.polylines(s, [np.array([p(*q) for q in pts], np.int32)], closed, ink, t, cv2.LINE_AA)

        def ring(x, y, r, width=None, a=0, b=360):
            cv2.ellipse(s, p(x, y), (int(r * u), int(r * u)), 0, a, b, ink, t if width is None else width, cv2.LINE_AA)
        if name == "controls":
            for y, x in ((7.5, 15.5), (16.5, 8.5)):
                line((3, y), (21, y))
                cv2.circle(s, p(x, y), int(3.6 * u), (0, 0, 0, 0), -1)
                ring(x, y, 3)
        elif name == "wb":
            ring(12, 12, 4)
            for i in range(8):
                c, d = math.cos(i * math.pi / 4), math.sin(i * math.pi / 4)
                line((12 + 7 * c, 12 + 7 * d), (12 + 9.6 * c, 12 + 9.6 * d))
        elif name == "shape":
            line((6.5, 2), (6.5, 17.5), (22, 17.5))
            line((2, 6.5), (17.5, 6.5), (17.5, 22))
        elif name in ("range", "filter"):
            ring(12, 12, 9)
            ring(12, 12, 9, -1, -90, 90)
        elif name == "timer":
            ring(12, 13.5, 8)
            line((12, 13.5), (12, 9))
            line((9.5, 2.5), (14.5, 2.5))
        elif name == "focus":
            for x, y, dx, dy in ((3, 3, 1, 1), (21, 3, -1, 1), (3, 21, 1, -1), (21, 21, -1, -1)):
                line((x + 5 * dx, y), (x, y), (x, y + 5 * dy))
            ring(12, 12, 2.4, -1)
        elif name == "flicker":
            line((13.5, 2.5), (5, 13.5), (11.5, 13.5), (10.5, 21.5), (19, 10.5), (12.5, 10.5), closed=True)
        elif name == "histogram":
            for x, y in ((4, 15), (9.3, 8), (14.6, 4), (20, 12)):
                line((x, 20.5), (x, y))
        elif name == "presets":
            line((6, 3), (18, 3), (18, 21), (12, 16), (6, 21), closed=True)
        elif name == "wifi":
            for r in (5, 9, 13):
                ring(12, 19, r, a=-135, b=-45)
            ring(12, 19, 1.4, -1)
        elif name == "charge":
            line((2.5, 7), (19, 7), (19, 17), (2.5, 17), closed=True)
            line((22, 10.5), (22, 13.5))
            cv2.rectangle(s, p(5.4, 9.8), p(12, 14.2), ink, -1)
        elif name == "lens":
            ring(12, 12, 9.5)
            for i in range(6):
                a, b = math.radians(i * 60), math.radians(i * 60 + 110)
                line((12 + 9.5 * math.cos(a), 12 + 9.5 * math.sin(a)), (12 + 4.4 * math.cos(b), 12 + 4.4 * math.sin(b)))
        elif name == "help":
            line((12, 21), (12, 3.5))
            line((7, 8.5), (12, 3.5), (17, 8.5))
            line((5, 21), (19, 21))
        elif name == "close":
            line((6.5, 6.5), (17.5, 17.5))
            line((17.5, 6.5), (6.5, 17.5))
        elif name == "done":
            line((4.5, 12.5), (10, 18), (19.5, 6.5))
        elif name in ("newer", "older"):
            y = 15.5 if name == "newer" else 8.5
            line((5, y), (12, 24 - y), (19, y))
        elif name == "photo":
            line((3, 5), (21, 5), (21, 19), (3, 19), closed=True)
            line((3, 16), (9, 11), (14, 15.5), (17, 13), (21, 16))
    return smooth(size, size, draw)


class Pocket:
    def __init__(self, api):
        self.api = api
        self.lock = threading.Lock()
        self.st, self.accent, self.style = {}, AMBER, None
        self.dx, self.px = PIC, 0                    # left edges of the dock and the picture
        self.standing_down = False
        self.view, self.fit = None, (100, 0)
        # What the dock shows: None (home), "dial", "list", "presets" or
        # "photos".  `ready` follows `page` once its pictures are drawn.
        self.page = self.ready = self.back = None
        self.faces, self.faces_key = {}, {}          # finished docks, turned for the canvas
        self.shown_at, self.now_shown = 0.0, None     # the fade from one page to the next
        self.old = self.fading = None
        self.quick, self.cells = {}, {}              # id: (value, caption, lit), and its picture
        self.kept, self.masks = {}, {}
        # a dial
        self.ruler, self.strip, self.rows = None, None, []
        self.pos, self.target, self.drag = 0.0, 0.0, None
        self.touched, self.refusal = 0.0, ""
        # a list
        self.lines, self.sheet, self.sheet_key = [], None, None
        self.scroll, self.speed, self.last_y = 0.0, 0.0, (0.0, 0.0)
        # photos
        self.thumb, self.thumb_no, self.grab = None, 0, False
        self.photo, self.photos, self.photo_i = None, [], 0
        self.job, self.thread, self.stopped = None, None, False
        self.hist, self.badge, self.zoom = None, None, 1.0

    # -- life ----------------------------------------------------------------
    def on_start(self):
        self.stopped = False
        self.apply_settings()
        self.refresh()
        self.ask("thumb")

    def on_stop(self):
        self.stopped = True
        thread = self.thread
        if thread is not None:
            thread.join(2.0)

    def apply_settings(self):
        get, ui = self.api.settings.get, self.api.ui
        left = get("hand") == "left"
        self.dx, self.px = (0, DOCK) if left else (PIC, 0)
        self.fit = None                              # places the picture again
        swipe = "plugin" if get("swipe_looks") else None
        ui.gestures(swipe_left=swipe, swipe_right=swipe)

    def on_event(self, name, data):
        if name == "setting_changed":
            self.apply_settings()
        elif name == "photo_taken":
            self.grab = True                         # the next frame becomes the thumbnail
        elif name == "shutter_pressed":
            if self.page == "photos":                # back to the live picture
                self.show(None)
        elif name in ("sleep", "charger_connected"):
            self.show(None)

    # -- what the camera is set to -------------------------------------------
    def refresh(self):
        st = self.st = self.api.camera.state()
        ui = self.api.ui
        colours = {"amber": AMBER, "white": WHITE}
        self.accent = colours.get(self.api.settings.get("accent"), ui.colors["accent"])
        style = (ui.theme.text_scale, ui.theme.font, self.accent)
        if style != self.style:                      # the theme changed: draw all text again
            self.style = style
            self.kept, self.faces_key, self.sheet_key, self.strip = {}, {}, None, None
        hud = ui.hud()
        s_auto, i_auto = bool(st.get("shutter_auto")), self.is_auto_iso()
        ev = st.get("ev")
        manual = not s_auto and not i_auto
        self.quick = {
            "shutter": (self.live(hud.get("shutter") or st.get("shutter")), "AUTO" if s_auto else "SHUTTER", s_auto),
            "iso": (self.live(hud.get("iso") or st.get("iso")), "AUTO ISO" if i_auto else "ISO", i_auto),
            "ev": ("M" if manual else "%+.1f" % ev if ev else "0", "MANUAL" if manual else "EXPOSURE", False),
            "look": (str(st.get("film_label") or "None"), "LOOK", False),
        }

    def paint(self, now):
        """Draw what the screen needs next.  Never called from on_canvas."""
        a = self.accent
        for name, look in self.quick.items():
            self.cells[name] = self.keep((name, look, a), lambda: self.draw_cell(*look))
        text = "%.1fx" % self.zoom if self.zoom > 1.05 else None
        self.badge = text and self.keep(("badge", text, a), lambda: self.draw_badge(text))

    @staticmethod
    def live(text):
        """The camera's own readout, without the word the caption says."""
        text = str(text or "-")
        short = text.replace("AUTO", "").replace("Auto", "").strip(" ()")
        if short.startswith("1/"):
            short = short.rstrip("s")
        return short or "Auto"

    def is_auto_iso(self):
        return "AUTO" in str(self.st.get("iso") or "").upper()

    def table(self, name):
        return self.api.camera.options().get(LISTS[name][0]) or []

    def say(self, text):
        """The camera's message, with nothing of ours in front of it."""
        if self.page == "photos":
            self.show(None)
        self.api.toast(text)

    def show(self, page):
        self.page, self.touched, self.speed = page, time.monotonic(), 0.0
        if page != "dial":
            self.ruler = None
        if page is None:
            self.back = None

    def change(self, name, row):
        ok, reason = self.api.camera.set(**{LISTS[name][2]: row[LISTS[name][3]]})
        if ok:
            self.refusal = ""
        elif reason != self.refusal:                 # said once, not on every step of a slide
            self.refusal = reason
            self.say(reason)
        self.refresh()
        return ok

    def cycle(self, name, step=1):
        rows, own = self.table(name), LISTS[name][3]
        if len(rows) > 1:
            now = next((i for i, r in enumerate(rows) if r[own] == self.st.get(LISTS[name][1])), 0)
            self.change(name, rows[(now + step) % len(rows)])

    # -- a dial --------------------------------------------------------------
    def open_dial(self, name, back=None):
        if name == "ev" and self.quick["ev"][1] == "MANUAL":
            self.say("Set shutter or ISO to AUTO")
            return
        self.show("dial")
        self.ruler, self.strip, self.back = name, None, back

    def is_reset(self, name, row):
        if name == "shutter":
            return not row["us"]
        if name == "iso":
            return row["gain"] is None
        if name == "ev":
            return abs(row["value"]) < 0.01
        if name == "shape":
            return not row["ratio"]
        return str(row["key"]) in ("none", "auto", "pan")

    def build_strip(self, name):
        """Main loop, on_tick: the whole scale as one tall picture."""
        rows = self.table(name)
        if name in ("shutter", "iso"):               # AUTO has its own key
            rows = [r for r in rows if not self.is_reset(name, r)]
        if name == "iso":
            rows = sorted(rows, key=lambda r: r["gain"])
        if not rows:
            self.show(None)
            return
        art = np.zeros(((len(rows) - 1) * STEP + DIAL_H, DOCK, 4), np.uint8)
        size = 22 if LISTS[name][5] else 17          # numbers, or names
        for i, row in enumerate(rows):
            self.text(art, str(row["label"]), DOCK // 2, DIAL_H // 2 + i * STEP, size, WHITE, centre=True, room=DOCK - 24)
        self.rows = rows
        self.pos = self.target = float(self.where(name, rows))
        self.strip = (name, cv2.rotate(art[:, :, :3].copy(), cv2.ROTATE_180))

    def where(self, name, rows):
        """Where on the scale the camera is: in AUTO, at the metered value."""
        key, st = {"shutter": "us", "iso": "gain"}.get(name), self.st
        auto = st.get("shutter_auto") if name == "shutter" else name == "iso" and self.is_auto_iso()
        if auto:
            got = st.get("exposure_us" if name == "shutter" else "analogue_gain")
            if not got or got <= 0:
                return 0
            return min(range(len(rows)), key=lambda i: abs(math.log(rows[i][key] / got)))
        own, now = LISTS[name][3], st.get(LISTS[name][1])
        return next((i for i, r in enumerate(rows) if r[own] == now), 0)

    def pick(self, i):
        name, rows = self.ruler, self.rows
        i = max(0, min(len(rows) - 1, i))
        if name and rows and rows[i][LISTS[name][3]] != self.st.get(LISTS[name][1]):
            self.change(name, rows[i])
        self.target = float(i)

    def reset(self):
        name = self.ruler
        if not name:
            return
        row = next((r for r in self.table(name) if self.is_reset(name, r)), None)
        if row is None:
            return
        if name in ("shutter", "iso") and row["idx"] == self.st.get(LISTS[name][1]):
            self.pick(self.where(name, self.rows))   # AUTO off: hold what it had chosen
        else:
            self.change(name, row)

    # -- fingers -------------------------------------------------------------
    def on_drag(self, rect_id, x, y, phase):
        x, y, now = W - x, H - y, time.monotonic()
        self.touched = now
        if phase == "start":
            self.drag = [rect_id, x, y, self.scroll if rect_id == "list" else self.pos, False]
            self.speed, self.last_y = 0.0, (y, now)
            return
        drag = self.drag
        if drag is None or drag[0] != rect_id:
            return
        dx, dy = x - drag[1], y - drag[2]
        if rect_id == "photo":
            if phase == "end":
                self.drag = None
                if abs(dx) > 50:
                    self.browse(1 if dx > 0 else -1)
                else:
                    self.show(None)
            return
        moved, drag[4] = drag[4], drag[4] or abs(dy) > 10
        if rect_id == "list":
            self.list_drag(drag, y, dy, now, phase)
        else:                                        # a dial, or a setting that turns into one
            name = rect_id[2:] if rect_id.startswith("q_") else self.ruler
            if drag[4] and not moved:                # counts from here, so nothing jumps
                drag[2], drag[3] = y, self.pos
                if self.ruler != name:
                    self.open_dial(name)
                    drag[3] = None
            elif drag[4] and self.strip is not None and self.strip[0] == name == self.ruler:
                if drag[3] is None:                  # the scale was not drawn yet
                    drag[2], drag[3] = y, self.pos
                self.pos = max(-0.3, min(len(self.rows) - 0.7, drag[3] + (drag[2] - y) / float(STEP)))
                self.pick(int(round(self.pos)))
            if phase == "end":
                self.drag = None
                if not drag[4] and rect_id == "dial":        # a tap goes to the value under it
                    self.pick(int(round(self.pos + (y - DIAL_Y - DIAL_H // 2) / float(STEP))))
                elif not drag[4]:
                    self.open_dial(name)

    def list_drag(self, drag, y, dy, now, phase):
        if drag[4]:
            self.scroll = drag[3] - dy
            before, then = self.last_y
            if now - then > 0.02:
                self.speed, self.last_y = (before - y) / (now - then), (y, now)
        if phase != "end":
            return
        self.drag = None
        if now - self.last_y[1] > 0.15:              # it had come to rest: no glide
            self.speed = 0.0
        if not drag[4]:
            at = y - LIST_Y + self.scroll
            name = next((n for n, top, tall in self.lines if n and top <= at < top + tall), None)
            if name:
                self.choose(name)

    def on_tap(self, rect_id, x, y):
        self.touched = time.monotonic()
        if rect_id == "controls":
            if self.page:
                self.show(None)
            elif not self.st.get("recording"):
                self.open_list("list")
        elif rect_id == "mode":
            self.menu("multishot")
        elif rect_id == "last":
            if self.page == "photos":
                self.show(None)
            else:
                self.photo = None
                self.show("photos")
                self.ask("photo", 0)
        elif rect_id == "reset":
            self.reset()
        elif rect_id == "done":
            self.show(self.back)                     # a dial from the list goes back to it
        elif rect_id in ("newer", "older"):
            self.browse(1 if rect_id == "older" else -1)

    def browse(self, step):
        self.ask("photo", max(0, min(len(self.photos) - 1, self.photo_i + step)), again=False)

    def on_gesture(self, name, data):
        if self.standing_down or self.page == "photos":
            return
        if name == "swipe_up":
            if not self.st.get("recording"):
                self.open_list("list")
        elif not self.st.get("recording"):
            self.cycle("look", 1 if name == "swipe_left" else -1)

    def menu(self, name):
        """One of the camera's own pages: these open on the picture."""
        self.show(None)
        ok, reason = self.api.ui.open_menu(name)
        if not ok:
            self.say(reason)

    # -- a list: Controls, or the presets ------------------------------------
    def open_list(self, page):
        self.show(page)
        self.scroll, self.sheet_key = 0.0, None

    def items(self):
        """(id, name, value, lit), only what this camera has; a heading has no id."""
        st, menus = self.st, self.api.ui.menu_names
        if self.page == "presets":
            return [("preset_" + p["name"], "PRESET", p["name"], bool(p["active"])) for p in self.api.camera.presets()]
        options = self.api.camera.options()
        out = []

        def add(name, usual):
            rows = options.get(LISTS[name][0]) or []
            if len(rows) > 1:
                now = st.get(LISTS[name][1])
                label = next((str(r["label"]) for r in rows if r[LISTS[name][3]] == now), "-")
                out.append((name, TITLES[name], label, usual is not None and str(now) != usual))
        add("wb", "auto")
        add("shape", None)
        add("range", "dr100")
        add("timer", "off")
        add("flicker", "off")
        if str(st.get("sensor_mode") or "").endswith("-monoraw"):
            add("filter", "pan")
        if self.api.camera.presets():
            out.append(("presets", "Presets", str(st.get("preset") or "Choose"), False))
        shown = bool(self.api.settings.get("histogram"))
        out.append(("histogram", "Histogram", "On" if shown else "Off", shown))
        out.append(("", "OPENS ON PICTURE", "", False))        # the camera draws these itself
        focus = str(st.get("focus_mode") or "Off").replace("Peaking Off", "Off")
        out.append(("focus", "Focus aid", focus, focus != "Off"))
        for name, title, value in (("lens", "Lens", "Aperture"), ("wifi", "Wi-Fi", "Connect"),
                                   ("charge", "Power", "Sleep, off"), ("help", "Gestures", "Show")):
            if name in menus:
                out.append((name, title, value, False))
        return out

    def choose(self, name):
        if name.startswith("preset_"):
            ok, reason = self.api.camera.apply_preset(name[7:])
            if not ok:
                self.say(reason)
        elif name in ("range", "timer", "flicker"):
            self.cycle(name)
        elif name == "histogram":
            self.api.settings.set("histogram", not self.api.settings.get("histogram"))
        elif name in LISTS:
            self.open_dial(name, back="list")
        elif name == "presets":
            self.open_list("presets")
        else:
            self.menu(name)

    def build_list(self):
        """Main loop, on_tick: every row, in one tall picture."""
        items = self.items()
        key = (tuple(items), self.accent)
        if key == self.sheet_key:
            return
        lines, y = [], 0
        for item in items:
            lines.append((item[0], y, ROW if item[0] else HEADING))
            y += lines[-1][2]
        art = np.zeros((max(LIST_H, y + 10), DOCK, 4), np.uint8)
        for item, (name, top, tall) in zip(items, lines):
            over(art, self.keep(("row", item, self.accent), lambda: self.draw_row(*item)), 0, top)
        self.lines, self.sheet, self.sheet_key = lines, cv2.rotate(art[:, :, :3].copy(), cv2.ROTATE_180), key

    def draw_row(self, name, title, value, lit):
        if not name:
            art = np.zeros((HEADING, DOCK, 4), np.uint8)
            cv2.rectangle(art, (14, 6), (DOCK - 15, 6), tone(WHITE, 0.22), -1)
            self.text(art, title, 14, 17, 11, DIM, room=DOCK - 28)
            return art
        art = np.zeros((ROW, DOCK, 4), np.uint8)
        ink = self.accent if lit else WHITE
        over(art, icon("presets" if name.startswith("preset_") else name, 26, ink), 14, 16)
        self.text(art, title, 52, 13, 12, GREY, room=DOCK - 58)
        self.text(art, value, 52, 32, 17, ink, room=DOCK - 58)
        return art

    # -- photos --------------------------------------------------------------
    def ask(self, what, i=0, again=True):
        """Read a saved photo away from the main loop; the newest wish wins."""
        if not again and i == self.photo_i:
            return
        with self.lock:
            self.job = (what, i)
            if self.thread is not None or self.stopped:
                return
            self.thread = threading.Thread(target=self.reader, name="pocket-photos", daemon=True)
            self.thread.start()

    def reader(self):
        while not self.stopped:
            with self.lock:
                job, self.job = self.job, None
                if job is None:
                    self.thread = None
                    return
            try:
                self.read(*job)
            except Exception as exc:
                self.api.log("photo not read:", exc)
                if job[0] == "photo" and self.page == "photos":
                    self.show(None)
        self.thread = None

    def read(self, what, i):
        if i == 0:
            with os.scandir(str(self.api.files.capture_dir)) as found:
                files = [(e.stat().st_mtime, e.path) for e in found if e.name.lower().endswith(".jpg")]
            self.photos = [p for _, p in sorted(files, reverse=True)[:100]]
        if not self.photos:
            if what == "photo":
                self.say("No photos yet")
            return
        i = max(0, min(len(self.photos) - 1, i))
        path = self.photos[i]
        small = what == "thumb" or os.path.getsize(path) > 9_000_000
        img = cv2.imread(path, cv2.IMREAD_REDUCED_COLOR_8 if small else cv2.IMREAD_REDUCED_COLOR_4)
        if img is None:
            raise ValueError(os.path.basename(path))
        if what == "thumb":
            self.set_thumb(img)
            return
        h, w = img.shape[:2]
        k = min(PIC / w, H / h)
        img = cv2.resize(img, (max(1, int(w * k)), max(1, int(h * k))),
                         interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR)
        page = np.zeros((H, PIC, 3), np.uint8)
        h, w = img.shape[:2]
        y, x = (H - h) // 2, (PIC - w) // 2
        page[y:y + h, x:x + w] = img
        self.photo, self.photo_i = cv2.rotate(page, cv2.ROTATE_180), i

    def set_thumb(self, img):
        """The middle of a picture (the right way up) as a rounded square."""
        h, w = img.shape[:2]
        n = min(h, w)
        img = img[(h - n) // 2:(h + n) // 2, (w - n) // 2:(w + n) // 2]
        face = cv2.resize(img, (FOOT, FOOT), interpolation=cv2.INTER_AREA)
        mask = plate(FOOT, FOOT, 16, WHITE)
        self.thumb = cv2.merge([cv2.multiply(face, mask[:, :, :3], scale=1 / 255.0), mask[:, :, 3]])
        self.thumb_no += 1

    # -- the clock: everything that is slow to draw is drawn here ------------
    def on_tick(self, now):
        self.refresh()
        st = self.st
        mode = str(st.get("shooting_mode") or "single")
        self.stand_down(mode == "long_exposure" or mode.startswith("brenizer"))
        if self.standing_down:
            return
        self.place_picture()
        if self.page and self.page != "photos" and self.drag is None and now - self.touched > IDLE_S:
            self.show(None)
        if self.ruler:
            if self.strip is None:
                self.build_strip(self.ruler)
            elif self.drag is None:
                self.target = float(self.where(self.ruler, self.rows))
        if self.page in ("list", "presets"):
            self.build_list()
        self.paint(now)
        self.build_face(mode)
        self.ready = (self.page, self.ruler)

    def stand_down(self, want):
        """Long Exposure and Brenizer lay out the whole screen themselves."""
        if want == self.standing_down:
            return
        self.standing_down = want
        self.show(None)
        if want:
            self.api.ui.show(*HIDDEN)
            self.api.ui.gestures()
        else:
            self.api.ui.reset()
            self.apply_settings()

    def place_picture(self):
        """As large as fits beside the dock, whatever its shape."""
        if self.view is None:
            return
        w, h, size = self.view
        full_w, full_h = w * 100.0 / size, h * 100.0 / size
        want = max(50, min(100, int(100 * min(PIC / full_w, H / full_h, 1.0) + 0.6)))
        got = full_w * want / 100.0
        x = int(round(100 * (self.px + (PIC - got) / 2) / max(1.0, W - got)))
        spot = (want, max(0, min(100, x)))
        if self.fit is None or max(abs(spot[0] - self.fit[0]), abs(spot[1] - self.fit[1])) > 1:
            self.fit = spot
            self.api.ui.picture(size=spot[0], x=spot[1], y=50)

    def build_face(self, mode):
        """What stands still in the dock: its head, its foot, a dial's marks."""
        st, page = self.st, self.page
        pct = st.get("battery_pct")
        pct = None if pct is None else int(round(pct))
        saving = bool(st.get("saves_pending") or st.get("capture_busy"))
        name = MODES.get(mode, mode.split(":")[-1].replace("_", " ").upper())
        recording = bool(st.get("recording"))
        timer = str(st.get("self_timer_key") or "off") != "off"
        if page == "dial":
            key = (self.ruler, self.in_reset(self.ruler), self.back, self.accent)
        else:
            count = (self.photo_i + 1, len(self.photos)) if page == "photos" else None
            key = (pct, st.get("on_charger"), name, recording, timer, saving, self.thumb_no, count, self.accent)
        if key == self.faces_key.get(page):
            return
        art = np.zeros((H, DOCK, 4), np.uint8)
        art[:] = tone(DOCK_BG)
        if page == "dial":
            self.text(art, TITLES[self.ruler], DOCK // 2, 25, 15, GREY, centre=True, room=DOCK - 20)
            over(art, plate(DOCK - 16, STEP, 14, WHITE, 0.15), 8, DIAL_Y + (DIAL_H - STEP) // 2)
            word, on = LISTS[self.ruler][4], key[1]
            if word:
                over(art, plate(FOOT, FOOT, FOOT // 2, self.accent if on else WHITE, 1.0 if on else 0.12), 14, FOOT_Y)
                self.text(art, word, 14 + FOOT // 2, FOOT_Y + FOOT // 2, 14, INK if on else WHITE, centre=True,
                          room=FOOT - 10)
            self.foot(art, "done", False)
        else:
            self.draw_battery(art, pct, timer)
            if page is None:
                name = "REC" if recording else name
                pill = min(DOCK - 24, max(84, self.api.ui.measure(name, 14)[0] + 32))
                over(art, plate(pill, 34, 17, RED if recording else WHITE, 1.0 if recording else 0.10),
                     DOCK // 2 - pill // 2, MODE_Y - 17)
                self.text(art, name, DOCK // 2, MODE_Y, 14, WHITE if recording else self.accent, centre=True,
                          room=pill - 20)
            elif page == "photos":
                n, of = count
                for word, y, more in (("newer", 66, n > 1), ("older", 256, n < of)):
                    over(art, plate(DOCK - 24, 94, 22, WHITE, 0.12 if more else 0.05), 12, y)
                    ink = WHITE if more else DIM
                    over(art, icon(word, 30, ink), DOCK // 2 - 15, y + 18)
                    self.text(art, word.capitalize(), DOCK // 2, y + 68, 14, ink, centre=True)
                if of:
                    self.text(art, "%d of %d" % count, DOCK // 2, 208, 15, GREY, centre=True, room=DOCK - 20)
            x = 14                                   # the last photo
            if self.thumb is not None:
                over(art, self.thumb, x, FOOT_Y)
            else:
                over(art, plate(FOOT, FOOT, 16, WHITE, 0.10), x, FOOT_Y)
                over(art, icon("photo", 26, DIM), x + 17, FOOT_Y + 17)
            if saving:                               # still on its way to storage
                cv2.circle(art, (x + FOOT - 3, FOOT_Y + 3), 7, tone(DOCK_BG), -1, cv2.LINE_AA)
                cv2.circle(art, (x + FOOT - 3, FOOT_Y + 3), 5, tone(self.accent), -1, cv2.LINE_AA)
            self.foot(art, "close" if page else "controls", bool(page))
        self.faces[page], self.faces_key[page] = cv2.rotate(art[:, :, :3].copy(), cv2.ROTATE_180), key

    def foot(self, art, name, lit):
        x = DOCK - 14 - FOOT
        over(art, plate(FOOT, FOOT, FOOT // 2, WHITE, 0.94 if lit else 0.12), x, FOOT_Y)
        over(art, icon(name, 28, INK if lit else WHITE), x + 16, FOOT_Y + 16)

    def draw_battery(self, art, pct, timer):
        if pct is None:
            return
        charging = self.st.get("on_charger")
        colour = RED if pct <= 15 and not charging else self.accent if charging else WHITE
        text = "%d%%" % pct
        tw = self.api.ui.measure(text, 14)[0]
        x = DOCK // 2 - (tw + 40) // 2 + (12 if timer else 0)

        def cell(s, k):
            rounded(s, 0, 0, 26 * k, 13 * k, 4 * k, tone(WHITE, 0.45))
            rounded(s, int(1.3 * k), int(1.3 * k), int(23.4 * k), int(10.4 * k), 3 * k, tone(DOCK_BG))
            level = max(3, 21 * min(100, pct) / 100.0)
            rounded(s, int(2.5 * k), int(2.5 * k), int(level * k), 8 * k, 2 * k, tone(colour))
            rounded(s, 27 * k, 4 * k, 2 * k, 5 * k, k, tone(WHITE, 0.45))
        self.text(art, text, x, 18, 14, WHITE)
        over(art, smooth(30, 13, cell), x + tw + 10, 18)
        if timer:                                    # the next press waits: say so
            over(art, icon("timer", 18, self.accent), x - 26, 15)

    # -- small drawing helpers -----------------------------------------------
    def keep(self, key, make):
        """A finished piece, drawn once."""
        hit = self.kept.get(key)
        if hit is None:
            if len(self.kept) > 120:
                self.kept.clear()
            hit = self.kept[key] = make()
        return hit

    def text(self, art, text, x, y, size, colour, centre=False, room=None):
        """Text with the top left (or the middle) of its capitals at x, y;
        smaller, then cut, when it has less room than it needs."""
        ui, text = self.api.ui, str(text)
        w = ui.measure(text, size)[0]
        while room and w > room and size > 11:
            size -= 1
            w = ui.measure(text, size)[0]
        while room and w > room and len(text) > 3:
            text = text[:-2].rstrip(". ") + "."
            w = ui.measure(text, size)[0]
        caps = ui.measure("H", size)[1]
        if centre:
            x, y = x - (w + 4) // 2, y - (caps + 4) // 2
        # ui.label places the top of the ink; line words up on their baseline.
        rise = [ui.measure("l", size)[1]] if any(c in "bdfhkl" for c in text) else []
        if any(c.isupper() or c.isdigit() for c in text):
            rise.append(caps)
        if "/" in text:
            rise.append((ui.measure("/", size)[1] + caps) // 2)
        if rise:
            y += caps - max(rise)
        ui.label(art, text, x, y, size, colour, outline=False)

    def glass(self, canvas, x, y, w, h, r):
        """What is behind, blurred and darkened, under a rounded plate."""
        x1, y1, x2, y2 = flip(x, y, w, h)
        roi = canvas[y1:y2, x1:x2]
        soft = cv2.resize(roi[::2, ::2], (w // 16, h // 8), interpolation=cv2.INTER_AREA)
        soft = cv2.resize(cv2.blur(soft, (5, 3)), (w, h), interpolation=cv2.INTER_LINEAR)
        soft = cv2.convertScaleAbs(soft, alpha=0.42, beta=16)
        mask = self.masks.get((w, h, r))
        if mask is None:
            m = cv2.merge([plate(w, h, r, WHITE)[:, :, 3]] * 3)
            mask = self.masks[(w, h, r)] = (m, 255 - m)
        for part in (slice(0, r), slice(w - r, w)):  # only the rounded ends let anything through
            roi[:, part] = cv2.add(cv2.multiply(roi[:, part], mask[1][:, part], scale=1 / 255.0),
                                   cv2.multiply(soft[:, part], mask[0][:, part], scale=1 / 255.0))
        roi[:, r:w - r] = soft[:, r:w - r]

    def put(self, canvas, x, y, art):
        h, w = art.shape[:2]
        cx, cy, _, _ = flip(x, y, w, h)
        self.api.ui.art(canvas, cx, cy, w, h, art, key=0)

    def zone(self, name, x, y, w, h, drag=False):
        self.api.ui.touch_rect(name, flip(x, y, w, h), drag=drag)

    # -- every frame: copy and blend, nothing else ---------------------------
    def on_preview(self, frame, ctx):
        if self.grab:
            self.grab = False
            self.set_thumb(cv2.rotate(frame, cv2.ROTATE_180))
        if ctx["compute"] and self.api.settings.get("histogram"):
            bins = cv2.calcHist([frame[::4, ::4]], [1], None, [64], [0, 256])
            bins = cv2.GaussianBlur(bins, (1, 5), 0).ravel()
            self.hist = np.sqrt(bins / max(1.0, float(bins.max())))

    def on_canvas(self, canvas, ctx):
        x, y, w, h = ctx["view"]
        self.view = (w, h, self.fit[0] if self.fit else 100)
        # Not ctx["minimal"]: the camera hides its buttons by itself after 30 s to
        # clear the picture.  The dock is beside it, and is the only way back.
        if ctx.get("viewfinder") or self.standing_down:
            return
        px = self.px
        x1, _, x2, _ = flip(px, 0, PIC, H)
        if self.page == "photos" and self.photo is not None:
            canvas[:, x1:x2] = self.photo
            self.zone("photo", px, 0, PIC, H, drag=True)
        else:
            if self.hist is not None and self.api.settings.get("histogram"):
                self.draw_histogram(canvas)
            self.zoom = ctx["zoom"]
            if self.badge is not None:
                self.put(canvas, px + (PIC - self.badge.shape[1]) // 2, H - 50, self.badge)
        left, right = flip(self.dx, 0, DOCK, H)[::2]
        self.draw_dock(canvas, ctx, x + w <= left + 4 or x >= right - 4)     # the picture is not in it

    def draw_dock(self, canvas, ctx, clear):
        x1, _, x2, _ = flip(self.dx, 0, DOCK, H)
        dock = canvas[:, x1:x2]
        if self.ready is None:
            dock[:] = DOCK_BG
            return
        # A long message of the camera's reaches in here from the middle of the
        # screen.  Nothing else is ever drawn on this side, so while it is there
        # what it crosses makes room for it.
        top = CELL_Y + 2 * CELL_GAP - 2
        row, said = slice(H - top - 2 * CELL_GAP, H - top), None
        if clear and dock[row, 6:-6].max() > 60:
            said = dock[row].copy()
        page, now = self.ready[0], time.monotonic()
        dock[:] = self.faces[page]
        if page == "dial":
            self.draw_dial(dock, ctx["dt"])
        elif page in ("list", "presets"):
            self.draw_list(dock, ctx["dt"])
        elif page == "photos":
            self.zone("newer", self.dx, 60, DOCK, 110)
            self.zone("older", self.dx, 246, DOCK, 110)
        else:
            for i, name in enumerate(QUICK):
                y = CELL_Y + i * CELL_GAP
                if name in self.cells:
                    self.put(canvas, self.dx + 8, y, self.cells[name])
                self.zone("q_" + name, self.dx, y - 2, DOCK, CELL_GAP, drag=True)
            self.zone("mode", self.dx + 4, MODE_Y - 26, DOCK - 8, 52)
        for name, x in (("reset" if page == "dial" else "last", self.dx),
                        ("done" if page == "dial" else "controls", self.dx + DOCK // 2)):
            self.zone(name, x, FOOT_Y - 12, DOCK // 2, H - FOOT_Y + 12)
        # From one page to the next in a short fade.
        if self.ready != self.now_shown:
            self.fading = self.old if self.now_shown is not None else None
            self.now_shown, self.shown_at = self.ready, now
        t = (now - self.shown_at) / FADE_S
        if self.fading is not None and t < 1.0:
            dock[:] = cv2.addWeighted(self.fading, 1.0 - t, dock, t, 0)
        else:
            self.fading = None
            if self.old is None:
                self.old = np.empty((H, DOCK, 3), np.uint8)
            np.copyto(self.old, dock)
        if said is not None:
            dock[row] = said

    def ramp(self, name, tall):
        """What a dial or a list is multiplied by: it fades towards its ends,
        and the value in the middle of a dial takes the accent colour."""
        key = (name, self.accent)
        got = self.masks.get(key)
        if got is None:
            y = np.arange(tall, dtype=np.float32)
            off = np.abs(y - (tall - 1) / 2.0)
            if name == "dial":
                part = np.clip(0.92 - off / (tall * 0.56), 0.0, 1.0)[:, None] * np.float32(WHITE)
                part[off < STEP / 2.0] = self.accent
            else:
                part = np.clip((tall / 2.0 - off) / 16.0, 0.0, 1.0)[:, None] * np.float32(WHITE)
            got = self.masks[key] = np.repeat(part.astype(np.uint8)[:, None, :], DOCK, 1)
        return got

    def draw_dial(self, dock, dt):
        strip = self.strip
        self.zone("dial", self.dx, DIAL_Y, DOCK, DIAL_H, drag=True)
        if strip is None:
            return
        if self.drag is None:                        # glide to rest on a value
            self.pos += (self.target - self.pos) * min(1.0, dt * 14.0)
            if abs(self.target - self.pos) < 0.01:
                self.pos = self.target
        self.window(dock, "dial", strip[1], int(round(self.pos * STEP)), DIAL_Y, DIAL_H)

    def draw_list(self, dock, dt):
        self.zone("list", self.dx, LIST_Y, DOCK, LIST_H, drag=True)
        if self.sheet is None:
            return
        most = self.sheet.shape[0] - LIST_H
        if self.drag is None:                        # it glides on, and comes back from past its ends
            self.scroll += self.speed * dt
            self.speed *= max(0.0, 1.0 - 5.0 * dt)
            rest = max(0.0, min(float(most), self.scroll))
            if rest != self.scroll:
                self.speed = 0.0
                self.scroll += (rest - self.scroll) * min(1.0, dt * 14.0)
                if abs(rest - self.scroll) < 1.0:
                    self.scroll = rest
        self.scroll = max(-40.0, min(most + 40.0, self.scroll))
        self.window(dock, "list", self.sheet, int(round(self.scroll)), LIST_Y, LIST_H)

    def window(self, dock, name, tall, at, y, h):
        """The part of a tall (turned) picture that starts `at` down, seen at y."""
        at = tall.shape[0] - h - at                  # the same place, from its turned end
        a, b = max(0, at), min(tall.shape[0], at + h)
        if b <= a:
            return
        top = H - y - h + a - at
        roi = dock[top:top + b - a]
        lit = cv2.multiply(tall[a:b], self.ramp(name, h)[a - at:b - at], scale=1 / 255.0)
        cv2.max(roi, lit, roi)

    def draw_cell(self, value, caption, lit):
        w, h = DOCK - 16, CELL_H
        art = np.zeros((h, w, 4), np.uint8)
        art[:] = tone(DOCK_BG)                       # solid: it only has to be copied
        self.text(art, value, w // 2, 24, 23, WHITE, centre=True, room=w - 20)
        self.text(art, caption, w // 2, 47, 11, self.accent if lit else GREY, centre=True, room=w - 16)
        return art

    def draw_badge(self, text):
        w = self.api.ui.measure(text, 14)[0] + 32
        art = plate(w, 34, 17, INK, 0.7)
        self.text(art, text, w // 2, 17, 14, WHITE, centre=True)
        return art

    def in_reset(self, name):
        if name == "shutter":
            return bool(self.st.get("shutter_auto"))
        if name == "iso":
            return self.is_auto_iso()
        i = int(self.target)
        return self.strip is not None and 0 <= i < len(self.rows) and self.is_reset(name, self.rows[i])

    def draw_histogram(self, canvas):
        w, h = 144, 64
        x, y = (self.px + PIC - w - 16 if self.px == 0 else self.px + 16), 16
        self.glass(canvas, x, y, w, h, 14)
        n = len(self.hist)
        xs = x + 10 + np.arange(n) * (w - 20) / (n - 1.0)
        ys = y + h - 10 - self.hist * (h - 20)
        pts = np.stack([W - 1 - np.concatenate([[xs[0]], xs, [xs[-1]]]),
                        H - 1 - np.concatenate([[y + h - 9], ys, [y + h - 9]])], 1)
        cv2.fillPoly(canvas, [np.round(pts).astype(np.int32)], (225, 225, 225), cv2.LINE_AA)


def setup(api):
    return Pocket(api)
