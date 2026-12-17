# LSC DJ Sync 2.0

Make your LSC Smart Connect (Tuya) wifi bulbs move with your DJ set, live. Everything runs automatically
from the sound: there are no buttons to press during a set. The lamps are controlled **locally over wifi**,
without the cloud.

**New in 2.0** (details in [CHANGELOG.md](CHANGELOG.md)):

- **Dashboard on your phone**: see the lamps live, tune the timing, pick a colour theme, cap the brightness,
  or switch to calm "normal light" between sets. Scan the QR code in the terminal.
- **Analyze a recording of your set** (`analyze`): in seconds you get a report with the tempo, keys, every
  buildup and drop, and a preview where you play the recording and watch the lamps move along. Check the
  beats by ear (a tick on every beat it found) and mark drops it missed or got wrong.
- **`check`**: one command that tests Python, the packages, every lamp (reachable? key OK? how fast?), the
  audio and the dashboard port before a set.
- **Timing fix**: version 1.0.0 shifted the light 25 ms earlier after every session. Fixed.
- **`--safe` really works now**: at most 3 flashes per second (in 1.0.0 it did nothing).
- **Tighter beats on Windows** (1 ms timer while the show runs), colour themes, maximum brightness.
- **Everything in English**: code, commands, messages, dashboard and report.
- **The light show itself is unchanged**: for the same music, 2.0 sends exactly the same colours as 1.0.0
  (checked frame by frame, see *For developers*). Your settings and lamp list are taken over automatically.

## What it does

| In the music | Light |
|---|---|
| **Quiet part** (vocals, pads, intro, breakdown, no kick) | no beat light; a soft wave of light across the lamps, in one colour |
| **Groove** (kick running) | bright *on* every kick, then quickly back to dimmed (not off). Follows how loud the music is. When the kick stops, so does the beat light |
| **Bass turned out, beat keeps going** | the middle lamp breathes softly, the outer lamps tick along on the beat |
| **Buildup** | one colour that gets brighter and whiter; in the last bar a countdown 3-2-1-dark |
| Silence right before the drop | blackout |
| **Drop** | impact: all lamps fully on, 2 bars all together on the kick, then big patterns. The colour moves to a new one in 5 s. Only the drop goes to 100% |
| Kick returns after a breakdown | softly brighter in its own colour |
| Low-pass filter on the mixer | "tunnel": the light pulls back to the middle lamp |

**No strobe.** The light reacts to the kick and the drop, it doesn't flash for no reason.

**On the beat, not in between.** Brightness jumps *on* the beat and falls back to dimmed. Nothing jerky
happens between the beats (no flashes on hi-hats, no colour changes per bar). With `--style calm` it becomes
a flowing wave instead: bright on the beat, soft in between.

**Three levels, like a lighting designer.** The music is sorted by energy into LOW, MID and HIGH (like the
"Mood" in rekordbox). Higher means brighter and more movement. The groove stays below the maximum
(75 / 88 / 97%); only the drop gets 100%, so the drop feels bigger.

**Colour fits the mood and always changes slowly.** The colour only changes at a new part of the music
(drop, kick back after a breakdown, new track), and never suddenly: a normal change takes 8 seconds, at a
drop 5 seconds. Only the brightness reacts fast, on the beat. With the `auto` theme the colour follows the
mood: minor + high energy = red, minor and calm = purple or deep blue, major + high energy = orange/gold,
major and calm = teal/cyan. The other themes (`warm`, `fire`, `sunset`, `neon`, `ocean`, `toxic`, `rave`)
are fixed palettes that move one step at every new scene.

**The room moves along.** Looking straight into a bulb you only see brightness; walls and ceiling only show
movement when the lamps differ from each other. So underneath the beat there is always a slow **colour
wave** (the hue rolls along the row of lamps) and a **light sweep** (the brightest spot moves back and forth,
4 bars per side). In groove and drop the colours stay saturated, because white and pastel hardly show on a
wall.

**Movements** (change every 8 bars, always in the same order, depending on the level):

| Pattern | What you see |
|---|---|
| `frequency` | the middle lamp swells on the bass/kick, one outer lamp follows vocals and synths, the other the hi-hats |
| `together` / `slam` | all lamps swell together on the kick |
| `wave` | a brightness wave rolls smoothly across the lamps |
| `alternate` | middle and outer lamps bright in turn, per beat |
| `bounce` | the bright lamp jumps back and forth along the row, per beat |
| `fan-out` | every kick bursts from the middle outwards |
| `offbeat` | house: the middle lamp on the kick, the outer lamps pulse softly on the offbeat (hi-hat) |

