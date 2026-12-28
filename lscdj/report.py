"""Set analysis without lamps: process a recording (or track) in one go, much faster than live.

Uses exactly the same analysis and light show as the live show, and writes an HTML report with a
timeline of the whole set and a preview: play the recording and watch the lamps move along.
"""
import base64
import json
import math
import os
import sys
import time
from urllib.parse import quote

import numpy as np

from . import __version__, runtime
from .audio import AudioFileError, file_blocks, open_audio_file
from .engine import MODE_NAMES, Engine
from .show import LEVEL_NAMES
from .util import hsv_to_rgb8, mmss

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
MODES = ["ambient", "groove", "buildup", "drop", "silence", "calibrate"]


def _b64(a):
    return base64.b64encode(np.ascontiguousarray(a).tobytes()).decode("ascii")


class Cancelled(Exception):
    """The analysis was stopped (the app's Cancel button)."""


def analyze_file(path, n_lamps=3, style="mix", theme="auto", max_brightness=1.0, phrase=8, use_key=True,
                 sens=1.0, rate=20.0, block=512, progress=True, on_progress=None, stop=None, rekordbox=None):
    """Process an audio file. Returns a dict with time series, events and metadata.

    on_progress(seconds done, total seconds or None) is called a few times per second;
    setting the `stop` event raises Cancelled. rekordbox = settings for the rekordbox library ("rekordbox",
    "rekordbox_folder", as in settings.json); None = from the sound alone.
    """
    af = open_audio_file(path)
    sr = af.sr
    rbx = _rekordbox(rekordbox, sr, phrase, use_key) if rekordbox is not None else None
    runtime.set_logging(False)            # the analysis does not write to the live show's log
    eng = Engine(sr, block, n_lamps, latency_ms=0.0, style=style, theme=theme, max_brightness=max_brightness,
                 phrase=phrase, use_key=use_key, sens=sens, rbx=rbx, now=0.0, max_events=None, log_events=False)
    dur_est = getattr(af, "duration", None)
    cols, modes, intensity, energy, loudness, bpm, kick = [], [], [], [], [], [], []
    fx, keys, beats = [], [], []
    step = 1.0 / rate
    next_t = 0.0
    peak_rms = 0.0
    kicked = False
    last_fx = last_key = None
    t0 = time.perf_counter()
    last_print = 0.0
    k = 0
    try:
        for blk in file_blocks(af, block):
            k += 1
            now = k * block / sr
            res = eng.step(blk, now)
            if res is None:
                continue
            ev, out = res
            if ev["tick"]:
                # where the program expects this beat (the light is sent 'lead' earlier)
                bt = ev["t"] + eng.an.lead if eng.rbx_on else eng.an.clock.last_fired
                if bt is None or abs(bt - ev["t"]) > 0.5:
                    bt = ev["t"]
                beats.append(int(round(max(0.0, bt) * 1000.0)) * 2 + (1 if ev["downbeat"] else 0))
            peak_rms = max(peak_rms, ev["rms"])
            kicked = kicked or ev["beat"]
            lab = eng.show.fx_label
            if lab != last_fx:
                fx.append([round(ev["t"], 2), lab])
                last_fx = lab
            kn = ev["key_name"]
            if kn != last_key:
                keys.append([round(ev["t"], 2), kn])
                last_key = kn
            while ev["t"] >= next_t:
                for c in out:
                    cols.extend(hsv_to_rgb8(c))
                modes.append(MODES.index(eng.show.mode) if eng.show.mode in MODES else 0)
                intensity.append(eng.show.intensity)
                energy.append(int(max(0.0, min(1.0, ev["energy"])) * 255))
                db = 20.0 * math.log10(peak_rms + 1e-9)
                loudness.append(int(max(0.0, min(1.0, (db + 60.0) / 60.0)) * 255))
                bpm.append(int(round(ev["bpm"] * 10)))
                kick.append(1 if kicked else 0)
                peak_rms = 0.0
                kicked = False
                next_t += step
            if (progress or on_progress) and time.perf_counter() - last_print > (0.5 if progress else 0.25):
                last_print = time.perf_counter()
                if progress:
                    _progress(ev["t"], dur_est, last_print - t0)
                if on_progress:
                    on_progress(ev["t"], dur_est)
                if stop is not None and stop.is_set():
                    raise Cancelled()
    finally:
        runtime.set_logging(True)
        if rbx is not None:
            rbx.close()
    elapsed = time.perf_counter() - t0
    duration = k * block / sr
    if progress:
        _progress(duration, duration, elapsed)
        sys.stdout.write("\n")
    return {
        "meta": {"file": os.path.basename(path), "path": os.path.abspath(path), "duration": round(duration, 2),
                 "rate": rate, "lamps": n_lamps, "version": __version__, "style": eng.show.style,
                 "theme": eng.show.theme, "made": time.strftime("%Y-%m-%d %H:%M"),
                 "rekordbox": rbx is not None, "elapsed": round(elapsed, 1), "speed": round(duration / max(elapsed, 1e-6), 1)},
        "colors": np.array(cols, np.uint8), "mode": np.array(modes, np.uint8),
        "intensity": np.array(intensity, np.uint8), "energy": np.array(energy, np.uint8),
        "loudness": np.array(loudness, np.uint8), "bpm": np.array(bpm, np.uint16), "kick": np.array(kick, np.uint8),
        "beats": np.array(beats, np.uint32),
        "events": list(eng.events), "fx": fx, "keys": keys,
        "jumps": dict(eng.show.jumps), "offbeats": dict(eng.show.offbeats), "errors": eng.errors,
    }


