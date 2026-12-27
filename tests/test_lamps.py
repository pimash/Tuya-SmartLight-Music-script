"""Tuya data points sent to the lamps (DP24 colour, DP28 control and music, DP5 for older lamps)."""
import pytest

from lscdj.lamps import DP_MODES, Bulb, _light_values, hsv_close


def bulb(dp="colour", scheme="B", gamma=1.0):
    b = Bulb({"name": "t", "id": "x", "key": "k"}, dp, max_rate=10, sim=True, gamma=gamma)
    b.scheme = scheme
    return b


def test_colour_mode_payload():
    b = bulb("colour")
    p = b.payload((120.0, 1.0, 0.5))
    assert p == {"24": "007803e801f4", "20": True, "21": "colour"}
    b.mode_set = True
    assert b.payload((120.0, 1.0, 0.5)) == {"24": "007803e801f4"}


@pytest.mark.parametrize("dp,mode", [("music", "music"), ("control", "colour")])
def test_jump_mode_payloads(dp, mode):
    p = bulb(dp).payload((300.0, 0.5, 1.0))
    assert p["28"] == "0" + "012c" + "01f4" + "03e8" + "0000" + "0000"      # DP 28 in both (LSC lamps ignore DP 27)
    assert p["20"] is True and p["21"] == mode and "27" not in p


def test_brightness_never_fully_off_and_gamma():
    assert bulb().payload((0.0, 1.0, 0.0))["24"].endswith("000a")       # minimum V = 10 (lamp stays on)
    assert bulb(gamma=2.0).payload((0.0, 1.0, 0.5))["24"].endswith(f"{250:04x}")


def test_old_tuya_scheme_a():
    p = bulb(scheme="A").payload((0.0, 1.0, 1.0))
    assert p["5"].startswith("ff0000") and p["1"] is True and p["2"] == "colour"


def test_set_mode_resends_the_mode():
    b = bulb("colour")
    b.mode_set = True
    b.set_mode("music")
    assert b.dp_mode == "music" and not b.mode_set and b.payload((0, 1, 1))["21"] == "music"


def test_hsv_close_and_status():
    assert hsv_close((359.0, 1.0, 1.0), (1.0, 1.0, 1.0))
    assert not hsv_close((0.0, 1.0, 1.0), (10.0, 1.0, 1.0))
    assert not hsv_close(None, (0, 0, 0))
    st = bulb().status()
    assert st["ok"] and st["sim"] and st["name"] == "t"
    assert DP_MODES == ("colour", "control", "music")


def test_plain_light_values():
    assert _light_values("B", {"mode": "off"}) == {"20": False} and _light_values("A", {"mode": "off"}) == {"1": False}
    warm = _light_values("B", {"mode": "white", "brightness": 0.0, "warmth": 1.0})
    assert warm == {"20": True, "21": "white", "22": 10, "23": 0}                 # never below what a lamp accepts
    assert _light_values("B", {"mode": "white", "warmth": 0.0})["23"] == 1000
    assert _light_values("B", {"mode": "colour", "hue": 120, "brightness": 0.5})["24"] == "007803e801f4"
    old = _light_values("A", {"mode": "white", "brightness": 1.0, "warmth": 0.0})
    assert old == {"1": True, "2": "white", "3": 255, "4": 255}
    assert _light_values("A", {"mode": "colour", "hue": 0, "brightness": 1.0})["5"] == "ff00000000ffff"


def test_a_lamp_without_an_address_does_not_search_by_itself():
    with pytest.raises(RuntimeError, match="no IP address"):
        Bulb({"name": "t", "id": "x", "key": "k", "ip": ""}).connect()
