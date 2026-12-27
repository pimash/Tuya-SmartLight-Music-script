"""Taking over the lamps, settings and keys of an earlier version (the folder with start.bat)."""
import json
import os

from lscdj import takeover
from lscdj.settings import load_settings

LAMP = {"name": "Left", "id": "id-a", "key": "aaaaaaaaaaaaaaaa", "ip": "192.168.1.41", "version": "3.3"}


def version(folder, age=0, **files):
    """An earlier version: lsc_dj.py plus files, e.g. lamps=[...] -> lamps.json. `age` in seconds."""
    folder.mkdir(parents=True)
    (folder / "lsc_dj.py").write_text("")
    for name, data in files.items():
        p = folder / (name + ".json")
        p.write_text(json.dumps(data), encoding="utf-8")
        os.utime(p, (1.7e9 - age, 1.7e9 - age))
    return folder


def read(name):
    with open(name, encoding="utf-8") as f:
        return json.load(f)


def test_first_start_copies_everything_and_leaves_the_old_folder_alone(in_tmp, tmp_path_factory):
    desk = tmp_path_factory.mktemp("Desktop")
    old = version(desk / "LSC-main" / "LSC-main", lamps=[LAMP], settings={"latency_ms": 230, "web_token": "secret-1"},
                  devices=[{"id": "id-a", "key": LAMP["key"]}], tinytuya={"apiKey": "k"})
    (old / "recordings").mkdir()
    hit = takeover.first_start([str(desk), str(desk / "does not exist"), None])
    assert hit["folder"] == str(old) and hit["lamps"] == 1
    assert read("lamps.json") == [LAMP] and read("devices.json")[0]["id"] == "id-a" and read("tinytuya.json")
    cfg = load_settings()
    assert cfg["latency_ms"] == 230 and cfg["web_token"] == "secret-1"
    assert cfg["recording_folders"] == [str(old / "recordings")]
    assert json.loads((old / "settings.json").read_text()) == {"latency_ms": 230, "web_token": "secret-1"}
    os.remove("lamps.json")
    assert takeover.first_start([str(desk)]) is None               # only the first time


def test_the_version_with_lamps_that_was_used_last_wins(in_tmp, tmp_path_factory):
    desk = tmp_path_factory.mktemp("Desktop")
    version(desk / "a", age=500, lamps=[LAMP])
    last = version(desk / "b", age=100, lamps=[LAMP, dict(LAMP, id="id-b")])
    version(desk / "c", age=0, settings={"style": "wild"})         # newer, but without lamps
    version(desk / "d", age=0, lamps=[])
    (desk / "other program").mkdir()
    (desk / "other program" / "settings.json").write_text("{}")
    hit = takeover.find([str(desk)])
    assert hit["folder"] == str(last) and hit["lamps"] == 2
    assert takeover.find([str(desk)], skip=[str(last)])["folder"] == str(desk / "a")
    assert takeover.find([str(desk / "other program")]) is None


def test_version_1_files_are_converted(in_tmp, tmp_path_factory):
    old = version(tmp_path_factory.mktemp("Desktop") / "v1", lampen=[LAMP],
                  instellingen={"latency_ms": 125, "stijl": "rustig"})
    assert takeover.take_over(str(old))["lamps"] == 1
    assert read("lamps.json") == [LAMP]
    assert load_settings() == {"latency_ms": 100, "style": "calm"}


def test_taking_over_later_keeps_a_copy_and_the_phone_link(in_tmp, tmp_path_factory):
    with open("settings.json", "w") as f:
        json.dump({"web_token": "now", "style": "mix"}, f)
    with open("lamps.json", "w") as f:
        json.dump([dict(LAMP, id="id-now")], f)
    old = version(tmp_path_factory.mktemp("Desktop") / "x", lamps=[LAMP], settings={"web_token": "old", "style": "wild"})
    assert takeover.take_over(str(old), keep=("web_token", "web_port"))
    assert load_settings() == {"web_token": "now", "style": "wild"}
    assert read("lamps.json")[0]["id"] == "id-a" and read("lamps.json.before")[0]["id"] == "id-now"
    assert read("settings.json.before")["style"] == "mix"
    assert takeover.take_over(".") is None and takeover.take_over(str(old.parent)) is None
