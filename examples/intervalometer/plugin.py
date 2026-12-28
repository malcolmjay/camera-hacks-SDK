"""Intervalometer — fires the shutter every N seconds for M frames.

Demonstrates on_tick (the main-loop timer), camera.shutter(), a bottom-bar
chip that starts/stops the run, a countdown drawn on the canvas, and a web
endpoint a phone can drive:

    GET  /api/plugin/intervalometer/            -> status JSON
    POST /api/plugin/intervalometer/start  {"interval": 5, "count": 20}
    POST /api/plugin/intervalometer/stop

(Both token-gated like every camera route: send the page's X-WLV-Token.)
"""
import time

PLUGIN = {
    "id": "intervalometer",
    "name": "Intervalometer",
    "version": "1.0",
    "api": 1,
    "description": "Time-lapse: a shot every N seconds, started from a chip or the web.",
    "tick_interval": 0.25,
    "settings": [
        {"key": "interval_s", "type": "float", "default": 5.0, "min": 1.0, "max": 3600.0,
         "step": 0.5, "unit": "s", "label": "Interval"},
        {"key": "count", "type": "int", "default": 20, "min": 0, "max": 10000,
         "label": "Frames", "help": "0 = until stopped."},
        {"key": "first_shot_now", "type": "bool", "default": True,
         "label": "Fire the first shot immediately"},
    ],
}


class Intervalometer:
    def __init__(self, api):
        self.api = api
        self.running = False
        self.next_at = 0.0
        self.taken = 0
        self.target = 0
        self.interval = 5.0

    # -- control --------------------------------------------------------
    def start(self, interval=None, count=None):
        s = self.api.settings
        self.interval = float(interval if interval is not None else s.get("interval_s"))
        self.target = int(count if count is not None else s.get("count"))
        self.taken = 0
        now = time.monotonic()
        self.next_at = now if s.get("first_shot_now") else now + self.interval
        self.running = True
        self.api.toast(f"Interval: every {self.interval:g}s", 2.0)
        self.api.log(f"start interval={self.interval} count={self.target or 'unbounded'}")

    def stop(self, why="stopped"):
        if self.running:
            self.api.log(f"{why} after {self.taken} frame(s)")
            self.api.toast(f"Interval {why} ({self.taken})", 2.0)
        self.running = False

    def status(self):
        return {"ok": True, "running": self.running, "taken": self.taken,
                "target": self.target, "interval": self.interval,
                "next_in": max(0.0, self.next_at - time.monotonic()) if self.running else None}

    # -- hooks ----------------------------------------------------------
    def on_stop(self):
        self.running = False

    def on_tick(self, now):
        if not self.running or now < self.next_at:
            return
        # Never fire into a mode that owns the shutter differently: the
        # camera's own remote-shutter path refuses those with a reason.
        ok, reason = self.api.camera.shutter()
        if ok:
            self.taken += 1
            self.next_at = now + self.interval
            if self.target and self.taken >= self.target:
                self.stop("done")
        else:
            self.api.log(f"shutter refused: {reason}")
            self.next_at = now + 1.0     # retry shortly rather than give up

    def on_canvas(self, canvas, ctx):
        ui = self.api.ui
        label = f"INT {self.taken}" if self.running else "INT"
        ui.chip(canvas, ui.width // 2 - 108, ui.height - ui.bar_h + 13, label,
                w=84, h=38, rect_id="toggle", active=self.running)
        if self.running:
            remaining = max(0.0, self.next_at - time.monotonic())
            text = f"next in {remaining:0.1f}s"
            tw, th = ui.measure(text, 16)
            x, _ = ui.anchor("top-right", tw + 12, th + 8, margin=100)   # beside the rail
            _, y = ui.anchor("top-right", tw + 12, th + 8)
            ui.panel(canvas, x, y, x + tw + 12, y + th + 8, (30, 30, 30), 6)
            ui.label(canvas, text, x + 4, y + 2, 16, ui.colors["accent"])

    def on_tap(self, rect_id, x, y):
        if rect_id == "toggle":
            if self.running:
                self.stop()
            else:
                self.start()

    def web_get(self, path, query):
        return self.status()

    def web_post(self, path, payload):
        payload = payload or {}
        if path == "start":
            self.start(payload.get("interval"), payload.get("count"))
        elif path == "stop":
            self.stop()
        else:
            return 404, {"ok": False, "reason": "use start or stop"}
        return self.status()


def setup(api):
    return Intervalometer(api)
