# Changelog

## 3.2.2 (2027-01-02)

**Changed**
- **Check for updates** is now at the bottom left of the window, on every page, in the place of *Quit*. What it finds opens
  in a window of its own, and installing is still a separate click.
- To stop the program, close its window. Only when it runs in the browser or with `start.bat`, where closing that window
  is not enough, there is a button **Quit LSC DJ Sync** on the Settings page.

## 3.2.1 (2026-12-28)

**New**
- **rekordbox**: the show uses the beat grids, phrases, waveforms and cues of your own rekordbox library. The program
  recognizes which track is playing and where it is, so it knows where the drop is before it comes: the light is there
  on the beat of the drop, breakdowns and buildups start where they really start, and beats and bars are those of
  rekordbox.
- The new page **rekordbox** reads your library (about a minute the first time, after that only what changed) and shows
  the track that is playing, its position and the next drop. The Show page, the phone remote and the analysis of a
  recording show the tracks too.
- A hot cue or memory cue named `drop` or `no drop` corrects a drop.
- Your library is only read, never changed, and rekordbox may be open. **Use rekordbox** on the page switches it off
  (`--no-rekordbox` for the commands).
- rekordbox doesn't tell other programs what is on the decks. Recognizing a track by its sound takes 10 to 30 seconds;
  until then, and for tracks that are not in your library, the show follows the sound as before.

**Fixed**
- With loud, busy music the program could hold on to a wrong tempo, for example 175 instead of 131 BPM. The light was
  then off the beat, and drops were missed. Now it notices this within seconds and corrects the tempo.
- When a timing video is refused, for example because another one is being measured, the phone now shows why. It could
  say *No connection to LSC DJ Sync* instead.

## 3.1.0 (2026-12-28)

**New**
- **Check for updates** on the Settings page looks on GitHub for a newer version and shows what is new in it.
  **Install update** downloads it, closes the program, installs it and opens the program again. Your lamps, settings, keys
  and recordings stay as they are. The download is only used when it is exactly the file of the release.

This version is the last one to install by hand: 3.0.0 doesn't have the button yet.

## 3.0.0 (2026-12-28)

**New**
- **A real Windows program**: download one installer, double-click it, and LSC DJ Sync is in the Start menu and on the
  desktop, with its own icon and its own window. No Python, no `start.bat` and no black window any more.
- **Your lamps, settings and Tuya keys come along**: at the first start the program finds the folder of the version
  with `start.bat` on your desktop, in Downloads or in Documents and copies them. **Import from an earlier version…**
  on the Settings page does the same for a folder somewhere else. The old folder is not changed, and its recordings
  stay in the list on the Analyze page.
- **Updating** is running the new installer. Lamps, settings, keys and recordings are in a folder of their own
  (**Open data folder** on the Settings page), so an update can't overwrite them.
- Closing the window stops the program. During a show it asks first.
- Starting the program a second time brings the open window to the front.

**Fixed**
- On Windows a second copy of the program could start next to the first one on the same network port. Now the
  second one notices the first.

`start.bat` and the commands still work for those who run the program from the source code.

## 2.5.0 (2026-12-27)

**New**
- **Set the timing with a video.** Tap **Film the lamps** on the phone remote and film the lamps for 10 seconds with the
  sound on, while a track with a clear kick plays. The program finds the music of the video back in what it heard,
  compares the flashes with the kicks, and sets the timing. *Undo* puts the old timing back. In the app, *Choose
  video…* on the Timing card does the same with a video you already made. The video goes only to your own PC and is
  deleted after measuring.
- MP3, FLAC and M4A recordings can be analyzed without installing ffmpeg yourself: it now comes with the packages that
  the program installs (`imageio-ffmpeg`, a download of about 40 MB, once).

## 2.4.0 (2026-12-27)

**New**
- **Add lamps in the app**: *Add lamp…* on the Lamps page searches your network and lists every Tuya device it
  finds. One click adds a lamp whose key is known; for a new lamp the program asks your Tuya account for the key
  when you saved your Access ID and Secret, or you type the key yourself. The lamp is tried before it is added, so
  a wrong key shows up right away. **Remove** takes a lamp out of the list.
- **One file to start**: `start.bat` installs the packages it needs by itself, the first time and after an update.
  `install.bat`, `check.bat`, `calibrate.bat` and `analyze.bat` are gone, because everything they did is in the
  app. Without Python on the PC, `start.bat` says what to do and opens the download page.
- **Create desktop shortcut** on the Settings page, with an icon and the black window minimized.
- **Lamps with a new IP address are found again**: with *Update IP addresses* on the Lamps page, and by itself
  during a show when a lamp can't be reached.
- **Drop now** and **Blackout** in the app (keys `D` and `B`) and on the phone. The show still runs by itself; these
  are for a drop the program doesn't hear, or a moment you want dark.
- **Light without a show** on the Lamps page: all lamps off, white (cool to warm) or one colour.
- **Lamps after a show** on the Settings page: warm light, as before, or off.

**Changed**
- A lamp without an IP address in the list is reported as such right away. The connection used to search the
  network by itself and hold up that lamp.

The light show itself is unchanged: without the new buttons it is still identical to 1.0.0, frame by frame.

## 2.3.0 (2026-12-17)

