# Writing plugins: patterns and rules

The [API reference](api-reference.md) says what each call does. This page
says how to put them together so a plugin behaves like part of the camera:
fast, quiet, out of the way, and never the reason a photograph was lost.

## The camera you are writing for

WLV-01 is a waist-level camera on a Raspberry Pi 5, run from two 18650
cells. The photographer holds it at the waist and looks down at a 4-inch,
800×480 touch panel; the camera's own controls sit at the edges and the
middle is kept clear for composing. It must never crash or drop a capture,
and every change is judged against battery life. A plugin runs inside that
camera, so the same rules apply to it.

## Ten rules

1. **Never block a hook.** No `time.sleep`, waiting loop, network call or
   large file I/O in any hook. A wait is a timestamp compared in `on_tick`.
2. **Draw every frame, compute every Nth.** Expensive work only when
   `ctx["compute"]` is true; draw from cached results otherwise.
3. **Stay under budget.** The camera retires a plugin whose draw hooks
   average more than 6 ms a frame. Aim under 1 ms on the camera.
4. **Keep the middle clear and the camera's buttons uncovered.** Use the
   bar beside its centre, or the screen edges beside the rails.
5. **Draw text with `api.ui`** (`label`, `chip`, `readout`): the panel shows
   the canvas turned 180°.
6. **Do work on the main loop.** Hooks on other threads only record what
   happened; `on_tick` acts on it.
7. **Change camera settings only through `api.camera.set`**, check every
   `(ok, reason)`, and put back what you changed when you are done.
8. **Write only inside `api.data_dir`.**
9. **Stop everything you start in `on_stop`**: threads, timers, sequences.
10. **Fail quietly.** Guard your own I/O; a hook that keeps raising is
    retired, and the photographer loses the plugin mid-shoot.

## Patterns

### Cached drawing

```python
def on_preview(self, frame, ctx):
    if ctx.get("compute") or self.mask is None or self.mask.shape != frame.shape[:2]:
        self.mask = self.analyse(frame)          # every frame_skip-th frame
    cv2.copyTo(self.colour, self.mask, frame)    # every frame
```

`ctx["compute"]` also slows down by itself when the camera is hot or the
screen is dimmed, so a plugin that follows it sheds work with the camera.

Paint masks with `cv2.copyTo(colour_plane, mask, frame)`, not
`frame[mask > 0] = colour`: boolean indexing costs ~3 ms on a 640×416
preview and grows with how much is painted; the masked copy is ~0.06 ms
whatever the coverage. Prefer `cv2` operations on `uint8` over NumPy float
arithmetic on whole frames, and analyse a half- or quarter-size copy.

### Your own graphics

Anything beyond a chip, a label or a plate belongs in `api.ui.art`: any OpenCV
drawing, the right way up, see-through where you leave it empty, and painted
again only when its `key` changes. Keep what never moves apart from what does:

```python
ui.art(canvas, x, y, W, H, self.face, key=look)                  # painted once
ui.art(canvas, x, y, W, H, self.needle, key=(look, round(angle)))  # once per degree
```

### A wait without sleeping

```python
def on_tick(self, now):
    if now < self.next_at:
        return
    self.next_at = now + 5.0
    ...
```

Set `tick_interval` to the resolution you need (0.1–1 s), not smaller.

### Hand-over from another thread

```python
def on_event(self, name, data):            # save worker / button / HTTP thread
    if name == "file_saved":
        with self.lock:
            self.pending.append(data["path"])

def on_tick(self, now):                    # main loop
    with self.lock:
        paths, self.pending = self.pending, []
    for p in paths:
        ...
```

Keep such queues bounded (drop the oldest past a few hundred).

### Counting photos

`file_saved` is one event per **file**. A photo saved as JPG and raw raises
two, with the same name and different extensions, in either order; video
raises one with `kind` `mp4`. To count photographs, count new names among
`jpg` and `dng` files (remember the last few dozen names), not events.

With API 5, `photo_taken` is one event per **photograph**, sent once the
picture is taken, before its files are saved. Use it to react quickly; use
`file_saved` when it matters that the photo is really on the card.

### Reacting instead of asking