def _rekordbox(cfg, sr, phrase, use_key):
    """The rekordbox library for an analysis, or None when it is off or can't be used."""
    from .rekordbox_db import LibraryError
    from .rekordbox_sync import from_settings
    sync = from_settings(cfg, sr, phrase=phrase, use_key=use_key, threaded=False)
    try:
        if sync is not None:
            sync.prepare()
        return sync
    except (LibraryError, OSError, ValueError):
        return None


def _progress(t, total, elapsed):
    if total:
        p = min(1.0, t / total)
        eta = elapsed / max(p, 1e-6) - elapsed
        bar = "#" * int(30 * p) + "-" * (30 - int(30 * p))
        sys.stdout.write(f"\r  [{bar}] {100 * p:5.1f}%  {mmss(t)} / {mmss(total)}  about {mmss(eta)} left   ")
    else:
        sys.stdout.write(f"\r  {mmss(t)} processed ({t / max(elapsed, 1e-6):.0f}x faster than live)   ")
    sys.stdout.flush()


def summarize(res):
    """Summary of an analysis (for the terminal and the top of the report)."""
    rate = res["meta"]["rate"]
    modes = res["mode"]
    n = max(1, len(modes))
    share = {MODE_NAMES[m]: round(100.0 * float(np.sum(modes == i)) / n, 1) for i, m in enumerate(MODES)
             if np.any(modes == i)}
    bpm = res["bpm"].astype(float) / 10.0
    grooving = (modes == 1) | (modes == 3)
    b = bpm[grooving & (bpm > 0)]
    if not len(b):
        b = bpm[bpm > 0]
    tempo = None
    if len(b):
        tempo = {"median": round(float(np.median(b)), 1), "min": round(float(np.percentile(b, 3)), 1),
                 "max": round(float(np.percentile(b, 97)), 1)}
    # keys: how long each key was detected
    keys = res["keys"]
    dur = res["meta"]["duration"]
    kd = {}
    for i, (t, kn) in enumerate(keys):
        t_end = keys[i + 1][0] if i + 1 < len(keys) else dur
        if kn and kn != "--":
            kd[kn] = kd.get(kn, 0.0) + (t_end - t)
    top_keys = [k for k, _ in sorted(kd.items(), key=lambda x: -x[1])[:4]]
    ev = res["events"]
    drops = [e for e in ev if e["kind"] == "drop"]
    cancels = [e for e in ev if e["kind"] == "drop_cancel"]
    buildups = [e for e in ev if e["kind"] == "mode" and e["text"] == MODE_NAMES["buildup"]]
    breakdowns = 0
    prev = None
    for m in modes:
        if prev in (1, 3) and m == 0:
            breakdowns += 1
        prev = m
    tracks = [e["text"].split(": ", 1)[-1] for e in ev if e["kind"] == "track"]
    lv = np.bincount(res["intensity"], minlength=3) / n * 100.0
    return {
        "duration": dur, "tempo": tempo, "keys": top_keys, "time_per_part": share,
        "drops": len(drops), "drop_times": [d["t"] for d in drops], "drops_cancelled": len(cancels),
        "buildups": len(buildups), "breakdowns": breakdowns, "tracks": tracks,
        "levels": {LEVEL_NAMES[i]: round(float(lv[i]), 1) for i in range(3)},
        "flicker": sum(res["jumps"].values()), "flicker_per_effect": res["jumps"],
        "offbeat_accents": sum(res["offbeats"].values()),
        "speed": res["meta"]["speed"], "compute_time": res["meta"]["elapsed"], "errors": res["errors"],
        "per_second": rate,
    }


