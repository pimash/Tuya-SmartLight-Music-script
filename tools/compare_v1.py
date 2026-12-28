"""Check that the light show is still exactly the same as in v1.0.0.

Runs synthetic DJ tracks through the old single-file program (taken from the git tag V1.0.0) and through
the current lscdj package, frame by frame, and compares everything the analysis reports, the colour of
every lamp, and the show state. Labels were translated from Dutch to English in 2.0; they are compared
through a translation table. Changes made on purpose since v1.0.0 are not covered: --safe (now really
limits flashes) and the dashboard settings (theme, max brightness, pause), which v1.0.0 did not have.

    python tools/compare_v1.py            (needs git and the V1.0.0 tag; takes about a minute)
"""
import importlib.util
import math
import os
import subprocess
import sys
import tempfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
import synth  # noqa: E402
from lscdj import runtime  # noqa: E402
from lscdj.engine import Engine  # noqa: E402

PATTERN = {"frequentie": "frequency", "samen": "together", "golf": "wave", "wissel": "alternate", "loop": "bounce",
           "offbeat": "offbeat", "uitwaaier": "fan-out", "klap": "slam", "geen": "none"}
FILL = {"stop": "stop", "rol": "roll", "trap": "sweep", "dubbel": "double", "opbouw": "stack"}
BUILDUP = {"opbouw": "pulse", "versnellen": "accelerate", "vullen": "fill", "sirene": "siren",
           "snareloop": "snare-chase", "ademen": "breathe"}
LEVEL = {"LAAG": "LOW", "MIDDEN": "MID", "HOOG": "HIGH"}
FIXED = {"flits op de beat": "flash on the beat", "stilte voor drop": "silence before drop", "stil": "silence",
         "ambient (zang)": "ambient (vocals)", "ambient": "ambient", "groove zonder bas": "groove without bass",
         "LOW-PASS": "LOW-PASS", "DROP: inslag": "DROP: impact", "": ""}
STYLE = {"rustig": "calm", "mix": "mix", "wild": "wild"}


def translate(label):
    if label in FIXED:
        return FIXED[label]
    if label.startswith("groove "):
        lvl, pat = label[7:].split(": ")
        return f"groove {LEVEL[lvl]}: {PATTERN[pat]}"
    if label.startswith("effect: "):
        return "effect: " + FILL[label[8:]]
    if label.startswith("DROP: "):
        return "DROP: " + PATTERN[label[6:]]
    if label.endswith(" -> aftellen"):
        return BUILDUP[label[:-12]] + " -> countdown"
    if label.endswith(" -> opzwellen"):
        return BUILDUP[label[:-13]] + " -> swell"
    return BUILDUP[label]


def load_v1():
    for ref in ("V1.0.0", "v1.0.0", "529e0c3"):
        r = subprocess.run(["git", "-C", ROOT, "show", f"{ref}:lsc_dj.py"], capture_output=True)
        if r.returncode == 0:
            src = r.stdout
            break
    else:
        sys.exit("Cannot find v1.0.0 in git. Run 'git fetch --tags' first.")
    path = os.path.join(tempfile.mkdtemp(), "lsc_dj_v1.py")
    with open(path, "wb") as f:
        f.write(src)
    spec = importlib.util.spec_from_file_location("lsc_dj_v1", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def same(a, b):
    if isinstance(a, float) and isinstance(b, float):
        return a == b or (math.isnan(a) and math.isnan(b))
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def compare(v1, x, name, n_lamps=3, style="mix", block=512):
    clock = {"t": 0.0}
    v1.time.monotonic = lambda: clock["t"]          # the old Show reads the clock itself
    an0 = v1.Analyzer(sr=44100, block=block, lead=0.125)
    sh0 = v1.Show(n_lamps, 10.0)
    sh0.phrase_len = 8
    sh0.stijl = style
    eng = Engine(44100, block, n_lamps, 100.0, style=STYLE[style], now=0.0, log_events=False,
                 classic=True)
    frames = 0
    for i in range(0, len(x) - block, block):
        blk = x[i:i + block]
        ev0 = an0.process(blk)
        clock["t"] = ev0["t"]
        c0 = sh0.frame(ev0, ev0["t"])
        ev1, c1 = eng.step(blk, ev0["t"])
        frames += 1
        for k, v in ev0.items():
            if not same(v, ev1.get(k)):
                print(f"[{name}] DIFFERENT at frame {frames} (t={ev0['t']:.3f}): {k} {v!r} vs {ev1.get(k)!r}")
                return False
        if not same(c0, c1):
            print(f"[{name}] DIFFERENT colours at frame {frames} (t={ev0['t']:.3f}): {c0} vs {c1}")
            return False
        mode0 = "calibrate" if sh0.mode == "kalibreer" else sh0.mode
        if sh0.urgent != eng.show.urgent or translate(sh0.fx_label) != eng.show.fx_label or mode0 != eng.show.mode:
            print(f"[{name}] DIFFERENT show state at frame {frames}: {sh0.urgent, sh0.fx_label, sh0.mode} vs "
                  f"{eng.show.urgent, eng.show.fx_label, eng.show.mode}")
            return False
    drops = sum(1 for e in eng.events if e["kind"] == "drop")
    print(f"[{name}] identical over {frames} frames ({frames * block / 44100:.0f} s), {drops} drop(s)")
    return True


def main():
    runtime.set_logging(False)
    v1 = load_v1()
    v1.log = lambda msg: None
    ok = True
    x, _ = synth.standard_track(128.0)
    ok &= compare(v1, x, "standard 128 BPM")
    x, _ = synth.standard_track(122.0, chords=synth.CHORDS_C)
    ok &= compare(v1, x, "standard 122 BPM, C major, wild, 4 lamps", style="wild", n_lamps=4)
    x, _ = synth.dj_tricks_track(126.0)
    ok &= compare(v1, x, "DJ tricks 126 BPM")
    a, _ = synth.standard_track(124.0)
    b, _ = synth.dj_tricks_track(131.0)
    ok &= compare(v1, synth.mix_two(a, b), "mix 124 -> 131 BPM, calm", style="rustig")
    noise = (np.random.RandomState(7).randn(44100 * 40) * 0.05).astype(np.float32)
    noise[44100 * 10:44100 * 14] = 0
    ok &= compare(v1, noise, "noise and silence, 1 lamp", n_lamps=1)
    print("ALL IDENTICAL to v1.0.0" if ok else "DIFFERENCES FOUND")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
