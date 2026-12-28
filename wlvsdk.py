#!/usr/bin/env python3
"""wlvsdk — build, check and package plugins for the WLV-01 camera.

  python3 wlvsdk.py doctor                   is this computer ready?
  python3 wlvsdk.py new <id> [--template T]  start a plugin in plugins/<id>/
  python3 wlvsdk.py new --list               the templates
  python3 wlvsdk.py run <dir> [--out png]    run it against the camera's host, render the screen
  python3 wlvsdk.py check <dir> [--out png]  the conformance check (exit 0 = ready to ship)
  python3 wlvsdk.py package <dir>... --out F build the ZIP the camera's Updates page installs
  python3 wlvsdk.py selftest                 check every template and example in this kit

Every command runs the camera firmware's own plugin host (sdk/wlv_host.py)
and the Updates page's own ZIP checks (sdk/wlv_zipcheck.py), so what passes
here is what the camera accepts.  See AGENTS.md (for coding agents) and
README.md (for people).
"""
import argparse
import json
import re
import shutil
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parent
if sys.version_info < (3, 10):
    sys.exit("wlvsdk needs Python 3.10 or newer (the camera runs 3.11).")
sys.path.insert(0, str(KIT))

ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
TEMPLATES = KIT / "templates"
EXAMPLES = KIT / "examples"
WORKSPACE = KIT / "plugins"


def _need_numpy_cv2():
    try:
        import numpy  # noqa: F401
        import cv2  # noqa: F401
    except ImportError as exc:
        sys.exit(f"wlvsdk needs numpy and OpenCV: {exc}\n"
                 f"  python3 -m pip install -r {KIT / 'requirements.txt'}")


def _overrides(items):
    out = {}
    for item in items or []:
        key, _, val = item.partition("=")
        try:
            out[key] = json.loads(val)
        except ValueError:
            out[key] = val
    return out


def _template_info(path):
    """(id, first docstring line) of a template, without running it."""
    import ast
    text = (path / "plugin.py").read_text(encoding="utf-8")
    tree = ast.parse(text)
    doc = (ast.get_docstring(tree) or "").splitlines()
    return doc[0] if doc else ""


# -- commands -------------------------------------------------------------------

def cmd_doctor(args):
    ok = True
    print(f"Python      {sys.version.split()[0]}  (camera: 3.11)")
    try:
        import numpy
        major = int(numpy.__version__.split(".")[0])
        flag = "" if major < 2 else "  ! the camera has numpy 1.24; numpy 2-only APIs will fail there"
        print(f"numpy       {numpy.__version__}{flag}")
    except ImportError:
        ok = False
        print("numpy       MISSING")
    try:
        import cv2
        print(f"OpenCV      {cv2.__version__}  (camera: 4.6 or 4.10)")
    except ImportError:
        ok = False
        print("OpenCV      MISSING")
    from sdk import harness
    ver = harness.kit_version()
    print(f"SDK         revision {ver.get('sdk_revision', '?')}, plugin API level "
          f"{ver.get('plugin_api_level', '?')}, host {ver.get('host_sha256', '?')}")
    if ok:
        import contextlib
        import io
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                host = harness.build_host()
            print(f"Camera host loads: plugin API level {host['_PLUGIN_API_VERSION']}")
        except Exception as exc:
            ok = False
            print(f"Camera host FAILED to load: {exc}")
    if not ok:
        print(f"\nInstall the requirements:  python3 -m pip install -r {KIT / 'requirements.txt'}")
    return 0 if ok else 1


