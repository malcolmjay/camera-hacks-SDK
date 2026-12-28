# Instructions for a coding agent

You are building a **plugin for the WLV-01 camera**. This folder is the
complete kit: the camera's plugin host extracted from its firmware, a
harness that runs plugins against it, a conformance check, templates,
examples and the documentation. Everything you need is in this folder; you
do not need, and will not get, the camera's firmware source.

A plugin is **one folder holding one file**, `plugins/<id>/plugin.py`. The
camera loads it into its own Python process, so a plugin that blocks,
leaks or raises costs the photographer their camera mid-shoot. The kit's
`check` command is the gate: it runs your plugin through the **same code
the camera runs** (`sdk/wlv_host.py`, `sdk/wlv_zipcheck.py`), so what passes
here is what the camera accepts.

Follow the steps below in order. Do not skip step 6.

## Step 0: set up (once)

```
cd <this folder>
python3 -m venv .venv && . .venv/bin/activate      # optional but recommended
python3 -m pip install -r requirements.txt           # can take a few minutes
python3 wlvsdk.py doctor
```

On Windows use `py` for `python3`, and `.venv\Scripts\activate`.

`doctor` must end with `Camera host loads: plugin API level 5`. Python 3.10
or newer; the camera runs 3.11, numpy 1.24, OpenCV 4.6 or 4.10. If `doctor`
reports numpy 2, nothing breaks here, but do not use numpy-2-only APIs.

## Step 1: understand the request, then read

Unless they say otherwise, assume the person is a photographer, not a
programmer: ask about what they want to see and do, never about code, and
do every command and edit yourself.

Read, in this order, before writing code:

1. [`docs/guide.md`](docs/guide.md) **in full**: the camera, the ten rules,
   the patterns, the common mistakes.
2. The sections of [`docs/api-reference.md`](docs/api-reference.md) your
   plugin uses. Always §1 (how a plugin runs), §2 (the manifest), §3 (hooks)
   and §10 (errors and budget). Then: §5 if it changes settings or takes
   photos, §6 if it draws, §7 if it adds buttons, popups, hides camera
   controls or changes gestures, §8 if it adds menu entries, §9 if it has a web endpoint.
3. The template you will start from (step 2) and the closest example in
   [`examples/`](examples/README.md).

Then restate the request as: **what the photographer sees, where it sits on
the screen, what they tap, what the camera does, and what is put back when
the plugin stops.** If a part of the request cannot be done through the API
(see "Out of scope" below), say so to the person now, and build the rest.

## Step 2: start from a template

```
python3 wlvsdk.py new --list
python3 wlvsdk.py new <id> --template <template> --name "<Name shown on the camera>"
```

`<id>`: 2–32 characters of `a-z`, `0-9`, `_`, starting with a letter. It is
also the folder name; the camera refuses a plugin whose folder and id
differ. The plugin is created in `plugins/<id>/`.

| the request is… | template |
| --- | --- |
| something drawn over the picture (guide, readout, indicator), with an on/off chip | `overlay` |
| photos on a schedule, a countdown, anything that waits | `timer` |
| a colour look, or a composition grid, chosen from the camera's menus | `look` |
| a control of its own on the button rails, with a popup of choices | `button` |
| reacting to photos being saved, or to a hardware button | `events` |
| analysing the preview (focus, exposure, detection) | `focus_aid` |
| changing what one shutter press does (brackets, bursts, sequences) | `shooting_mode` |

Several apply? Start from the one closest to the hardest part and copy
patterns from the others.

## Step 3: write the plugin

Edit `plugins/<id>/plugin.py`. Keep:

- `PLUGIN` a **literal** dict (the camera reads it without running the
  file). Always declare `"api"`: the **lowest** level that covers what you
  use (1 basic, 2 menus, 3 camera UI, 4 `camera.options()` and the extra
  state fields, 5 the rest of the camera's settings, saved presets and the
  camera's events). `check` tells you if it is too low.
- Everything in this one file. Imports: the Python standard library, `numpy`,
  `cv2`. Nothing else exists on the camera.
- Every hook fast and non-blocking: no `time.sleep`, no waiting loops, no
  network, no file I/O per frame. Waits are timestamps compared in
  `on_tick`; heavy analysis runs on `ctx["compute"]` frames, at reduced
  size, and the result is drawn from a cache on every frame.
- Text drawn with `api.ui.label` / `api.ui.chip` / `api.ui.readout`, never
  `cv2.putText` on the canvas (the panel shows it turned 180°).
- Any other graphic (a dial, a gauge, an illustration, an animation) drawn
  with `api.ui.art`: any OpenCV call, the right way up, see-through, with a
  `key` so it is painted only when it changes. Do not turn a design down
  because there is no ready-made part for it.
- Swipes, taps and holds of the camera changed through `ui.gestures`, only the
  ones the request needs, and named in the hand-over note.
- Controls at the edges, clear of the camera's button rails; the middle of
  the picture clear. Readouts: x from `anchor(..., margin=100)`, y from
  `anchor(...)` with the default margin (see the guide).
- Camera settings changed only through `api.camera.set`, every
  `(ok, reason)` checked, the previous value recorded and put back in
  `on_stop` if nobody changed it since.
- Files written only inside `api.data_dir`.
- `on_stop` stopping everything you started.

## Step 4: run the check and look at the screen

```
python3 wlvsdk.py check plugins/<id> --out dist/<id>.png
```

Exit code 0 means no FAIL. Then **open `dist/<id>.png` and look at it**: it is
the camera's 800×480 screen turned the way the photographer sees it, with
the camera's own buttons drawn, taken before the check taps anything. (Keep
pictures out of the plugin's own folder: everything there goes in the ZIP.)
Check that what you drew is there, legible,
not over a button, not in the middle of the picture unless that is the
point. `check` cannot judge appearance; you must.

Each finding is `LEVEL [area] message`:

| area | what it judges | typical fix |
| --- | --- | --- |
| `syntax` | parses as Python 3.11 | no 3.12+ syntax (no `type X = …`, no nested f-string quotes) |
| `manifest` | the camera's own manifest validator | the message names the field |
| `api level` | declared `api` covers the calls used | raise `"api"` to the level named |
| `imports` | only stdlib / numpy / cv2 | remove the import, keep code in `plugin.py` |
| `review` | the camera's pre-import review | remove what it names; see "The review" below |
| `load` | the camera's loader and `setup()` | the traceback is in the detail lines |
| `errors` | no hook raised while driven | fix the traceback; never wrap a whole hook in `try/except: pass` to hide it |
| `budget` | per-frame cost × 4 (camera estimate) under 6 ms; WARN above 2 ms | `frame_skip`, `ctx["compute"]`, smaller analysis, `cv2.copyTo` |
| `threads` | nothing left running after `on_stop` | stop threads and timers in `on_stop` |
| `touch` | every tap target answers | register targets in `on_canvas` every frame; ≥ 36 px |
| `layout` | nothing over the camera's buttons, histogram or battery (the camera keeps those in front, so what you draw there is hidden) | move it; see Step 3 |
| `gestures` | every gesture you bind runs | add `on_gesture` for the ones bound to `"plugin"` |
| `menus` | menu entries dispatch and return the right shape | `on_film` returns the frame, each entry has its hook |
| `settings` | every setting at its limits and every option | handle every value the manifest allows |
| `web` | web hooks answer | return a dict, `(code, dict)`, `(code, text, content_type)` or a str; never `None` |
| `drawing`, `feedback` | quality warnings | read the message |
| `package` | the Updates page accepts the ZIP | the message names the problem |

Fix every FAIL. Fix every WARN unless you can say why it does not apply,
and say so in your hand-over. Re-run until clean.

Also useful:

```
python3 wlvsdk.py run plugins/<id> --out shot.png --set key=value     # drive it with a setting
python3 wlvsdk.py run plugins/<id> -v --photos 8 --no-taps --out shot.png   # after 8 photos, nothing tapped
python3 wlvsdk.py run plugins/<id> -v --photos 3 --keep-data          # run twice: does saved state survive?
python3 wlvsdk.py run plugins/<id> --seconds 20 --set every_s=2       # real time, for timers
python3 wlvsdk.py check plugins/<id> -v --json report.json            # everything, machine-readable
```

## Step 5: package

```
python3 wlvsdk.py package plugins/<id> --out dist/<id>-<version>.zip
```

`package` re-runs the check and refuses a failing plugin, then validates the
ZIP with the camera's Updates-page code. Bump `"version"` in `PLUGIN` for
every release you hand over.

## Step 6: hand over

Give the person:

1. the ZIP from step 5;
2. the check summary (`Result: PASSED — 0 fail, N warn`), with a reason for
   each remaining WARN;
3. the picture from step 4, `dist/<id>.png`;
4. a short note for the photographer, following
   [`docs/installing.md`](docs/installing.md) §4: what it adds and where,
   its settings, what it changes on the camera and puts back, the API
   level it needs, and how to install it (Plugins page: drop the ZIP on *Add
   a plugin someone gave you*; for several plugins or extra files, Open
   Updates, upload, choose Plugins);
5. anything from the request you did not build, and why.

## Definition of done

- [ ] `python3 wlvsdk.py check plugins/<id>` exits 0
- [ ] every WARN fixed or explained
- [ ] the screen picture looked at and right
- [ ] `PLUGIN["api"]` is the lowest level that covers the plugin
- [ ] the ZIP from `wlvsdk.py package` exists
- [ ] the hand-over note written

## Hard rules

- **Never edit `sdk/`, `wlvsdk.py` or `VERSION`.** They are the camera's own
  code; changing them makes `check` stop telling the truth. If you believe
  the kit is wrong, say so to the person instead.
- **Never work around the review** (building names with `getattr`, `exec`,
  importing through `__import__` or `importlib`, splitting strings to hide
  a module name). The review exists to protect the photographer; obfuscation
  is itself a review finding, and the camera will hold the plugin.
- **Do not pass `--allow-review`** unless the person asked for something that
  genuinely needs a reviewed operation (for example deleting a file the
  plugin created). Then tell them the camera will ask the photographer to
  approve it, and why.
- No `print` for user feedback: use `api.toast` (rarely) or `api.log`.
- Do not claim behaviour on real hardware that the check could not see
  (timing, how the camera reacts to a refusal): say "checked in the
  simulator".

## The review

Before running any plugin, the camera reads its source and **holds** one that
does something known to destabilise it until the photographer approves that
exact file. *Blocked*: exiting the process, `subprocess`, `signal`,
`ctypes`, importing the firmware, camera or GPIO libraries, writing to the
camera's or the photos' files. *Held for review*: sleeping or unbreakable
loops in hooks, `eval` / `exec` / dynamic imports, network modules, pickle,
deleting or renaming files, absolute-path writes, huge literal allocations,
OpenCV window calls. *Noted only*: threads, writes inside `api.data_dir`.
The full list is in `docs/api-reference.md` §11. A plugin that passes
`check` without `--allow-review` installs without a prompt.

## Out of scope for plugins

Say so rather than attempting these: driving GPIO pins (the photographer
binds a button to *Run a Studio creation or plugin* instead; you receive
`hardware_button`); network access; replacing the capture or save pipeline
(a plugin gets `photo_taken` and `file_saved` events and can apply a look
through `on_film`); moving the focus point or a lens; adding values to the
camera's lists (shutter, ISO, EV, aspect, sensor modes): it can choose any
value they hold; saving or deleting the photographer's presets; changing
sensor drivers; running other programs; anything needing a
package that is not the standard library, numpy or OpenCV.

## Layout of this folder

```
AGENTS.md            this file
README.md            the same kit, for people
wlvsdk.py            the command line: doctor, new, run, check, package, selftest
requirements.txt     numpy and OpenCV for the harness
VERSION              which camera firmware this kit was extracted from
docs/
  guide.md           how to write a good plugin
  api-reference.md   every hook, call and manifest field
  installing.md      packaging, installing, statuses, troubleshooting
  pdf/               the SDK user guide, this reference and the photographer's guide as PDFs
templates/           starting points (wlvsdk.py new)
examples/            complete plugins to read
plugins/             your work goes here
sdk/                 the camera's code and the harness: do not edit
```