def print_summary(res, summ):
    m = res["meta"]
    print(f"\n{m['file']}  ({mmss(m['duration'])}, processed in {m['elapsed']:.0f} s = {m['speed']:.0f}x faster "
          "than live)\n")
    t = summ["tempo"]
    if t:
        rng = f" (from {t['min']:.1f} to {t['max']:.1f})" if t["max"] - t["min"] >= 0.5 else ""
        print(f"  Tempo        {t['median']:.1f} BPM{rng}")
    else:
        print("  Tempo        not found (no kick?)")
    print(f"  Key          {', '.join(summ['keys']) or 'unknown'}")
    parts = ", ".join(f"{k} {v:.0f}%" for k, v in sorted(summ["time_per_part"].items(), key=lambda x: -x[1]))
    print(f"  Parts        {parts}")
    print("  Level        " + ", ".join(f"{k} {v:.0f}%" for k, v in summ["levels"].items()))
    dt = ", ".join(mmss(x) for x in summ["drop_times"][:12]) + (" ..." if len(summ["drop_times"]) > 12 else "")
    print(f"  Drops        {summ['drops']}" + (f"  ({dt})" if summ["drops"] else ""))
    if summ["drops_cancelled"]:
        print(f"               {summ['drops_cancelled']} cancelled (single bass hit)")
    print(f"  Buildups     {summ['buildups']}")
    print(f"  Breakdowns   {summ['breakdowns']}")
    if m.get("rekordbox"):
        print(f"  rekordbox    {len(summ['tracks'])} track(s) recognized")
        for name in summ["tracks"][:40]:
            print(f"               {name}")
    if summ["flicker"]:
        per = ", ".join(f"{k} {v}x" for k, v in sorted(summ["flicker_per_effect"].items(), key=lambda x: -x[1])[:4])
        print(f"  Flicker      {summ['flicker']}x between the beats ({per})")
    else:
        print("  Flicker      no jumps between the beats")
    if summ["errors"]:
        print(f"  Note: {summ['errors']} error(s) caught during the analysis")


def default_report_path(audio_path):
    base, _ = os.path.splitext(audio_path)
    return base + ".lightshow.html"


def default_marks_path(audio_path):
    base, _ = os.path.splitext(audio_path)
    return base + ".marks.json"


def load_marks(path):
    """Marks saved from a report: drops the listener says were missed or false. None if unusable."""
    try:
        with open(path, encoding="utf-8") as f:
            m = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(m, dict):
        return None
    out = {"missed": [], "false": [], "detected": []}
    for k in out:
        v = m.get(k, [])
        if isinstance(v, list):
            out[k] = sorted(float(x) for x in v if isinstance(x, (int, float)) and not isinstance(x, bool))
    out["note"] = str(m.get("note", ""))[:2000]
    return out


def score_marks(drops, marks, tol=1.0):
    """Compare detected drop times with the listener's marks.

    The real drops are the ones detected when the marks were made, minus the ones marked false,
    plus the ones marked missed. Returns found/missed/false lists (times) and the counts.
    """
    def near(t, ts):
        return any(abs(t - x) <= tol for x in ts)

    real = [t for t in marks["detected"] if not near(t, marks["false"])] + list(marks["missed"])
    real.sort()
    found = [t for t in real if near(t, drops)]
    missed = [t for t in real if not near(t, drops)]
    false = [t for t in drops if not near(t, real)]
    return {"real": len(real), "found": found, "missed": missed, "false": false}


def print_score(sc):
    if not sc["real"] and not sc["false"]:
        print("  Your marks   no drops in this recording")
        return
    pct = f" ({100.0 * len(sc['found']) / sc['real']:.0f}%)" if sc["real"] else ""
    print(f"  Your marks   {len(sc['found'])} of {sc['real']} real drops found{pct}")
    if sc["missed"]:
        print("               missed: " + ", ".join(mmss(t) for t in sc["missed"][:12]))
    if sc["false"]:
        print(f"               {len(sc['false'])} false: " + ", ".join(mmss(t) for t in sc["false"][:12]))


