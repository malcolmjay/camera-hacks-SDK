"""Events: react to saved photos and to a hardware button, writing a log.

Start here for anything that follows what the camera does. Shows: on_event
for file_saved and hardware_button, handing work from other threads to the
main loop through a lock, writing only inside api.data_dir, and a web
endpoint serving the log as text.
"""
import threading
import time

PLUGIN = {
    "id": "events",
    "name": "Field notes",
    "version": "1.0",
    "api": 1,
    "description": "Logs each saved photo; a camera button set to run a plugin adds a marker.",
    "tick_interval": 1.0,
}


class Events:
    def __init__(self, api):
        self.api = api
        self.lock = threading.Lock()
        self.pending = []          # lines waiting for on_tick to write
        self.count = 0

    def on_event(self, name, data):
        # Runs on the save worker or the button thread: only queue the work.
        if name == "file_saved" and data.get("kind") == "jpg":
            line = "%s photo %s" % (time.strftime("%H:%M:%S"), data.get("path"))
        elif name == "hardware_button" and data.get("action") == "plugin":
            line = "%s MARK %s (%s)" % (time.strftime("%H:%M:%S"), data.get("label"), data.get("gesture"))
        else:
            return                 # ignore anything else, including names added later
        with self.lock:
            if len(self.pending) < 200:        # bounded
                self.pending.append(line)

    def on_tick(self, now):
        with self.lock:
            lines, self.pending = self.pending, []
        if not lines:
            return
        self.count += len(lines)
        try:
            with open(self.api.data_dir / "notes.txt", "a", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
        except OSError as exc:
            self.api.log("could not write notes:", exc)

    def web_get(self, path, query):
        if path == "notes.txt":
            try:
                text = (self.api.data_dir / "notes.txt").read_text(encoding="utf-8")
            except OSError:
                text = ""
            return 200, text, "text/plain; charset=utf-8"
        return {"ok": True, "lines": self.count}


def setup(api):
    return Events(api)
