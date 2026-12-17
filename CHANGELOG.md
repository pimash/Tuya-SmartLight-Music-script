# Changelog

## 2.2.0 (2026-12-17)

**Changed**
- Clearer and more consistent texts in the app and on the phone: shorter sentences, one name for each thing,
  capitals where they belong, and messages that say what to do next.
- New button names: *Light up* is now **Identify**, *Which lamp is where?* is **Set positions…**, *Get my
  lamps* is **Import lamps** (under **Import from Tuya**), *Test the lamps* is **Run lamp test**, *Tuning mode*
  is **Timing test**, *Normal light* is **Pause effects**, *Without lamps* is **Preview without lamps**,
  *New colour* is **Next colour**, and *Start the show* is **Start show**. How colours are sent is now called
  the **Control mode** (Colour, Control or Music). The timing buttons say what they are for: *Light is late*
  (+10 ms, +50 ms) and *Light is early* (−10 ms, −50 ms).
- The Music card and the event log show the program's patterns and effects in plain words (*Pattern: wave*,
  *Low-pass filter*, *Countdown to the drop*) instead of internal names.
- The Check page and the `check` command: clearer results and advice for every line.
- A calmer look: flatter buttons, smaller corners, no glow on the logo and a solid start button.
- README and pictures updated to the new names.

## 2.1.2 (2026-12-17)

**Fixed**
- *music* on the Settings page (how colours are sent) did nothing with LSC lamps. In music mode the colour now
  goes to data point 28, like *control* (tinytuya does the same), instead of data point 27, which these lamps
  ignore.

## 2.1.1 (2026-12-17)

**Fixed**
- The show stopped right away with *RuntimeError: Error 0x800401f0* when it was started in the app after the
  check or the Settings page had used the sound card. On Windows the sound card works through COM, which has to
  be started in every thread that uses it; the show, the check and the Settings page now each do that.
- The sound card is released as soon as a show stops, so the check or the next show can use it right away.
- The file dialog on the Analyze page and opening reports and folders run in a thread of their own, in the COM
  mode that Windows wants for them.

**Tests**
- New tests for the sound card in several threads on Windows (they reproduce the error), and for releasing
  it when a show stops. The Windows test machines on GitHub now install soundcard for them.

## 2.1.0 (2026-12-17)

**New**
- **The app**: double-click `start.bat` and a window opens with buttons for everything, so no more commands
  to type. Five pages: **Show** (start and stop, the lamps live, timing, style, colours, brightness, what
  happened, QR code for your phone), **Lamps**, **Analyze**, **Check** and **Settings** (sound input, control
  mode, brightness curve, safe mode, record every set). It runs on this PC only: the window is a local web
  page that opens in Microsoft Edge or Chrome as an app window. The phone dashboard is still there.
- **Which lamp is which?** Every lamp has a *Light up* button: that lamp turns bright white and the others go
  dark. *Which lamp is where?* walks past the lamps one by one, asks where the white one stands (left, middle,
  right), then puts them in the right order and can name them Left, Middle and Right.
- **Get your lamps from Tuya inside the app**: fill in the Access ID and Secret of your Tuya cloud project and
  the program fetches the keys, finds the IP addresses on your network and writes the lamp list. No more
  tinytuya wizard. Errors from Tuya come with what to do (wrong secret, data center, expired trial).
- Lamps page: rename lamps, change IP addresses and delays, switch lamps off, change the order, and test them
  (colours, response time, speed) with the results in a table.
- `install.bat` installs the Python packages.
- 21 new tests for the app (101 in total).

**Changed**
- The README is rewritten as one story: what it is, what you need, how it works, and step by step from
  installing to your first set, with pictures.
