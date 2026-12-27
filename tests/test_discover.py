"""Adding lamps in the app: the network search, trying a key on a (pretend) lamp, and changed IP addresses."""
import json
import threading
import time

import pytest

from fake_lamp import PLUG, FakeLamp
from lscdj import discover, runtime, tuya
from lscdj.lamps import Bulb, halt_all

ID_A, ID_B, ID_P = "bf11aa22bb33cc44dd5a", "bf22bb33cc44dd55ee6b", "bf99plug99plug99plug"
KEY_A, KEY_B = "k1K1k1K1k1K1k1K1", "k2'K2&k2<K2k2K2k"          # real keys have such characters too


def quiet(*_):
    pass


def saved():
    with open("lamps.json", encoding="utf-8") as f:
        return json.load(f)


def write(name, data):
    with open(name, "w", encoding="utf-8") as f:
        json.dump(data, f)


def scan_gives(monkeypatch, found):
    asked = []

    def scan(out=print, want=None):
        asked.append(want)
        return {i: s for i, s in found.items() if not want or i in want}
    monkeypatch.setattr(tuya, "scan_network", scan)
    return asked


def new(lid=ID_A, key=KEY_A, ip="", name="", version=""):
    return discover.clean_lamp({"id": lid, "key": key, "ip": ip, "name": name, "version": version})


def test_what_you_type_is_checked():
    ok = discover.clean_lamp({"id": f"  {ID_A} ", "key": KEY_B + "\n", "ip": None, "name": " Left "})
    assert ok == {"id": ID_A, "key": KEY_B, "ip": "", "name": "Left", "version": ""}
    for bad, text in (({"id": ""}, "device ID"), ({"id": "with space 123"}, "device ID"),
                      ({"id": ID_A, "key": "short"}, "16 characters"), ({"id": ID_A, "version": "9"}, "protocol"),
                      ({"id": 5}, "invalid"), ({"id": ID_A, "name": "x" * 61}, "invalid")):
        with pytest.raises(ValueError, match=text):
            discover.clean_lamp(bad)


def test_probe_finds_the_protocol_and_rejects_a_wrong_key():
    with FakeLamp("127.0.0.31", ID_A, KEY_A):
        version, dps = discover.probe(ID_A, KEY_A, "127.0.0.31")
        assert version == "3.3" and discover.looks_like_lamp(dps)
        with pytest.raises(tuya.TuyaError, match="not to this key"):
            discover.probe(ID_A, KEY_B, "127.0.0.31", "3.3")
    with pytest.raises(tuya.TuyaError, match="does not respond"):
        discover.probe(ID_A, KEY_A, "127.0.0.39")


def test_a_plug_is_not_a_lamp():
    assert not discover.looks_like_lamp(PLUG)                       # its DP 20 is a voltage
    assert discover.looks_like_lamp({"1": True, "2": "white", "3": 255})
    assert discover.looks_like_lamp({"20": False})


def test_add_lamps(in_tmp, monkeypatch):
    asked = scan_gives(monkeypatch, {ID_B: {"ip": "127.0.0.33", "version": "3.3"}})
    with FakeLamp("127.0.0.32", ID_A, KEY_A), FakeLamp("127.0.0.33", ID_B, KEY_B):
        r = discover.add_lamp(new(ip="127.0.0.32", name="Left"), out=quiet)
        assert r == {"id": ID_A, "name": "Left", "connected": True} and not asked
        write("devices.json", [{"id": ID_B, "key": KEY_B, "name": "Bulb 2", "category": "dj"}])
        r = discover.add_lamp(new(ID_B, key=""), out=quiet)          # key from the last import, IP from the search
        assert r["name"] == "Bulb 2" and asked == [[ID_B]]
    assert saved() == [
        {"name": "Left", "id": ID_A, "key": KEY_A, "ip": "127.0.0.32", "version": "3.3", "enabled": True, "delay_ms": 0},
        {"name": "Bulb 2", "id": ID_B, "key": KEY_B, "ip": "127.0.0.33", "version": "3.3", "enabled": True, "delay_ms": 0}]


def test_add_a_lamp_again_keeps_its_place(in_tmp):
    write("lamps.json", [{"id": ID_A, "name": "Left", "key": "old" * 5 + "x", "ip": "10.0.0.1", "delay_ms": 20,
                          "enabled": False}, {"id": ID_B, "name": "Right", "key": KEY_B, "ip": "10.0.0.2"}])
    with FakeLamp("127.0.0.34", ID_A, KEY_A):
        discover.add_lamp(new(ip="127.0.0.34"), out=quiet)          # e.g. paired again: new key
    a, b = saved()
    assert a["name"] == "Left" and a["key"] == KEY_A and a["ip"] == "127.0.0.34"
    assert a["delay_ms"] == 20 and a["enabled"] is False and b["name"] == "Right"


def test_add_says_what_is_wrong_and_can_be_forced(in_tmp, monkeypatch):
    scan_gives(monkeypatch, {})
    with pytest.raises(tuya.TuyaError, match="needs its local key"):
        discover.add_lamp(new(key=""), out=quiet, force=True)
    with pytest.raises(tuya.TuyaError, match="not found on the network"):
        discover.add_lamp(new(), out=quiet)
    with FakeLamp("127.0.0.35", ID_P, KEY_A, PLUG):
        with pytest.raises(tuya.TuyaError, match="does not look like a lamp"):
            discover.add_lamp(new(ID_P, ip="127.0.0.35"), out=quiet)
    assert not (in_tmp / "lamps.json").exists()
    r = discover.add_lamp(new(), out=quiet, force=True)             # switched off now, add it anyway
    assert r["connected"] is False and saved()[0]["name"] == "Lamp 1" and saved()[0]["ip"] == ""


