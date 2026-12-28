# Shipping a plugin

How a finished plugin gets onto a camera, what the photographer sees, and
what to do when it does not run.

## 1. Package it

```
python3 wlvsdk.py package plugins/<id> --out dist/<id>-<version>.zip
```

`package` runs the full check first and refuses a plugin that fails it,
then writes a ZIP laid out as `plugins/<id>/…` and runs the camera's own
Updates-page checks on it. Several plugins can go in one ZIP: list several
folders. The plugin's `data/` folder (its saved state) is left out unless
you pass `--with-data`; on the camera, a `data/` in a ZIP is used only on a
first install, never over the photographer's existing data.

A plugin that is only `plugin.py` can also be handed over as that one file.

## 2. Install it on the camera

The camera's web page is reached at `http://<camera address>:8080/` from a
phone or computer on the same Wi-Fi (the camera shows the address and a QR
code when Wi-Fi connects).

| way | how | when |
| --- | --- | --- |
| **A file, on the Plugins page** | **Plugins → Add a plugin someone gave you**: drop a `plugin.py`, or a ZIP holding one single-file plugin | the simplest way to hand someone a plugin |
| **A plugin ZIP** | **Plugins → Open Updates**, upload the ZIP, choose **Plugins** | required when the plugin ships more than `plugin.py`; installs several at once |
| **SFTP** | copy the folder to `/home/pi/plugins/<id>/`, then **Rescan** under *For plugin writers* on the Plugins page | development |

A ZIP installs while the camera keeps running: no charge mode, no restart.
Each plugin is reloaded and is live (or shows why not) when the page says
done. Replacing an installed plugin keeps its `data/` folder and its
settings. **Reload** on a plugin's card re-imports its file in place, which
is the quick loop when developing over SFTP.

Nothing in an uploaded file runs while it is checked: the camera reads the
manifest with `ast.literal_eval`, reviews the source, and only then loads
it.

## 3. What the photographer sees

The **Plugins** page lists every plugin with an on/off switch, its status,
**Only this** (switch the others off) and **Details**. A plugin's card shows its
description, version, settings (built from your manifest), the menu entries
and camera-interface changes it makes, its per-frame cost, and **Open its
page** if it answers web requests.

A plugin that changes the camera's screen can always be set aside on the
camera itself: **holding a finger on the picture for 2 seconds** shows the
camera's own screen, and holding again brings the plugin's layout back.
The plugin keeps running meanwhile; it is not drawn and gets no taps. The
camera announces this in a message when such a plugin is installed or
switched on.

| status shown | meaning | what the photographer can do |
| --- | --- | --- |
| running | loaded and switched on | — |
| off | switched off | switch it on |
| **needs review** | the review found something that holds it | read the findings; *I trust it — let it run* |
| **blocked** | the review found something serious | tick the acknowledgement; *Run it anyway* |
| **stopped** | it froze the camera or a thread, or crashed it while loading | *Try it again* or delete it |
| paused | (`retired`) it failed five times in a row, or went over the per-frame budget, this session | Reload, or delete it |
| not working | (`error`) it could not load; the reason is on the card | install a corrected copy |

Approval is for that exact file: an updated `plugin.py` is reviewed again.
A plugin that passes `wlvsdk.py check` without `--allow-review` never
reaches *needs review* or *blocked*.

## 4. Telling the photographer about it

Ship a short note with every plugin:

- what it adds and where its controls appear (bar chip, rail button, which
  menu);
- its settings and what they do;
- what it changes on the camera while running (ISO, exposure compensation,
  photos taken), and that it puts them back;
- if it uses anything that makes the camera ask for approval, which and
  why, so the prompt is not a surprise;
- the API level it needs (older cameras refuse a plugin that needs more than
  they have, saying so).

## 5. When it does not run on the camera

| symptom | cause | fix |
| --- | --- | --- |
| "plugin needs API level N" | the camera's firmware is older than the level you declared | update the camera, or declare a lower level if you do not use the newer features |
| *needs review* / *blocked* | a review finding (`wlvsdk.py check` lists them) | remove it, or tell the photographer why approval is needed |
| *error* with an `ImportError` | an import the camera does not have | use the standard library, numpy and cv2 only; keep code in `plugin.py` |
| *retired* "… ms per frame over the budget" | the camera's CPU is slower than your estimate | do less per frame: `frame_skip`, `ctx["compute"]`, smaller analysis |
| *retired* "failed 5 times in a row" | a hook keeps raising on the camera | the error is in the camera's journal (`journalctl -u camera`); guard the failing code |
| controls do not answer taps | tap targets not registered every frame, or covered | register in `on_canvas` each frame; check placement in `wlvsdk.py check --out` |
| "Plugins are disabled on this camera" | the camera runs with `WLV_PLUGINS=0` | the owner re-enables plugins in the camera's service settings |
| nothing happens on a hardware button | the button is not bound to *Run a Studio creation or plugin* | the photographer sets it on Customize → Buttons |
