"""settings.json / lamps.json, and taking over the files of v1.0.0."""
import json

import pytest

from lscdj import settings


def write(path, obj):
    path.write_text(json.dumps(obj), encoding="utf-8")


def test_migrate_v1(in_tmp):
    write(in_tmp / "instellingen.json", {"latency_ms": 125, "stijl": "rustig", "dp": "music", "gamma": 1.8,
                                         "input": "Speakers"})
    lamps = [{"name": "Links", "id": "a", "key": "k", "ip": "192.168.1.2", "version": "3.3", "enabled": True}]
    write(in_tmp / "lampen.json", lamps)
    msgs = settings.migrate(verbose=False)
    assert len(msgs) == 2
    new = json.loads((in_tmp / "settings.json").read_text(encoding="utf-8"))
    assert new == {"latency_ms": 100, "style": "calm", "dp": "music", "gamma": 1.8, "input": "Speakers"}
    assert json.loads((in_tmp / "lamps.json").read_text(encoding="utf-8")) == lamps
    assert (in_tmp / "instellingen.json").exists() and (in_tmp / "lampen.json").exists()   # left alone
    assert settings.migrate(verbose=False) == []                                            # only once


def test_migrate_does_not_overwrite(in_tmp):
    write(in_tmp / "instellingen.json", {"latency_ms": 300})
    write(in_tmp / "settings.json", {"latency_ms": 80})
    settings.migrate(verbose=False)
    assert settings.load_settings()["latency_ms"] == 80


def test_v1_latency_never_negative():
    new, notes = settings.convert_v1_settings({"latency_ms": 10, "stijl": "wild"})
    assert new["latency_ms"] == 0 and new["style"] == "wild" and notes


def test_save_and_token(in_tmp):
    assert settings.save_settings({"style": "wild"})
    assert settings.save_settings({"theme": "neon"})
    assert settings.load_settings() == {"style": "wild", "theme": "neon"}
    tok = settings.web_token(settings.load_settings())
    assert len(tok) >= 6 and settings.web_token(settings.load_settings()) == tok


def test_load_lamps(in_tmp):
    write(in_tmp / "lamps.json", [{"name": "a", "enabled": False}, {"name": "b"}])
    assert [l["name"] for l in settings.load_lamps("lamps.json")] == ["b"]
    assert settings.count_lamps("lamps.json") == 1
    assert settings.count_lamps("missing.json") == 3
    (in_tmp / "bad.json").write_text("[{,}]", encoding="utf-8")
    with pytest.raises(SystemExit):
        settings.load_lamps("bad.json")
    with pytest.raises(SystemExit):
        settings.load_lamps("missing.json")


def test_write_waits_while_windows_holds_the_file(in_tmp, monkeypatch):
    """On Windows a file that is open for reading can't be replaced for a moment: try again."""
    real, calls = settings.os.replace, []

    def busy_twice(src, dst):
        calls.append(dst)
        if len(calls) <= 2:
            raise PermissionError(13, "The process cannot access the file")
        real(src, dst)
    monkeypatch.setattr(settings.os, "replace", busy_twice)
    assert settings.save_settings({"style": "wild"})
    assert len(calls) == 3 and json.loads((in_tmp / "settings.json").read_text())["style"] == "wild"
    calls.clear()
    monkeypatch.setattr(settings.os, "replace", lambda s, d: (_ for _ in ()).throw(PermissionError(13, "busy")))
    with pytest.raises(PermissionError):
        settings._write_json("lamps.json", [], tries=3)
