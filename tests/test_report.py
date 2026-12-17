"""Offline set analysis and the HTML report."""
import base64
import json
import os

import numpy as np

import synth
from lscdj.report import analyze_file, default_report_path, load_marks, score_marks, summarize, write_report


def test_analyze_and_report(tmp_path):
    x, info = synth.standard_track(128.0)
    wav = tmp_path / "my set.wav"
    synth.write_wav(str(wav), x)
    res = analyze_file(str(wav), n_lamps=3, progress=False)
    n = len(res["mode"])
    assert abs(n - res["meta"]["duration"] * 20) <= 2
    assert len(res["colors"]) == n * 3 * 3
    summ = summarize(res)
    assert abs(summ["tempo"]["median"] - 128.0) < 0.3
    assert summ["drops"] == 1 and abs(summ["drop_times"][0] - info["drops"][0]) < 0.5
    assert summ["buildups"] >= 1
    assert abs(sum(summ["time_per_part"].values()) - 100) < 1
    assert set(summ["levels"]) == {"LOW", "MID", "HIGH"}

    out = default_report_path(str(wav))
    assert out.endswith("my set.lightshow.html")
    write_report(res, summ, out)
    page = open(out, encoding="utf-8").read()
    assert "<title>Light show: my set.wav</title>" in page
    data = json.loads(page.split('<script id="data" type="application/json">', 1)[1].split("</script>", 1)[0])
    assert data["meta"]["audio"] == "my%20set.wav"           # relative to the report, works when both move
    assert len(base64.b64decode(data["mode"])) == n
    assert data["summary"]["drops"] == 1
    assert not os.path.exists(out + ".tmp")


def test_report_escapes_script_end(tmp_path):
    x, _ = synth.groove_track(128.0, bars=4)
    wav = tmp_path / "a</script>b.wav"
    try:
        synth.write_wav(str(wav), x)
    except OSError:
        return                                                # file system without '<' or '>' (Windows)
    res = analyze_file(str(wav), progress=False)
    out = str(tmp_path / "r.html")
    write_report(res, summarize(res), out)
    page = open(out, encoding="utf-8").read()
    assert page.count("</script>") == 2                       # only the two real script tags
    assert np.all(np.frombuffer(base64.b64decode(json.loads(
        page.split('type="application/json">', 1)[1].split("</script>", 1)[0])["kick"]), np.uint8) <= 1)


def test_beats_are_recorded(tmp_path):
    x, info = synth.groove_track(126.0, bars=16)
    wav = tmp_path / "g.wav"
    synth.write_wav(str(wav), x)
    res = analyze_file(str(wav), progress=False)
    beats = res["beats"].astype(np.int64)
    t = (beats >> 1) / 1000.0
    down = beats & 1
    assert len(t) > 0.8 * len(info["beats"])
    period = 60.0 / 126.0
    assert abs(np.median(np.diff(t)) - period) < 0.01
    assert 0.2 < down.mean() < 0.3                         # one in four beats is the 1 of the bar
    late = [b for b in info["beats"] if b > 8.0]
    err = [np.min(np.abs(t - b)) for b in late]
    assert np.median(err) < 0.03                           # the beat grid sits on the real kicks


def test_marks_score(tmp_path):
    p = tmp_path / "set.marks.json"
    p.write_text(json.dumps({"detected": [60.0, 120.0, 300.0], "false": [120.0], "missed": [200.0], "note": "x"}),
                 encoding="utf-8")
    m = load_marks(str(p))
    assert m["detected"] == [60.0, 120.0, 300.0] and m["missed"] == [200.0]
    sc = score_marks([60.4, 120.0, 301.5], m)
    assert sc["real"] == 3                                 # 60, 300 and the missed one at 200
    assert sc["found"] == [60.0] and sc["missed"] == [200.0, 300.0] and sc["false"] == [120.0, 301.5]
    (tmp_path / "bad.json").write_text("nope", encoding="utf-8")
    assert load_marks(str(tmp_path / "bad.json")) is None


def test_marks_are_shown_in_the_report(tmp_path):
    x, _ = synth.groove_track(128.0, bars=4)
    wav = tmp_path / "m.wav"
    synth.write_wav(str(wav), x)
    res = analyze_file(str(wav), progress=False)
    out = str(tmp_path / "m.html")
    write_report(res, summarize(res), out, marks={"missed": [3.0], "false": [], "detected": [], "note": ""})
    page = open(out, encoding="utf-8").read()
    data = json.loads(page.split('<script id="data" type="application/json">', 1)[1].split("</script>", 1)[0])
    assert data["marks"]["missed"] == [3.0] and data["beats"]
