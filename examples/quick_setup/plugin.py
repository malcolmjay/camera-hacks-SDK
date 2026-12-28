"""Quick setup: the camera's settings and saved presets one tap away, and a
running note of the last photo (API level 5).

A SET button opens a popup with the photographer's own presets, white
balance, dynamic range and self-timer, each showing what is in force.  Shows:

    * api.camera.presets() / apply_preset(): a preset is accepted now and in
      force a moment later, so the news comes from the preset_applied event
    * api.camera.options() / set(): choices are read when the popup opens and
      set by the values the camera lists, and every refusal is said out loud
    * photo_taken and sleep instead of polling api.camera.state()
"""

PLUGIN = {
    "id": "quick_setup",
    "name": "Quick setup",
    "version": "1.0",
    "api": 5,
    "description": "A SET button with your presets, white balance, dynamic range and self-timer.",
    # A column holds five buttons, so SET takes the place of Flip (which stays
    # on the web page).
    "ui": {
        "hide": ["flip"],
        "buttons": [{"id": "set", "label": "Quick setup", "glyph": "SET",
                     "accent": "creative", "column": "left"}],
    },
    "settings": [
        {"key": "show_last", "type": "bool", "default": True, "label": "Show the last photo's name"},
    ],
}

# Popup section: (chip prefix, header, options() table, set() keyword, columns)
SECTIONS = (
    ("wb", "White balance", "wb", "wb_key", 4),
    ("dr", "Dynamic range", "dynamic_range", "dynamic_range_key", 3),
    ("st", "Self-timer", "self_timer", "self_timer_key", 3),
)


class QuickSetup:
    def __init__(self, api):
        self.api = api
        self.last = ""

    def on_tap(self, rect_id, x, y):
        if rect_id == "set":
            self.open_popup()
            return
        prefix, _, value = rect_id.partition(":")
        if prefix == "preset":
            ok, reason = self.api.camera.apply_preset(value)
        else:
            keyword = next((s[3] for s in SECTIONS if s[0] == prefix), None)
            if keyword is None:
                return
            ok, reason = self.api.camera.set(**{keyword: value})
        if not ok:
            self.api.toast(reason)

    def open_popup(self):
        cam = self.api.camera
        state, options = cam.state(), cam.options()
        sections = []
        presets = cam.presets()
        if presets:
            sections.append({"header": "Presets", "cols": 3, "chips": [
                {"id": "preset:" + p["name"], "label": p["name"][:18],
                 "active": p["active"] and not p["changed"]} for p in presets]})
        for prefix, header, table, keyword, cols in SECTIONS:
            chips = [{"id": f"{prefix}:{o['key']}", "label": o["label"],
                      "active": state.get(keyword) == o["key"]} for o in options[table]]
            if chips:                       # empty on a sensor it does not apply to
                sections.append({"header": header, "cols": cols, "chips": chips})
        ok, reason = self.api.ui.popup(sections, anchor="set")
        if not ok:
            self.api.toast(reason)

    def on_event(self, name, data):
        if name == "photo_taken":
            self.last = data["name"]
        elif name == "sleep":
            self.last = ""                  # a fresh start after a rest
        elif name == "preset_applied" and not data["ok"]:
            self.api.log(f"preset {data['name']} was not applied: {data['reason']}")

    def on_canvas(self, canvas, ctx):
        if not self.last or not self.api.settings.get("show_last"):
            return
        ui = self.api.ui
        w, h = ui.measure(self.last, 15)
        x = ui.anchor("top-left", w, h, margin=100)[0]
        y = ui.anchor("top-left", w, h)[1]
        ui.label(canvas, self.last, x, y, size=15)


def setup(api):
    return QuickSetup(api)
