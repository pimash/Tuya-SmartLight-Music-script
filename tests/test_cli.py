"""Command line: parsing, and a short live run with simulated lamps."""
import json

import pytest

import synth
from lscdj import cli


def test_parser():
    p = cli.build_parser()
    a = p.parse_args(["run", "--sim", "--style", "calm", "--theme", "neon", "--max-brightness", "0.5"])
    assert a.cmd == "run" and a.style == "calm" and a.theme == "neon" and a.max_brightness == 0.5
    assert p.parse_args(["analyse", "set.wav"]).cmd == "analyse"
    assert p.parse_args(["analyze", "set.wav", "--no-open"]).no_open
    with pytest.raises(SystemExit):
        p.parse_args(["run", "--style", "rustig"])


def test_run_sim_file(in_tmp, capsys):
    x, _ = synth.groove_track(128.0, bars=2)
    synth.write_wav("short.wav", x[: 44100 * 3])
    cli.main(["run", "--sim", "--file", "short.wav", "--no-web", "--sim-count", "2"])
    out = capsys.readouterr().out
    assert "started" in out and "Stopped." in out
    assert not (in_tmp / "settings.json").exists()           # a test run (--sim/--file) saves nothing


def test_run_takes_over_v1_settings(in_tmp, capsys):
    (in_tmp / "instellingen.json").write_text(json.dumps({"latency_ms": 150, "stijl": "wild"}), encoding="utf-8")
    x, _ = synth.groove_track(128.0, bars=2)
    synth.write_wav("short.wav", x[: 44100 * 2])
    cli.main(["run", "--sim", "--file", "short.wav", "--no-web"])
    out = capsys.readouterr().out
    assert "taken over" in out and "latency: 125 ms" in out and "style: wild" in out


def test_analyze_command(in_tmp, capsys):
    x, _ = synth.groove_track(126.0, bars=8)
    synth.write_wav("set.wav", x)
    cli.main(["analyze", "set.wav", "--no-open"])
    out = capsys.readouterr().out
    assert "126.0 BPM" in out and (in_tmp / "set.lightshow.html").exists()


def test_check_runs_without_lamps(in_tmp, capsys):
    (in_tmp / "lamps.json").write_text("[]", encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        cli.main(["check", "--no-lamps", "--no-audio", "--web-port", "0"])
    out = capsys.readouterr().out
    assert e.value.code == 1 and "No lamps enabled" in out and "Python" in out


def test_analyze_uses_marks_next_to_the_recording(in_tmp, capsys):
    x, _ = synth.groove_track(126.0, bars=8)
    synth.write_wav("set.wav", x)
    (in_tmp / "set.marks.json").write_text(json.dumps({"detected": [], "false": [], "missed": [10.0]}),
                                           encoding="utf-8")
    cli.main(["analyze", "set.wav", "--no-open"])
    out = capsys.readouterr().out
    assert "0 of 1 real drops found" in out and "missed: 0:10" in out