def write_report(res, summ, out_path, marks=None):
    """Write the HTML report (one file, works without internet)."""
    meta = dict(res["meta"])
    audio_abs = meta.pop("path")
    try:
        rel = os.path.relpath(audio_abs, os.path.dirname(os.path.abspath(out_path)) or ".")
    except ValueError:                    # Windows: report and audio on different drives
        rel = audio_abs
    meta["audio"] = "/".join(quote(p) for p in rel.replace("\\", "/").split("/"))
    if os.path.isabs(rel):
        meta["audio"] = "file:///" + meta["audio"].lstrip("/")
    data = {
        "meta": meta, "summary": summ,
        "colors": _b64(res["colors"]), "mode": _b64(res["mode"]), "intensity": _b64(res["intensity"]),
        "energy": _b64(res["energy"]), "loudness": _b64(res["loudness"]),
        "bpm": _b64(res["bpm"].astype("<u2")), "kick": _b64(res["kick"]),
        "beats": _b64(res["beats"].astype("<u4")),
        "events": res["events"], "fx": res["fx"], "keys": res["keys"],
        "jumps": res["jumps"], "offbeats": res["offbeats"], "marks": marks,
    }
    js = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    with open(os.path.join(WEB_DIR, "report.html"), encoding="utf-8") as f:
        page = f.read()
    title = f"Light show: {meta['file']}"
    page = page.replace("__TITLE__", _html_escape(title)).replace("__DATA__", js)
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(page)
    os.replace(tmp, out_path)
    return out_path


def _html_escape(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def make_report(path, n_lamps=3, style="mix", theme="auto", max_brightness=1.0, phrase=8, use_key=True,
                sens=1.0, report_path=None, marks_path=None, progress=False, on_progress=None, stop=None,
                rekordbox=None):
    """Analyze a recording and write its HTML report. Returns (res, summ, report path, marks score or None).

    Marks (missed/false drops from an earlier report) are read from marks_path, or from
    <recording>.marks.json when it exists.
    """
    out = report_path or default_report_path(path)
    mp = marks_path or default_marks_path(path)
    marks = load_marks(mp) if os.path.exists(mp) else None
    res = analyze_file(path, n_lamps=n_lamps, style=style, theme=theme, max_brightness=max_brightness,
                       phrase=phrase, use_key=use_key, sens=sens, progress=progress, on_progress=on_progress,
                       stop=stop, rekordbox=rekordbox)
    if res["meta"]["duration"] < 1.0:
        raise AudioFileError("the file is (almost) empty")
    summ = summarize(res)
    sc = None
    if marks is not None:
        sc = score_marks(summ["drop_times"], marks)
        summ["marks_score"] = {"real": sc["real"], "found": len(sc["found"]), "missed": sc["missed"],
                               "false": sc["false"]}
    write_report(res, summ, out, marks)
    return res, summ, out, sc


def cmd_analyze(args):
    from .settings import count_lamps, load_settings
    cfg = load_settings()
    n_lamps = args.lamp_count or count_lamps(args.lamps)
    style = args.style or cfg.get("style", "mix")
    theme = args.theme or cfg.get("theme", "auto")
    maxb = cfg.get("max_brightness", 1.0)
    if args.marks and load_marks(args.marks) is None:
        sys.exit(f"Cannot read the marks in {args.marks}.")
    print(f"Analyzing {args.file}  ({n_lamps} lamps, style {style}, colours {theme})")
    try:
        res, summ, out, sc = make_report(args.file, n_lamps=n_lamps, style=style, theme=theme,
                                         max_brightness=maxb, phrase=args.phrase, use_key=not args.no_key,
                                         sens=args.sens, report_path=args.report, marks_path=args.marks,
                                         progress=True, rekordbox=None if args.no_rekordbox else cfg)
    except AudioFileError as e:
        sys.exit(f"Cannot read {args.file}: {e}")
    except KeyboardInterrupt:
        sys.exit("\nStopped.")
    print_summary(res, summ)
    if sc is not None:
        print_score(sc)
    print(f"\nReport: {os.path.abspath(out)}")
    if not args.no_open:
        open_in_browser(out)


def open_in_browser(path):
    """Open a file (the report) in the default browser."""
    try:
        import pathlib
        import webbrowser
        webbrowser.open(pathlib.Path(path).resolve().as_uri())
        return True
    except Exception:
        return False
