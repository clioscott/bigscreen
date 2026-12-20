"""A feed still catching up (its first run started START_BACK_SEC behind live) sends faster than it's filmed after the
Pi has started playing. The Pi's start counts the video still to come (the hub's lag_of in each frame's header), so
the catch-up never fills the buffer past PLAY_MAX_SEC, where frames used to drop mid-play (a jump ahead). When it does
fill, the reader waits for room instead (the hub holds the frames), so a start no longer waits for the catch-up: only
for one so far behind that the hub couldn't hold the rest."""

import collections

import numpy as np

from display.modules import webcam as wm
from hub import webcams as wc


def _stream(fps=30):
    st = wm.Stream.__new__(wm.Stream)
    st.fps, st.video, st.frame, st.frame_t, st.black_since, st.error = fps, True, None, 0.0, None, ""
    st._q = collections.deque(maxlen=int(fps * wm.PLAY_MAX_SEC) + 4)
    st._play_t0, st._play_k, st._play_pos, st._play_last, st._shown = None, 0, 0.0, 0.0, None
    st._played, st._buffer_since = False, 0.0
    st.held_sec, st.lag, st.alive = 0.0, 0.0, True
    st.last_use = 1e18                                  # (drawn: never idle)
    st.__dict__.pop("_lag_hist", None)
    return st


def _receive(st, n):
    """The reader's side (Stream._read), for frame number n: False when it can't take it yet (playing and full: the
    reader waits, _wait_for_room, and the hub keeps the frame)."""
    if st._play_t0 is not None and len(st._q) >= st._q.maxlen:
        st.held_sec += 1.0 / st.fps
        return False
    st._q.append(np.full((1, 1, 3), n % 256, np.uint8))
    if st._play_t0 is None:
        keep = int(st.fps * (wm.PLAY_BUFFER_SEC + wm.PREROLL_KEEP_SEC))
        while len(st._q) > keep:
            st._q.popleft()
    return True


