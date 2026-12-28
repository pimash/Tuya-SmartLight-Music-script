"""Command line: app (the default), setup, test, audio, run, analyze and check.

Start it with  python lsc_dj.py <command>  (or python -m lscdj <command>); without a command the app opens.
"""
import argparse
import json
import os
import queue
import sys
import threading
import time

from . import __version__, runtime
from .audio import AudioSource, list_audio
from .engine import MAX_LATENCY_MS, Engine
from .lamps import DP_MODES, Bulb
from .live import apply_commands
from .runtime import LOG_PATH, PreciseTimers, log
from .settings import LAMPS, SETTINGS, count_lamps, load_lamps, load_settings, migrate, save_settings, web_token
from .show import STYLES, THEMES
from .util import ansi
from .video_timing import ShowMemory

DEFAULT_WEB_PORT = 8765
TUYA_PORT = 6668


# --------------------------------------------------------------------------
# Keyboard (without Enter), only used in calibration mode
# --------------------------------------------------------------------------
def start_keys(q):
    if os.name == "nt":
        import msvcrt

        def loop():
            while runtime.running():
                if msvcrt.kbhit():
                    q.put(msvcrt.getwch())
                time.sleep(0.02)
        threading.Thread(target=loop, daemon=True).start()
        return lambda: None

    if not sys.stdin.isatty():
        return lambda: None
    import select
    import termios
    import tty
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    tty.setcbreak(fd)

    def loop():
        while runtime.running():
            r, _, _ = select.select([sys.stdin], [], [], 0.05)
            if r:
                q.put(sys.stdin.read(1))
    threading.Thread(target=loop, daemon=True).start()
    return lambda: termios.tcsetattr(fd, termios.TCSADRAIN, old)


def _chain(first, gen):
    yield first
    yield from gen


# --------------------------------------------------------------------------
# setup / test / audio
# --------------------------------------------------------------------------
def cmd_setup(args):
    from .tuya import build_lamps, scan_network
    if not os.path.exists(args.devices):
        sys.exit(f"{args.devices} not found. Add your lamps in the app (Lamps page), "
                 "or run this first: python -m tinytuya wizard")
    with open(args.devices, encoding="utf-8") as f:
        devs = json.load(f)
    known = {}
    if os.path.exists("snapshot.json"):
        with open("snapshot.json", encoding="utf-8") as f:
            for d in json.load(f).get("devices", []):
                known[d.get("id")] = d
    found = dict(known)
    found.update(scan_network(out=print))
    existing = []
    if os.path.exists(args.out):
        try:
            with open(args.out, encoding="utf-8") as f:
                existing = json.load(f)
        except ValueError:
            existing = []
    out = build_lamps(devs, found, existing if isinstance(existing, list) else [], include_all=args.all)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    print(f"\n{len(out)} lamp(s) saved to {args.out}:")
    for l in out:
        print(f"  - {l['name']:<25} ip={l['ip'] or '??':<15} v{l['version']}")
    if any(not l["ip"] for l in out):
        print(f"\nNote: no IP address was found for some lamps. Fill it in yourself in {args.out} "
              "(your router shows it), or make sure they are switched on and run setup again.")
    print("\nThe order in the file is the order of the lamps in the room (left to right): "
          "with 3 lamps the second one does the bass, so put the middle lamp second.")


def cmd_test(args):
    from .checks import lamp_test
    migrate()
    lamps = load_lamps(args.lamps)
    dp = args.dp or load_settings().get("dp", "colour")
    print(f"Control mode: {dp}")
    try:
        lamp_test(lamps, dp, out=print)
    except KeyboardInterrupt:
        pass
    finally:
        runtime.stop()


def cmd_audio(args):
    try:
        list_audio()
    except ImportError:
        sys.exit("The 'soundcard' package is missing. Install it with: pip install -r requirements.txt")


