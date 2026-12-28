"""Capture log — one CSV line per saved file, with the camera state at save.

Demonstrates on_event (``file_saved`` arrives from the save-worker thread,
so the handler only appends to a file it owns), api.data_dir (a folder under
the plugin's own directory that survives reloads), and a web endpoint that
serves the log as text:

    GET /api/plugin/capture_log/           -> the CSV
    GET /api/plugin/capture_log/?tail=20   -> the last 20 lines
"""
import threading
import time

PLUGIN = {
    "id": "capture_log",
    "name": "Capture log",
    "version": "1.0",
    "api": 1,
    "description": "Appends shutter, ISO, EV, film and sensor mode to a CSV for every saved file.",
    "settings": [
        {"key": "kinds", "type": "choice", "default": "jpg",
         "label": "Log which files",
         "options": [("jpg", "JPG only"), ("dng", "DNG only"), ("all", "Every file")]},
    ],
}

COLUMNS = ["time", "file", "kind", "shutter", "iso", "ev", "film", "aspect",
           "sensor_mode", "exposure_us", "analogue_gain", "lux", "battery_pct"]


class CaptureLog:
    def __init__(self, api):
        self.api = api
        self.lock = threading.Lock()
        self.path = api.data_dir / "captures.csv"

    def on_start(self):
        if not self.path.exists():
            self.path.write_text(",".join(COLUMNS) + "\n")

    def on_event(self, name, data):
        if name != "file_saved":
            return
        want = self.api.settings.get("kinds")
        if want != "all" and data.get("kind") != want:
            return
        st = self.api.camera.state()
        row = [time.strftime("%Y-%m-%d %H:%M:%S"), data.get("path", ""), data.get("kind", "")]
        for key in COLUMNS[3:]:
            val = st.get(key)
            row.append("" if val is None else str(val).replace(",", ";"))
        with self.lock:
            with open(self.path, "a") as fh:
                fh.write(",".join(row) + "\n")

    def web_get(self, path, query):
        try:
            text = self.path.read_text()
        except OSError:
            text = ",".join(COLUMNS) + "\n"
        tail = query.get("tail")
        if tail:
            try:
                n = max(1, int(tail))
                lines = text.splitlines()
                text = "\n".join(lines[:1] + lines[1:][-n:]) + "\n"
            except ValueError:
                pass
        return 200, text, "text/csv; charset=utf-8"


def setup(api):
    return CaptureLog(api)