def test_search_corrects_addresses_and_never_shows_keys(in_tmp, monkeypatch):
    write("lamps.json", [{"id": ID_A, "name": "Left", "key": KEY_A, "ip": "192.168.1.5", "version": "3.3"},
                         {"id": "gone-lamp-0001", "name": "Right", "key": KEY_B, "ip": "192.168.1.6"}])
    write("devices.json", [{"id": ID_B, "key": KEY_B, "name": "Bulb 2", "category": "dj"},
                           {"id": ID_P, "key": KEY_B, "name": "Plug", "category": "cz"}])
    scan_gives(monkeypatch, {ID_A: {"ip": "192.168.1.77", "version": "3.4"}, ID_P: {"ip": "192.168.1.8"},
                             ID_B: {"ip": "192.168.1.9", "version": "3.5"}, "unknown-0001": {"ip": "192.168.1.10"}})
    from lscdj.app import read_lamps
    r = discover.search(read_lamps, out=quiet)
    assert r["updated"] == [{"name": "Left", "old": "192.168.1.5", "new": "192.168.1.77"}] and r["missing"] == ["Right"]
    assert saved()[0]["ip"] == "192.168.1.77" and saved()[0]["version"] == "3.4" and saved()[1]["ip"] == "192.168.1.6"
    rows = {f["id"]: f for f in r["found"]}
    assert r["found"][0]["id"] == ID_B and rows[ID_B]["has_key"] and rows[ID_B]["light"] is True     # usable first
    assert rows[ID_A]["added"] and rows[ID_P]["light"] is False
    assert not rows["unknown-0001"]["has_key"] and rows["unknown-0001"]["light"] is None
    assert KEY_A not in json.dumps(r) and KEY_B not in json.dumps(r)


def test_search_gets_new_keys_from_the_cloud_when_it_can(in_tmp, monkeypatch):
    write("tinytuya.json", {"apiKey": "acc", "apiSecret": "sec", "apiRegion": "eu"})
    scan_gives(monkeypatch, {ID_B: {"ip": "192.168.1.9", "version": "3.5"}})
    calls = []

    def fetch(out=print):
        calls.append(1)
        if len(calls) == 1:
            raise tuya.TuyaError("The free trial has expired.")
        write("devices.json", [{"id": ID_B, "key": KEY_B, "name": "Bulb 2", "category": "dj"}])
    monkeypatch.setattr(tuya, "fetch_devices", fetch)
    lines = []
    r = discover.search(lambda: [], out=lines.append)               # expired: the search still works
    assert not r["found"][0]["has_key"] and any("expired" in x for x in lines)
    assert discover.search(lambda: [], out=quiet)["found"][0]["has_key"]
    discover.search(lambda: [], out=quiet)
    assert len(calls) == 2                                          # key known now: the cloud is left alone


def test_remove_lamp(in_tmp):
    write("lamps.json", [{"id": ID_A, "key": KEY_A}, {"id": ID_B, "key": KEY_B}])
    assert [l["id"] for l in discover.remove_lamp(ID_A)] == [ID_B] and [l["id"] for l in saved()] == [ID_B]
    with pytest.raises(ValueError):
        discover.remove_lamp(ID_A)


def test_scan_network_asks_only_for_what_it_needs(monkeypatch):
    import tinytuya
    from tinytuya import scanner
    seen = {}
    monkeypatch.setattr(tinytuya, "deviceScan", lambda **kw: seen.update(all=kw) or {"a": {"ip": "1.2.3.4"}, None: {}})
    monkeypatch.setattr(scanner, "devices", lambda **kw: seen.update(want=kw) or {})
    assert tuya.scan_network(out=quiet) == {"a": {"ip": "1.2.3.4"}} and seen["all"]["poll"] is False
    assert tuya.scan_network(out=quiet, want=["b"]) == {} and seen["want"]["wantids"] == ["b"]

    def busy(**kw):
        raise OSError("address in use")
    monkeypatch.setattr(tinytuya, "deviceScan", busy)
    with pytest.raises(tuya.TuyaError, match="IP address yourself"):
        tuya.scan_network(out=quiet)


def test_show_follows_a_lamp_to_its_new_address(in_tmp, monkeypatch):
    """The router gave the lamp another address: found again during the show, and saved."""
    runtime.reset()
    runtime.set_logging(False)
    cfg = {"id": ID_A, "name": "Left", "key": KEY_A, "ip": "127.0.0.36", "version": "3.3"}
    write("lamps.json", [cfg])
    scan_gives(monkeypatch, {ID_A: {"ip": "127.0.0.37", "version": "3.3"}})
    monkeypatch.setattr(discover.AddressWatcher, "FIRST_S", 0.3)
    b, halt = Bulb(dict(cfg)), threading.Event()
    with FakeLamp("127.0.0.37", ID_A, KEY_A) as lamp:
        b.start()
        b.set_target((120, 1, 1))
        discover.AddressWatcher([b], halt).start()
        end = time.monotonic() + 15
        while time.monotonic() < end and not lamp.log:
            time.sleep(0.05)
        halt.set()
        halt_all([b])
        assert b.cfg["ip"] == "127.0.0.37" and lamp.log[0]["24"] == "007803e803e8"
    assert saved()[0]["ip"] == "127.0.0.37" and saved()[0]["key"] == KEY_A
    runtime.set_logging(True)