With API 5 the camera tells you about a mode change, sleep, the charger, a
preset or a press (the table under `on_event` in the API reference). Prefer
those events to comparing `state()` in `on_tick`: less code, and nothing runs
while nothing happens. Read `state()` once in `on_start` for where things
stand: events only report changes.

### Setting the camera up for a scene

If the photographer has saved a preset, offer it: `api.camera.presets()`,
then `apply_preset(name)`. For single settings, `set` one at a time and stop
at the first refusal. Choices come from `options()` each time you show them:
a list can be empty (white balance on a monochrome sensor), and then the
control should not be there at all. `examples/quick_setup` does all of this.

### Long work

Anything that takes longer than a frame (a file to parse, a big
computation) runs on a `threading.Thread` started in `on_start`, stopped in
`on_stop` (a `threading.Event` the loop checks), handing its result to the
main loop through a locked attribute. Never start a thread per frame. A
thread is a *note* in the review, not a hold.

### Taking photos

- From a timer or sequence: `api.camera.shutter()` (honours whatever
  shooting mode is in force).
- From your own shooting mode (`on_shutter`): record the request, return
  `True`, and take the frames from `on_tick` with `api.camera.capture()`.
- Before each one: `capture_pending` and `capture_busy` false,
  `saves_pending` ≤ 2. On `(False, reason)`: log it, retry after a second
  or stop the sequence and tell the photographer once.

### Changing a setting and giving it back

```python
self.before = st["ev_idx"]                     # before the first change
ok, reason = api.camera.set(exp_comp_idx=target)
if ok:
    self.applied = target
...
# when done, and in on_stop:
if self.before is not None and api.camera.state()["ev_idx"] == self.applied:
    api.camera.set(exp_comp_idx=self.before)   # only if nobody changed it since
```

Find an index by value with `api.camera.options()`; indices move when the
sensor mode or the photographer's custom tables change.

### A control the photographer can reach

Three choices, from lightest to strongest:

1. A **chip in the bar** beside its centre (`api.ui.chip(..., rect_id=...)`
   with `x` from 290 to 640, `y = ui.height - ui.bar_h + 13`: the space
   between the histogram and the battery).
2. A **rail button** in `PLUGIN["ui"]["buttons"]`, opening a **popup**
   (`api.ui.popup(..., anchor=button_id)`). It looks and behaves like the
   camera's own controls.
3. A **menu entry** (`PLUGIN["menus"]`) when the feature is a focus aid, a
   look, a grid or a shooting mode: it then lives where the photographer
   already looks for those.

A physical button: the photographer wires one on the camera's **Customize →
Buttons** page and binds it to *Run a Studio creation or plugin*; you get
`on_event("hardware_button", ...)` with `action == "plugin"`. A plugin never
opens GPIO pins itself (blocked).

### Readouts

Small and at an edge. Take x beside the rail and y at the edge:

```python
w, h = ui.measure(text, 16)
x, _ = ui.anchor("top-left", w + 16, h + 12, margin=100)
_, y = ui.anchor("top-left", w + 16, h + 12)
ui.panel(canvas, x, y, x + w + 16, y + h + 12, (30, 30, 30), 8)
ui.label(canvas, text, x + 6, y + 4, 16)
```

`api.ui.readout()` draws the camera's own HUD style; `api.ui.hud()` gives
the strings the HUD shows if you hide it and draw your own.

### Toasts

`api.toast` covers the middle of the picture. Use it for something the
photographer must know now (a sequence finished, a refusal), at most every
few seconds, never per frame.

### Settings

Declare them in the manifest; the camera builds the controls on its web
page, validates every value and persists it. Read them when you use them
(they change underneath you), or cache them and refresh on
`setting_changed`. Do not keep your own copy in `data_dir`.

### Web endpoints

`web_get` / `web_post` let a phone or a script talk to the plugin at
`/api/plugin/<id>/<path>`; the camera has already checked the page token.
Return small JSON. Do the work in `on_tick` if it touches the camera.

### State that must survive