def cmd_new(args):
    if args.list or not args.id:
        print("Templates (python3 wlvsdk.py new <id> --template NAME):")
        for t in sorted(p for p in TEMPLATES.iterdir() if (p / "plugin.py").is_file()):
            print(f"  {t.name:15s} {_template_info(t)}")
        return 0 if args.list else 2
    pid = args.id
    if not ID_RE.match(pid):
        sys.exit(f"{pid!r} is not a valid plugin id: 2-32 characters of a-z, 0-9 and _, starting with a letter")
    tdir = TEMPLATES / args.template
    if not (tdir / "plugin.py").is_file():
        sys.exit(f"no template {args.template!r}; see: python3 wlvsdk.py new --list")
    dest_root = Path(args.dir) if args.dir else WORKSPACE
    dest = dest_root / pid
    if dest.exists():
        sys.exit(f"{dest} already exists")
    text = (tdir / "plugin.py").read_text(encoding="utf-8")
    old_id = tdir.name
    text, n = re.subn(r'("id"\s*:\s*)"%s"' % re.escape(old_id), r'\1"%s"' % pid, text, count=1)
    if n != 1:
        sys.exit(f"template {args.template} does not declare its id literally")
    name = args.name or pid.replace("_", " ").capitalize()
    text = re.sub(r'("name"\s*:\s*)"[^"]*"', lambda m: m.group(1) + json.dumps(name), text, count=1)
    text = re.sub(r'("version"\s*:\s*)"[^"]*"', r'\1"0.1"', text, count=1)
    shutil.copytree(tdir, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "data"))
    (dest / "plugin.py").write_text(text, encoding="utf-8")
    print(f"created {dest}/plugin.py from the {args.template!r} template")
    print(f"next:  python3 {Path(sys.argv[0]).name} check {dest} --out dist/{pid}.png")
    return 0


def cmd_run(args):
    _need_numpy_cv2()
    from sdk import harness
    rec, _, _ = harness.run(args.plugin_dir, args.frames, args.out, _overrides(args.set),
                            quiet=not args.verbose, seconds=args.seconds,
                            photos=args.photos, taps=not args.no_taps, keep_data=args.keep_data)
    return 0 if rec is not None and rec.status == "loaded" else 1


def cmd_check(args):
    _need_numpy_cv2()
    from sdk import checks
    failed = False
    reports = []
    for d in args.plugin_dir:
        out = args.out
        if out and len(args.plugin_dir) > 1:
            out = str(Path(out).with_name(f"{Path(d).name}-{Path(out).name}"))
        report = checks.check(d, frames=args.frames, allow_review=args.allow_review,
                              pi_factor=args.pi_factor, out=out)
        reports.append(report)
        print(checks.format_report(report, verbose=args.verbose))
        if out and report.stats.get("png"):
            print(f"  screen: {out} (as the photographer sees it — look at it)")
        print()
        failed |= report.failed
    if args.json:
        Path(args.json).write_text(json.dumps([r.as_dict() for r in reports], indent=2))
    return 1 if failed else 0


def cmd_package(args):
    _need_numpy_cv2()
    from sdk import checks, wlv_zipcheck
    folders = [Path(d).resolve() for d in args.plugin_dir]
    if not args.skip_check:
        for d in folders:
            report = checks.check(d, frames=60, allow_review=args.allow_review, pi_factor=args.pi_factor)
            if report.failed:
                print(checks.format_report(report))
                print(f"\nNot packaged: {d.name} does not pass the check.")
                return 1
            print(f"{d.name}: check passed ({report.count('WARN')} warning(s))")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    done = checks.build_zip(folders, out, with_data=args.with_data)
    try:
        info = wlv_zipcheck.inspect_zip(out)
    except ValueError as exc:
        out.unlink(missing_ok=True)
        print(f"The camera's Updates page would refuse this ZIP: {exc}")
        return 1
    size = out.stat().st_size
    if size > wlv_zipcheck.MAX_ZIP:
        print(f"The ZIP is {size // (1024 * 1024)} MB; the Updates page takes {wlv_zipcheck.MAX_ZIP // (1024 * 1024)} MB")
        return 1
    print(f"wrote {out} ({size // 1024 or 1} KB): "
          + ", ".join(f"{p['id']} v{p['version']} ({dict(done).get(p['id'], 0)} files)" for p in info["plugins"]))
    if len(done) == 1 and done[0][1] == 1:
        print("Install: on the camera's web page open Plugins and drop this ZIP on 'Add a plugin someone gave you'.")
    else:
        print("Install: on the camera's web page open Plugins > Open Updates, upload this ZIP, choose Plugins.")
    return 0


