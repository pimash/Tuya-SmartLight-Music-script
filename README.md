# LSC DJ Sync

**Turn a few cheap LSC Smart Connect wifi bulbs into a light show that follows your DJ set.**

LSC DJ Sync listens to the music your PC plays. It hears the beat, the buildups and the drops, and moves your
lamps along, all by itself: there is nothing to press while you mix. Bright on every kick, one colour that
gets brighter during a buildup, a blackout just before the drop, and then everything at once. The lamps are
controlled directly over your wifi, so the light lands on the beat, and nothing goes through the cloud
during a show.

![The app during a drop: three lamps in different colours, the tempo, the key and the timing](docs/images/app-show.png)

*The app while a set is playing. The three circles are your lamps, live.*

## Contents

1. [What it does during a set](#what-it-does-during-a-set)
2. [What you need](#what-you-need)
3. [How it works](#how-it-works)
4. [Getting started](#getting-started): install, the keys of your lamps, the order, the check, the timing,
   your first set
5. [rekordbox](#rekordbox): your own beat grids, phrases and drops
6. [Phone remote](#phone-remote)
7. [Analyze a recording of your set](#analyze-a-recording-of-your-set), and check the beats and drops yourself
8. [The light show in detail](#the-light-show-in-detail)
9. [Problems and tips](#problems-and-tips)
10. [Updating](#updating)
11. [Command line](#command-line) (for advanced users), [rkbx_link](#rkbx_link-optional-experimental),
    [for developers](#for-developers)

## What it does during a set

Imagine three lamps in a row behind your decks. This is what they do while you play:

| In the music | The lamps |
|---|---|
| **Intro, breakdown, vocals** (no kick) | a slow, soft wave of light across the lamps, in one colour |
| **Groove** (the kick is running) | bright *on* every kick, then quickly back to dimmed. The busier the music, the more movement |
| **Buildup** | one colour that gets brighter and whiter, faster and faster; in the last bar a countdown 3-2-1 |
| **Just before the drop** | dark |
| **Drop** | everything at full power on the kick, then big patterns, and a new colour |
| **You turn the bass out or close the filter** | the light follows: the middle lamp breathes, or the light pulls back to the middle |

There is **no strobe**, and the colour never jumps: it only changes at a new part of the music, and glides
there in 5 to 8 seconds. Only the brightness reacts fast, on the beat. The groove never goes to 100%, so the
drop always feels bigger. There is a *safe mode* that allows at most 3 flashes per second.

With three lamps the **middle one does the bass** and the outer two the mid and high sounds. Two, four or
more lamps work too. All the details are in [The light show in detail](#the-light-show-in-detail).

## What you need

- A **Windows 10 or 11 PC** that plays the music: rekordbox with a controller, Serato, Spotify, YouTube,
  anything.
- **LSC Smart Connect** colour bulbs (Action) or other **Tuya** wifi bulbs. Three in a row works best.
- The **Smart Life** app on your phone (free). Your lamps have to move from the LSC app to Smart Life, see
  [step 2](#2-put-your-lamps-in-the-smart-life-app).
- A free **Tuya developer account**, once, to get the secret key of every lamp (about 15 minutes, see
  [step 3](#3-get-the-keys-of-your-lamps)).
- The PC and the lamps on the **same network** (the lamps use 2.4 GHz wifi; the PC may use a cable).

## How it works

![Your music goes into LSC DJ Sync on your PC, which sends the light over your wifi to the lamps. The Tuya cloud is only used once, for the keys. Your phone can watch and change the show.](docs/images/how-it-works.png)

The program listens to what your PC plays (the same sound that goes to your speakers, not a microphone),
finds the beat and the structure of the music, and decides the colour and brightness of every lamp about 20
times a second. It sends each lamp its colour **a little ahead of the beat** (you set how much once, in
[step 6](#6-tune-the-timing-once)), because a wifi bulb needs a moment to react. Do you play with rekordbox? Then it
also uses the beat grids and phrases of your own library, see [rekordbox](#rekordbox).

LSC lamps are Tuya lamps. A Tuya lamp only obeys commands that are locked with its own secret key (the
*local key*). Only the Tuya cloud knows that key, so the program fetches it **once**, with your own free
developer account. After that, the cloud is only used when you add a new lamp: the show runs on your PC and your
wifi only.

## Getting started

### 1. Install the program

1. Download **`LSC-DJ-Sync-Setup-<version>.exe`** from the
   [latest release](https://github.com/pimash/Tuya-SmartLight-Music-script/releases/latest) (under *Assets*).
2. Double-click it. Windows may say *Windows protected your PC*, because the installer has no paid certificate:
   click **More info → Run anyway**.
3. Click **Install**. LSC DJ Sync is now in the Start menu and, if you like, on your desktop. You don't need Python
   and no administrator password.

The first time, Windows asks whether LSC DJ Sync may use the network. Allow **Private networks**, otherwise your
phone can't connect and the program can't search for lamps.

**Did you use the version with `start.bat`?** Close it first. At its first start the program looks for that folder on
your desktop, in Downloads and in Documents, and copies your lamps, settings and Tuya keys. A message in the app
says which folder it used. Is the folder somewhere else? Click **Import from an earlier version…** on the
**Settings** page. The old folder stays as it is; delete it once everything works. Your recordings stay there too
(the Analyze page lists them), so keep its `recordings` folder if you want to keep them.

**Closing the window stops the program.** While a show is running it asks first. (With `start.bat` it is the black window
that you close, or you click **Quit LSC DJ Sync** on the Settings page.)

Everything is done with buttons in the app from here on. There are six pages: **Show**, **Lamps**, **rekordbox**,
**Analyze**, **Check** and **Settings**.

### 2. Put your lamps in the Smart Life app

The keys of your lamps can only be fetched from an account of the **Smart Life** (or Tuya Smart) app. An
account of the **LSC Smart Connect** app can't be linked to the Tuya developer website. The lamps work just
as well in Smart Life:

1. Install **Smart Life** and make an account. Choose your own country: it decides the data center of your
   account (Netherlands and Belgium: *Central Europe*), which you need in step 3.
2. In the **LSC Smart Connect** app, remove the lamps.
3. In **Smart Life**, add them: **+** → **Add Device**, and follow the app (usually: switch the lamp off and
   on three times, until it blinks quickly).
4. Give every lamp a name you recognise, and check that you can switch it on and off in Smart Life.

> **Keep them in Smart Life.** A lamp gets a new secret key every time it is removed and added again. If
> that happens, click *Import lamps* again in the app (step 3.6); your names and order are kept.

### 3. Get the keys of your lamps

This is done once, on the Tuya developer website. It is free (the API you need is a free trial, see the
problems below).

1. **Make an account** on [platform.tuya.com](https://platform.tuya.com) (*iot.tuya.com* goes to the same
   place). If it asks for an *Account Type*, choose to skip this step.
2. **Make a cloud project**: in the menu on the left click **Cloud → Development → Create Cloud Project**.
   - *Project Name*: anything, for example *LSC DJ Sync*.
   - *Industry* and *Development Method*: **Smart Home**.
   - *Data Center*: the data center of your Smart Life account. For the Netherlands and Belgium that is
     **Central Europe Data Center** (other countries: see [Tuya's list](https://github.com/tuya/tuya-home-assistant/blob/main/docs/regions_dataCenters.md)).
3. **Choose the API services.** After *Create*, a wizard asks which API services the project needs. Add
   **Smart Home Basic Service** and **Device Status Notification** if they are offered, and confirm. Then open
   the tab **Service API** of your project and check that **IoT Core** and **Authorization Token Management**
   are listed. If not: **Go to Authorize**, pick them and subscribe. Turn off pop-up blockers for this page,
   otherwise subscribing fails without a message.
4. **Link your Smart Life account**: in your project open the tab **Devices → Link Tuya App Account → Add
   App Account**. Choose **Automatic** and **Read Only Status** (the program can still control the lamps)
   and click OK. A QR code appears. In Smart Life on your phone, go to **Me** (bottom right), tap the **scan
   icon** at the top right, scan the code and confirm. Your lamps now appear in the device list of the
   project.
5. **Copy the two codes**: in the tab **Overview** of your project you find the **Access ID** (also called
   Client ID) and the **Access Secret** (Client Secret).
6. **In the app**: open the **Lamps** page, paste both codes under *Import from Tuya*, choose the
   same data center as your project, and click **Import lamps**. Switch the lamps on first. In about 30
   seconds the program fetches the keys, searches your network for the IP address of every lamp, and makes
   your lamp list.

**When something goes wrong**, the app tells you what to do. The usual problems:

| You see | What to do |
|---|---|
| *The Access ID or Access Secret is not right* | Copy both again from the **Overview** tab (no spaces), and pick the data center of your project in the app. |
| *Your Tuya project has no devices* | Do step 4 (link Smart Life). Linked already? Then the data center of the project is not the one of your Smart Life account: add the right data center to the project and choose it in the app. |
| *The project has no permission* | Tab **Service API** → **Go to Authorize** → add **IoT Core** and **Authorization Token Management** (pop-up blockers off). |
| *The free IoT Core trial has expired* | The trial lasts a month. **Cloud → Cloud Services** (or **Project Management**) → **IoT Core** → **Extend Trial Period**. Approval takes from minutes to a day or two. You only need it when you fetch keys again; the show itself never uses the cloud. |
| *No IP address found for …* | That lamp is not switched on (wall switch?), or on another network (guest wifi), or Windows blocked the search (see *Your phone can't connect* in [Problems and tips](#problems-and-tips)). Switch it on and click **Update IP addresses** on the Lamps page, or type the address there; your router shows it. |
| The QR code doesn't scan | Turn off dark-mode extensions in your browser (like Dark Reader) and reload the page. |
| Your lamps are in the LSC Smart Connect app | That account can't be linked: do step 2. |

The program saves the codes in `tinytuya.json` and the keys in `devices.json` and `lamps.json`, in the
data folder of the program. **Keep these files to yourself**: with them anyone on your network can control your lamps.

#### Adding a lamp later

![The Add lamp window: the devices found on the network, one with the button Add and one that still needs its key](docs/images/app-add-lamp.png)

Bought another lamp? Add it to Smart Life (step 2), switch it on, and click **Add lamp…** on the **Lamps** page. The
program searches your network and lists every Tuya device it finds:

- **Add**: the program knows the key of this lamp. One click and it is in your list. When you saved the two codes
  from step 3, the program asks your Tuya account for the key of a new lamp by itself.
- **Enter key**: the key is not known yet. Click **Import from Tuya** to get it, or type the local key yourself if
  you have it, for example from Home Assistant or the tinytuya wizard.

The lamp is tried before it is added, so a wrong key or a lamp that is switched off shows up right away and not
during your set. **Remove** takes a lamp out of the list; it stays in Smart Life.

### 4. Put the lamps in the right order

![The Lamps page: three lamps named Left, Middle and Right; the middle one is lit](docs/images/app-lamps.png)

The program needs to know where every lamp stands, from left to right. On the **Lamps** page:

- **Identify** makes one lamp bright white and turns the others off, so you see which one it is.
- **Set positions…** does this for every lamp: the lamps light up one by one, and you click where
  the white one stands. At the end the lamps are put in the right order, and can be named *Left*, *Middle*
  and *Right*.

![Set lamp positions: "Where does the white lamp stand?" with the buttons Left, Middle and Right](docs/images/app-calibrate.png)

On the same page you can rename lamps, switch a lamp off for the show, change the order with the arrows, and
**Run lamp test**: they go red, green, blue, white and purple, and the program measures how fast every lamp
reacts. If one lamp is visibly faster than the others, the test suggests a **hold back** value for it, which
keeps it in step with the others. Otherwise leave *Hold back* at 0: the timing of all lamps together is set on
the Show page (step 6). Click **Save changes** when you changed something.

**Update IP addresses** finds lamps that got a new address from your router. During a show the program does this by
itself for a lamp it can't reach. **Light without a show** switches all lamps off, or gives them white light or
one colour, for when you are not playing.

### 5. Check that everything is ready

![The Check page: everything green, three lamps reachable with their response times](docs/images/app-check.png)

The **Check** page tests the program, your settings, every lamp (reachable? key right? how
fast?) and the sound, and tells you what to do about every red line. Click **Run check** before every set.

### 6. Tune the timing (once)

The light should land exactly on the kick. The program knows the tempo, so it predicts every kick and sends
the light a little earlier: the **Timing** on the Show page says how much. That time is not about the speed
of your internet: it is how long your lamps take to show a change (wifi plus the lamp itself, including its
fade), often a few hundred milliseconds even on a fast network. With too little, the light comes late, and
around a quarter of a second late it lands exactly between the kicks. You tune it once.

**The easy way: film the lamps**

<img src="docs/images/phone-timing.png" alt="The Timing card on the phone: Film the lamps, and the result: Timing set to 262 ms, the light came 162 ms too late" width="270" align="right">

1. Click **Start show** and play a track with a clear, steady kick, loud enough to hear in the room.
2. Open the [phone remote](#phone-remote) and tap **Film the lamps**. The lamps now flash white on every beat. Film
   them for about 10 seconds, **with the sound on**, and choose *Use video*. Hold the phone still, with all lamps in
   the picture and little other light.
3. After a few seconds the phone shows how much too late or too early the light came, and the timing is set. Tap
   **End timing test** to go back to the show, or **Undo** to put the old timing back.

The program knows what it heard and when it sent each flash. It finds that music back in the sound of your video, so
it can compare the flashes with the kicks, to about 20 ms. The video goes only to your own PC, over your own wifi, and
is deleted after measuring. Did you film with the camera app of your phone during the timing test? Tap **Use a video
from this phone**, or use **Choose video…** on the PC, within 9 minutes.

<br clear="right">

**By eye**

1. Play a track with a clear kick.
2. On the **Show** page, switch on **Timing test**. The lamps now only flash white on every beat.
3. Where does the flash land?
   - **Between the kicks** (on the "and": 1 *and* 2 *and* 3 *and* 4 *and*): click **Shift half a beat**.
   - **After** the kick: click **+10 ms** next to *Light is late* (the program sends earlier).
   - **Before** the kick: click **−10 ms** next to *Light is early*.

   The 50 ms buttons take bigger steps. Repeat until the flash falls on the kick.

Optional: try the three control modes on the **Settings** page (*Colour*, *Control*, *Music*) and keep
the one that looks tightest. In *Colour* mode many Tuya bulbs fade a little by themselves, which feels
like a small delay; tune the timing again after you change the mode.

Switch the timing test off again. The timing is saved.

### 7. Your first set

Click **Start show** and play music. That's all.

- **Sound**: by default the program listens to what you hear on this PC. Using rekordbox with a controller?
  rekordbox then often takes the sound card for itself (ASIO). Turn on **PC MASTER OUT** in rekordbox's
  audio settings, so the mix also goes to a Windows output, and choose that output on the **Settings** page
  if it isn't your default one.
- **Light**: on the Show page you choose the style (*Calm*, *Mix*, *Wild*), the colour theme (*Auto*
  follows the mood of the music; or a fixed palette like *Neon*, *Ocean*, *Fire*), the maximum brightness,
  and **Next colour**. **Pause effects** gives steady warm light, for between sets.
- **Take over** (not needed: the show runs by itself): **Drop now** (key `D`) starts the drop at the moment you
  press it, for a drop the program doesn't hear. **Blackout** (key `B`) keeps the lamps dark until you press it
  again or press *Drop now*.
- **Record this set** saves what the program hears in the `recordings` folder, to analyze it afterwards.
- **Preview without lamps** shows the light only on the screen, to try things out.

Everything you change is saved for the next time. What the lamps do when you stop the show (**warm light** or
**off**) is on the Settings page.

![The Settings page: where the program listens (what you hear on this PC, an output of your controller, or a microphone), the control mode, safe mode](docs/images/app-settings.png)

## rekordbox

![The rekordbox page: how many tracks are ready for the show, the track that is playing with its position and the next drop, and what the show uses](docs/images/app-rekordbox.png)

From the sound alone the program can only notice a drop when it is already there. rekordbox knows your tracks from
beginning to end. With **Use rekordbox** on (it is, by default), the show uses what rekordbox found out about them, and
the light is there on the beat of the drop.

**Setting it up:** open the **rekordbox** page and click **Read library**. The first time takes about a minute for a few
thousand tracks. After that, new and changed tracks are read by themselves at the start of a show. The page says how many
tracks are ready. *Not analyzed* are tracks without a beat grid or waveform: let rekordbox analyze them first.

While you play, **Now playing** shows the track, the position, and how many bars it is to the next drop. The Show page
and the phone remote show the track and the next drop too.

| From rekordbox | What the show does with it |
|---|---|
| **Beat grid** | The beats and the first beat of every bar, exactly as you see them in rekordbox. A grid that is wrong there is wrong here too. |
| **Phrases** | New patterns and colours start at a new phrase, and the countdown ends exactly at the drop. |
| **Waveform** | Where the bass leaves and really comes back: that makes a part a breakdown, a buildup or a drop. |
| **Cues** | You decide: a hot cue or memory cue named `drop` makes that beat a drop, `no drop` removes one. Nothing else in the name. |
| **History** | A track that you just started is recognized sooner. |

**What is not possible.** rekordbox doesn't tell other programs which track is on a deck, or where it is. The program
therefore recognizes the track by its sound:

- That takes 10 to 30 seconds from the moment you hear the track clearly. Until then the show follows the sound, as it
  always did. During a transition it does so too, until the new track is the louder one.
- It works for tracks in your rekordbox library that have been analyzed. For streaming tracks without an analysis on this
  PC, other people's USB sticks and other music, the show follows the sound.
- The sound has the last word. When you take the bass out, repeat a part in a loop or jump to another cue, the show follows
  what you hear, and a drop where the bass doesn't come back is cancelled.

Your library is only read, never changed, and rekordbox may be open. Everything stays on your PC. Tested with the library
of rekordbox 7.2. Pioneer has not published how the library is stored, so an update of rekordbox can change it. The
rekordbox page then says that the library can't be read, and the show goes on with the sound.

## Phone remote

<img src="docs/images/phone.png" alt="The phone dashboard: three lamps live, DROP, 128 BPM" width="270" align="right">

The **Phone remote** card on the Show page has a QR code. Scan it with your phone's camera (same wifi as the PC) and you see the show
live in the DJ booth: the lamps, the tempo, the track (with [rekordbox](#rekordbox)), the key, where you are in the phrase, and what happened. You
can also press **Drop now** and **Blackout**, [set the timing with a video](#6-tune-the-timing-once), change the timing, the style, the colours and the brightness, or
pause the effects.

The link contains a secret code, so nobody else on the network can change your lights. The first time,
Windows may ask whether LSC DJ Sync may use the network: allow **Private networks**, otherwise your phone can't
connect. Only the PC itself can change the lamp list, the settings files or quit the program.

<br clear="right">

## Analyze a recording of your set

![The Analyze page: a recording of 4:05 at 126.3 BPM with 2 drops, and the list of recordings](docs/images/app-analyze.png)

On the **Analyze** page you pick a recording (your recordings are listed; *Choose file…* opens any WAV,
mp3, flac or m4a). In a few minutes the program runs the whole
set through exactly the same analysis and light show as live, and shows the tempo, the drops, the buildups
and the breakdowns. **Open report** for all the details:

![The report: summary tiles, the lamps, and a timeline with the parts of the music, the colours of every lamp and the drops](docs/images/report.png)

- a timeline of the whole set (zoom with the mouse wheel): loudness and kicks, the part of the music, the
  colour of every lamp, the tempo, and the drops
- a preview: press **Play** and you hear the recording while the lamps on screen do what your real lamps
  would do
- a list of everything the program heard and did; click a line to jump there

### Check the beats and drops yourself

The report is made to check whether the program hears your music right:

- **Beats**: press Play and switch on **Beat click**. You hear a tick on every beat the program found (a
  higher one on the 1 of the bar); the ticks should land on the kicks. Zoom in on the timeline and white
  lines show the beat grid on top of the loudness, where the peaks are the kicks. Compare the tempo with the
  BPM in rekordbox.
- **A drop it missed**: pause where the drop is and press **+ Missed drop here** (or the `D` key).
- **A drop that wasn't one**: click **Not a drop** next to that line in the list.
- **Save marks**: your browser saves `<recording>.marks.json` (usually in Downloads). Put it next to the
  recording and analyze it again: the program then says how many of your real drops it found, which it
  missed and which were false.

Your marks don't change the program. Recordings with marked mistakes are exactly what is needed to make the
drop detection better without tuning it to one set: keep them (the WAV and the `.marks.json`).

## The light show in detail

**Three levels, like a lighting designer.** The music is sorted by energy into LOW, MID and HIGH (like the
"Mood" in rekordbox). Higher means brighter and more movement. The groove stays below the maximum
(75 / 88 / 97%); only the drop gets 100%, so the drop feels bigger.

**On the beat, not in between.** Brightness jumps *on* the beat and falls back to dimmed. Nothing jerky
happens between the beats (no flashes on hi-hats, no colour changes per bar). The *calm* style makes it a
flowing wave instead: bright on the beat, soft in between. *wild* is deeper and faster.

**Colour fits the mood and always changes slowly.** The colour only changes at a new part of the music
(drop, kick back after a breakdown, new track), and never suddenly: a normal change takes 8 seconds, at a
drop 5 seconds. With the *auto* colours the colour follows the mood: minor + high energy = red, minor and
calm = purple or deep blue, major + high energy = orange/gold, major and calm = teal/cyan. The other colour
themes (*warm*, *fire*, *sunset*, *neon*, *ocean*, *toxic*, *rave*) are fixed palettes that move one step at
every new part.

**The room moves along.** Looking straight into a bulb you only see brightness; walls and ceiling only show
movement when the lamps differ from each other. So underneath the beat there is always a slow **colour
wave** (the colour rolls along the row of lamps) and a **light sweep** (the brightest spot moves back and
forth, 4 bars per side). In groove and drop the colours stay saturated, because white and pastel hardly show
on a wall.

| In the music | Light |
|---|---|
| Quiet part (vocals, pads, intro, breakdown, no kick) | no beat light; a soft wave of light across the lamps, in one colour |
| Groove (kick running) | bright *on* every kick, then quickly back to dimmed (not off). Follows how loud the music is. When the kick stops, so does the beat light |
| Bass turned out, beat keeps going | the middle lamp breathes softly, the outer lamps tick along on the beat |
| Buildup | one colour that gets brighter and whiter; in the last bar a countdown 3-2-1-dark |
| Silence right before the drop | blackout |
| Drop | impact: all lamps fully on, 2 bars all together on the kick, then big patterns. The colour moves to a new one in 5 s. Only the drop goes to 100% |
| Kick returns after a breakdown | softly brighter in its own colour |
| Low-pass filter on the mixer | "tunnel": the light pulls back to the middle lamp |

**Movements** (change every 8 bars, in a fixed order, depending on the level):

| Pattern | What you see |
|---|---|
| `frequency` | the middle lamp swells on the bass/kick, one outer lamp follows vocals and synths, the other the hi-hats |
| `together` / `slam` | all lamps swell together on the kick |
| `wave` | a brightness wave rolls smoothly across the lamps |
| `alternate` | middle and outer lamps bright in turn, per beat |
| `bounce` | the bright lamp jumps back and forth along the row, per beat |
| `fan-out` | every kick bursts from the middle outwards |
| `offbeat` | house: the middle lamp on the kick, the outer lamps pulse softly on the offbeat (hi-hat) |

**Fills.** In the last bar before a new phrase the light now and then does something else for one bar:
`stop` (2½ beats of hits, then dark until the 1 of the new phrase), `roll` (the light rolls across the lamps
every half beat), `sweep` (on every beat the light runs from left to right), `double` (double time: outer
lamps on the beat, middle in between) and `stack` (one more lamp on every beat). Fills change only brightness
and movement, never the colour.

**Buildups** use, in turn: `pulse` (a pulse per beat, later per half beat, brighter and brighter),
`accelerate` (a bright spot bounces across the lamps, faster and faster), `fill` (lamps switch on one by
one), `siren` (swells faster and faster), `snare-chase` (snare hits move the light one lamp along) and
`breathe`.

**Drops are recognised** when the bass comes back hard after a buildup, after a breakdown of 4 s or longer,
or after a kick roll. A single bass hit in a breakdown that is gone again is withdrawn within a second. The
detection was tuned on real recordings of club sets (it finds about 4 out of 5 drops); a drop right after a
kick-roll buildup is the one it misses most.

**Made for colour mode.** In colour mode many Tuya bulbs fade to every new colour by themselves. That is why
the hit on the beat stays up for a moment before it falls back, and why patterns jump per beat instead of
gliding.

## Problems and tips

| Problem | What to do |
|---|---|
| *Smart App Control blocked an app that may be unsafe* | Some Windows 11 PCs only allow programs with a paid certificate, and then there is no *Run anyway*. Use `start.bat` instead, see [Command line](#command-line). |
| The app opens in the browser instead of its own window | The *WebView2 Runtime* of Microsoft Edge is missing. It is part of Windows 11 and an up-to-date Windows 10; otherwise [download it from Microsoft](https://developer.microsoft.com/microsoft-edge/webview2/consumer/). Until then, stop the program with **Quit LSC DJ Sync** on the Settings page. |
| *An earlier version of LSC DJ Sync is still running* | The version with the black window is still open. Close that window first. |
| *Another program uses network port 8765* | Close that program, or set another port: add `"web_port": 8766` to `settings.json` in the data folder. |
| No sound / the level stays at zero | rekordbox with ASIO: turn on **PC MASTER OUT** in rekordbox and pick that output on the Settings page. Then run the Check. |
| *No rekordbox library was found on this computer* | rekordbox must be installed for this Windows user and opened at least once. Is the library somewhere else? Type the folder with `master.db` on the rekordbox page. |
| A track is not recognized | It must be in your rekordbox library and analyzed there; the rekordbox page shows how many tracks are ready. Give it 10 to 30 seconds, and check that the program gets a clean signal (not a microphone). |
| A drop of a track comes at the wrong moment | Correct the beat grid in rekordbox, or put a cue named `drop` on the right beat (and `no drop` on a wrong one). Changes count from the next show. |
| Your phone can't connect | Same wifi as the PC? Allow LSC DJ Sync on **Private networks** in the Windows firewall, and make sure Windows treats your home wifi as private: Settings > Network & internet > Wi-Fi > *your network* properties > **Private network**. Guest networks often block devices from seeing each other. |
| A lamp is not reachable | Switched on at the wall? Same network? Then click **Update IP addresses** on the Lamps page: your router may have given it a new address. A fixed IP address in your router prevents this. |
| *Add lamp* doesn't find the lamp | It must be switched on, in Smart Life, and on the same network as this PC (not a guest network). The search listens to the lamps, so Windows must allow LSC DJ Sync on **Private networks**, see *Your phone can't connect*. You can also type the ID, key and IP address under *Details*. |
| *responds, but … key … is probably wrong* | The lamp was removed and added again in Smart Life: click **Import lamps** again. |
| The lamps stutter | Wifi bulbs manage about 8 to 12 updates per second. Good 2.4 GHz signal helps; on the command line `--max-rate 7` sends less. |
| The light lands between the kicks (on the "and") | The timing is too low. It is not about your internet speed: lamps need a few hundred ms to react. Tap **Film the lamps** on the phone remote, or switch on **Timing test** and click **Shift half a beat** (step 6). |
| *The music in the video was not recognised* | The music must be loud enough in the video, with the sound on, and the video at most 9 minutes old. Slow-motion videos don't work. |
| *No flashes found* in the video | Film from closer, with all lamps in the picture, and dim other lights. The lamps must flash white on every beat while you film. |
| The lamps are out of step with each other | **Run lamp test** on the Lamps page and give the faster lamps the suggested hold back value. |
| The colours seem random | Key colours are experimental with music without a clear key: pick a fixed colour theme. |

Everything the program heard and did is in `lsc_dj.log` in the data folder (**Open data folder** on
the Settings page). When something flickers that
shouldn't, the report of a recording shows a **flicker check** (brightness jumps *between* the beats, and
lamps that had to reconnect).

## Updating

![Check for updates at the bottom left of the window: a newer version is available, what is new in it, and the button Install update](docs/images/app-update.png)

Click **Check for updates** at the bottom left of the window. When there is a newer version on GitHub you see what is new, and
**Install update** does the rest: it downloads the installer, closes LSC DJ Sync, installs the new version and opens it
again. Stop the show first. The program only contacts GitHub when you click these buttons.

You can also do it yourself, and version 3.0.0 doesn't have the button yet: close LSC DJ Sync, download the installer from the
[latest release](https://github.com/pimash/Tuya-SmartLight-Music-script/releases/latest) and run it.

An update never touches your lamps, settings, keys and recordings: those are in a folder of their own,
`%LOCALAPPDATA%\LSC DJ Sync` (**Open data folder** on the Settings page).

**Removing it:** Windows Settings → Apps → LSC DJ Sync → Uninstall. It asks whether your lamps, settings and keys must
go too. Your recordings are always kept.

**Coming from the version with `start.bat`?** See [step 1](#1-install-the-program).

**Coming from 1.0.0?** Your `instellingen.json` and `lampen.json` are converted into `settings.json` and
`lamps.json`. The saved latency is corrected for a bug in 1.0.0 (it shifted
the light 25 ms earlier after every session), so the timing is what you had at the end of your last session.
The old files are left alone; delete them once everything works.

## Command line

Everything in the app can also be done with commands, for example to start the show without the window. The installed
program has no commands: for these you need Python 3.8 or newer ([python.org](https://www.python.org/downloads/), tick
*Add python.exe to PATH*) and the source code (on GitHub: **Code → Download ZIP**). `start.bat` in that folder installs
the packages and opens the app. Run this way, the program keeps its files in its own folder.

| Command | What |
|---|---|
| `python lsc_dj.py` | the app (the same as `start.bat`) |
| `python lsc_dj.py run` | the show in the terminal (stop with Ctrl+C), with the phone dashboard |
| `python lsc_dj.py run --calibrate` | tune the timing: `[` `]` ±10 ms, `{` `}` ±50 ms, `h` half a beat, `m` control mode, `q` save |
| `python lsc_dj.py analyze set.wav` | analyze a recording; `--marks file.json` uses your marks |
| `python lsc_dj.py check` | the check |
| `python lsc_dj.py test` | the lamp test |
| `python lsc_dj.py setup` | make `lamps.json` from the `devices.json` of tinytuya's own wizard (`python -m tinytuya wizard`) |
| `python lsc_dj.py audio` | list the audio devices |

Options of `run` (usually not needed; the ones marked *saved* are remembered):

| Option | What |
|---|---|
| `--input "DDJ"` | a specific audio output/input (part of its name; `audio` lists them). Saved; back with `--input default` |
| `--mic` | listen through a microphone near the speakers |
| `--style calm` / `mix` / `wild` | the style (saved) |
| `--theme auto` / `neon` / ... | the colours (saved) |
| `--max-brightness 0.6` | never brighter than 60%, for a small room (saved) |
| `--safe` | at most 3 flashes per second (photosensitive epilepsy) |
| `--gamma 2` | brightness curve for the eye (saved) |
| `--no-key` | don't let the colour depend on the key of the music |
| `--record set.wav` | record what the program hears |
| `--sim` / `--sim --file track.wav` | no lamps: colours in the terminal / a file instead of live sound |
| `--dp colour` / `control` / `music` | how colours are sent (saved) |
| `--max-rate 7` | at most 7 updates per second per lamp |
| `--web-port 8766` / `--no-web` | another port for the dashboard / no dashboard |
| `--no-rekordbox` | don't use the rekordbox library (also for `analyze`) |
| `--osc 8000` | rkbx_link instead of the rekordbox library (below) |

## rkbx_link (optional, experimental)

The program reads your rekordbox library by itself, see [rekordbox](#rekordbox). This is another way, for those who already
use the separate program [rkbx_link](https://github.com/grufkork/rkbx_link). It reads the beat and the phrase live from
rekordbox and sends them as OSC. With `--osc` the show uses that for the beat, bar and phrase instead of the library.
Everything else (buildup, drop, effects, colour) then comes from the sound. Without OSC data everything falls back to the
sound only.

1. Install and start rkbx_link following its own README (Windows, works with specific rekordbox versions; for newer
   versions of rekordbox it asks for a paid licence).
2. In rkbx_link set the OSC target to `127.0.0.1` port `8000` and switch on the beat, time and phrase
   messages (they are off by default).
3. Start the show with `python lsc_dj.py run --osc 8000`. The status line shows `RBX` as soon as data
   arrives. Pick a specific deck with `--osc-deck 1` (default `master`).

**Note, untested:** this was tested with a simulated rkbx_link sender, **not** with real rekordbox or
rkbx_link. rkbx_link is an unofficial tool that reads rekordbox's memory; it only works with certain rekordbox
versions and can break after an update. Whether rekordbox allows this is outside what could be checked: read
the terms yourself and use it at your own risk.

## For developers

The code is in the `lscdj` package; `lsc_dj.py` only starts it (`python -m lscdj` works too).

| Module | What |
|---|---|
| `analysis.py` | beat, tempo, bar/phrase, key, buildup and drop detection |
| `show.py` | the light show (states, patterns, fills, buildups, room layer, colour) |
| `engine.py` | analysis → rekordbox → show → pause/brightness/safe mode; shared by `run`, `analyze` and the app |
| `envelope.py` | the loudness of bass, middle and treble over time, and the tempo in it |
| `rekordbox_db.py`, `rekordbox_anlz.py` | reading rekordbox's library (`master.db`) and its analysis files |
| `rekordbox_library.py`, `rekordbox_plan.py` | the tracks and their index (`rekordbox_index.npz`); per track: drops, breakdowns, buildups, energy |
| `rekordbox_follow.py`, `rekordbox_sync.py` | recognizing the track and the position in it; what the show gets from that |
| `lamps.py` | Tuya protocol, one thread per lamp |
| `audio.py` | live audio (soundcard loopback/mic) and audio files |
| `app.py`, `web/app.html` | the app: a local web server with the pages, the show in a background thread, jobs |
| `dashboard.py`, `web/dashboard.html` | phone dashboard (standard library web server + Server-Sent Events) |
| `report.py`, `web/report.html` | set analysis and HTML report |
| `discover.py`, `tuya.py` | searching, adding and removing lamps, following changed IP addresses; getting the lamps from the Tuya cloud |
| `video_timing.py` | the timing from a phone video: finds the sound back, measures the flashes |
| `desktop.py`, `takeover.py` | the installed Windows program: its window, data folder, second start; copying the lamps and settings of an earlier version |
| `updates.py` | *Check for updates* and *Install update*: the releases on GitHub, downloading and starting the installer |
| `packages.py` | with `start.bat`: installs what `requirements.txt` asks for when the app starts (standard library only) |
| `checks.py`, `live.py` | the check and lamp test, live settings |
| `cli.py`, `settings.py`, `rekordbox.py` | commands, settings files, rkbx_link OSC |

The app only accepts changes from the PC itself (and every request needs the secret code); the phone gets
the live dashboard. The cloud is only contacted when you click *Import lamps*, and when a search for lamps finds
a new device without a key while the Access ID and Secret are saved. GitHub is only contacted when you click *Check for
updates* or *Install update*.

**The Windows program** is made by GitHub Actions (`.github/workflows/windows-program.yml`) from the files in
`windows/`: PyInstaller puts Python, the packages and the program in one folder, and Inno Setup makes the installer.
`windows/smoke_test.py` then installs it on a clean Windows machine, uses it (window, fake lamp, show, analysis, closing,
updating) and removes it again. The installer of every pull request is on the page of its run, under *Artifacts*. **Every new
version gets a release by itself**: after a merge into main, `tools/release.py` publishes the versions (in
`lscdj/__init__.py`) that have no release yet, with their chapter of `CHANGELOG.md` and the installer. A new package goes
in `requirements.txt`; when it brings files that PyInstaller doesn't find by itself, add them in
`windows/lsc_dj_sync.spec`.

Tests (no lamps or audio device needed; they use synthetic DJ tracks with known beats and drops from
`tests/synth.py`, a made-up rekordbox library (`tests/fake_rekordbox.py`), simulated lamps, made-up phone videos of
them (`tests/film.py`), a fake lamp that speaks the Tuya protocol on this PC, a fake Tuya cloud and a fake GitHub):
```
pip install pytest
python -m pytest
```
`python tools/compare_v1.py` runs synthetic tracks through 1.0.0 (from the git tag) and through the current
code and checks that every colour of every lamp is identical, frame by frame. The synthetic tracks are only
used to check the program, never to tune it. The detection is that of 1.0.0, which was tuned on real recordings, with one
addition: a wrong tempo is corrected (`_check_tempo` in `analysis.py`; the comparison leaves it out).

The pictures in this README were made with simulated lamps (`docs/images`).
