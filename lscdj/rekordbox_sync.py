"""Lets rekordbox's own analysis drive the show: `RekordboxSync` sits between the audio analysis and the show.

The follower (rekordbox_follow.py) hears which track is playing and where it is; the plan (rekordbox_plan.py) says
what happens there. From that, `apply` sets the beat, the bar, the phrase, breakdowns, buildups and drops, one
latency ahead, so the light of a drop is on time instead of after the first kick.

The sound stays in charge: a drop is only shown if the bass was really gone, and it is withdrawn if the bass does
not come back. If the DJ does something else than what the track does (EQ, filter, loop), or if a track is not in
the collection, the audio analysis takes over, exactly as without rekordbox.
"""
import math
import threading
import time
from collections import deque, namedtuple
from datetime import datetime, timezone

from .rekordbox_db import LibraryError
from .rekordbox_follow import Follower
from .rekordbox_library import Library
from .rekordbox_plan import BREAKDOWN, BUILDUP, NORMAL
from .runtime import log
from .util import clip

# The beat clock of the audio analysis runs this far behind rekordbox's beat grid (a kick has to be heard first;
# measured on real tracks). The same delay here, so the latency setting means the same with and without rekordbox.
GRID_DELAY = 0.045
FOLLOW = 0.55                    # fit from which a track may drive the show
WORK_EVERY = 0.5                 # s between two measurements of the position
HISTORY_EVERY = 2.0              # s between two looks at rekordbox's history
DROP_BEATS = 32                  # length of the 'drop' state, as in the audio analysis
NEW_COLOUR = ("Chorus", "Down")  # phrases that may start with a new colour

Playing = namedtuple("Playing", "track plan t pos rate score good_t")