def cmd_selftest(args):
    _need_numpy_cv2()
    from sdk import checks
    dirs = sorted(p for p in TEMPLATES.iterdir() if (p / "plugin.py").is_file())
    dirs += sorted(p for p in EXAMPLES.iterdir() if (p / "plugin.py").is_file())
    bad = 0
    for d in dirs:
        report = checks.check(d, frames=40)
        status = "FAILED" if report.failed else "ok"
        print(f"{d.relative_to(KIT)!s:32s} {status}  ({report.count('WARN')} warn)")
        if report.failed:
            bad += 1
            print(checks.format_report(report))
    print(f"\n{len(dirs) - bad} of {len(dirs)} templates and examples pass.")
    return 1 if bad else 0


def main(argv=None):
    # A Windows program reading this output (an agent, a redirect) gets the
    # legacy code page, which has no check mark and ended `check` in a crash.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="wlvsdk.py", description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog=__doc__.split("\n\n", 1)[1])
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("doctor", help="check Python, numpy, OpenCV and the camera host")
    p.set_defaults(fn=cmd_doctor)

    p = sub.add_parser("new", help="start a plugin from a template")
    p.add_argument("id", nargs="?", help="the plugin id (also its folder name)")
    p.add_argument("--template", "-t", default="overlay")
    p.add_argument("--name", help="the name shown on the camera")
    p.add_argument("--dir", help=f"where to create it (default: {WORKSPACE})")
    p.add_argument("--list", action="store_true", help="list the templates")
    p.set_defaults(fn=cmd_new)

    def common(p, frames):
        p.add_argument("--frames", type=int, default=frames)
        p.add_argument("--out", help="write the screen as a PNG, turned the way the photographer sees it (check: before it taps anything)")
        p.add_argument("--verbose", "-v", action="store_true")

    p = sub.add_parser("run", help="load and drive a plugin, print what it did")
    p.add_argument("plugin_dir")
    common(p, 120)
    p.add_argument("--seconds", type=float, help="run in real time for this long (timers, on_tick)")
    p.add_argument("--set", action="append", metavar="KEY=VALUE", help="override a setting (repeatable)")
    p.add_argument("--photos", type=int, metavar="N", help="save N photos (a jpg and a dng each) while it runs")
    p.add_argument("--no-taps", action="store_true", help="do not tap anything: the picture shows normal use")
    p.add_argument("--keep-data", action="store_true",
                   help="keep the plugin's data/ folder between runs, as switching the camera off and on does")
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("check", help="the conformance check; exit 0 means ready to ship")
    p.add_argument("plugin_dir", nargs="+")
    common(p, 200)
    p.add_argument("--allow-review", action="store_true",
                   help="accept findings that make the camera ask the photographer to approve the plugin")
    p.add_argument("--pi-factor", type=float, default=4.0,
                   help="how much slower the camera's CPU is than this computer (default 4, an estimate)")
    p.add_argument("--json", help="also write the report as JSON")
    p.set_defaults(fn=cmd_check)

    p = sub.add_parser("package", help="build the ZIP the camera's Updates page installs")
    p.add_argument("plugin_dir", nargs="+")
    p.add_argument("--out", required=True, help="the ZIP to write")
    p.add_argument("--with-data", action="store_true",
                   help="include data/ (used only on a first install)")
    p.add_argument("--skip-check", action="store_true", help="package without running the check")
    p.add_argument("--allow-review", action="store_true")
    p.add_argument("--pi-factor", type=float, default=4.0)
    p.set_defaults(fn=cmd_package)

    p = sub.add_parser("selftest", help="check every template and example in this kit")
    p.set_defaults(fn=cmd_selftest)

    args = ap.parse_args(argv)
    if not getattr(args, "fn", None):
        ap.print_help()
        return 2
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
