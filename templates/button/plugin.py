"""Button: your own button on the camera's rail, opening a popup of choices.

Start here for a control the photographer reaches with a thumb. Shows: a
rail button declared in PLUGIN["ui"], a popup of the camera's own kind
anchored to it, finding a setting's index by value with
api.camera.options(), and api.camera.set with its (ok, reason).
"""

PLUGIN = {
    "id": "button",
    "name": "Quick ISO",
    "version": "1.0",
    "api": 4,
    "description": "One button on the camera, three ISO choices.",
    # A column holds five buttons, so this one takes the place of Flip.
    "ui": {
        "hide": ["flip"],
        "buttons": [{"id": "qiso", "label": "Quick ISO", "glyph": "Q",
                     "accent": "exposure", "column": "left"}],
    },
}

CHOICES = ("400", "1600", "6400")


class Button:
    def __init__(self, api):
        self.api = api

    def on_tap(self, rect_id, x, y):
        if rect_id == "qiso":
            now = self.api.camera.state().get("iso") or ""
            self.api.ui.popup(
                [{"header": "ISO", "cols": 3,
                  "chips": [{"id": "iso_" + c, "label": c, "active": c == now}
                            for c in CHOICES]}],
                anchor="qiso")
        elif rect_id.startswith("iso_"):
            want = rect_id[4:]
            for opt in self.api.camera.options().get("iso", []):
                if opt.get("label") == want:
                    ok, reason = self.api.camera.set(iso_idx=opt["idx"])
                    if not ok:
                        self.api.toast(str(reason), 2.0)
                    break
            else:
                self.api.toast("ISO " + want + " is not offered in this mode", 2.0)


def setup(api):
    return Button(api)
