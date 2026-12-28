"""Timer: photos on a schedule, without ever blocking, with a web endpoint.

Start here for anything that acts over time. Shows: a state machine in
on_tick (a wait is a timestamp, never a sleep), pacing captures so the
camera is never outrun, checking every (ok, reason), and GET/POST endpoints
at /api/plugin/<id>/... for a phone or a script.
"""
import time

PLUGIN = {
    "id": "timer",
    "name": "Shot clock",
    "version": "1.0",
    "api": 4,
    "description": "A photo every N seconds, started from a chip or the web.",
    "tick_interval": 0.25,
    "settings": [
        {"key": "every_s", "type": "float", "default": 5.0, "min": 1.0,
         "max": 3600.0, "step": 0.5, "unit": "s", "label": "Seconds between photos"},
        {"key": "count", "type": "int", "default": 10, "min": 0, "max": 5000,
         "label": "Photos (0 = until stopped)"},
    ],
}


class Timer:
    def __init__(self, api):
        self.api = api
        self.running = False
        self.next_at = 0.0
        self.taken = 0

    def start(self):
        self.taken = 0
        self.next_at = time.monotonic()
        self.running = True

    def stop(self):
        self.running = False

    def on_stop(self):
        self.running = False

    def on_tick(self, now):
        if not self.running or now < self.next_at:
            return
        st = self.api.camera.state()
        # Never outrun the camera: wait while a shot or its save is in flight.
        busy = st.get("capture_pending") or st.get("capture_busy")
        if busy or (st.get("saves_pending") or 0) > 2:
            self.next_at = now + 0.5
            return
        ok, reason = self.api.camera.shutter()
        if not ok:
            self.api.log("shutter refused:", reason)
            self.next_at = now + 1.0          # retry later, never in a loop
            return
        self.taken += 1
        self.next_at = now + float(self.api.settings.get("every_s") or 5.0)
        target = int(self.api.settings.get("count") or 0)
        if target and self.taken >= target:
            self.running = False
            self.api.toast("Shot clock done: %d photos" % self.taken, 2.0)

    def on_canvas(self, canvas, ctx):
        ui = self.api.ui
        ui.chip(canvas, ui.width // 2 - 108, ui.height - ui.bar_h + 13,
                "CLK %d" % self.taken if self.running else "CLK",
                w=84, h=38, rect_id="toggle", active=self.running)

    def on_tap(self, rect_id, x, y):
        if rect_id == "toggle":
            self.stop() if self.running else self.start()

    # GET /api/plugin/<id>/          -> status
    # POST /api/plugin/<id>/start    -> start; /stop -> stop
    def web_get(self, path, query):
        return {"ok": True, "running": self.running, "taken": self.taken}

    def web_post(self, path, payload):
        if path == "start":
            self.start()
        elif path == "stop":
            self.stop()
        else:
            return 404, {"ok": False, "reason": "use start or stop"}
        return {"ok": True, "running": self.running}


def setup(api):
    return Timer(api)
