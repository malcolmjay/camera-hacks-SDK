# Examples

Complete plugins to read alongside the templates. Each passes
`python3 wlvsdk.py check` and can be installed as it is.

| example | API | shows |
| --- | --- | --- |
| [`hud_badge`](hud_badge/plugin.py) | 1 | the smallest useful plugin: a readout at an edge, a setting, a tap |
| [`capture_log`](capture_log/plugin.py) | 1 | `file_saved` events (from the save thread), a CSV in `api.data_dir`, a web endpoint serving it |
| [`roll_counter`](roll_counter/plugin.py) | 1 | counting photographs (not files), state that survives losing power, a two-tap confirmation, a choice of corner. Built by an AI agent from one plain request: the worked example in the SDK user guide |
| [`intervalometer`](intervalometer/plugin.py) | 1 | a timer that never blocks, refusals handled, a progress readout |
| [`menu_pack`](menu_pack/plugin.py) | 2 | one entry in each of the focus, film, grid and shooting-mode menus |
| [`custom_ui`](custom_ui/plugin.py) | 3 | hiding camera controls, reordering a rail, own buttons and a popup |
| [`zen_screen`](zen_screen/plugin.py) | 3 | taking the whole screen and handing it back |
| [`quick_setup`](quick_setup/plugin.py) | 5 | the photographer's presets, white balance, dynamic range and self-timer in one popup; reacting to `photo_taken`, `sleep` and `preset_applied` |
| [`pocket`](pocket/plugin.py) | 5 | a phone-like screen with nothing on the picture: four quick settings, dials to slide, a Controls list and the last photos, all in a dock beside it, so a viewfinder can sit over the picture; slow drawing kept in `on_tick`, and a layout that makes way for the camera's messages and its Long Exposure and Brenizer screens |
| [`needle_meter`](needle_meter/plugin.py) | 5 | a swinging light meter drawn with plain OpenCV calls (`ui.art`), and the photographer's own swipes and double tap put to use (`ui.gestures`) |

Run one to see it:

```
python3 wlvsdk.py run examples/hud_badge --out hud.png
python3 wlvsdk.py check examples/custom_ui -v
```

To build on one, copy its folder into `plugins/`, rename the folder **and**
the `"id"` in `PLUGIN` to the same new id, and set `"version"`.