**Fills.** In the last bar before a new phrase the light now and then does something else for one bar (in
turn): `stop` (2½ beats of hits, then dark until the 1 of the new phrase), `roll` (the light rolls across the
lamps every half beat), `sweep` (on every beat the light runs from left to right), `double` (double time:
outer lamps on the beat, middle in between) and `stack` (one more lamp on every beat). Fills change only
brightness and movement, never the colour.

**Buildups** use, in turn: `pulse` (a pulse per beat, later per half beat, brighter and brighter),
`accelerate` (a bright spot bounces across the lamps, faster and faster), `fill` (lamps switch on one by
one), `siren` (swells faster and faster), `snare-chase` (snare hits move the light one lamp along) and
`breathe`.

**Drops are recognised** when the bass comes back hard after a buildup, after a breakdown of 4 s or longer,
or after a kick roll. A single bass hit in a breakdown that is gone again is withdrawn within a second.

**Made for colour mode.** In colour mode many Tuya bulbs fade to every new colour by themselves. That is why
the hit on the beat stays up for a moment before it falls back, and why patterns jump per beat instead of
gliding.

## Installation (once)

**1. Python 3.8 or newer, and the packages**
```
pip install -r requirements.txt
```

**2. Put the lamps in the Smart Life app.** The LSC Smart Connect app cannot be linked to the Tuya developer
platform, but the lamps work fine with the free **Smart Life** app. Remove them from the LSC app and add
them in Smart Life.

**3. Get the local keys** (needed to control the lamps locally)
1. Make a free account on https://platform.tuya.com
2. *Cloud → Development → Create Cloud Project*: choose "Smart Home" and data center **Central Europe**.
3. In the project: *Devices → Link App Account* → scan the QR code with Smart Life (Me → scan icon).
4. Write down the **Access ID** and **Access Secret** (Overview tab).
5. In this folder, run:
   ```
   python -m tinytuya wizard
   ```
   Fill in the ID/secret, region `eu`, and answer **yes** to the network scan. This makes `devices.json`.

> Re-pairing a lamp in the app gives it a new key. Run the wizard and `setup` again after that.

**4. Make the lamp list**
```
python lsc_dj.py setup
```
This makes `lamps.json`. In it you can switch lamps off (`"enabled": false`), fill in a missing IP address,
or change the order. **The order matters.** With 3 lamps in a row, put the **middle** lamp second in the
list: it does the bass, the outer two do the mid and high sounds.

**5. Check and test**
```
python lsc_dj.py check
python lsc_dj.py test
```
`check` (or double-click `check.bat`) shows in one list whether Python, the packages, every lamp, the audio
and the dashboard port are OK, and what to do when something isn't. `test` makes the lamps go red, green,
blue, white and purple, and measures how fast every lamp reacts. Then tune the timing once (see below).

## Running

Double-click **`start.bat`**, or:
```
python lsc_dj.py run
```
That's all. Stop with **Ctrl+C**. Your saved timing, control mode, style and colours are used automatically.

Other options (usually not needed):

| Option | What |
|---|---|
| `--input "DDJ"` | a specific audio output/input (part of its name); `python lsc_dj.py audio` lists them. Remembered; back to the default with `--input default` |
| `--mic` | listen through a microphone near the speakers |
| `--style mix` / `wild` / `calm` | `mix` (default): bright on the beat, quickly back. `wild`: deeper and faster. `calm`: flowing wave. Saved |
| `--theme auto` / `neon` / ... | colours: `auto` follows the music; `warm`, `fire`, `sunset`, `neon`, `ocean`, `toxic`, `rave` are fixed palettes. Saved |
| `--max-brightness 0.6` | never brighter than 60% (small room). Saved |
| `--safe` | at most 3 flashes per second (photosensitive epilepsy) |
| `--no-key` | don't let the colour depend on the key of the music |
| `--gamma 2` | brightness curve for the eye; try 1.8–2.2 when dimming near the top makes little visible difference (saved) |
| `--record set.wav` | record what the program hears, to analyze it afterwards (see below) |
| `--sim` | no lamps: the colours are shown in the terminal |
| `--sim --file track.wav` | test with a file instead of live audio, without lamps |
| `--web-port 8766` / `--no-web` | other port for the dashboard / no dashboard |
| `--osc 8000` | optional rekordbox link (see below) |

