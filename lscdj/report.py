"""Set-analyse zonder lampen: een opname (of track) in één keer doorrekenen, veel sneller dan live.

Gebruikt precies dezelfde analyse en lichtshow als de live show, en maakt een HTML-rapport met een
tijdlijn van de hele set en een voorvertoning: speel de opname af en zie de lampen meebewegen.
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
from .engine import Engine
from .show import NIVEAU_NAAM
from .util import hsv_to_rgb8, mmss

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
MODES = ["ambient", "groove", "buildup", "drop", "silence", "kalibreer"]
MODE_NL = {"ambient": "rustig", "groove": "groove", "buildup": "buildup", "drop": "drop", "silence": "stilte",
           "kalibreer": "kalibreren"}


def _b64(a):
    return base64.b64encode(np.ascontiguousarray(a).tobytes()).decode("ascii")


def analyse_file(path, n_lamps=3, stijl="mix", thema="auto", max_helderheid=1.0, phrase=8, use_key=True,
                 sens=1.0, rate=20.0, block=512, progress=True):
    """Reken een audiobestand door. Geeft een dict met tijdreeksen, gebeurtenissen en een samenvatting."""
    af = open_audio_file(path)
    sr = af.sr
    runtime.set_logging(False)            # de analyse schrijft niet in het logboek van de live show
    eng = Engine(sr, block, n_lamps, latency_ms=0.0, stijl=stijl, thema=thema, max_helderheid=max_helderheid,
                 phrase=phrase, use_key=use_key, sens=sens, now=0.0, max_events=None, log_events=False)
    dur_est = getattr(af, "duration", None)
    cols, modes, niv, energy, level, bpm, kick = [], [], [], [], [], [], []
    fx, keys = [], []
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
                niv.append(eng.show.niveau)
                energy.append(int(max(0.0, min(1.0, ev["energy"])) * 255))
                db = 20.0 * math.log10(peak_rms + 1e-9)
                level.append(int(max(0.0, min(1.0, (db + 60.0) / 60.0)) * 255))
                bpm.append(int(round(ev["bpm"] * 10)))
                kick.append(1 if kicked else 0)
                peak_rms = 0.0
                kicked = False
                next_t += step
            if progress and time.perf_counter() - last_print > 0.5:
                last_print = time.perf_counter()
                _progress(ev["t"], dur_est, last_print - t0)
    finally:
        runtime.set_logging(True)
    elapsed = time.perf_counter() - t0
    duration = k * block / sr
    if progress:
        _progress(duration, duration, elapsed)
        sys.stdout.write("\n")
    return {
        "meta": {"file": os.path.basename(path), "path": os.path.abspath(path), "duration": round(duration, 2),
                 "rate": rate, "lamps": n_lamps, "version": __version__, "stijl": eng.show.stijl,
                 "thema": eng.show.thema, "made": time.strftime("%Y-%m-%d %H:%M"),
                 "elapsed": round(elapsed, 1), "speed": round(duration / max(elapsed, 1e-6), 1)},
        "colors": np.array(cols, np.uint8), "mode": np.array(modes, np.uint8), "niveau": np.array(niv, np.uint8),
        "energy": np.array(energy, np.uint8), "level": np.array(level, np.uint8),
        "bpm": np.array(bpm, np.uint16), "kick": np.array(kick, np.uint8),
        "events": list(eng.events), "fx": fx, "keys": keys,
        "jumps": dict(eng.show.jumps), "offbeats": dict(eng.show.offbeats), "errors": eng.errors,
    }


def _progress(t, total, elapsed):
    if total:
        p = min(1.0, t / total)
        eta = elapsed / max(p, 1e-6) - elapsed
        bar = "#" * int(30 * p) + "-" * (30 - int(30 * p))
        sys.stdout.write(f"\r  [{bar}] {100 * p:5.1f}%  {mmss(t)} / {mmss(total)}  nog ±{mmss(eta)}   ")
    else:
        sys.stdout.write(f"\r  {mmss(t)} verwerkt ({t / max(elapsed, 1e-6):.0f}x sneller dan live)   ")
    sys.stdout.flush()


def summarize(res):
    """Samenvatting van een analyse (voor de terminal en de kop van het rapport)."""
    rate = res["meta"]["rate"]
    modes = res["mode"]
    n = max(1, len(modes))
    share = {MODE_NL[m]: round(100.0 * float(np.sum(modes == i)) / n, 1) for i, m in enumerate(MODES)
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
    # toonsoorten: hoe lang elke toonsoort gold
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
    buildups = [e for e in ev if e["kind"] == "mode" and e["text"] == "buildup"]
    breakdowns = 0
    prev = None
    for m in modes:
        if prev in (1, 3) and m == 0:
            breakdowns += 1
        prev = m
    lv = np.bincount(res["niveau"], minlength=3) / n * 100.0
    return {
        "duur": dur, "tempo": tempo, "toonsoorten": top_keys, "tijd_per_deel": share,
        "drops": len(drops), "drop_tijden": [d["t"] for d in drops], "drops_ingetrokken": len(cancels),
        "buildups": len(buildups), "breakdowns": breakdowns,
        "niveaus": {NIVEAU_NAAM[i]: round(float(lv[i]), 1) for i in range(3)},
        "knipperen": sum(res["jumps"].values()), "knipperen_per_effect": res["jumps"],
        "offbeat_accenten": sum(res["offbeats"].values()),
        "snelheid": res["meta"]["speed"], "rekentijd": res["meta"]["elapsed"], "fouten": res["errors"],
        "per_seconde": rate,
    }


def print_summary(res, summ):
    m = res["meta"]
    print(f"\n{m['file']}  ({mmss(m['duration'])}, doorgerekend in {m['elapsed']:.0f} s = {m['speed']:.0f}x sneller "
          "dan live)\n")
    t = summ["tempo"]
    if t:
        rng = f" (van {t['min']:.1f} tot {t['max']:.1f})" if t["max"] - t["min"] >= 0.5 else ""
        print(f"  Tempo        {t['median']:.1f} BPM{rng}")
    else:
        print("  Tempo        niet gevonden (geen kick?)")
    print(f"  Toonsoort    {', '.join(summ['toonsoorten']) or 'onbekend'}")
    parts = ", ".join(f"{k} {v:.0f}%" for k, v in sorted(summ["tijd_per_deel"].items(), key=lambda x: -x[1]))
    print(f"  Delen        {parts}")
    print(f"  Niveau       " + ", ".join(f"{k} {v:.0f}%" for k, v in summ["niveaus"].items()))
    dt = ", ".join(mmss(x) for x in summ["drop_tijden"][:12]) + (" ..." if len(summ["drop_tijden"]) > 12 else "")
    print(f"  Drops        {summ['drops']}" + (f"  ({dt})" if summ["drops"] else ""))
    if summ["drops_ingetrokken"]:
        print(f"               {summ['drops_ingetrokken']} keer ingetrokken (losse bas-klap)")
    print(f"  Buildups     {summ['buildups']}")
    print(f"  Breakdowns   {summ['breakdowns']}")
    if summ["knipperen"]:
        per = ", ".join(f"{k} {v}x" for k, v in sorted(summ["knipperen_per_effect"].items(), key=lambda x: -x[1])[:4])
        print(f"  Knipperen    {summ['knipperen']}x tussen de beats ({per})")
    else:
        print("  Knipperen    geen sprongen tussen de beats")
    if summ["fouten"]:
        print(f"  Let op: {summ['fouten']} fout(en) opgevangen tijdens de analyse")


def default_report_path(audio_path):
    base, _ = os.path.splitext(audio_path)
    return base + ".lichtshow.html"


def write_report(res, summ, out_path):
    """Schrijf het HTML-rapport (één bestand, werkt zonder internet)."""
    meta = dict(res["meta"])
    audio_abs = meta.pop("path")
    rel = os.path.relpath(audio_abs, os.path.dirname(os.path.abspath(out_path)) or ".")
    meta["audio"] = "/".join(quote(p) for p in rel.replace("\\", "/").split("/"))
    data = {
        "meta": meta, "summary": summ,
        "colors": _b64(res["colors"]), "mode": _b64(res["mode"]), "niveau": _b64(res["niveau"]),
        "energy": _b64(res["energy"]), "level": _b64(res["level"]),
        "bpm": _b64(res["bpm"].astype("<u2")), "kick": _b64(res["kick"]),
        "events": res["events"], "fx": res["fx"], "keys": res["keys"],
        "jumps": res["jumps"], "offbeats": res["offbeats"],
    }
    js = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    with open(os.path.join(WEB_DIR, "report.html"), encoding="utf-8") as f:
        page = f.read()
    title = f"Lichtshow: {meta['file']}"
    page = page.replace("__TITLE__", _html_escape(title)).replace("__DATA__", js)
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(page)
    os.replace(tmp, out_path)
    return out_path


def _html_escape(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def cmd_analyse(args):
    from .settings import count_lamps, load_settings
    cfg = load_settings()
    n_lamps = args.lampen or count_lamps(args.lamps)
    stijl = args.stijl or cfg.get("stijl", "mix")
    thema = args.thema or cfg.get("thema", "auto")
    maxb = cfg.get("max_helderheid", 1.0)
    out = args.rapport or default_report_path(args.bestand)
    print(f"Analyse van {args.bestand}  ({n_lamps} lampen, stijl {stijl}, kleuren {thema})")
    try:
        res = analyse_file(args.bestand, n_lamps=n_lamps, stijl=stijl, thema=thema, max_helderheid=maxb,
                           phrase=args.phrase, use_key=not args.no_key, sens=args.sens)
    except AudioFileError as e:
        sys.exit(f"Kan {args.bestand} niet lezen: {e}")
    except KeyboardInterrupt:
        sys.exit("\nAfgebroken.")
    if res["meta"]["duration"] < 1.0:
        sys.exit("Het bestand is (bijna) leeg.")
    summ = summarize(res)
    print_summary(res, summ)
    write_report(res, summ, out)
    print(f"\nRapport: {os.path.abspath(out)}")
    if not args.niet_openen:
        try:
            import pathlib
            import webbrowser
            webbrowser.open(pathlib.Path(out).resolve().as_uri())
        except Exception:
            pass