class RekordboxSync:
    def __init__(self, open_library, sr, phrase=8, use_key=True, threaded=True):
        """open_library() returns the `Library`; it is called later, so opening it doesn't hold up the show.
        threaded: listen and search in a thread (live), else within `feed` (analyze)."""
        self.open_library = open_library
        self.lib = self.follower = None
        self.sr = sr
        self.phrase = phrase
        self.use_key = use_key
        self.playing = ()                        # Playing per track that is followed, the lead first
        self.error = ""
        self.preparing = None                    # (done, total) while new tracks are read
        self.log = deque(maxlen=200)             # (time, text): tracks that were found and lost
        self._ready = False
        self._seen = None                        # entries of the history that were handled
        self._tried = set()
        self._blocks = deque()
        self._zero = None                        # time in the show of the first sample the follower heard
        # the show
        self.active = False
        self.now = None                          # the Playing that drives the show
        self.beats = {}                          # track -> number of the last beat that was sent
        self.bar_pos = 0
        self.tick_t = self.drop_t = self.drop_until = self.cancel_t = self.phrase_t = self.back_t = -99.0
        self.drop_kind = ""
        self.drop_check = None                   # [from, until, sum, count]: does the bass really come back?
        self.drop_before = -99.0
        self.grooving = False
        self.energy = None
        self.prev_t = 0.0
        self.new_track = False
        self.name = ""
        self.bass = deque()                      # (time, bass compared with the groove) of the last 2 s
        self._stop = threading.Event()
        self._thread = None
        if threaded:
            self._thread = threading.Thread(target=self._loop, name="rekordbox", daemon=True)
            self._thread.start()

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(5.0)

    # ------------------------------------------------------------------ the slow part: what is playing?
    def _reset(self):
        self.follower = Follower(self.sr, self.lib.index, self.lib.load)
        self._zero = None
        self._work_t = 0.0
        self._logged = 0
        self.playing = ()

    def feed(self, block, t):
        """Every audio block goes in here; t = time at the end of the block."""
        if self._thread is not None:
            self._blocks.append((block.copy(), t))
            return
        if not self._ready:
            self.prepare()
        self._hear(block, t)
        if self.follower.live.seconds - self._work_t >= WORK_EVERY:
            self._work()

    def _hear(self, block, t):
        if self._zero is None:
            self._zero = t - len(block) / self.sr
        self.follower.feed(block)

    def prepare(self):
        """Open the library and read the tracks that are new since the last time (the first time: all of them)."""
        def progress(done, total):
            self.preparing = (done, total)
            if self._thread is not None:
                time.sleep(0.001)                # the show goes first
        if self.lib is None:
            self.lib = self.open_library()
        try:
            self.lib.update_index(progress, self._stop.is_set)
        finally:
            self.preparing = None
        if not self.lib.index.ids:
            raise LibraryError("None of the tracks in rekordbox has been analyzed yet.")
        self._ready = True
        self._blocks.clear()
        self._reset()

    def _work(self):
        f = self.follower
        self._work_t = f.live.seconds
        f.work()
        order = sorted(f.decks, key=lambda d: (d is not f.lead, -d.score))
        found = []
        for d in order:
            plan = self.lib.plan(d.track)
            if plan is not None:
                found.append(Playing(d.track, plan, d.t + self._zero, d.pos, d.rate, d.score, d.good_t + self._zero))
        self.playing = tuple(found)              # one assignment: the audio thread sees the old or the new one
        for t, text in f.changes[self._logged:]:
            what, track = text.split(" ")[0], text.rsplit(" ", 1)[1]
            self.log.append((t + self._zero, what, track))
            if what in ("found", "lost") and self._thread is not None:
                log(f"rekordbox: {what} {self.lib.title(track)}")
        self._logged = len(f.changes)

    def _history(self):
        """A track that rekordbox just added to its history is most likely the one that is coming in."""
        self.lib.refresh()
        rows = self.lib.db.history(6)
        if self._seen is None:                   # at the start: only what was played in the last 10 minutes
            self._seen = {r["entry"] for r in rows if _age(r["played"]) > 600.0}
        for r in reversed(rows):
            if r["entry"] in self._seen:
                continue
            self._seen.add(r["entry"])
            track = r["track"]
            if track not in self.lib.index.number and track not in self._tried:
                self._tried.add(track)           # analyzed after the show was started
                if self.lib.update_index(None, self._stop.is_set):
                    self.follower.index = self.lib.index
            self.follower.hint(track)

    def _loop(self):
        history = -99.0
        while not self._stop.is_set():
            try:
                if not self._ready:
                    self.prepare()
                if time.monotonic() - history > HISTORY_EVERY:
                    history = time.monotonic()
                    self._history()
                count = len(self._blocks)
                for _ in range(count):
                    self._hear(*self._blocks.popleft())
                if count:
                    self._work()
                self.error = ""
            except Exception as e:               # never disturb the show: the sound alone is enough
                text = str(e) if isinstance(e, LibraryError) else f"unexpected error {e!r}"
                if text != self.error:
                    log(f"rekordbox: {text}")
                self.error, self.playing = text, ()
                self._stop.wait(10.0)            # then try again
                self._blocks.clear()
                if self._ready:
                    self._reset()
            self._stop.wait(WORK_EVERY)
        if self.lib is not None:
            self.lib.close()

    # ------------------------------------------------------------------ per block: drive the show
    def apply(self, ev, now, lead):
        """Adjust the event of the audio analysis. Returns True while rekordbox drives the show."""
        t = ev["t"]
        self.bass.append((t, ev.get("bass_level", 0.0)))
        while self.bass[0][0] < t - 2.0:
            self.bass.popleft()
        p = self._current(t)
        if p is None:
            if ev["tick"]:
                self.tick_t = t
            if ev["drop"]:
                self._start_drop(t, "audio", ev["beat_period"])
            elif ev["state"] != "drop":
                self.drop_until = min(self.drop_until, t)
            self.active, self.now, self.drop_check, self.energy = False, None, None, None
            self.grooving = ev["grooving"]
            self.beats.clear()
            return False
        if self.now is None or p.track != self.now.track:
            self.new_track = self.new_track or self.now is not None
            self.name = ""
        self.active, self.now = True, p
        self._drive(ev, t, lead, p)
        self.prev_t = t
        return True

    def _current(self, t):
        for p in self.playing:
            if p.score > FOLLOW - (0.1 if self.now is not None and p.track == self.now.track else 0.0) \
                    and t - p.good_t < 6.0:
                b, _ = p.plan.beat_at(p.pos + p.rate * (t - p.t) - GRID_DELAY)
                if 0 <= b < p.plan.n - 2:
                    return p
        return None

    def _heard(self, t, seconds):
        """The bass of the last seconds compared with the groove (1 = as loud)."""
        v = [x for u, x in self.bass if u > t - seconds]
        return math.sqrt(sum(v) / len(v)) if v else 0.0

    def _start_drop(self, t, kind, period):
        self.drop_before, self.drop_t, self.drop_kind = self.drop_t, t, kind
        self.drop_until = t + max(10.0, DROP_BEATS * period)

    def _step(self, p, t, lead):
        """(beat whose light has to be sent now, part of the way to the next, is it another beat than before,
        does it start right now?)."""
        b, part = p.plan.beat_at(p.pos + p.rate * (t + lead - GRID_DELAY - p.t))
        b = int(clip(b, 0, p.plan.n - 2))
        last = self.beats.get(p.track)
        if last is not None and b == last - 1:   # the position was corrected a little: don't count a beat twice
            return last, 0.0, False, False
        self.beats[p.track] = b
        return b, part, b != last, b != last and (part < 0.15 or (last is not None and b == last + 1))

    def _drive(self, ev, t, lead, p):
        plan = p.plan
        here = int(clip(plan.beat_at(p.pos + p.rate * (t - p.t))[0], 0, plan.n - 2))
        per = float(plan.times[here + 1] - plan.times[here]) / p.rate
        lead = min(lead, 0.85 * per)
        b, part, moved, new = self._step(p, t, lead)
        tick = new and t - self.tick_t > 0.55 * per
        if tick:
            self.tick_t = t
        heard = self._heard(t, 2 * per)
        others = [q for q in self.playing if q.track != p.track and q.score > FOLLOW]
        for track in [x for x in self.beats if x != p.track and all(x != q.track for q in others)]:
            del self.beats[track]

        sure = p.score > 0.65 and not others     # nothing else can be heard: the plan knows what is in the sound
        has_bass = float(plan.level[here:here + 2].mean()) >= 0.6             # according to the plan, now ...
        had_bass = here > 0 and float(plan.level[max(0, here - 8):here].mean()) >= 0.7    # ... and just before

        # ---- drops
        drop, kind, length = False, "", 0.0
        if new and self._drop_here(p, b, t, heard, True):
            drop, kind, length = True, "rekordbox", plan.drops[b] * per
        for q in others:                         # the drop of the track that is being mixed in
            qb, _, _, qnew = self._step(q, t, lead)
            if qnew and not drop and self._drop_here(q, qb, t, heard, False):
                drop, kind, length = True, "rekordbox", q.plan.drops[qb] * per
        if ev["manual_drop"]:
            drop, kind, length = True, "manual", 0.0
        elif ev["drop"] and not drop and t - self.drop_t > 20.0:
            # The track itself has no drop here. It is one when the DJ had taken the bass out, when the bass
            # can come from another track, or when a drop was just withdrawn (loop, jump).
            if t - self.cancel_t < 40.0 or (has_bass and had_bass and ev["lowbass_len"] >= 4.0) or (
                    not has_bass and not sure):
                drop, kind, length = True, ev["drop_kind"], ev["lowbass_len"]
        cancel = False
        if drop:
            self._start_drop(t, kind, per)
            self.drop_check = [t + lead + 0.08, t + lead + 0.6, 0.0, 0] if kind == "rekordbox" else None
            self.grooving = True
        elif self.drop_check is not None:
            c = self.drop_check
            if t >= c[0]:
                c[2] += ev.get("bass_level", 0.0)
                c[3] += 1
            if t >= c[1]:
                self.drop_check = None
                if c[2] < 0.2 * c[3]:            # the bass did not come back
                    cancel, self.cancel_t, self.drop_until, self.drop_t = True, t, t, self.drop_before
        elif ev["drop_cancel"] and self.drop_kind not in ("", "rekordbox") and t < self.drop_until:
            cancel, self.drop_until = True, t

        # ---- state
        want, level = int(plan.state[b]), float(plan.level[max(0, b - 2):b].mean()) if b else 0.0
        audio = "normal" if ev["state"] == "drop" else ev["state"]
        score = ev["score"]
        if ev["state"] == "silence":
            state, self.drop_until = "silence", t
        elif t < self.drop_until and (t < self.drop_t + 3.0 or heard > 0.35):
            state = "drop"
        else:
            self.drop_until = min(self.drop_until, t)
            if want == NORMAL:                   # bass gone while the track has it: the DJ does something
                state = audio if heard <= 0.35 and level > 0.5 else "normal"
            elif heard > 0.6 and level < 0.5 and not sure:      # another track's bass runs through this breakdown
                state = "normal"
            else:
                state = "buildup" if want == BUILDUP else "breakdown"
                score = 0.45 + 0.5 * float(plan.build[b]) if want == BUILDUP else 0.0
        if drop:
            score = 0.0

        # ---- kicks and groove
        back = new and not drop and b in plan.returns and heard < 0.6 and t - self.back_t > 8.0
        if ev["kick_return"] and has_bass and had_bass and state != "drop" and t - self.back_t > 8.0:
            back = True                          # the DJ took the bass out for a moment
        if back:
            self.back_t = t
        kick = ev["beat"] and (not sure or plan.kicks[b] > 0.25 or level < heard - 0.4)
        if moved:
            ahead = float(plan.kick[b:b + 4].mean())
            kick = kick or bool(plan.kick[b] and (heard > 0.3 or drop or back))
            if back or drop or (ahead >= 0.75 and heard > 0.35):
                self.grooving = True
            elif heard < 0.25 or (ahead <= 0.25 and sure):
                self.grooving = False
            elif not sure:
                self.grooving = ev["grooving"]

        # ---- bars and phrases
        downbeat = phrase_start = False
        section = None
        if moved:
            left = plan.to_boundary(b)
            if left is None:
                self.bar_pos = (self.bar_pos + (plan.bib[b] == 0)) % self.phrase
            else:                                # count down: the last bar before a phrase or drop is always the last
                self.bar_pos = -((left + 3) // 4) % self.phrase
            downbeat = tick and (drop or plan.bib[b] == 0)
            if tick and (plan.starts[b] or drop or (downbeat and self.bar_pos == 0)) and t - self.phrase_t > 3.0:
                phrase_start, self.phrase_t = True, t
            name = plan.phrase_name(b)
            if phrase_start and state != "drop" and (self.new_track or (
                    self.name and name != self.name and name in NEW_COLOUR)):
                section, self.new_track = "novelty", False
            if name != self.name and (plan.starts[b] or not self.name):
                self.name = name

        # ---- energy
        target = float(plan.energy[b])
        if heard < 0.35 and level > 0.5 or not plan.has_wave:
            target = min(target, ev["energy"]) if plan.has_wave else ev["energy"]
        if self.energy is None:
            self.energy = ev["energy"]
        self.energy += (1.0 - math.exp(-clip(t - self.prev_t, 0.0, 0.2) / 1.5)) * (target - self.energy)

        ev.update(tick=tick, beat=bool(kick or drop), drop=drop, drop_kind=kind, lowbass_len=length,
                  drop_cancel=cancel, state=state, score=score, bpm=60.0 / per, beat_period=per,
                  gap=bool(state == "buildup" and (plan.quiet[b] or ev["gap"])),
                  beat_in_bar=0 if drop else int(plan.bib[b]), bar_pos=0 if drop else int(self.bar_pos),
                  downbeat=bool(downbeat), phrase_start=phrase_start, section=section,
                  kick_return=bool(back),
                  grooving=bool(self.grooving), energy=self.energy,
                  tick_eta=max(0.0, (1.0 - part) * per))
        if self.use_key and plan.key:
            ev["key_name"] = plan.key

    def _drop_here(self, p, b, t, heard, lead):
        """Does this beat start a drop that can be heard too? The bass has to be as good as gone before it."""
        if b not in p.plan.drops or t - self.drop_t < 16.0:
            return False
        before = float(p.plan.level[max(0, b - 2):b].mean()) if b else 0.0
        if before > 0.6:                         # a drop with the kick running up to it: then this track must be it
            return lead and p.score > 0.65
        return heard < max(0.6, before + 0.25)

    # ------------------------------------------------------------------ for the app
    @property
    def title(self):
        """Artist and title of the track that drives the show, or ''."""
        p = self.now
        return self.lib.title(p.track) if p is not None else ""

    def info(self):
        """What is playing according to rekordbox, for the app and the phone."""
        d = {"active": self.active, "ready": self._ready, "error": self.error, "track": None}
        if self.preparing:
            d["preparing"] = list(self.preparing)
        p = self.now
        if p is not None:
            b = self.beats.get(p.track, 0)
            to_drop = p.plan.next_drop(b)
            row = self.lib.tracks.get(p.track, {})
            d["track"] = {"title": row.get("title") or "", "artist": row.get("artist") or "",
                          "phrase": p.plan.phrase_name(b), "position": round(float(p.plan.times[b]), 1),
                          "length": round(float(p.plan.times[-1]), 1), "fit": round(p.score, 2),
                          "drop_in": None if to_drop is None else int(to_drop - b)}
        return d


def from_settings(cfg, sr, **kw):
    """A running RekordboxSync according to settings.json, or None when it is switched off."""
    if not cfg.get("rekordbox", True):
        return None
    folder = cfg.get("rekordbox_folder") or None
    return RekordboxSync(lambda: Library(folder), sr, **kw)


def _age(text):
    """Seconds since a time in rekordbox's notation ('2026-12-26 14:50:46.406 +00:00', UTC)."""
    try:
        then = datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return 1e9
    return (datetime.now(timezone.utc) - then).total_seconds()