# --------------------------------------------------------------------------
# run: the live show
# --------------------------------------------------------------------------
def _start_dashboard(port, cfg):
    from .dashboard import Dashboard, print_qr
    try:
        dash = Dashboard(port=port, token=web_token(cfg)).start()
    except OSError as e:
        print(f"Dashboard not started: port {port} is not available ({e}).\n"
              f"   Is LSC DJ Sync already running? Otherwise pick another port with --web-port {port + 1}.\n")
        return None
    local, lan = dash.urls()
    print("Dashboard (also on your phone, same wifi):")
    for u in lan:
        print(f"   {u}")
    print(f"   {local}   (on this PC)")
    if lan and print_qr(lan[0]):
        print("   Scan the QR code with your phone's camera.")
    if os.name == "nt":
        print("   If Windows asks about the firewall: allow 'Private networks', otherwise your phone can't connect.")
    print()
    log(f"dashboard on port {dash.port}")
    return dash


def cmd_run(args):
    if os.name == "nt":
        os.system("")  # turn on ANSI colours in the Windows console
    migrate()
    cfg = load_settings()
    dp = args.dp or cfg.get("dp", "colour")
    if dp not in DP_MODES:
        dp = "colour"
    lat_ms = args.latency if args.latency is not None else float(cfg.get("latency_ms", 100.0))
    if not 0.0 <= lat_ms <= MAX_LATENCY_MS:
        print(f"Latency {lat_ms:.0f} ms is outside 0-{MAX_LATENCY_MS:.0f} ms; using the nearest limit.")
    style = args.style or cfg.get("style", "mix")
    theme = args.theme or cfg.get("theme", "auto")
    max_b = args.max_brightness if args.max_brightness is not None else float(cfg.get("max_brightness", 1.0))
    gamma = args.gamma if args.gamma is not None else float(cfg.get("gamma", 1.0))
    if args.sim:
        n_sim = args.sim_count or count_lamps(args.lamps)
        lamps = [{"name": f"sim{i + 1}"} for i in range(n_sim)]
    else:
        lamps = load_lamps(args.lamps)
    persist = not args.sim and not args.file
    bulbs = [Bulb(l, dp, args.max_rate, sim=args.sim, gamma=gamma) for l in lamps]
    for b in bulbs:
        b.start()                                           # lamps connect while the audio opens
    if not args.sim:
        from .discover import AddressWatcher
        AddressWatcher(bulbs, threading.Event()).start()    # follows lamps that got a new IP address

    log(f"=== start LSC DJ Sync {__version__} ===")
    inp = args.input
    if inp and inp.lower() == "default":
        inp = None
        save_settings({"input": None, "input_loopback": None})
    elif inp and not args.file:
        save_settings({"input": inp, "input_loopback": None})  # remembered for next time
    elif not inp and not args.mic and not args.file and cfg.get("input"):
        inp = cfg["input"]
        print(f"Saved audio input: {inp}   (pick another: --input ...; back to default: --input default)")
    src = AudioSource(input_name=inp, mic=args.mic, wav_path=args.file, rec_path=args.record,
                      input_loopback=cfg.get("input_loopback") if inp and inp == cfg.get("input") else None)
    gen = src.blocks()
    try:
        first = next(gen)
    except StopIteration:
        sys.exit("No audio received (empty file?).")
    except ImportError:
        sys.exit("The 'soundcard' package is missing. Install it with: pip install -r requirements.txt")

    rbx = None
    if args.osc:
        from .rekordbox import OscIn, RbxSync
        try:
            osc = OscIn(args.osc)
        except OSError as e:
            sys.exit(f"Cannot listen on UDP port {args.osc}: {e}")
        osc.start()
        rbx = RbxSync(osc, deck=args.osc_deck, phrase=args.phrase)
        print(f"rekordbox link: listening on UDP port {args.osc} (deck '{args.osc_deck}'). "
              "No data = automatically back to the audio analysis.")
    elif not args.no_rekordbox:
        from .rekordbox_sync import from_settings
        rbx = from_settings(cfg, src.sr, phrase=args.phrase, use_key=not args.no_key)

    now = time.monotonic()
    engine = Engine(src.sr, src.block, len(bulbs), lat_ms, max_rate=args.max_rate, safe=args.safe,
                    phrase=args.phrase, use_key=not args.no_key, sens=args.sens, style=style, theme=theme,
                    max_brightness=max_b, rbx=rbx, now=now)
    dash = None if args.no_web else _start_dashboard(args.web_port or int(cfg.get("web_port", DEFAULT_WEB_PORT)), cfg)
    if dash is not None:
        engine.memory = dash.memory = ShowMemory(src.sr, src.block)

    keys = queue.Queue()
    restore = start_keys(keys) if args.calibrate else (lambda: None)
    print(f"LSC DJ Sync {__version__} started. Everything is automatic. Stop: Ctrl+C\n")
    if args.record:
        print(f"Recording to {args.record} (replay it exactly afterwards with: run --sim --file {args.record})\n")
    log(f"settings: dp={dp} latency={engine.latency_ms}ms style={engine.show.style} theme={engine.show.theme} "
        f"lamps={len(bulbs)} gamma={gamma} input={inp or ('mic' if args.mic else ('file' if args.file else 'loopback'))}")
    print(f"Control mode: {dp}   latency: {engine.latency_ms} ms   style: {engine.show.style}   "
          f"colours: {engine.show.theme}\n")
    if args.safe:
        print("Safe mode: at most 3 flashes per second.\n")
    if args.calibrate:
        engine.show.calib = True
        print("CALIBRATE: play a track with a clear kick. All lamps flash white on the beat.\n"
              "  Flash comes AFTER the kick  -> press [  (10 ms earlier)  or  {  (50 ms earlier)\n"
              "  Flash comes BEFORE the kick -> press ]  (10 ms later)    or  }  (50 ms later)\n"
              "  Flash comes BETWEEN the kicks (on the 'and') -> press h  (half a beat)\n"
              "  m = try another control mode (colour / control / music): pick the tightest\n"
              "  q = stop and save\n"
              "  (The same buttons are on the dashboard.)\n")

    extra = {"dp": dp, "version": __version__}
    last_print = 0.0
    beat_flash = 0.0
    try:
        with PreciseTimers():
            for block in _chain(first, gen):
                now = time.monotonic()
                if dash is not None:
                    cmds = dash.pending()
                    if cmds:
                        state = {"dp": dp, "extra": extra}
                        apply_commands(cmds, engine, bulbs, state, now, persist)
                        dp = state["dp"]
                while not keys.empty():                 # calibration mode only
                    k = keys.get().lower()
                    if k == "q":
                        runtime.stop()
                    elif k in "[{":
                        engine.set_latency(engine.latency_ms + (50 if k == "{" else 10))
                    elif k in "]}":
                        engine.set_latency(engine.latency_ms - (50 if k == "}" else 10))
                    elif k == "h":
                        engine.shift_half_beat()
                    elif k == "m" and not args.sim:
                        dp = DP_MODES[(DP_MODES.index(dp) + 1) % len(DP_MODES)] if dp in DP_MODES else "colour"
                        extra["dp"] = dp
                        for b in bulbs:
                            b.set_mode(dp)
                if not runtime.running():
                    break

                res = engine.step(block, now)
                if res is None:
                    continue
                ev, colours = res
                show = engine.show
                for b, c in zip(bulbs, colours):
                    b.set_target(c, show.urgent, ev["tick_eta"])
                if dash is not None and dash.want_publish(now):
                    dash.publish(engine.snapshot(bulbs, extra), now)

                if ev["beat"]:
                    beat_flash = now
                if now - last_print > 0.08:
                    last_print = now
                    dot = "●" if now - beat_flash < 0.1 else " "
                    conn = sum(1 for b in bulbs if b.ok)
                    sw = "".join(ansi(c) for c in colours[:8])
                    src_tag = "RBX" if engine.rbx_on else ("rbx?" if rbx and args.osc else "")
                    if show.calib:
                        line = (f"\rCALIBRATE {ev['bpm']:5.1f} BPM {dot} | latency {engine.latency_ms:3d} ms "
                                f"| mode {dp:<7} | {conn}/{len(bulbs)} ok {sw}      ")
                    else:
                        line = (f"\r{show.mode.upper():<9} {ev['bpm']:5.1f} BPM {dot} {src_tag:<4}| "
                                f"{show.fx_label[:22]:<22} | {ev['key_name']:<3} {ev['bar_pos'] + 1}/{args.phrase} | "
                                f"E{ev['energy']:.1f} G{ev['groove']:.1f} V{ev['vocal']:.1f} | "
                                f"lat {engine.latency_ms:3d} | {conn}/{len(bulbs)} ok {sw}   ")
                    sys.stdout.write(line)
                    sys.stdout.flush()
    except KeyboardInterrupt:
        pass
    finally:
        runtime.stop()
        restore()
        src.close()
        if hasattr(rbx, "close"):
            rbx.close()
        if dash is not None:
            dash.stop()
        _exit_summary(engine, bulbs, dp, gamma, persist)