**Audio when DJing:** by default the program listens to what your PC plays (loopback). If you use rekordbox
with a controller (ASIO), turn on **PC MASTER OUT** in rekordbox: the mix then *also* goes to a Windows
output the program can listen to (pick it with `--input` if it isn't your default output). Or use `--mic`.

## Dashboard on your phone

When the show starts, the terminal shows a link (and a QR code) like `http://192.168.1.10:8765/?k=...`.
Open it on your phone (same wifi as the PC) or on the PC itself. You see:

- the lamps live, the tempo, the key, the level (LOW/MID/HIGH), the energy and where you are in the phrase
- **Timing**: buttons for when the light comes after or before the kick, and calibration mode
- **Light**: style, colour theme, "new colour", maximum brightness and **normal light** (pauses the show
  with a calm warm light; switch it off and the show fades back in)
- **What happened**: drops, buildups, effects, setting changes

Changes are saved and used next time. The `?k=...` part is a secret key that is made once: without it
nobody else on the network can change your lights. Windows may ask whether Python may use the network the
first time: allow **Private networks**, otherwise your phone can't connect. For the QR code in the terminal
the `qrcode` package is needed (it is in `requirements.txt`).

## Tune the timing to the beat (once)

Double-click **`calibrate.bat`**, or:
```
python lsc_dj.py run --calibrate
```
Play a track with a clear kick. All lamps now only flash white on the beat. Use the keys (or the buttons on
the dashboard):

| Key | |
|---|---|
| `[` / `{` | flash comes **after** the kick: send 10 / 50 ms earlier |
| `]` / `}` | flash comes **before** the kick: send 10 / 50 ms later |
| `m` | another control mode: `colour` → `control` → `music` (pick the tightest) |
| `q` | stop and save to `settings.json` |

In `colour` mode many Tuya bulbs show a soft transition by themselves, which feels like a delay; `control`
and `music` jump instantly.

**Lamps not in step with each other?** `python lsc_dj.py test` measures the response time of every lamp and
suggests a `"delay_ms"` for the faster ones in `lamps.json`.

## Analyze a recording of your set

Record what the program hears during a set:
```
python lsc_dj.py run --record myset.wav
```
Afterwards, drag `myset.wav` onto **`analyze.bat`**, or run:
```
python lsc_dj.py analyze myset.wav
```
This runs the whole recording through exactly the same analysis and light show as the live show, about 30
times faster than real time, and opens `myset.lightshow.html` in your browser:

- summary: length, tempo, keys, number of drops/buildups/breakdowns, and how the set was split into parts
- a timeline of the whole set (zoom with the mouse wheel, drag to scroll): loudness and kicks, the part of
  the music, the colour of every lamp, the tempo, and red lines at the drops
- a preview: press play and you hear the recording while the lamps on screen do what your real lamps would
  do (keep the report next to the recording)
- a list of everything the program heard and did; click a line to jump there

WAV works always (8/16/24/32-bit and float). mp3, flac and m4a work when [ffmpeg](https://ffmpeg.org) is
installed. Any WAV/mp3 of a mix works, it doesn't have to be recorded by the program.

### Is it hearing the beats and drops right?

The report is made to check that yourself:

- **Beats:** press play and switch on **Beat click**. You hear a tick on every beat the program found (a
  higher one on the 1 of the bar); the ticks should land on the kicks. In a breakdown without kicks
  the ticks stop after a few seconds, just like the beat flashes of the lamps. Zoom in on the timeline and
  white lines show the beat grid on top of the loudness, where the peaks are the kicks. Compare the tempo
  with the BPM rekordbox shows.
- **Missed drop:** pause where the drop is and press **+ Missed drop here** (or the `D` key).
- **Drop that wasn't one:** click **Not a drop** next to that DROP line in the list.
- Press **Save marks**: your browser saves `myset.marks.json` (usually in Downloads). Put it next to
  `myset.wav`, or point to it with `--marks`:
  ```
  python lsc_dj.py analyze myset.wav --marks myset.marks.json
  ```
  `analyze` then prints how many of your drops it finds, and shows your marks in the report:
  ```
    Your marks   7 of 8 real drops found (88%)
                 missed: 41:12
                 1 false: 12:30
  ```

Your marks are also kept in the browser, so you can close the report and continue later. The marks don't
change the program. Recordings with marked mistakes are what the drop detection needs to get better
without tuning it to one set; keep them (WAV + `.marks.json`) and share them when you want it improved.

## Updating from 1.0.0

- Your `instellingen.json` and `lampen.json` are taken over automatically into `settings.json` and
  `lamps.json` the first time 2.0 runs. The old files are left alone; delete them once 2.0 works for you.
- The saved latency is corrected for the 1.0.0 bug, so the timing is exactly what you had at the end of your
  last session. Check it once with `calibrate.bat` anyway.
- Command names are English now: `--kalibreer` → `--calibrate`, `--stijl rustig` → `--style calm`,
  `--opname` → `--record`, `--input standaard` → `--input default`. `start.bat` and `calibrate.bat` are
  updated.

## rekordbox link (optional, experimental)

**What doesn't work:** rekordbox's Lighting mode only sends DMX512 (through an RB-DMX1, DDJ-FLX10 or ENTTEC
interface), so it can't drive wifi bulbs directly. rekordbox's phrase data also doesn't come out through an
official route without SoundSwitch (paid, separate subscription).

**What does work:** the separate open-source program [rkbx_link](https://github.com/grufkork/rkbx_link) reads
the beat grid and phrase data from rekordbox and sends it as OSC. This program can receive that and uses it to
pin beat, bar and phrase *exactly* instead of estimating them from the audio. Everything else (buildup,
drop, effects, colour) still comes from the audio analysis. Without OSC data everything falls back to audio
only.

1. Install and start rkbx_link following its own README (Windows, works with specific rekordbox versions).
2. In rkbx_link set the OSC target to `127.0.0.1` port `8000` and switch on the beat, time and phrase
   messages (they are off by default).
3. Start this program with `python lsc_dj.py run --osc 8000`. The status line shows `RBX` as soon as data
   arrives. Pick a specific deck with `--osc-deck 1` (default `master`).

**Note, untested:** this was tested with a simulated rkbx_link sender, **not** with real rekordbox or
rkbx_link. rkbx_link is an unofficial tool that reads rekordbox's memory; it only works with certain rekordbox
versions and can break after an update. Whether rekordbox allows this is outside what could be checked: read
the terms yourself and use it at your own risk. If it doesn't work, run without `--osc`; you only miss the
exact bar boundaries.

## Does it flicker anyway?

When you stop (Ctrl+C) the program shows a **flicker check**: which effects made brightness jumps *between*
the beats, and how often a lamp had to reconnect (wifi). The analysis report shows the same. Send that
overview along when something flickers that shouldn't.

## Good to know

- **Wifi bulbs are not DMX.** Each lamp manages about 8 to 12 updates per second. If the lamps stutter, try
  `--max-rate 7`.
- Give the lamps a **fixed IP address** in your router and make sure they have a good 2.4 GHz signal.
- **Key colours are experimental.** With music without a clear key the colour choice can be less logical;
  `--no-key` or a fixed theme gives steady, well-matching colours.
- Everything the program heard and did during a show is in `lsc_dj.log`.
- Getting an error about `fromstring` on Windows? `pip install "numpy<2"` helps.

## For developers

The code is in the `lscdj` package; `lsc_dj.py` only starts it (`python -m lscdj` works too).

| Module | What |
|---|---|
| `analysis.py` | beat, tempo, bar/phrase, key, buildup and drop detection |
| `show.py` | the light show (states, patterns, fills, buildups, room layer, colour) |
| `engine.py` | analysis → rekordbox → show → pause/brightness/safe mode; shared by `run` and `analyze` |
| `lamps.py` | Tuya protocol, one thread per lamp |
| `audio.py` | live audio (soundcard loopback/mic) and audio files |
| `dashboard.py`, `web/dashboard.html` | phone dashboard (standard library web server + Server-Sent Events) |
| `report.py`, `web/report.html` | set analysis and HTML report |
| `cli.py`, `settings.py`, `rekordbox.py` | commands, settings files, rkbx_link OSC |

Tests (no lamps or audio device needed; they use synthetic DJ tracks with known beats and drops from
`tests/synth.py` and simulated lamps):
```
pip install pytest
python -m pytest
```
`python tools/compare_v1.py` runs synthetic tracks through 1.0.0 (from the git tag) and through the current
code and checks that every colour of every lamp is identical, frame by frame. The synthetic tracks are only
used to check the program, never to tune it: the detection itself is unchanged since 1.0.0, which was tuned
on real recordings.
