"""Offline set analysis and the HTML report."""
import base64
import json
import os

import numpy as np

import synth
from lscdj.report import analyze_file, default_report_path, summarize, write_report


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
