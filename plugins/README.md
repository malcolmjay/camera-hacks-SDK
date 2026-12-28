# Your plugins

`python3 wlvsdk.py new <id>` creates each plugin here as `plugins/<id>/plugin.py`.
The folder name is the plugin's id and must match `PLUGIN["id"]`.

`run` and `check` drive a temporary copy, so what a plugin saves is thrown
away afterwards. `run --keep-data` starts from and keeps its `data/` folder,
which `package` leaves out unless you pass `--with-data`. Everything else in
the folder goes in the ZIP, so write screen pictures to `dist/` instead.
This folder's contents (except this file) are ignored by the kit's
`.gitignore`; keep your plugins under your own version control.