def _exit_summary(engine, bulbs, dp, gamma, persist):
    show = engine.show
    log("stopped" + (f" ({engine.errors} errors caught)" if engine.errors else ""))
    print("\nStopped.")
    if engine.errors:
        print(f"Note: {engine.errors} error(s) caught; details in {LOG_PATH}.")
    if not show.jumps:
        print("Flicker check: no jumps between the beats.")
    else:
        tot = sum(show.jumps.values())
        print(f"Flicker check (jumps BETWEEN the beats, total {tot}):")
        for lab, c in sorted(show.jumps.items(), key=lambda x: -x[1])[:6]:
            print(f"   {c:4d}x  {lab}")
    for b in bulbs:
        if getattr(b, "reconnects", 0) > 1:
            print(f"   {b.name}: reconnected {b.reconnects - 1}x (wifi)")
    if persist:
        st = {"latency_ms": engine.latency_ms, "dp": dp, "style": show.style, "theme": show.theme,
              "max_brightness": round(engine.max_brightness, 2), "gamma": gamma}
        if save_settings(st):
            print(f"Saved to {SETTINGS}: latency {engine.latency_ms} ms, mode {dp}, style {show.style}, "
                  f"colours {show.theme} (used automatically next time).")
    for b in bulbs:
        if not b.ok and b.err:
            print(f"  {b.name}: {b.err}")