**New**
- **Shift half a beat** on the Timing card (app and phone; key `h` in `run --calibrate`). When the light lands
  between the kicks (on the "and": 1 *and* 2 *and* 3 *and* 4 *and*), one click moves the timing half a beat at
  the current tempo. With the 10 and 50 ms steps that took many clicks.

**Changed**
- The Timing card explains what the timing is: the program predicts every kick and sends the light that much
  earlier, and lamps need time to react, often a few hundred milliseconds, even on a fast network. The number
  now reads *ms before the beat*, and every button says when to use it: the flash comes after, before or
  between the kicks.
- The *Delay* per lamp on the Lamps page is now called **Hold back**, so it can't be mistaken for the timing.
  It only keeps a faster lamp in step with the others.
- README: step 6 explains the timing and the new button, and *Problems and tips* has a line for light that
  lands between the kicks.

## 2.2.1 (2026-12-17)

**Fixed**
- The program window filled up with *SoundcardRuntimeWarning: data discontinuity in recording*. Each of those
  warnings meant that a piece of sound was lost: the program asked the sound card to keep only 512 samples
  (12 ms) for it, so every hiccup on the PC longer than that lost sound. The sound card now keeps half a second,
  so short hiccups lose nothing. Gaps that still happen are counted in `lsc_dj.log` instead of printed.
- A phone or browser that drops its connection (for example when the phone's screen locks) no longer prints a
  *ConnectionResetError* traceback in the window. Other errors in the web server are one line in the window,
  with the details in `lsc_dj.log`.
- *Audio input: …* appears in the window only when the input changes, and only once it has been opened. It
  used to appear at every start, also when the input could not be opened. The sample rate is on the same line
  when it is not 44100 Hz.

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

## 1.0.0 (first version on GitHub)

The first version: a Python program that makes LSC Smart Connect (Tuya) lamps follow a DJ set live, over
your own wifi. The program and its messages are in Dutch in this version.

**The light show**
- Listens to what the PC plays and finds the beat, the tempo (to 0.05 BPM, also with missed kicks or a bass
  line between the kicks), the key, buildups and drops by itself.
- Colour never changes suddenly: new colours glide in over 8 s (5 s at a drop). The drop starts with an
  impact in its own colour, and its first 2 bars hit all lamps together.
- Patterns in the groove and the drop (`frequency`, `together`, `wave`, `alternate`, `bounce`, `offbeat`,
  `fan-out`), a short effect in the last bar before a new phrase (`stop`, `roll`, `sweep`, `double`,
  `stack`), buildup effects such as `accelerate`, and a countdown in the last bar of a buildup.
- Low-pass filter on the mixer: the light pulls back to the middle lamp, like a tunnel. Bass out with the EQ
  while the beat continues: the middle lamp breathes and the outer lamps tick along.

**The room moves along.** Looking straight into a bulb you only see brightness; walls and ceiling only move
when the lamps differ. A room layer runs underneath the beat response all the time:
- Colour wave: the hue rolls along the row of lamps (one round per 8 bars, at most ±25° per second); small in
  calm music (±18°), bigger at HIGH and in the drop (±44°).
- Light sweep: the brightest spot moves slowly back and forth (4 bars per side). It only dims *between* the
  beats; the hit on the kick stays full on all lamps.
- Saturated: in groove and drop the colours stay at least 86% saturated (white and pastel hardly show on a wall).
- Shock wave at the drop: the impact goes from the middle lamp outwards, the outer lamps 80 ms later.

On a real set the hue difference between the lamps reaches ±60° in groove and drop, while the beat peaks stay
full and the colour never changes suddenly.

**Detection, tuned on real sets**

Tuned on two real house sets of over an hour: Luuk van Dijk at Creamfields 2026 (131 BPM) and an own set
with tempo changes (127–133 BPM).

| | Creamfields | Own set |
|---|---|---|
| Tempo right* | 95% | 94% |
| Big drops recognised | 32 of 40 | 20 of 26 |
| False drops | 5 | 9 |

\* measured where two independent tempo measurements agree. On the own set there were no sudden colour
changes and no sudden white at all.

- Steady tempo: remembers the tempo of the last minutes, doesn't jump to wrong grids (131 → 175 or 98 BPM)
  because of syncopated bass and percussion, and locks quickly at the start of a set.
- Tight on the beat: a kick is recognised about 25 ms after its attack, so the light is sent that much
  earlier.
- Few false drops: a drop has to fall on a beat and start with a kick and a bass that stays; doubtful cases
  are confirmed a moment later, and the beat clock is set on the real kick. A kick roll with a pause, taking
  the bass out for 1½–2 bars with the EQ, or a single sub hit gives no drop, and a single bass hit in a
  breakdown is withdrawn within a second, so it doesn't block the real drop.
- After a drop: when the bass goes away the drop is over, and it doesn't "come back" with a new hit and
  colour.
- Calm where it should be: no buildup light for one-second buildups, no switch to the quiet part on a short
  pause in the kick, a new colour after a short break at most once per 30 s, and no echo effect in the
  groove.

**Using it**
- Double-click `start.bat` to start the show, and `calibrate.bat` to tune the timing.
- The audio input is remembered.
- Keeps going during a set: when the audio drops out the light carries on calmly and the program reconnects.
  Errors in the analysis are caught and logged.
- Log file `lsc_dj.log`: what the program heard and did (BPM and key, buildups, drops and why, effects,
  connection problems).
- Recording for analysis (`run --opname`): record what the program hears and replay exactly the same show
  without lamps.
