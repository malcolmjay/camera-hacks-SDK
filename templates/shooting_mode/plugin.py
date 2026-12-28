"""Shooting mode: one shutter press takes an exposure bracket.

Start here for anything that owns the shutter. Shows: a shooting-mode
menu entry and on_shutter, a capture sequence run from on_tick with
api.camera.capture() (never shutter(), which would re-enter the mode),
pacing on capture_pending / saves_pending, and the restore ledger: the
exposure compensation is put back only if the camera still holds the value
the plugin set, so the photographer's own later change is never undone.
"""

PLUGIN = {
    "id": "shooting_mode",
    "name": "Bracket",
    "version": "1.0",
    "api": 4,
    "description": "A shooting mode: one press takes three photos, under, as set and over.",
    "tick_interval": 0.1,
    "menus": [{"menu": "multishot", "key": "bracket3", "label": "Bracket x3",
               "osd": "BRACKET", "group": "Capture"}],
    "settings": [
        {"key": "stops", "type": "float", "default": 1.0, "min": 0.5, "max": 2.0,
         "step": 0.5, "unit": "EV", "label": "Stops between photos"},
    ],
}


class Bracket:
    def __init__(self, api):
        self.api = api
        self.queue = []            # EV indices still to shoot (main loop owns it)
        self.request = None        # set by on_shutter, picked up by on_tick
        self.before = None         # ev_idx before the sequence
        self.applied = None        # ev_idx this plugin set last
        self.wait_until = 0.0
        self.shot_out = False      # a capture was asked for and is not yet taken

    # -- the shutter's thread: record the request only -----------------------
    def on_shutter(self, key):
        if not self.queue:
            self.request = True
        return True                # handled: the camera takes no normal still

    # -- the main loop ----------------------------------------------------------
    def on_tick(self, now):
        if self.request:
            self.request = None
            self.begin()
        if not self.queue or now < self.wait_until:
            return
        st = self.api.camera.state()
        if st.get("capture_pending") or st.get("capture_busy") or (st.get("saves_pending") or 0) > 2:
            return
        if self.shot_out:          # the last photo has been taken
            self.shot_out = False
            self.queue.pop(0)
            if not self.queue:
                self.finish("Bracket done")
                return
        target = self.queue[0]
        if st.get("ev_idx") != target:
            ok, reason = self.api.camera.set(exp_comp_idx=target)
            if not ok:
                self.finish("Bracket stopped: %s" % reason)
                return
            self.applied = target
            self.wait_until = now + 0.3          # let the exposure settle
            return
        ok, reason = self.api.camera.capture()
        if not ok:
            self.finish("Bracket stopped: %s" % reason)
            return
        self.shot_out = True
        self.wait_until = now + 0.2

    def begin(self):
        st = self.api.camera.state()
        evs = self.api.camera.options().get("ev", [])
        cur = st.get("ev_idx")
        if cur is None or not evs:
            self.api.toast("Bracket needs exposure compensation", 2.0)
            return
        step = float(self.api.settings.get("stops") or 1.0)
        base = evs[cur]["value"]

        def nearest(value):
            return min(evs, key=lambda e: abs(e["value"] - value))["idx"]
        self.before = cur
        self.queue = [nearest(base - step), cur, nearest(base + step)]

    def finish(self, message):
        self.queue = []
        self.shot_out = False
        self.restore()
        self.api.toast(message, 1.5)

    def restore(self):
        """Put the exposure back only if it still holds what this plugin set."""
        if self.before is not None and self.applied is not None:
            if self.api.camera.state().get("ev_idx") == self.applied:
                self.api.camera.set(exp_comp_idx=self.before)
        self.before = self.applied = None

    def on_menu(self, menu, key, active):
        if not active and self.queue:            # the mode was left mid-sequence
            self.finish("Bracket cancelled")

    def on_stop(self):
        self.queue = []
        self.restore()


def setup(api):
    return Bracket(api)