# --------------------------------------------------------------------------
# check: is everything ready for a set?
# --------------------------------------------------------------------------
def cmd_check(args):
    from . import checks
    print(f"LSC DJ Sync {__version__}: checking whether everything is ready for a set\n")
    res = checks.Results(out=print)
    port = args.web_port or int(load_settings().get("web_port", DEFAULT_WEB_PORT))
    checks.collect(res, lamps_path=args.lamps, port=port, lamps=not args.no_lamps, audio=not args.no_audio)
    print()
    print(res.summary())
    if res.problems:
        sys.exit(1)


# --------------------------------------------------------------------------
# command line
# --------------------------------------------------------------------------
def build_parser():
    p = argparse.ArgumentParser(prog="lsc_dj.py",
                                description=f"LSC Smart Connect (Tuya) DJ light sync {__version__}")
    p.add_argument("--version", action="version", version=f"LSC DJ Sync {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="command")

    g = sub.add_parser("app", aliases=["gui"], help="open the app window (the default without a command)")
    g.add_argument("--web-port", type=int, default=None, help=f"port of the app and dashboard (default {DEFAULT_WEB_PORT})")
    g.add_argument("--no-window", action="store_true", help="don't open a window; only print the link")

    s = sub.add_parser("setup", help=f"make {LAMPS} from tinytuya's devices.json")
    s.add_argument("--devices", default="devices.json")
    s.add_argument("--out", default=LAMPS)
    s.add_argument("--all", action="store_true", help="also include devices that are not lamps")

    t = sub.add_parser("test", help="test the lamps (colours, response time, speed)")
    t.add_argument("--lamps", default=LAMPS)
    t.add_argument("--dp", choices=DP_MODES, default=None)

    sub.add_parser("audio", help="list audio devices")

    r = sub.add_parser("run", help="start the light show")
    r.add_argument("--lamps", default=LAMPS)
    r.add_argument("--dp", choices=DP_MODES, default=None,
                   help="how colours are sent; 'control'/'music' jump instantly, 'colour' lets some lamps "
                        "fade by themselves (slower). Default: saved choice, otherwise colour")
    r.add_argument("--input", help="part of the audio device name (remembered; 'default' = back to default)")
    r.add_argument("--mic", action="store_true", help="microphone instead of loopback")
    r.add_argument("--file", help="play an audio file as input (WAV; mp3/flac with ffmpeg), for testing")
    r.add_argument("--sens", type=float, default=1.0, help="beat sensitivity (0.3-3)")
    r.add_argument("--max-rate", type=float, default=10.0, help="max. updates per second per lamp")
    r.add_argument("--latency", type=float, default=None,
                   help="ms the light is sent ahead of the beat (wifi + lamp delay); "
                        "default: the saved value, otherwise 100")
    r.add_argument("--style", choices=STYLES, default=None,
                   help="calm = soft pulse; mix = default; wild = deep pulse and more patterns")
    r.add_argument("--theme", choices=list(THEMES), default=None,
                   help="colours: auto follows the mood of the music, the others are fixed palettes")
    r.add_argument("--max-brightness", type=float, default=None, metavar="0.05-1",
                   help="maximum brightness (e.g. 0.6 in a small room)")
    r.add_argument("--gamma", type=float, default=None,
                   help="brightness curve: 1 = linear (default), 1.8-2.2 = dimming looks more even to the eye")
    r.add_argument("--record", metavar="FILE.wav",
                   help="record what the program hears (to replay it exactly later with --sim --file)")
    r.add_argument("--calibrate", action="store_true",
                   help="only a white flash on the beat, to tune the latency and control mode")
    r.add_argument("--safe", action="store_true",
                   help="safe mode: at most 3 flashes per second (photosensitive epilepsy)")
    r.add_argument("--osc", type=int, default=0, metavar="PORT",
                   help="optional: listen to rkbx_link (rekordbox) via OSC on this UDP port, e.g. 8000")
    r.add_argument("--no-rekordbox", action="store_true", help="don't use the rekordbox library: only the sound")
    r.add_argument("--osc-deck", default="master", help="which deck: master (default), 1, 2, 3 or 4")
    r.add_argument("--phrase", type=int, default=8, help="bars per phrase (default 8)")
    r.add_argument("--no-key", action="store_true", help="don't let the colour follow the key of the music")
    r.add_argument("--sim", action="store_true", help="no lamps, colours in the terminal")
    r.add_argument("--sim-count", type=int, default=None, help="number of simulated lamps (default: as in the lamp list, else 3)")
    r.add_argument("--web-port", type=int, default=None, help=f"port of the dashboard (default {DEFAULT_WEB_PORT})")
    r.add_argument("--no-web", action="store_true", help="don't start the dashboard")

    a = sub.add_parser("analyze", aliases=["analyse"],
                       help="analyze a recording of a set and make an HTML report with a light show preview")
    a.add_argument("file", help="audio file (WAV; mp3/flac/m4a when ffmpeg is installed)")
    a.add_argument("--report", metavar="FILE.html", help="where to write the report (default: next to the audio file)")
    a.add_argument("--lamp-count", type=int, default=None, help="number of lamps (default: as in the lamp list, else 3)")
    a.add_argument("--lamps", default=LAMPS)
    a.add_argument("--style", choices=STYLES, default=None)
    a.add_argument("--theme", choices=list(THEMES), default=None)
    a.add_argument("--phrase", type=int, default=8)
    a.add_argument("--no-key", action="store_true")
    a.add_argument("--sens", type=float, default=1.0)
    a.add_argument("--no-rekordbox", action="store_true", help="don't use the rekordbox library: only the sound")
    a.add_argument("--no-open", action="store_true", help="don't open the report in the browser")
    a.add_argument("--marks", metavar="FILE.json",
                   help="drops you marked in an earlier report (default: <recording>.marks.json if it exists); "
                        "shows how many real drops are found")

    c = sub.add_parser("check", help="check Python packages, lamps, audio and the dashboard port")
    c.add_argument("--lamps", default=LAMPS)
    c.add_argument("--web-port", type=int, default=None)
    c.add_argument("--no-lamps", action="store_true", help="skip contacting the lamps")
    c.add_argument("--no-audio", action="store_true", help="skip the audio check")
    return p


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if not argv:
        argv = ["app"]                     # no command (double-click): open the app
    args = build_parser().parse_args(argv)
    runtime.reset()
    if args.cmd in ("app", "gui"):
        from .app import cmd_app
        cmd_app(args)
    elif args.cmd == "setup":
        cmd_setup(args)
    elif args.cmd == "test":
        cmd_test(args)
    elif args.cmd == "audio":
        cmd_audio(args)
    elif args.cmd == "run":
        cmd_run(args)
    elif args.cmd in ("analyze", "analyse"):
        from .report import cmd_analyze
        migrate()
        cmd_analyze(args)
    elif args.cmd == "check":
        cmd_check(args)