def _catch_up(st, behind, seconds=150, fps=30, seg=5.0, speed=2.0, use_lag=True, phase=0.0, stall=None):
    """Live video is listed a segment at a time; the hub starts ``behind`` seconds back and sends ``speed`` times
    faster than it's filmed until it reaches the newest it knows of. As the hub does: it reads the playlist every
    PLAYLIST_EVERY while it has a segment to go on with, about every second once it hasn't, and its lag_of moves the
    edge on by the time since it last moved. ``stall`` (from, to) s: the hub only decodes in real time meanwhile (a
    run restarting). The hub decodes whether or not the Pi takes the frames (a full buffer: it holds them). Returns
    the frame numbers shown, the deepest buffer here and the most the hub held."""
    t0 = 1000.0 + phase
    sent = (t0 - behind) * fps                          # frames decoded so far (frame n is n / fps on the timeline)
    edge = edge_t = polled = None
    n = int(sent) - int(wm.PLAY_BUFFER_SEC + wm.PREROLL_KEEP_SEC) * fps
    for k in range(n, int(sent)):
        _receive(st, k)                                 # prerolled: what the start keeps
    n, shown, deepest, held, dec = int(sent), [], 0, 0, float(int(sent))
    for i in range(int(seconds * fps)):
        now = t0 + i / fps
        known = edge * fps if edge is not None else 0
        if polled is None or now - polled >= (wc.PLAYLIST_EVERY if dec < known - fps * seg else 1.0):
            listed = (now // seg) * seg                 # the newest whole segment's end (s)
            if edge is None or abs(listed - edge) > 0.5:
                edge, edge_t = listed, now
            polled, known = now, listed * fps
        stalled = stall is not None and stall[0] <= i / fps < stall[1]
        dec = min(float(known), dec + (1.0 if stalled else speed if dec < known - fps * seg else 2.0))
        while n < int(dec):                             # (the newest: decoded once it's fed)
            if not _receive(st, n):
                break                                   # (the hub keeps it: the same frame next time)
            n += 1
            lag = edge + min(wc.EDGE_AHEAD_SEC, now - edge_t) - n / fps
            st.note_lag(max(0.0, lag) if use_lag else 0.0, now)
        held = max(held, int(dec) - n)
        fr = st.current(now)
        shown.append(None if fr is None else int(fr[0, 0, 0]))
        deepest = max(deepest, len(st._q))
    return shown, deepest, held


HELD_MAX = int(wc.BACKLOG_SEC * 30)                     # all the hub keeps of a zone's frames


def test_a_feed_catching_up_starts_at_once_and_plays_every_frame():
    for speed in (1.2, 1.5, 2.0, 3.0):                  # the capped catch-up (CATCHUP_SPEED), a busy hub, the old rates
        for behind in (wc.START_BACK_SEC, wc.START_BACK_SEC + 5):
            for phase in (0.0, 1.3, 2.7, 4.1, 6.6, 8.9):    # where the playlist reads fall against the segments
                st = _stream()
                shown, deepest, held = _catch_up(st, behind=behind, speed=speed, phase=phase)
                steps = [(b - a) % 256 for a, b in zip(shown, shown[1:])]
                first = steps.index(1)
                assert first < 30 and st._played            # prerolled: it starts at once, catch-up or not
                assert deepest <= st._q.maxlen and held < HELD_MAX / 2, (speed, behind, phase, held)
                assert st.dry_runs == 0 and set(steps[first:]) == {1}   # every frame once: no jump, no freeze


def test_a_feed_far_behind_waits_only_as_long_as_the_hub_could_not_hold_it():
    for speed in (1.5, 3.0):
        st = _stream()
        shown, deepest, held = _catch_up(st, behind=wm.LAG_ROOM_SEC + 15, speed=speed)
        steps = [(b - a) % 256 for a, b in zip(shown, shown[1:])]
        first = steps.index(1)
        assert held < HELD_MAX and st.dry_runs == 0 and set(steps[first:]) == {1}, (speed, held)


def test_a_feed_that_cannot_catch_up_still_plays():
    st = _stream()                                      # a busy hub: real time, as far behind as it started
    shown, deepest, held = _catch_up(st, behind=wm.LAG_ROOM_SEC + 5, speed=1.0, seconds=60)
    steps = [(b - a) % 256 for a, b in zip(shown, shown[1:])]
    first = steps.index(1)
    assert first < 30 * (wm.LAG_TREND_SEC + 3)          # it stops waiting once the lag isn't falling
    assert held == 0 and st.dry_runs == 0 and set(steps[first:]) == {1}


def test_a_feed_a_little_behind_starts_at_once_and_never_overfills():
    st = _stream()
    shown, deepest, held = _catch_up(st, behind=12)
    steps = [(b - a) % 256 for a, b in zip(shown, shown[1:])]
    assert steps[0] == 1 and set(steps) == {1} and st.held_sec == 0 and st.dry_runs == 0


def test_a_full_buffer_waits_for_room_and_never_drops_a_frame():
    st = _stream()                                      # (an old hub: no lag in the header) the buffer fills up: that
    shown, deepest, held = _catch_up(st, behind=wc.START_BACK_SEC + 5, use_lag=False)   # dropped frames on the
    steps = [(b - a) % 256 for a, b in zip(shown, shown[1:])]                    # wall; now the hub holds them
    assert st.held_sec > 0 and deepest <= st._q.maxlen and held < HELD_MAX
    assert st.dry_runs == 0 and set(steps) == {1}       # every frame once


def test_a_catch_up_that_stalls_then_speeds_up_never_jumps():
    for speed in (1.5, 2.0, 3.0):                       # seen on the wall: the hub restarted its run as the Pi started,
        st = _stream()                                  # then the catch-up went on
        shown, deepest, held = _catch_up(st, behind=wc.START_BACK_SEC + 5, speed=speed, stall=(0.0, 12.0))
        steps = [(b - a) % 256 for a, b in zip(shown, shown[1:])]
        first = steps.index(1)
        assert held < HELD_MAX and st.dry_runs == 0 and set(steps[first:]) == {1}, (speed, st.held_sec)


def test_a_capped_catch_up_counts_as_falling():
    assert wc.CATCHUP_SPEED - 1 >= 2 * wm.LAG_FALL_MIN  # or the Pi would take a capped catch-up for a stuck hub


def test_the_reader_waits_for_room_only_while_playing():
    st = _stream()
    for n in range(st._q.maxlen):
        st._q.append(n)
    slept = []

    def sleep(dt):                                      # playback takes a frame while the reader waits
        slept.append(dt)
        if len(slept) == 3:
            st._q.popleft()
    st._wait_for_room(sleep=sleep)                      # not playing: a prerolled stream trims itself instead
    assert slept == []
    st._play_t0 = 1.0
    st._wait_for_room(sleep=sleep)
    assert len(slept) == 3 and len(st._q) == st._q.maxlen - 1 and abs(st.held_sec - 3 / 30) < 1e-9


def test_a_held_reader_stops_waiting_once_nobody_draws_it():
    st = _stream()
    for n in range(st._q.maxlen):
        st._q.append(n)
    st._play_t0 = 1.0                                   # playing, full, and the screen moved on: nothing takes frames
    st.last_use = wm.time.time() - wm.IDLE_SEC - 1
    slept = []
    st._wait_for_room(sleep=slept.append)               # returns, so _read sees it's idle and hangs up
    assert slept == []


def test_a_backlog_is_read_at_most_intake_speed():
    st = _stream()
    st._intake_next = 0.0
    slept, now = [], 100.0
    for _ in range(90):                                 # 3 s of backlog, all there at once
        st._pace_intake(now, sleep=slept.append)
        now += slept[-1]
    assert abs(now - 100.0 - 90 / (wm.INTAKE_SPEED * 30)) < 1e-6
    st._intake_next, slept = 0.0, []
    for i in range(30):                                 # real time: never held back past its next frame
        st._pace_intake(200.0 + i / 30, sleep=slept.append)
    assert max(slept) <= 1 / (wm.INTAKE_SPEED * 30) + 1e-9


def test_the_start_counts_the_video_still_to_come():
    st = _stream()
    for n in range(int(30 * 12)):                       # 12 s here and 9 s still to come: a full buffer
        _receive(st, n)
    st.note_lag(9.0, 100.0)
    assert st.buffered()
    st.current(100.0)
    assert len(st._q) == 30 * 11 - 1                    # started at 20 s all told (the first one is on screen)
    st = _stream()
    for n in range(int(30 * 8)):                        # 8 s here: too little to start on, whatever is coming
        _receive(st, n)
    st.note_lag(20.0, 100.0)
    assert not st.buffered() and st.current(100.0) is not None and st._play_t0 is None


def test_lag_of_is_how_far_a_frame_is_behind_the_newest_listed():
    f = wc.Feed.__new__(wc.Feed)
    assert f.lag_of(5) == 0.0                           # no run fed by segments: unknown
    f._last_run = {"base": 100, "fps": 30, "skip": 0, "edge": 30.0}
    assert f.lag_of(101) == 30.0                        # the run's first frame: the whole run's video ahead of it
    assert abs(f.lag_of(100 + 30 * 25 + 1) - 5.0) < 1e-9
    assert f.lag_of(100 + 30 * 40) == 0.0               # never below 0
    f._last_run = {"base": 100, "fps": 30, "skip": 60, "edge": 30.0}   # resumed: its first 2 s were dropped
    assert f.lag_of(101) == 28.0
    f._last_run = {"base": 0, "fps": 30, "skip": 0, "edge": 10_000.0}
    assert f.lag_of(1) == wc.LAG_MAX_SEC


def test_a_feed_started_for_a_zone_knows_it_before_its_first_run(monkeypatch):
    started = []

    class NoThread:                                     # (the run would look the stream up: here only its order)
        def __init__(self, target=None, **kw):
            self.target = target

        def start(self):
            started.append(f.live_wants() if (f := holder.get("f")) is not None else None)

    holder = {}
    monkeypatch.setattr(wc.threading, "Thread", NoThread)
    orig = wc.Feed.expect

    def expect(self, *a, **kw):
        holder["f"] = self
        return orig(self, *a, **kw)
    monkeypatch.setattr(wc.Feed, "expect", expect)
    wc.Feed("youtube", "https://www.youtube.com/watch?v=abcdefghijk", 30, zone=(224, 134, None, None))
    assert started and started[0] == [(224, 134, None)]  # the zone was there when its run thread started


def test_feed_passes_the_zone_to_a_new_feed_only(monkeypatch):
    made = []
    monkeypatch.setattr(wc, "Feed", lambda kind, url, fps, refresh, **kw: made.append(kw) or
                        type("F", (), {"state": "live", "kind": kind, "last_view": 0, "raise_fps": lambda s, f: None})())
    monkeypatch.setattr(wc, "_feeds", {})
    zone = (224, 134, None, None)
    wc.feed({"type": "youtube", "url": "https://www.youtube.com/watch?v=abcdefghijk"}, 30, zone=zone)
    wc.feed({"type": "youtube", "url": "https://www.youtube.com/watch?v=abcdefghijk"}, 30, zone=zone)
    assert made == [{"zone": zone}]
