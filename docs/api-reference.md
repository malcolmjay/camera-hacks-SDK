# WLV-01 Plugin SDK — API reference (API level 5)

Every hook, object, method, manifest key, event, limit and HTTP route a
plugin can use. Nothing outside this document is part of the API: the
camera's process contains much more, but only what is listed here is
versioned and kept stable.

Contents: [1 How a plugin runs](#1-how-a-plugin-runs) ·
[2 The file and its manifest](#2-the-file-and-its-manifest) ·
[3 Hooks](#3-hooks) · [4 The `api` object](#4-the-api-object) ·
[5 `api.camera`](#5-apicamera) · [6 `api.ui`: drawing](#6-apiui-drawing) ·
[7 `api.ui`: the camera's interface](#7-apiui-the-cameras-interface-api-3) ·
[8 Menu entries](#8-menu-entries-api-2) · [9 HTTP](#9-http) ·
[10 Errors, budget, watchdog](#10-errors-budget-watchdog) ·
[11 The pre-import review](#11-the-pre-import-review) ·
[12 Limits and API levels](#12-limits-and-api-levels)

---

## 1. How a plugin runs

- A plugin is **one folder**, `plugins/<id>/`, holding **`plugin.py`** and
  anything it ships beside it (icons, data). On the camera that is
  `/home/pi/plugins/<id>/plugin.py`.
- It runs **inside the camera's process**, on the camera's threads, after
  the first preview frame (never on the boot path). There is no sandbox.
  The safeguards are a review of the source before it runs (§11), an error
  contract, a per-frame budget and a watchdog (§10).
- It receives **one object, `api`**, the whole supported surface. A plugin
  never imports the firmware (`import wlf8` would start a second camera).
  It may import the Python 3.11 standard library, `numpy` (1.24) and `cv2`
  (OpenCV 4.6 or 4.10). Nothing else is installed on the camera.
- `WLV_PLUGINS=0` in the camera's service environment switches every
  plugin, plugin route and plugin operation off.

### Threads

The thread a hook runs on is part of its contract.

| thread | runs | rule |
| --- | --- | --- |
| main loop | `on_tick`, `on_preview`, `on_canvas`, `on_focus`, `on_grid`, `on_film` (preview), `on_stop`, and `on_start` on enable / reload | presents frames: never block, sleep, wait, or do network or large file I/O |
| touch thread | `on_tap`, `on_drag` | set state or make one camera change; anything longer in `on_tick` |
| save worker | `on_event("file_saved")`, `on_film` (saved files) | runs while the main loop keeps presenting |
| HTTP thread | `web_get`, `web_post`, `on_event("setting_changed")` | may take a little time, no long waits |
| button thread | `on_shutter` (hardware shutter), `on_event("hardware_button")` | return quickly |
| loader thread | module import, `setup`, first `on_start` | no long work at import |

A hook running off the main loop should only record what happened (assign
an attribute, append to a list under a `threading.Lock`) and let `on_tick`
act on it. Single assignments of Python objects are safe; guard anything
compound with a lock.

### Lifecycle

1. The camera reads the file and reviews it (§11). Nothing runs yet.
2. If nothing holds it, the bytes that were reviewed are compiled and
   imported as module `wlv_plugin_<id>`.
3. `setup(api)` is called; it returns the **handler**. Hooks are looked up
   on the handler by name.
4. `on_start()` runs; the plugin's status becomes `loaded`.
5. Hooks are called until the plugin is disabled, reloaded, deleted,
   retired or the camera shuts down; then `on_stop()` runs.

Enable, disable, reload, delete and rescan are requested from the web page
and **performed by the main loop**, so a handler is never torn down under a
running hook. Reload re-imports the file in place: no camera restart.

Statuses a plugin can have on the Plugins page: `loaded`, `disabled` (the
photographer switched it off), `error` (it could not load: the reason is
shown), `retired` (the camera switched it off this session: repeated
errors or over budget), `held` (shown as **needs review**, **blocked** or
**stopped**: §10, §11).

### What happens each frame (main loop order)

1. `on_tick` for plugins whose `tick_interval` has elapsed.
2. The film look (a plugin look's `on_film`), then the focus aid (a plugin
   focus mode's `on_focus`), then the grid (`on_grid`) on the preview.
3. `on_preview` on the display-sized preview.
4. The preview is placed on the 800×480 canvas; the camera draws its HUD,
   button rails (with plugin buttons) and any open popup.
5. `on_canvas` on the canvas. Tap targets registered here are published
   with this frame.
6. The camera's modal overlays (Wi-Fi, the gesture card) paint over
   everything.

---

## 2. The file and its manifest

```python
"""One line saying what the plugin does."""

PLUGIN = {"id": "hello", "name": "Hello", "version": "1.0", "api": 1,
          "description": "Says hello in the corner."}


class Hello:
    def __init__(self, api):
        self.api = api

    def on_canvas(self, canvas, ctx):
        ui = self.api.ui
        w, h = ui.measure("Hello", 20)
        x, _ = ui.anchor("top-left", w, h, margin=100)   # beside the button rail
        _, y = ui.anchor("top-left", w, h)               # at the top edge
        ui.label(canvas, "Hello", x, y, 20)


def setup(api):
    return Hello(api)
```

`setup(api)` returns the handler; any object works. A module with hook
functions at top level and no `setup` is also accepted (the module is then
the handler).

### `PLUGIN`

A **literal dict at module level**. The camera reads it with
`ast.literal_eval` without executing the file, so no names, calls,
f-strings, comprehensions or arithmetic may appear inside it.

| key | type | default | meaning |
| --- | --- | --- | --- |
| `id` | str | required | `^[a-z][a-z0-9_]{1,31}$`. **Must equal the folder name.** |
| `name` | str | the id | shown on the Plugins page |
| `version` | str | `""` | shown on the Plugins page and the Updates page |
| `description` | str | `""` | one sentence for the photographer |
| `api` | int | see note | the API level the plugin needs (§12). A level above the camera's refuses the load |
| `tick_interval` | float | 1.0 | seconds between `on_tick` calls; minimum 0.1 |
| `frame_skip` | int | 1 | `ctx["compute"]` is true every Nth frame |
| `settings` | list | `[]` | up to 32 setting specs (below) |
| `menus` | list | `[]` | entries in the camera's own menus (§8), API 2 |
| `ui` | dict | none | changes to the camera's interface (§7), API 3 |

**Always declare `api`.** When it is missing the camera assumes its *own*
level (and its Updates page assumes 1), so an undeclared plugin is judged
differently by different cameras. `wlvsdk.py check` fails a plugin without
it, and fails one that declares a level lower than what it uses.

### Setting specs

The camera renders each setting on its Plugins page, coerces and clamps
every write against the spec (the browser's limits are a convenience), and
persists the value in `camera_settings.json` under
`plugins.<id>.settings`. A stored value that no longer fits the spec falls
back to the default.

| field | meaning |
| --- | --- |
| `key` | `^[a-z][a-z0-9_]{0,31}$`, unique in the plugin |
| `type` | `bool`, `int`, `float`, `choice` or `text` |
| `default` | the value until the photographer changes it |
| `label`, `help` | shown beside the control (label up to 80 characters) |
| `min`, `max`, `step`, `unit` | numbers only; non-finite values are refused |
| `options` | `choice` only: a list of values, `(value, label)` pairs, or `{"value", "label"}` dicts |

Text values are capped at 200 characters.

```python
"settings": [
    {"key": "every_s", "type": "float", "default": 5.0, "min": 1.0, "max": 3600.0,
     "step": 0.5, "unit": "s", "label": "Seconds between photos"},
    {"key": "count", "type": "int", "default": 20, "min": 0, "max": 10000, "label": "Photos"},
    {"key": "show", "type": "bool", "default": True, "label": "Show the readout"},
    {"key": "corner", "type": "choice", "default": "top-left", "label": "Corner",
     "options": [("top-left", "Top left"), ("top-right", "Top right")]},
    {"key": "note", "type": "text", "default": "", "label": "Caption"},
],
```

---

## 3. Hooks

All hooks are optional; implement only what you need.

### `on_start()`
After `setup`, and again after an enable or a reload. Read settings, start
threads (and remember them to stop them).

### `on_stop()`
On disable, reload, delete, retirement and shutdown. Stop every thread and
timer you started, and put back any camera setting or theme value you
changed (§5, restore rule). Keep it fast.

### `on_tick(now)`
Main loop, every `tick_interval` seconds; `now` is `time.monotonic()`. The
place for timers, state machines and anything that is not drawing. A wait is
a timestamp compared against `now`, never a sleep.

### `on_preview(frame, ctx)` → `None` or an array
Main loop, every frame. `frame` is the display-sized BGR `uint8` preview
(after the film look, the focus aid and the grid). Draw in place and return
`None`, or return an array of the **same shape and dtype** to replace it.
Anything else returned is ignored.

### `on_canvas(canvas, ctx)`
Main loop, every frame. `canvas` is the 800×480 BGR `uint8` screen after the
camera's HUD, rails and popups, before its modal overlays. Register tap
targets here (§6); they belong to this frame only.

### `on_tap(rect_id, x, y)`
Touch thread. A tap landed on something of this plugin's drawn on the last
frame: a `touch_rect` or `chip` (its `rect_id`), a rail button (its button
id), a popup chip (its chip id), or the screen (`"screen"`) when the plugin
owns it. Where your own targets overlap, the first registered wins; where two plugins overlap, the one drawn in front. Not delivered in
charge mode.

### `on_drag(rect_id, x, y, phase)` — API 5
Touch thread for `"start"` and `"end"`, main loop for `"move"`. A finger
sliding on a control registered with `touch_rect(id, rect, drag=True)`.
`phase` is `"start"` where it went down, `"move"` with its newest place (at
most once a frame, only when it moved), and `"end"` once, where it lifted.
The finger is yours until then, also outside the rect: none of it is a swipe,
a hold or a tap of the camera's, and `on_tap` is not sent for that control.
`x`, `y` are canvas coordinates and can lie outside the rect: clamp them.

### `on_gesture(name, data)` — API 5
Main loop. A gesture you bound to `"plugin"` was made (`gestures`, §7).
`name` is the gesture; `data` holds `x`, `y`, where the finger was (canvas
coordinates; `None` for `shutter_hold`). A swipe also has `from_x`, `from_y`,
where it began, and `seconds`: enough to tell a swipe at the edge from one in
the middle.

### `on_event(name, data)`
On the thread that raised the event:

| name | `data` | thread |
| --- | --- | --- |
| `file_saved` | `path`, `kind` (the extension: `jpg`, `dng`, `mp4`, …) | save worker; raised once for every finished file from every capture path. A photo saved as JPG and raw raises two, same name, either order |
| `setting_changed` | `key`, `value` | web thread, or the caller of `api.settings.set` |
| `hardware_button` | `id`, `label`, `gesture` (`press` or `hold`), `action` | button thread; a button the photographer wired and named on the camera's **Customize → Buttons** page |

**The camera's moments — API 5.** Sent only to a plugin that declares
`"api": 5` or higher. All of them arrive on the **main loop**, a fraction of
a second after the moment, so keep the answer quick, as in `on_tick`:

| name | `data` | when |
| --- | --- | --- |
| `shutter_pressed` | `mode` | the photographer pressed the shutter (on the camera, the web page or a wired button). A press is not always a photo: it also starts a recording, arms the flash or starts the self-timer. Your own `shutter()` and `capture()` do not raise it |
| `photo_taken` | `name`, `folder`, `mode` | the picture is taken and on its way to storage. `name` is the file name without its extension, the one its `file_saved` events will carry. Raised for your own captures too: **never answer it by taking another photo without a limit** |
| `mode_changed` | `mode`, `previous` | another shooting mode is in force: `single`, `double_exposure`, `brenizer_5` / `_6` / `_9`, `long_exposure`, `video_1080p`, `video_4k`, `burst_sr`, `flash_sync`, or a plugin entry's key |
| `sensor_mode_changed` | `key`, `previous` | another sensor mode is in force |
| `preset_applied` | `name`, `ok`, `reason`, `skipped` | a saved preset was applied, by anyone. `skipped` names what the camera could not set; `ok` is `False` with a `reason` when it could not be applied at all |
| `sleep`, `wake` | none | the camera went to sleep, or woke |
| `charger_connected`, `charger_disconnected` | none | external power came or went |

Moments that come and go within a fifth of a second may be missed, and a
photo that is taken can still fail to save: what counts as saved is
`file_saved`.

For `hardware_button`, act only when `data["action"] == "plugin"`: the
photographer bound that button to **Run a Studio creation or plugin**. Other
values mean the button already does something (zoom, ISO…). **Ignore event
names you do not know**: new ones may be added.

### `web_get(path, query)` / `web_post(path, payload)`
HTTP thread. Serve `GET` / `POST /api/plugin/<id>/<path>`. `query` is a dict
of first values (the token removed); `payload` is the decoded JSON body.
Return a `dict` (sent as JSON, 200), `(code, dict)`,
`(code, body_text, content_type)`, or a `str` (sent as `text/plain`, 200).
Returning `None` or raising answers 500.
The camera checks the page token before your hook runs (§9).

### `on_menu(menu, key, active)` — API 2
One of this plugin's menu entries was selected (`True`) or left (`False`).
Sent once per change, on the thread that made the selection. The leaving
edge is delivered even while the plugin is being disabled.

### `on_focus(frame, ctx)` → `None` or an array — API 2
Main loop, every frame while this plugin's **focus** entry is selected. Same
frame and slot as the built-in focus aids; `ctx["key"]` is the entry key;
`ctx["compute"]` runs on a counter of its own.

### `on_film(frame, key, ctx)` → array — API 2
Apply the look `key` and **return the frame** (same shape, `uint8`). Called
on the main loop for the preview and on the save worker for every saved JPG,
where `ctx["save"]` is `True` and the frame is full size (10.7 to 47 MP).
Must be a **pure** per-frame transform: no state between calls. Budgeted on
the preview only; a result of the wrong shape is discarded and the frame is
saved without the look.

### `on_grid(frame, key, ctx)` — API 2
Main loop. Draw the composition grid `key` in place on the preview.

### `on_shutter(key)` → bool — API 2
The shutter was pressed while this plugin's shooting mode is in force.
Return `True` when handled, `False` to let the camera take an ordinary
still. Runs on the shutter's thread (hardware button, touch or HTTP): record
the request and act in `on_tick`.

### `ctx`, the draw context

| key | meaning |
| --- | --- |
| `compute` | `True` on frames where expensive work is allowed: every `frame_skip`-th frame, fewer under the thermal governor (`shed`), half as often while the screen is dimmed |
| `view` | `(x, y, w, h)` of the preview picture on the canvas. Read it every frame: the photographer (or a plugin) can make the picture smaller and move it |
| `zoom` | zoom factor; 1.0 when not zoomed |
| `shed` | thermal load-shed level, 0–2 |
| `dimmed` | the screen is dimmed (idle) |
| `minimal`, `viewfinder` | the UI modes in force |
| `dt` | seconds since the previous frame |
| `key` | `on_focus` / `on_grid`: the entry key |
| `save` | `on_film` only: `True` when developing a saved file |

**Draw every frame, compute every Nth.** The draw hooks run every frame (the
canvas is recomposited each frame; a skipped draw flickers). Do expensive
work only when `ctx["compute"]` is true and draw from cached results
otherwise:

```python
def on_canvas(self, canvas, ctx):
    if ctx.get("compute") or self.cache is None:
        self.cache = self.expensive()        # at most every Nth frame
    self.draw(canvas, self.cache)            # every frame, cheap
```

---

## 4. The `api` object

| member | meaning |
| --- | --- |
| `api.version` | the camera's API level (int) |
| `api.id` | the plugin id |
| `api.dir` | the plugin folder (`pathlib.Path`); read-only use |
| `api.data_dir` | `<folder>/data`, created on first use. Survives reloads and plugin updates. **The only place a plugin should write.** |
| `api.log(*parts)` | one journal line, prefixed `[Plugin:<id>]` |
| `api.toast(text, seconds=3.0)` | the camera's centred toast; returns `False` when there is no screen (the SDK harness records it). Use sparingly: it covers the picture |
| `api.battery_pct()` | cached battery percentage, or `None` |
| `api.cpu_temp()` | cached CPU temperature in °C, or `None` |
| `api.settings`, `api.camera`, `api.ui`, `api.files` | below |

### `api.settings`

| call | meaning |
| --- | --- |
| `get(key, default=None)` | the current value, coerced against its spec; `default` for an undeclared key |
| `all()` → dict | every declared setting with its value |
| `set(key, value)` → `(ok, reason)` | write a setting: coerced and clamped as a web write is, persisted, and `setting_changed` raised on the plugin |

Re-read settings when you use them (or on `setting_changed`); the
photographer can change them at any time from the web page.

### `api.files`

| member | meaning |
| --- | --- |
| `pictures_dir` | the camera's on-board pictures folder |
| `capture_dir` | where captures land now (a USB drive when one is the target) |

Read-only. Writing, moving or deleting there is a blocked review finding.

---

## 5. `api.camera`

Reads a snapshot of the camera and changes it through the camera's **own
validated setters**, the same path the web remote uses, so a plugin inherits
every refusal they enforce.

### `api.camera.state()` → dict
A read-only snapshot. Any value can be `None`.

| fields | meaning |
| --- | --- |
| `shutter`, `shutter_auto`, `shutter_us` | shutter label, whether AUTO, microseconds |
| `iso`, `ev` | ISO and exposure-compensation labels |
| `film`, `film_label` | the film look's key and label |
| `aspect`, `aspect_ratio` | aspect label and numeric ratio |
| `sensor_mode`, `sensor_mode_label` | the sensor mode's key and label |
| `focus_mode`, `zoom_active` | the focus aid in force; whether the view is zoomed |
| `video_mode`, `recording`, `long_exposure`, `brenizer`, `burst_sr`, `flash_mode`, `flash_armed`, `double_exposure` | shooting-mode flags |
| `charge_mode`, `sleeping`, `dimmed`, `minimal_ui`, `viewfinder_ui`, `grip_mode` | camera and UI state |
| `usb_target`, `capture_dir`, `image_count` | storage target, capture folder, shot count |
| `battery_pct`, `cpu_temp`, `heat_shed_level` | power and thermal readings |
| `ev_idx`, `ev_steps` | position in, and size of, the exposure-compensation table |
| `focus_key`, `shooting_mode_key` | plugin menu entries in force, if any |
| `exposure_us`, `analogue_gain`, `digital_gain`, `lux`, `colour_temp` | the last frame's achieved exposure and metering |
| `shutter_idx`, `iso_idx` (API 4) | the selections as positions in `options()` |
| `capture_pending` (API 4) | a still was asked for and is not yet taken |
| `capture_busy` (API 4) | the 47 MP capture owns the camera |
| `saves_pending` (API 4) | stills still being written |

| `wb_key`, `aspect_idx`, `dynamic_range_key`, `self_timer_key`, `antibanding_key`, `mono_filter_key` (API 5) | the selections, as `set` takes them |
| `shooting_mode` (API 5) | the mode in force, as in `mode_changed` |
| `self_timer_running` (API 5) | a countdown is running |
| `on_charger` (API 5) | external power; `None` when the camera cannot tell |
| `preset` (API 5) | the preset applied last, or `None` |

### `api.camera.options()` → dict — API 4
The live option tables, so a plugin can name a **value** and find the index
`set` takes:

| key | entries | notes |
| --- | --- | --- |
| `shutter` | `{idx, label, us}` | `us` 0 is AUTO; includes the photographer's custom speeds |
| `iso` | `{idx, label, gain}` | only the ISOs the current sensor mode offers; `gain` `None` is AUTO |
| `ev` | `{idx, label, value}` | exposure compensation in stops |
| `film` | `{key, label}` | built-in looks, the photographer's LUTs, plugin looks |

| `wb` (API 5) | `{key, label}` | white balance. `custom` is listed only once the photographer has measured it on the camera; empty on a monochrome sensor |
| `aspect` (API 5) | `{idx, label, ratio}` | `ratio` 0 is Full; includes custom ratios. Only Full while the sensor is mounted sideways |
| `dynamic_range` (API 5) | `{key, label}` | DR100, DR200, DR400 |
| `self_timer` (API 5) | `{key, label, seconds}` | |
| `antibanding` (API 5) | `{key, label}` | the flicker-safe shutter: off, 50 Hz, 60 Hz |
| `sensor_mode` (API 5) | `{key, label}` | |
| `mono_filter` (API 5) | `{key, label}` | the contrast filter of the Mono Raw modes; empty on a monochrome sensor |

Call it when you need it, not per frame: the tables change with the sensor
mode, custom shutter speeds and LUT uploads, and indices move with them.

### `api.camera.meta()` → dict
A copy of the last preview frame's libcamera metadata.

### `api.camera.set(**one_change)` → `(ok, reason)`
Exactly one of `shutter_idx=`, `iso_idx=`, `exp_comp_idx=` (API 2),
`film_key=`, `film_idx=`. On success the camera re-applies its controls,
dismisses its popups and persists the change, as a tap on the camera would.
Shutter and ISO are refused during a 47 MP capture.

API 5 adds `wb_key=`, `aspect_idx=`, `dynamic_range_key=`,
`self_timer_key=`, `antibanding_key=`, `sensor_mode_key=` and
`mono_filter_key=`. Each takes a value `options()` lists **now**; anything
else is refused, and choosing what is already in force does nothing and
returns `True`. They are refused while a recording, a long exposure, a
Brenizer sequence or a 47 MP capture is under way, with the flash armed, and
in charge mode or sleep.

`sensor_mode_key=` stops and restarts the picture: `True` means the camera
has accepted it, and `sensor_mode_changed` follows when it is in force. The
camera takes one sensor mode or preset from plugins every 3 seconds, and
refuses the rest.

### `api.camera.presets()` → list — API 5
The setups the photographer saved on the camera, in their order: `{name,
summary, active, changed}`. `active` marks the one applied last, `changed`
that a setting has moved since. Plugins cannot save, rename or delete them.

### `api.camera.apply_preset(name)` → `(ok, reason)` — API 5
Apply one by name, sensor mode included. `True` means accepted;
`preset_applied` follows when it is in force. Refused during video, long
exposure, Brenizer, charge mode or sleep, with the flash armed, and while a
self-timer or a capture is running.

### `api.camera.shutter()` → `(ok, reason)`
Press the shutter as the web remote does, including any plugin shooting
mode in force. Modes that own the shutter differently (video, flash sync,
charge mode) refuse with the reason.

### `api.camera.capture()` → `(ok, reason)` — API 2
One plain still through the normal capture path, bypassing shooting-mode
routing. This is what a plugin shooting mode takes its own frames with
(`shutter()` from `on_shutter` would re-enter the mode).

### `api.camera.record_activity()`
Count as user activity: defers the idle dim and auto-sleep.

### Rules for changing the camera

- **Check every `(ok, reason)`.** Never retry in a loop: retry from
  `on_tick` after at least a second.
- **Pace captures.** Before each capture require `capture_pending` and
  `capture_busy` false and keep `saves_pending` small (≤ 2).
- **Restore what you change.** Record the value before your first `set`.
  When your work ends and in `on_stop`, put it back **only if the camera
  still holds the value you set**, so a change the photographer made in the
  meantime is kept:

```python
def restore(self):
    if self.before is not None and self.api.camera.state().get("ev_idx") == self.applied:
        self.api.camera.set(exp_comp_idx=self.before)
    self.before = self.applied = None
```

---

## 6. `api.ui`: drawing

Canvas coordinates are the panel's **rotated** frame: the panel shows the
800×480 canvas turned 180°, so the photographer's top-left is the canvas's
bottom-right, and text drawn with raw `cv2.putText` reads upside down. These
helpers rotate text and follow the photographer's theme (typeface, text
size, accent colours).

| member | meaning |
| --- | --- |
| `width`, `height` | 800, 480 |
| `bar_h` | 64: the bar at canvas rows `height - bar_h .. height` (the photographer's **top** bar) |
| `colors` | dict of BGR tuples: `text`, `dim`, `accent`, `focus`, `danger`, `inactive`, `panel` |
| `anchor(corner, w, h, margin=12)` → `(x, y)` | canvas position for a `w×h` block at a **screen** corner as the photographer sees it: `top-left`, `top-right`, `bottom-left`, `bottom-right`; kept clear of the bar, and moved along the side when a camera readout or another plugin is already there. Ask every frame |
| `measure(text, size=16)` → `(w, h)` | size of `text` in the UI typeface, after the theme's text scale |
| `label(img, text, x, y, size=16, color=None, outline=True, rotate=True)` → `(w, h)` | text in the UI typeface; `rotate=True` turns it for the panel, `outline` adds a dark edge for legibility over the picture. With `outline=False` the text covers what is behind it, so dark text on a light plate works |
| `panel(img, x1, y1, x2, y2, color=None, radius=8, border=None)` | a rounded plate, the look of the camera's chips |
| `chip(img, x, y, text, w=80, h=38, rect_id=None, active=False)` | the camera's chip; with `rect_id` it is a tap target for this frame; `active` draws it lit |
| `art(img, x, y, w, h, paint, key=None, opacity=1.0, rect_id=None, drag=False)` → rect (API 5) | a picture of your own, drawn with any OpenCV call: see *Drawing anything* below |
| `ink(color, opacity=1.0)` → `(b, g, r, a)` (API 5) | a colour for an `art` surface |
| `image(name, w=None, h=None, tint=None)` → array (API 5) | a picture file from the plugin's folder, ready for `art`; give `w` or `h` to resize it in proportion, `tint` to paint its shape in one colour. Read once and kept. `ValueError` when it is missing or not a picture |
| `touch_rect(rect_id, (x1, y1, x2, y2), drag=False)` | register a tap target for this frame; call from `on_canvas`. `drag=True` (API 5) makes it a control a finger can slide along: `on_drag` instead of `on_tap` |

### Drawing anything: `api.ui.art` — API 5

There is no fixed set of shapes. `art` gives your `paint` function an empty,
see-through picture of `w`×`h`, **the right way up**, and you draw on it with
whatever OpenCV or numpy offers: lines, arcs, polygons, splines, gradients,
blurs, warps, `cv2.putText`, a decoded PNG. The camera turns it for the panel,
blends it over the screen and keeps it.

```python
def dial(self, img):                                   # img: h x w x 4, empty
    ui = self.api.ui
    cv2.circle(img, (60, 60), 58, ui.ink((30, 30, 30), 0.6), -1, cv2.LINE_AA)
    cv2.ellipse(img, (60, 60), (50, 50), -90, 0, self.angle, ui.ink((60, 160, 255)), 4, cv2.LINE_AA)
    ui.label(img, "ISO", 42, 48, 16)                   # the camera's typeface, upright here

def on_canvas(self, canvas, ctx):
    x, _ = self.api.ui.anchor("bottom-left", 120, 120, margin=100)
    _, y = self.api.ui.anchor("bottom-left", 120, 120)
    self.api.ui.art(canvas, x, y, 120, 120, self.dial, key=self.angle, rect_id="dial")
```

- **`key` says when to paint again.** While it is the same value, `paint` does
  not run and the kept picture is blended, which is cheap. Put everything
  the drawing depends on in it: `key=(value, colour)`. With `key=None` it is
  painted every frame. Draw what never moves and what does as two `art`
  calls, and round a moving value to the steps you can see: `key=round(angle)`.
- **Colours have four numbers**, `(b, g, r, 255)`; `ink(color, opacity)` makes
  them, also half-clear ones. A colour with only three adds light to what is
  behind it instead of covering it: right for a glow, wrong for a plate.
- `label`, `panel` and `chip` work on a surface too. Do not pass them a
  `rect_id` there: tap targets are in screen coordinates, so give `art` the
  `rect_id` (and `drag=True`).
- `paint` may be a finished `uint8` array of `h`×`w`×4 instead of a function,
  such as what `image()` returns. Change one in place only together with
  its `key`.
- `opacity` (0 to 1) fades the whole picture without painting it again.
- Up to 800×800. The camera keeps your 96 latest pictures, 24 MB in all.

It works on the preview in `on_preview` as well. There, any OpenCV operation
on the frame itself is open to you too: return a frame of the same shape.
`examples/needle_meter` is a swinging light meter drawn this way.

What OpenCV cannot do here: open windows, a camera or a video of its own
(§11), and calls outside the main modules. The camera runs OpenCV 4.6 or
4.10 without the contrib extras.

**Where to put things.** The screen's corners and both side edges hold the
camera's **button rails** (72 px buttons, canvas x 24–96 and 710–782, from
y = 18 every 84 px). `anchor()` returns the screen corner itself, so a
block there covers a camera button. To sit beside a rail at the screen
edge, take x and y separately:

```python
x, _ = ui.anchor("top-left", w, h, margin=100)   # clear of the rail
_, y = ui.anchor("top-left", w, h)               # at the top edge
```

Other free places: the bar between the histogram and the battery (chips
at `x` from 290 to 640, `y = ui.height - ui.bar_h + 13`, as the templates
do), or space you free by hiding camera buttons (§7). The middle
of the picture is for composition: keep it clear.

**Overlaps.** What the camera draws itself is always in front: its menus,
buttons, exit chips, readouts and warnings. The camera puts those areas back
after your `on_canvas`, and a tap there is never yours. Every couple of
seconds it also looks for what a plugin draws over, and for two plugins
sharing a spot, and says so on the plugin's card (`overlap` in the listing)
and in the journal. Hide an element (§7) if you mean to replace it.

**Tap targets** must be registered every frame from `on_canvas`; one you
stop drawing stops answering. Make them at least 38 px (the camera's chip
height) and 64 px where there is room: they are pressed by a thumb on a
4-inch panel.

---

## 7. `api.ui`: the camera's interface (API 3)

`PLUGIN["ui"]` reshapes the interface the camera draws around the preview;
`api.ui` changes it again at runtime.

```python
"ui": {
    "hide":    ["wifi", "charge", "histogram"],      # leave these undrawn
    "right":   ["iso", "film", "aspect", "pro"],     # a rail, top to bottom
    "buttons": [{"id": "pro", "label": "Pro", "glyph": "PRO", "accent": "creative"}],
    "screen":  False,                                # True: hide everything, own the taps
    "picture": {"size": 70, "x": 0, "y": 50},        # API 5: a smaller picture, at the left
    "magnifier": {"x": 100, "y": 0},                 # API 5: the focus magnifier, top right
    "gestures": {"swipe_up": "ev_up", "double_tap": "plugin"},   # API 5
}
```

### The chrome registry

| names | what they are |
| --- | --- |
| `flip`, `shutter`, `multishot`, `focus`, `info` | the left rail's buttons, in stock order |
| `aspect`, `film`, `wifi`, `charge`, `iso` | the right rail's buttons, in stock order |
| `hud` | the shutter / ISO line at the top of the preview |
| `status` | the zoom, shot-count, EV, timer and mode line beside it |
| `histogram`, `battery` | the bar's two readouts |

"Left" and "right" are **canvas** sides: the canvas's left is the
photographer's right.

### Manifest keys

| key | meaning |
| --- | --- |
| `hide` | names from the registry. A hidden button's popup goes with it; hidden `hud` / `status` strings stay available from `api.ui.hud()` |
| `left`, `right` | a rail's order, top to bottom: chrome button names and your button ids in any mix. A rail you do not name keeps its stock order; `[]` empties it. Your buttons you do not place are appended to their column |
| `buttons` | up to 6 button specs (below) |
| `screen` | `True` takes the whole screen: every element hidden, rails empty, every preview tap no rect of yours claims arrives as `on_tap("screen", x, y)`. The preview, swipes, the shutter hold, modals and storage / battery warnings stay |
| `picture` (API 5) | size and place of the live picture. `size`: 50–100, percent of the largest it can be (default 100). `x`, `y`: 0–100, percent of the room that leaves, **as the photographer sees it**: `0, 0` is their top left, `50, 50` (the default) the middle. It stays beside a button column that has buttons in it. Display only: photos and video are the same |
| `magnifier` (API 5) | where the focus magnifier rests, `x` / `y` as above (default `0, 0`). It is shown only when the photographer has it on, moves clear of the readouts, and steps to the other side while the area being focused is under it |
| `gestures` (API 5) | what swipes, taps and holds do: see *The photographer's gestures* below |

Button spec: `id` (1–32 chars of `a-z 0-9 _`, not a chrome name; delivered
as `on_tap`'s `rect_id`), `label` (≤ 16, shown on the Plugins page), `glyph`
(≤ 3 characters drawn in the button; default the label's first three,
upper-cased), `icon` (a `.png` inside the plugin folder, tinted like a theme
icon; its alpha is the shape), `column` (`left` / `right`, default right),
`accent` (`exposure`, `creative`, `system`, `focus`, `danger`: the ring
colour when active), `active` (starts lit). A rail fits five buttons. Minimal
mode and the viewfinder UI hide the rails, yours included.

Across plugins: hidden elements are the union; a rail order is the last live
plugin's, and so are the picture, the magnifier and each gesture; buttons append in plugin order; the screen belongs to the first
plugin that asks. A disabled, retired, reloaded or deleted plugin's changes
vanish at once.

### Runtime calls: `api.ui.hide()`, `api.ui.screen()`, … (each returns `(ok, reason)`, validated as the manifest is)

| call | effect |
| --- | --- |
| `hide(*names)`, `show(*names)` | hide or show chrome elements |
| `rails(left=None, right=None)` | set a rail's order; `None` leaves it alone |
| `buttons(specs)` | replace this plugin's rail buttons |
| `button(button_id, **spec)` | add or update one |
| `remove_button(button_id)` | remove one |
| `set_active(button_id, active=True)` | light or dim a button's ring |
| `screen(on=True)` | take or hand back the screen |
| `picture(size=None, x=None, y=None)` (API 5) | size and place of the live picture; what you leave out keeps its value, and no arguments hands it back to the photographer's own setting |
| `magnifier(x=None, y=None)` (API 5) | where the focus magnifier rests; no arguments hands it back |
| `gestures(**bind)` (API 5) | bind gestures: `gestures(swipe_up="iso_up", tap=None)`; `None` hands one back to the camera, no arguments hands back all |
| `gesture_names`, `gesture_actions` (properties, API 5) | everything `gestures` takes |
| `reset()` | back to the manifest's declaration |
| `chrome` (property) | the declaration in force, in manifest form |
| `chrome_names` (property) | the registry |

### The photographer's gestures — API 5

`"gestures": {gesture: action}` changes what the camera's own gestures do
while your plugin is on.

| gesture | what it is | without you |
| --- | --- | --- |
| `swipe_up`, `swipe_down`, `swipe_left`, `swipe_right` | a quick swipe, as the photographer sees it | what they chose in Settings; at first the viewfinder panel, sleep, slower and faster shutter |
| `tap` | a tap on the picture | zooms, or focuses with an EF lens |
| `double_tap` | two quick taps in one place | two taps |
| `hold` | a finger resting on the picture for 0.6 s | nothing |
| `shutter_hold` | the shutter button held (2 s, or what they chose) | what they chose in Settings |

| action | does |
| --- | --- |
| `"plugin"` | calls your `on_gesture(name, data)`: anything you like |
| `"none"` | nothing |
| `"menu:<name>"` | opens one of the camera's menus (the names under *The camera's own menus*) |
| `"shutter"` | takes a picture |
| `"zoom"`, `"zoom_step"` | zooms in and out, or a step further |
| `"focus_next"` | the next focus aid |
| `"shutter_faster"`, `"shutter_slower"`, `"iso_up"`, `"iso_down"`, `"ev_up"`, `"ev_down"` | one step |
| `"preset_next"`, `"preset_prev"` | the photographer's saved presets |
| `"minimal"`, `"viewfinder"`, `"sleep"` | hides the buttons, the viewfinder panels, sleep (the last two not for `shutter_hold`) |

What stays the camera's, whatever is bound:

- **A short press of the shutter takes the picture.** To give it another
  meaning, add a shooting mode (§8), which the photographer chooses.
- **Two seconds on the picture bring the camera's own screen back**, with the
  photographer's own gestures. That includes a tap target or a slide control
  covering more than a quarter of the screen.
- A tap leaves a zoom that is up, and works the focus aid in Focus Point and
  Object Track.
- Under a camera menu, in the viewfinder panel, and in modes that own the
  screen (a recording, a long exposure, Brenizer, charging) nothing changes.
- The photographer's settings are not written to: theirs return the moment the
  plugin is off. The camera's gesture card lists what is in force.

With `double_tap` bound, a single tap acts a third of a second later: the
camera waits for the second one. **A gesture of your own invention** (a circle,
a zigzag, a pull from the edge) is a `touch_rect` over the picture with
`drag=True`: `on_drag` gives you the finger's whole path to recognise. Every
swipe and tap that starts there is then yours, so leave a gesture alone that
you do not use by keeping the rect as small as you can.

### Popups

`api.ui.popup(sections, anchor=None, position=None, keep_open=False, cols=2)` →
`(ok, reason)` opens a popup of the camera's own kind (the renderer its
control menus use, with the same fade).

- `sections`: a list of `{"header": str | None, "chips": [...], "cols": int}`.
  A chip is `{"id", "label", "active"}` or a bare id string. A bare list of
  ids is one section. Up to 48 chips; labels up to 18 characters.
- `anchor`: one of your button ids (the popup hangs off it, opening to the
  side with room) or a canvas rect `(x1, y1, x2, y2)`. `position`: `left`,
  `right` or `center`.
- A chip tap arrives as `on_tap(chip_id, x, y)` and closes the popup unless
  `keep_open`. A tap outside closes it and is swallowed.
- One popup at a time camera-wide, and the camera's own menus come first:
  while one is open this returns `(False, "a camera menu is open")`.

`api.ui.close_popup()` closes it; `api.ui.popup_open` (property) says whether yours is up.

### The camera's own menus — API 5

`api.ui.open_menu(name)` → `(ok, reason)` opens one of the camera's menus, as
a tap on its button does, **whether or not that button is on the screen**: a
layout that hides the buttons can still reach everything behind them.
`api.ui.menu_names` lists what this camera has:

| name | opens |
| --- | --- |
| `shutter` | shutter speed, self-timer, anti-banding |
| `iso` | ISO, exposure compensation, dynamic range |
| `film` | film looks, white balance, mono filter, presets |
| `aspect` | picture shape and grid |
| `focus` | the focus aids |
| `multishot` | the shooting modes, video included |
| `lens` | aperture and autofocus; only with an EF lens adapter |
| `wifi`, `charge`, `help` | the Wi-Fi page, the charge screen, the gesture card |

It opens on the next frame, in front of everything a plugin draws, and works
like the camera's own from there. It is refused in modes that own the screen
(a recording, a long exposure, a Brenizer sequence, the viewfinder panel) and
unless the photographer has just touched your plugin: call it from `on_tap`,
or within two seconds of a tap, a slide or their hardware button.
`examples/pocket` opens several of them from its Controls list.

### HUD values and readouts

`api.ui.hud()` → dict: the strings the camera's HUD shows this frame: `shutter`,
`iso`, `ev`, `timer`, `zoom`, `image_count`, `aspect`, `set_mode`,
`status`, `blocked`. Empty until a frame has been drawn.

`api.ui.readout(img, segments, x, y, scale=1.0, plate=True, max_h=None, draw=True)`
→ `(w, h)`: a HUD-style line, the camera's rotated text block on its
translucent plate. `segments` is a string or a list of `{"text", "color",
"bold", "font_scale"}`. `draw=False` only measures; the block is cached, so
measure-then-draw costs one render.

### `api.ui.theme`

The Theme page's own setters. They **persist** like the photographer's own
edits: a plugin that wants a look only while it runs restores it in
`on_stop`. Do not touch the theme unless that is the plugin's purpose. Each
setter returns `(ok, reason)`; `(False, "unavailable")` in the SDK harness.

| member | meaning |
| --- | --- |
| `accent_slots`, `accents()` | the five roles and their colours, `{slot: "#rrggbb"}` |
| `set_accent(slot, "#rrggbb" or None)` | recolour a role; `None` returns it to the shipped colour |
| `text_scale`, `set_text_scale(v)` | label scale, clamped to 0.8–1.4 |
| `font`, `fonts()`, `set_font(key)` | typeface key in force, the inventory, the setter (`""` is built-in) |
| `icon_slots`, `set_icon(slot, png)`, `reset_icon(slot)` | replace or restore a button icon; `png` is bytes or a path inside the plugin folder |
| `presets()`, `apply_preset(name)` | saved themes; `""` is the shipped look |
| `reset()` | the shipped look |

---

## 8. Menu entries (API 2)

`PLUGIN["menus"]` adds entries to the camera's own popups, beside the
built-ins, in the four menus where an entry has behaviour a plugin can own.

```python
"menus": [
    {"menu": "focus",     "key": "zebra",   "label": "Zebra",   "osd": "ZEBRA"},
    {"menu": "film",      "key": "bleach",  "label": "Bleach",  "short": "Bleach"},
    {"menu": "grid",      "key": "cross",   "label": "Cross"},
    {"menu": "multishot", "key": "bracket", "label": "Bracket", "group": "Capture"},
],
```

| menu | appears in | selecting it | hook |
| --- | --- | --- | --- |
| `focus` | the focus popup, after the built-in modes | turns the built-in focus aids off; the plugin gets the preview | `on_focus` |
| `film` | the film popup after the looks and LUTs; the film and viewfinder strips | applies to the preview **and every saved JPG**; the label lands in capture EXIF | `on_film` |
| `grid` | the Grid section of the aspect popup | replaces the built-in grid | `on_grid` |
| `multishot` | the shooting-modes popup, in `group` or a trailing **Plugins** group | the plugin owns the shutter press; built-in modes are left first | `on_shutter` |

Fields: `key` (1–32 chars of `a-z 0-9 _`, unique per menu), `label` (≤ 24,
the chip text), `short` (≤ 8, the strips), `osd` (≤ 12, flashed after a
tap), `group` (shooting modes only: an existing header such as `Capture`,
`Brenizer` or `Video`). Up to 8 entries per menu. **Implement the hook for
every entry you declare**: an entry without its hook does nothing.

What the camera does for you: each entry has a global key
`plugin:<id>:<key>`, persisted as the camera persists a LUT, so a selection
survives reboots and reloads; when the plugin is disabled, retired, deleted
or reloaded its entries leave the popups at once and a selection that
pointed at one falls back to that menu's default (the plugin gets its
leaving `on_menu`); the web page's Camera menus view lists plugin entries,
so a photographer can hide them; shooting modes are session-only.

---

## 9. HTTP

Every route is gated by the camera page's per-boot token: the
`X-WLV-Token` header, or `?token=` on GET. With `WLV_PLUGINS=0` the POST
routes answer 403.

| route | purpose |
| --- | --- |
| `GET /api/plugin/<id>/<path>` | the plugin's `web_get(path, query)` |
| `POST /api/plugin/<id>/<path>` | the plugin's `web_post(path, payload)`, JSON body |
| `GET /api/plugins` | the camera's list of plugins (below) |
| `POST /api/plugins` | manage plugins (below) |
| `POST /api/plugin/upload` | body is a `plugin.py`; stored as `plugins/<id>/plugin.py` by its manifest, reviewed, then loaded by the main loop |

`GET /api/plugins`:

```json
{"ok": true, "api": 5, "dir": "/home/pi/plugins", "enabled": true, "loaded": true, "note": "",
 "plugins": [{
   "id": "hud_badge", "name": "HUD badge", "version": "1.0", "description": "...", "api": 1,
   "status": "loaded", "error": "", "enabled": true,
   "hooks": ["on_canvas", "on_tap"], "cost_ms": 0.11, "web": false,
   "path": "/home/pi/plugins/hud_badge/plugin.py",
   "settings": [{"key": "size", "type": "int", "default": 18, "min": 12, "max": 32,
                 "label": "Text size", "value": 18}],
   "menus": [{"menu": "film", "key": "bleach", "label": "Bleach"}],
   "ui": {"hide": ["info"], "buttons": ["Interval"], "rails": false, "screen": false},
   "review": {"sha256": "...", "verdict": "ok", "counts": {"block": 0, "review": 0, "note": 1},
              "findings": [{"level": "note", "line": 41, "code": "...", "message": "..."}],
              "summary": "...", "approved": false, "quarantined": ""}
 }]}
```

`ui` is `null` for a plugin that leaves the interface alone. `status` is one
of `loading`, `loaded`, `disabled`, `error`, `retired`, `held`.

`POST /api/plugins` actions (each success replies with the whole listing):

| body | effect |
| --- | --- |
| `{"action": "enable", "id"}` / `"disable"` | switch a plugin on / off |
| `{"action": "reload", "id"}` | re-import the file in place |
| `{"action": "delete", "id"}` | stop it and remove its folder |
| `{"action": "set", "id", "key", "value"}` | write one setting |
| `{"action": "rescan"}` | look for new folders |
| `{"action": "enable_all"}` / `"disable_all"` | switch every plugin |
| `{"action": "solo", "id"}` | enable that one, disable every other |
| `{"action": "approve", "id", "sha256", "override"}` | let a held plugin run; `sha256` must be the reviewed file's, `override: true` is required for a blocked one; also clears a quarantine |

---

## 10. Errors, budget, watchdog

| condition | what the camera does | status |
| --- | --- | --- |
| a hook raises | the exception is swallowed and journalled (rate-limited); a success resets the count | unchanged |
| 5 consecutive hook failures | retired: one toast, a journal line, `on_stop` | `retired` |
| per-frame draw cost averages over 6 ms | retired, with the number shown on its card (measured after a 30-frame warm-up) | `retired` |
| `SystemExit` from a hook or at import | caught; the plugin is retired instead of the camera quitting | `retired` |
| a hook does not return for 8 s on the main loop | quarantined; saves are drained, the camera restarts without it | `held` (stopped) |
| a hook does not return for 30 s on another thread | taken out of every future call | `held` (stopped) |
| the process dies while the plugin is loading | the next boot quarantines it | `held` (stopped) |
| it raises at import or in `setup` | an error row on the Plugins page; nothing else is affected | `error` |

**The budget.** Every draw hook a plugin runs in a frame (`on_preview`,
`on_canvas`, and a focus, grid or preview film entry) is billed to that
frame's **total**, and the camera keeps a moving average of the totals. Two
4 ms hooks are 8 ms a frame. The camera runs a capped CPU on two 18650
cells: aim well under 1 ms. `on_tick` is the place for anything that is not
drawing.

---

## 11. The pre-import review

The camera reads every `plugin.py` before any of it runs, at upload, at a
ZIP install and at every load (so a file copied over SFTP is covered). It is
a syntax-tree pass: nothing is imported or executed. Approval is of the
exact file: its SHA-256 is stored with the plugin's preferences, an edited
file is reviewed again, and the bytes the review read are the bytes that
run. **Write plugins that produce no finding that holds.**

**Blocked** (never runs without an explicit override):

| kind | names |
| --- | --- |
| process control | `sys.exit`, `exit`, `quit`, `os._exit`, `os.abort`, `os.kill`, `os.killpg`, `os.fork`, `os.setuid`, `os.setgid` |
| other programs | `os.system`, `os.popen`; importing `subprocess`, `multiprocessing`, `pty`, `signal` |
| native code | importing `ctypes`, `cffi` |
| the camera's hardware and firmware | importing `wlf8`, `picamera2`, `libcamera`, `gpiozero`, `RPi`, `lgpio`, `smbus`, `smbus2`, `pykms`, `evdev` |
| protected paths (write, delete, move) | `camera_settings.json`, `wlf8.py`, `update.sh`, `access.json`, `/boot`, `/etc/`, `/usr/`, `/lib/`, `/sys/`, `/dev/`, `/proc/`, `/var/lib/wlv`, `/home/pi/luts`, `/home/pi/theme`, `/home/pi/models`, `/home/pi/web`, `DCIM`, `Pictures`, `/media/` |

**Held until the photographer approves the file:**

| kind | names |
| --- | --- |
| blocking | `time.sleep` or `select.select` in a hook or at module level; `while True` with no way out in a hook or at module level; `input`, `breakpoint` |
| dynamic code | `eval`, `exec`, `compile`, `__import__`; importing `importlib`, `runpy`, `marshal`, `pickle`, `shelve`; `getattr` / `setattr` / `delattr` / `hasattr` with a name built at run time |
| reaching into the camera | `sys.modules`, `sys._getframe`, `sys.settrace`, `sys.setprofile`, `sys.setrecursionlimit`; importing `__main__`, `builtins`, `gc`, `inspect`; `__globals__`, `__code__`, `__builtins__`, `__subclasses__`, `f_globals`, `f_back` |
| network | importing `socket`, `ssl`, `http`, `urllib`, `requests`, `ftplib`, `smtplib`, `asyncio` |
| files | `os.remove`, `os.unlink`, `os.rmdir`, `os.removedirs`, `os.rename`, `os.replace`, `os.chmod`, `os.chown`, `shutil.rmtree`, `shutil.move`, `.unlink()`, `.rmdir()`, `.rmtree()`; opening an absolute path for writing |
| display | `cv2.imshow`, `cv2.namedWindow`, `cv2.waitKey`, `cv2.setMouseCallback`, `cv2.destroyWindow`, `cv2.destroyAllWindows`, `cv2.startWindowThread`, `cv2.VideoCapture`, `cv2.setNumThreads` |
| memory | a literal allocation of more than 64 million elements in one call |

**Notes** (never hold): `threading.Thread`, `threading.Timer`,
`_thread.start_new_thread`, `ThreadPoolExecutor` (stop them in `on_stop`);
opening a file for writing, `write_text`, `write_bytes` (keep it inside
`api.data_dir`); importing `shutil`; `os.nice`; `while True` in a function
that is not a hook.

The review is a screen, not a sandbox: §10's runtime backstop covers what
gets past it.

---

## 12. Limits and API levels

| thing | limit |
| --- | --- |
| `plugin.py` size | 512 KB |
| plugins installed | 24 |
| settings per plugin; text value | 32; 200 characters |
| `tick_interval` | ≥ 0.1 s |
| per-frame draw cost | 6 ms moving average, after 30 frames |
| consecutive hook errors | 5 |
| menu entries per menu; `label` / `short` / `osd` | 8; 24 / 8 / 12 characters |
| rail buttons per plugin; `label` / `glyph` | 6; 16 / 3 characters (5 fit a rail) |
| popup chips; chip label | 48; 18 characters |
| watchdog: main loop / other threads | 8 s / 30 s |
| a plugin in a ZIP | 500 files, 64 MB; the whole ZIP 128 MB |

| level | adds |
| --- | --- |
| 1 | the manifest and settings; `on_start`, `on_stop`, `on_tick`, `on_preview`, `on_canvas`, `on_tap`, `on_event`, `web_get`, `web_post`; the drawing helpers; `camera.state`, `meta`, `set`, `shutter` |
| 2 | `menus`; `on_menu`, `on_focus`, `on_film`, `on_grid`, `on_shutter`; `camera.capture`; `set(exp_comp_idx=)` |
| 3 | `ui`; the chrome, rail-button, popup, `hud`, `readout` and `theme` calls |
| 4 | `camera.options()`; `state()`'s `shutter_idx`, `iso_idx`, `capture_pending`, `capture_busy`, `saves_pending` |
| 5 | `ui.art`, `ui.ink` and `ui.image`; `ui.gestures` and `on_gesture`; `ui.picture` and `ui.magnifier`; `on_drag` and `touch_rect(drag=True)`; `ui.open_menu`; `set()` and `options()` for white balance, aspect, dynamic range, self-timer, anti-flicker, sensor mode and mono filter; `camera.presets`, `camera.apply_preset`; the events for the shutter, photos, modes, presets, sleep and the charger; `state()`'s matching fields |

Declare the **lowest level that covers what you use**: a camera with an
older firmware refuses a plugin that needs more than it has, with a clear
message, rather than half-running it.