- The steps for the Tuya developer website are checked against the website of December 2026 (it is now
  *platform.tuya.com*; *Devices > Link Tuya App Account*; the lamps must be in the Smart Life app, an LSC
  Smart Connect account can't be linked).
- `start.bat` opens the app instead of starting the show in the terminal. `python lsc_dj.py run` still
  works as before, and so do all other commands.
- Lamps stop and close their connection when a show, test or "light up" ends, so the next one can connect
  right away (most Tuya lamps take only one connection at a time).
- Clearer messages when the sound card can't be opened. The sound input you pick in the app is remembered
  together with its kind (output or microphone), because a USB controller can have both with the same name.
- A phone that opens the main link gets the phone dashboard.
- The lamps on screen (app, dashboard, report) glow in their own colour instead of with a grey centre.

The light show itself is unchanged (still frame by frame the same as 1.0.0).

## 2.0.0 (2026-12-17)

A big update around the light show, which itself is unchanged: for the same music, 2.0 sends exactly the
same colours to the lamps as 1.0.0 (checked frame by frame with `tools/compare_v1.py`).

**New**
- **Dashboard on your phone** (`http://<pc>:8765/?k=...`, QR code in the terminal): lamps live, tempo, key,
  level, energy, phrase position; latency buttons, calibration mode and control mode; style, colour theme,
  new colour, maximum brightness and "normal light" (pause with a soft crossfade); log of what happened.
  Protected with a secret key, standard library only, and it never slows down the show.
- **`analyze`**: process a recording of a set about 30x faster than live, with the same analysis and show as
  `run`. Prints a summary and writes a self-contained HTML report: timeline with zoom, lamp colours per
  moment, drops and buildups, events list, and a preview that plays the recording with the lamps on screen.
  `analyze.bat`: drag a recording onto it. Reads all common WAV formats in chunks (also 2-hour sets),
  mp3/flac/m4a through ffmpeg.
- **Check the detection yourself** in the report: *Beat click* plays a tick on every beat the program found
  (higher on the 1) and the zoomed timeline shows the beat grid. Mark missed drops (button or `D` key) and
  false ones (*Not a drop*), save them as `<recording>.marks.json`, and `analyze` (or `--marks`) prints how
  many real drops it found, which it missed and which were false.
- **`check`** (`check.bat`): Python and packages, settings and lamp list, every lamp (reachable on port 6668,
  key valid, response time), audio loopback and the dashboard port, with what to do when something fails.
- **Colour themes** (`--theme`: auto, warm, fire, sunset, neon, ocean, toxic, rave), `--max-brightness`.
- **Windows: 1 ms timer** while the show runs (instead of ~15.6 ms steps), so beat commands leave on time.
- `--sim` uses as many lamps as your lamp list (was always 4).
- Tests: 80 automatic tests on synthetic DJ tracks with known beats, buildups and drops, simulated lamps,
  the dashboard, the report and the settings, plus GitHub Actions on Windows and Linux.

**Fixed**
- **Latency crept 25 ms per session.** 1.0.0 saved the latency including its 25 ms kick-attack compensation
  and added the compensation again at the next start, so the light came 25 ms earlier after every session.
  Your saved value is corrected once when your settings are taken over.
- **`--safe` did nothing** in the automatic show (it only slowed down a manual strobe that no longer
  existed). It now limits every lamp to at most 3 flashes per second.
- The flicker check counted the deliberate 45 ms delay of the outer lamps in `fan-out` as flicker.
- The status line always showed `/8` for the bar in the phrase, also with `--phrase 16`.

**Changed**
- Everything is in English: code, commands, messages, dashboard, report, README.
  `instellingen.json` → `settings.json`, `lampen.json` → `lamps.json` (taken over automatically),
  `--kalibreer` → `--calibrate`, `--stijl rustig` → `--style calm`, `--opname` → `--record`,
  `--input standaard` → `--input default`. New `check.bat` and `analyze.bat` next to `start.bat` and `calibrate.bat`.
- The single 2800-line `lsc_dj.py` is now the `lscdj` package; `lsc_dj.py` only starts it.
- Unused code removed (manual strobe, blackout and flash triggers, forced drops, old looks).

**Known limitation**
- A drop right after a kick-roll buildup (kicks going 1/4 → 1/8 → 1/16 without a pause) can be missed, and
  bass coming back after 4 bars of EQ kill counts as a drop. This is the same in 1.0.0. Improving drop
  detection needs real recordings: record sets with `run --record` and analyze them.

## 1.0.0 (first version on GitHub; the code still said 5.3.0)

**The room moves along.** Looking straight into a bulb you only see brightness; walls and ceiling only move
when the lamps differ. A room layer now runs underneath the beat response all the time:
- Colour wave: the hue rolls along the row of lamps (one round per 8 bars, at most ±25° per second); small in
  calm music (±18°), bigger at HIGH and in the drop (±44°).
- Light sweep: the brightest spot moves slowly back and forth (4 bars per side). It only dims *between* the
  beats; the hit on the kick stays full on all lamps.
- Saturated: in groove and drop the colours stay at least 86% saturated (white and pastel hardly show on a wall).
- Shock wave at the drop: the impact goes from the middle lamp outwards, the outer lamps 80 ms later.

Measured on a real set: the hue difference between the lamps went from 0° to ±60° (groove and drop only),
the beat peaks stayed as bright, and there were still no sudden colour changes.

## 5.2.0

| | 5.0.1 | 5.1.0 | 5.2.0 |
|---|---|---|---|
| Tempo right (Creamfields / own set)* | 65% / 77% | 95% / 92% | 95% / 94% |
| Big drops recognised | 29/40 / 17/26 | 31/40 / 20/26 | 32/40 / 20/26 |
| False drops | 27 / 24 | 5 / 11 | 5 / 9 |
| Sudden colour changes per minute (own set) | ±2.7 | ±2.7 | 0 |
| Sudden white per minute (own set) | ±2.8 | ±2.8 | 0 |

\* measured where two independent tempo measurements agree.

- Colour never changes suddenly any more: new colours glide in over 8 s (5 s at a drop). The white hit at the
  drop became an impact in its own colour.
- New patterns `fan-out` and `offbeat`, new fills `stop`, `sweep` and `double`, buildup effect `accelerate`
  and a countdown in the last bar of a buildup. The first 2 bars of a drop hit all lamps together.
- Tighter on the beat: a kick is recognised ~25 ms after its attack, so the light is sent that much earlier.
- Low-pass filter = "tunnel" to the middle lamp; bass out with the EQ while the beat continues = middle
  breathes, outer lamps tick along.
- A single bass hit in a breakdown that is gone again is withdrawn within a second and no longer blocks the
  real drop. The tempo locks faster at the start of a set.

## 5.1.0 (tuned on real sets)

Tested and tuned on two real house sets of over an hour: Luuk van Dijk at Creamfields 2026 (131 BPM) and an
own set with tempo changes (127–133 BPM).

| | 5.0.1 | 5.1.0 |
|---|---|---|
| Tempo right (Creamfields / own set) | 66% / 69% | 94% / 81% |
| Big drops recognised | 29/40 / 17/26 | 31/40 / 20/26 |
| False drops (bass doesn't stay) | 27 / 24 | 5 / 11 |
| White hits per minute | ±1.4 | ±0.75 |
| Colour changes per minute | ±2.5 | ±1.7 |

- Steadier tempo: remembers the tempo of the last minutes and no longer jumps to wrong grids (131 → 175 or
  98 BPM) because of syncopated bass and percussion.
- Fewer false drops: a drop must start with a kick and a sustained bass; doubtful cases are confirmed a
  moment later, and the beat clock is set on the real kick.
- After a drop: when the bass goes away the drop is over and doesn't "come back" with a new hit and colour.
- No more echo effect in the groove (a running bass line was almost always taken for an echo).
- Calmer: no buildup light for one-second buildups, no flip to ambient on a short pause in the kick, and a
  new colour after a short break at most once per 30 s.

## 5.0.1

- Double-click `start.bat` to start the show, and the calibration file to tune the timing.
- The audio input is remembered.
- Doesn't crash in the middle of a set any more: when the audio drops out the light carries on calmly and the
  program reconnects. Errors in the analysis are caught and logged.
- Log file `lsc_dj.log`: what the program heard and did (BPM and key, buildups, drops and why, effects,
  connection problems).
- Recording for analysis: record what the program hears and replay exactly the same show without lamps.
- Fewer false drops: a drop only counts when it falls on a beat, and a kick roll with a pause no longer gives
  a drop. Taking the bass out for 1½–2 bars with the EQ or a single sub hit gives no drop.
- Better BPM and kick detection: accurate to 0.05 BPM, also with missed kicks or a bass line between kicks.