`api.data_dir` (the plugin's `data/` folder) survives reloads and updates.
Write small files there with `open(..., "w")` or `Path.write_text` (a
*note* in the review, never a hold), from `on_tick` or your own thread,
never per frame. Renaming and deleting files (`os.replace`, `os.remove`)
are *review* findings: avoid them, or accept that the photographer is asked
to approve the plugin and tell them why.

`on_stop` runs on a normal shutdown, but a battery pulled out runs nothing
and can leave a half-written file. For anything that matters, save soon
after it changes, write two files in turn with a rising number, and on start
take the newest one that reads back. Test it with
`wlvsdk.py run plugins/<id> --keep-data`, twice.

### Sharing the screen

The camera's own menus always come before plugins, from firmware 3.3.5 on.
While one is open, nothing your plugin draws in `on_canvas` covers it, no tap
reaches your plugin (a tap outside the menu closes it, as everywhere on the
camera), and `api.ui.popup()` answers `(False, "a camera menu is open")`. The
same goes for the Long Exposure panel and the Brenizer screens. `on_canvas`
still runs, so there is nothing to do in your code: the readout is back the
moment the menu closes.

The camera's buttons, readouts and warnings stay in front in the same way.
Anything you draw over them is hidden, and the plugin's card on the Plugins
page tells the photographer so. Place readouts with `api.ui.anchor()`, called
every frame: it moves clear of the camera's readouts and of other plugins.

Still keep readouts small, keep tap targets no larger than what is drawn, and
give the photographer a setting for the corner.

## What `wlvsdk.py check` cannot see

The check runs your plugin against the camera's own host with a simulated
camera, so it proves loading, review, dispatch, threads, budget and
packaging. It cannot prove:

- **Real timing.** Costs are measured on your computer and multiplied by an
  estimate (×4 by default) for the camera's CPU. Leave headroom.
- **The real panel.** Text is drawn with a stand-in font in the harness; the
  camera uses its UI typeface and the photographer's text size. Leave room
  around text.
- **Real camera reactions.** A capture, a setting change or a refusal is
  recorded, not performed; the simulated camera accepts almost everything.
  Read your code for what happens when the camera says no (video mode,
  charge mode, a 47 MP capture in progress).
- **Real elapsed time.** `check` forces `on_tick` often; use
  `wlvsdk.py run --seconds 20 --set every_s=2` to watch a timer for real.

## Common mistakes

| mistake | what happens | do instead |
| --- | --- | --- |
| building `PLUGIN` with code | the camera cannot read it; load refused | a literal dict |
| leaving out `"api"` | judged differently by different cameras | declare the lowest level you need |
| folder name ≠ `id` | load refused | name them the same |
| `time.sleep` in a hook | held for review; freezes the preview | compare `now` in `on_tick` |
| heavy work every frame | retired at 6 ms | gate on `ctx["compute"]`, cache, `cv2.copyTo` |
| `cv2.putText` on the canvas | upside-down text | `api.ui.label`, or draw it in `api.ui.art` |
| `api.ui.art` without a `key` | painted again every frame | `key=` what the drawing depends on |
| a three-number colour on an `art` surface | see-through, washed-out shapes | `api.ui.ink(color)` |
| `api.ui.anchor(corner, …)` alone for a readout | covers a camera button | x with `margin=100`, y with the default |
| drawing text afresh while a finger slides | retired in the middle of a slide | text is the dearest thing to draw, several times dearer in the camera's typeface than in the kit's stand-in: draw each piece once and copy it, as `examples/pocket` does |
| registering a tap target once | taps stop working | register in `on_canvas` every frame |
| `api.camera.shutter()` inside `on_shutter` | re-enters your own mode | `api.camera.capture()` from `on_tick` |
| ignoring `(ok, reason)` | silent no-ops, tight retry loops | check, log, retry after ≥ 1 s |
| changing ISO / EV and leaving it | the photographer's setting is lost | restore in `on_stop` if unchanged |
| a thread never stopped | outlives a reload, keeps the CPU awake | stop it in `on_stop` |
| state kept in `on_film` | wrong on saves (other thread, full size) | a pure transform |
| `on_film` returning `None` | the look is never applied | return the frame |
| writing beside `plugin.py` | lost on update; may be held | `api.data_dir` |
| importing a sibling `.py` | import error on the camera | keep the code in `plugin.py` |
| a package from PyPI | not installed on the camera | the standard library, numpy, cv2 |
| toasts every few seconds | covers the picture | a small edge readout |
