"""rkbx_link (rekordbox) OSC: packet parsing and beat sync."""
import struct
from collections import deque

from lscdj.rekordbox import RbxSync, parse_osc


def _s(text):
    b = text.encode() + b"\0"
    return b + b"\0" * (-len(b) % 4)


def msg(addr, *args):
    tags, data = ",", b""
    for a in args:
        if isinstance(a, bool):
            tags += "T" if a else "F"
        elif isinstance(a, int):
            tags += "i"
            data += struct.pack(">i", a)
        elif isinstance(a, float):
            tags += "f"
            data += struct.pack(">f", a)
        else:
            tags += "s"
            data += _s(a)
    return _s(addr) + _s(tags) + data


def test_parse_message_types():
    out = parse_osc(msg("/master/bpm/current", 128.0, 3, "Intro", True))
    assert out[0][0] == "/master/bpm/current"
    a = out[0][1]
    assert abs(a[0] - 128.0) < 1e-6 and a[1:] == [3, "Intro", True]


def test_parse_bundle():
    m1, m2 = msg("/beat/trigger/1", 1), msg("/master/phrase/current", "Chorus")
    bundle = _s("#bundle") + b"\0" * 8 + struct.pack(">i", len(m1)) + m1 + struct.pack(">i", len(m2)) + m2
    assert [a for a, _ in parse_osc(bundle)] == ["/beat/trigger/1", "/master/phrase/current"]


class FakeOsc:
    def __init__(self):
        self.q = deque()


def test_rbx_sync_takes_over_the_beat():
    osc = FakeOsc()
    rbx = RbxSync(osc, deck="master", phrase=8)
    per = 60.0 / 128.0
    ev = {}
    assert not rbx.apply(ev, 0.0, 0.1)           # no data yet: the audio analysis stays in charge
    t = 10.0
    ticks = []
    osc.q.append((t, "/master/bpm/current", [128.0]))
    for n in range(12):
        osc.q.append((t + n * per, "/master/beat/trigger/1", [1]))
        for k in range(20):
            now = t + n * per + k * per / 20
            ev = {}
            if rbx.apply(ev, now, 0.1) and ev["tick"]:
                ticks.append(now)
    assert abs(ev["bpm"] - 128.0) < 0.01
    gaps = [b - a for a, b in zip(ticks, ticks[1:])]
    assert len(ticks) >= 10 and all(abs(g - per) < per / 10 for g in gaps)
    # the tick comes 'lead' before the beat
    assert any(abs((tk + 0.1) - (t + n * per)) < per / 20 + 1e-6 for tk in ticks for n in range(12))


def test_other_deck_is_ignored():
    osc = FakeOsc()
    rbx = RbxSync(osc, deck="1")
    osc.q.append((1.0, "/2/beat/trigger/1", [1]))
    rbx.apply({}, 1.0, 0.1)
    assert rbx.last_wrap is None
