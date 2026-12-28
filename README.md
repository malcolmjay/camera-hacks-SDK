# WLV-01 Plugin SDK

Build plugins for the **WLV-01**, a waist-level digital camera built on the Raspberry Pi 5.

A plugin is one Python file. It can draw on the viewfinder, add buttons and menu entries, change camera settings, react to photos, or replace the whole screen. You build and test it on an ordinary computer, without a camera, and install it from the camera's web page.

> [!IMPORTANT]
> **This repository contains the Plugin SDK only.** The SDK is open source under the [Apache License 2.0](LICENSE). The WLV-01 core camera application is **proprietary**, isn't included here, and isn't covered by that licence. It is available only through the [Camera Hacks Customer Portal](https://www.camerahacks.co/downloads).
>
> **[Buy the WLV-01 software](https://camerahacksbymalcolmjay.com/products/monochrome-waist-level-camera-digital-files-only?variant=52642061549933)** · **[Customer Portal](https://www.camerahacks.co/downloads)**

![Pocket: a clear picture on the left, with shutter, ISO, exposure and look in a slim panel on the right](docs/images/pocket.png)

**Pocket**, one of the ten included examples, replaces the camera's screen with a phone-style layout. The picture stays clear, and every quick setting opens as a dial beside it. Its code is in [`examples/pocket`](examples/pocket/plugin.py).

| Pocket: ISO dial | Pocket: Controls list |
| --- | --- |
| ![The side panel turned into an ISO dial](docs/images/pocket_dial.png) | ![The side panel listing white balance, shape, dynamic range and more](docs/images/pocket_controls.png) |

| Needle meter | Film roll counter |
| --- | --- |
| ![A swinging light meter in the corner of the viewfinder](docs/images/needle_meter.png) | ![A counter reading 36 of 36 left](docs/images/roll_counter.png) |

*Examples from this kit, drawn by the camera's own interface code in a simulator.*

## Who it's for

Independent camera developers, photographers who like to tinker, and anyone with an idea for how a camera should work. You can build a plugin for yourself, share it, or sell it.

## Quick start

You need Python 3.10 or newer. Download or clone this repository, open a terminal in its folder, then:

```bash
python3 -m venv .venv && . .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 wlvsdk.py doctor

python3 wlvsdk.py new my_plugin --template overlay
python3 wlvsdk.py check plugins/my_plugin --out dist/my_plugin.png
python3 wlvsdk.py package plugins/my_plugin --out dist/my_plugin-0.1.zip
```

`check` tests the plugin and saves a picture of the camera's screen with the plugin running. `package` makes the ZIP you install.

On Windows, use `py` in place of `python3`, and activate with `.venv\Scripts\activate`.

## Not a programmer?

You can have an AI coding agent write the plugin. Give it this folder and describe what you want in plain words. [`AGENTS.md`](AGENTS.md) tells the agent how to build, test and hand back a finished plugin.

The [SDK User Guide (PDF)](docs/pdf/WLV-01-Plugin-SDK-User-Guide.pdf) covers what to type and how to try out what you get back.

## What a plugin looks like

This one counts the photos you've taken since switching on. Save it as `plugins/shot_counter/plugin.py`:

```python
PLUGIN = {
    "id": "shot_counter",
    "name": "Shot counter",
    "version": "1.0",
    "api": 5,
    "description": "Counts the photos taken since the camera was switched on.",
}


class ShotCounter:
    def __init__(self, api):
        self.api = api
        self.shots = 0

    def on_event(self, name, data):
        if name == "photo_taken":
            self.shots += 1

    def on_canvas(self, canvas, ctx):
        ui, text = self.api.ui, "%d shots" % self.shots
        w, h = ui.measure(text, 18)
        x, _ = ui.anchor("top-left", w, h, margin=100)    # clear of the camera's buttons
        _, y = ui.anchor("top-left", w, h)
        ui.label(canvas, text, x, y, 18)


def setup(api):
    return ShotCounter(api)
```

See it after eight simulated photos:

```bash
python3 wlvsdk.py run plugins/shot_counter --photos 8 --no-taps --out dist/shots.png
```

## What plugins can do

- **Draw on the viewfinder:** readouts, guides, meters, or anything OpenCV can draw.
- **Add controls:** buttons, popups, sliding dials and swipe gestures.
- **Redesign the screen:** hide or rearrange the camera's buttons, move the picture, or take over the display.
- **Extend the menus:** focus aids, film looks, composition grids and shooting modes.
- **Work the camera:** change shutter, ISO, exposure, white balance and more, take photos, or apply saved presets.
- **React to events:** photos taken, files saved, mode changes, hardware buttons, sleep and charging.
- **Offer settings and a web page:** settings appear on the camera's Plugins page automatically.

Plugins can't use the network, control GPIO pins, move the lens or replace how photos are captured and saved. The full list is in [`AGENTS.md`](AGENTS.md#out-of-scope-for-plugins).

## Templates

Start one with `python3 wlvsdk.py new <id> --template <name>`.

| Template | Use it for |
| --- | --- |
| `overlay` | a guide or readout over the picture, with an on/off control |
| `button` | your own button that opens a popup of choices |
| `look` | a film look or a composition grid |
| `focus_aid` | a new mode in the focus menu |
| `shooting_mode` | changing what a shutter press does, such as bracketing |
| `timer` | photos on a schedule |
| `events` | reacting to saved photos or a hardware button |

The [`examples/`](examples/README.md) folder has ten complete plugins to read, run or build on.

## Commands

| Command | What it does |
| --- | --- |
| `doctor` | checks that your computer is ready |
| `new` | starts a plugin from a template |
| `run` | runs a plugin in the simulator and can save a picture of the screen |
| `check` | runs every test; exit code 0 means nothing failed |
| `package` | checks the plugin, then builds the ZIP |
| `selftest` | checks every template and example in this kit |

Run them as `python3 wlvsdk.py <command>`, and add `--help` for the options.

## Install on the camera

You need a WLV-01 running the [camera software](#get-the-camera-software).

1. Connect to the same Wi-Fi as the camera and open `http://<camera address>:8080/`.
2. Go to **Plugins**.
3. Drop your ZIP on **Add a plugin someone gave you**.

The camera doesn't need a restart. If your ZIP holds several plugins or extra files, use **Open Updates** on the same page and choose **Plugins**. See [Shipping a plugin](docs/installing.md) for details and troubleshooting.

If a plugin changes the screen and you want the normal one back, hold a finger on the picture for 2 seconds.

## Get the camera software

You don't need the camera software to build and test plugins with this kit. You do need it to run them on a camera.

- **New to the WLV-01:** [buy the WLV-01 software](https://camerahacksbymalcolmjay.com/products/monochrome-waist-level-camera-digital-files-only?variant=52642061549933).
- **Already a customer:** download it from the [Camera Hacks Customer Portal](https://www.camerahacks.co/downloads).

The portal is the only official source for the core camera application. Please don't post copies of it in this repository, its issues or its pull requests.

## Compatibility

| | |
| --- | --- |
| Kit | revision 9 |
| Plugin API | level 5 |
| On the camera | Python 3.11, NumPy 1.24, OpenCV 4.6 or 4.10 |
| Allowed imports | Python's standard library, `numpy` and `cv2` |

Each plugin states the API level it needs. A camera with older firmware refuses a plugin that needs a higher level, and says which one.

## Testing and safety

`check` runs your plugin through the plugin-loading code taken from the camera's firmware. It can only estimate speed, and it can't show how a plugin behaves on real hardware, so **try your plugin on a camera before you share it**.

Plugins run inside the camera's own software and **are not sandboxed**. The camera reviews each plugin before running it and holds risky ones for your approval, but that review can't catch everything. Only install plugins from people you trust.

## Documentation

- [Writing plugins](docs/guide.md): rules, patterns and common mistakes
- [API reference](docs/api-reference.md): every hook, call and manifest field ([PDF](docs/pdf/WLV-01-Plugin-SDK-API-Reference.pdf))
- [Shipping a plugin](docs/installing.md): packaging, installing and troubleshooting
- [Plugins, Studio and Buttons (PDF)](docs/pdf/WLV-01-Plugins-Studio-Buttons-User-Guide.pdf): the photographer's guide, including building without code
- [Instructions for coding agents](AGENTS.md)

## Contributing

Bug reports and new examples are welcome. For a bug, include the output of `doctor` and `check`. For an example, make sure `check` passes and include a screenshot.

Unless you say otherwise, anything you contribute is submitted under the Apache License 2.0.

Please don't edit `sdk/wlv_host.py` or `sdk/wlv_zipcheck.py`: both are generated from the camera's firmware, and changes would be lost in the next revision.

## Updating

Each new kit revision replaces everything except your `plugins/` folder. Afterwards, run `doctor`, then `check` your plugins again.

## Licence

| | Licence | Where to get it |
| --- | --- | --- |
| **Plugin SDK** (everything in this repository) | [Apache License 2.0](LICENSE) | here |
| **WLV-01 core camera application** | proprietary, all rights reserved | [Camera Hacks Customer Portal](https://www.camerahacks.co/downloads) only |

- **You can** use, change, share and sell what's in this repository, including in commercial work, if you follow the terms of the Apache License.
- **Your plugins are yours.** You can license them however you like. If you start from a template or example, the Apache License still applies to the parts you copied.
- **Two files come from the camera software.** `sdk/wlv_host.py` and `sdk/wlv_zipcheck.py` hold the camera's plugin-support code, and are released here under the Apache License. That doesn't extend to any other part of the camera application.
- **Names aren't included.** The Apache License doesn't give permission to use the Camera Hacks or WLV-01 names or logos, except to say truthfully where the work came from. Saying that your plugin is "for the WLV-01" is fine.

See [`NOTICE`](NOTICE) for the copyright notice.

Copyright 2026 Camera Hacks by Malcolm Jay
