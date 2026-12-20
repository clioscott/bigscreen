"""A feed still catching up (its first run started START_BACK_SEC behind live) sends faster than it's filmed after the
Pi has started playing. The Pi's start counts the video still to come (the hub's lag_of in each frame's header), so
the catch-up never fills the buffer past PLAY_MAX_SEC, where frames used to drop mid-play (a jump ahead)."""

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
    st.overflowed, st.lag = 0, 0.0
    st.__dict__.pop("_lag_hist", None)
    return st


def _receive(st, n):
    """The reader's side (Stream._read), for frame number n."""
    if st._play_t0 is not None and len(st._q) == st._q.maxlen:
        st.overflowed += 1
    st._q.append(np.full((1, 1, 3), n % 256, np.uint8))
    if st._play_t0 is None:
        keep = int(st.fps * (wm.PLAY_BUFFER_SEC + wm.PREROLL_KEEP_SEC))
        while len(st._q) > keep:
            st._q.popleft()


def _catch_up(st, behind, seconds=150, fps=30, seg=5.0, speed=2.0, use_lag=True, phase=0.0):
    """Live video is listed a segment at a time; the hub starts ``behind`` seconds back and sends ``speed`` times
    faster than it's filmed until it reaches the newest it knows of. As the hub does: it reads the playlist every
    PLAYLIST_EVERY while it has a segment to go on with, about every second once it hasn't, and its lag_of moves the
    edge on by the time since it last moved. Returns the frame numbers shown and the deepest buffer."""
    t0 = 1000.0 + phase
    sent = (t0 - behind) * fps                          # frames sent so far (frame n is n / fps on the timeline)
    edge = edge_t = polled = None
    n = int(sent) - int(wm.PLAY_BUFFER_SEC + wm.PREROLL_KEEP_SEC) * fps
    for k in range(n, int(sent)):
        _receive(st, k)                                 # prerolled: what the start keeps
    n, shown, deepest, carry = int(sent), [], 0, 0.0
    for i in range(int(seconds * fps)):
        now = t0 + i / fps
        known = edge * fps if edge is not None else 0
        if polled is None or now - polled >= (wc.PLAYLIST_EVERY if n < known - fps * seg else 1.0):
            listed = (now // seg) * seg                 # the newest whole segment's end (s)
            if edge is None or abs(listed - edge) > 0.5:
                edge, edge_t = listed, now
            polled, known = now, listed * fps
        carry += speed if n < known - fps * seg else 2.0   # (the newest segment: decoded as soon as it's fed)
        while carry >= 1.0 and n < known:
            carry -= 1.0
            _receive(st, n)
            n += 1
            lag = edge + min(wc.EDGE_AHEAD_SEC, now - edge_t) - n / fps
            st.note_lag(max(0.0, lag) if use_lag else 0.0, now)
        carry = min(carry, 2.0)
        fr = st.current(now)
        shown.append(None if fr is None else int(fr[0, 0, 0]))
        deepest = max(deepest, len(st._q))
    return shown, deepest


def test_a_feed_catching_up_never_overfills_the_buffer():
    for speed in (1.5, 2.0, 2.5, 3.0):
        for phase in (0.0, 1.3, 2.7, 4.1, 6.6, 8.9):    # where the playlist reads fall against the segments
            st = _stream()
            shown, deepest = _catch_up(st, behind=wc.START_BACK_SEC + 5, speed=speed, phase=phase)
            steps = [(b - a) % 256 for a, b in zip(shown, shown[1:])]
            first = steps.index(1)                      # far behind: it waits for the hub to catch up some first
            assert first < 30 * 31 and st._played       # (as for any buffer still filling; 1.5x: ~30 s), then plays
            assert st.overflowed == 0 and deepest < st._q.maxlen, (speed, phase, st.overflowed)
            assert st.dry_runs == 0 and set(steps[first:]) == {1}   # every frame once: no jump ahead, no freeze


def test_a_feed_that_cannot_catch_up_still_plays():
    st = _stream()                                      # a busy hub: real time, as far behind as it started
    shown, deepest = _catch_up(st, behind=wc.START_BACK_SEC + 5, speed=1.0, seconds=60)
    steps = [(b - a) % 256 for a, b in zip(shown, shown[1:])]
    first = steps.index(1)
    assert first < 30 * (wm.LAG_TREND_SEC + 3)          # it stops waiting once the lag isn't falling
    assert st.overflowed == 0 and st.dry_runs == 0 and set(steps[first:]) == {1}


def test_a_feed_a_little_behind_starts_at_once_and_never_overfills():
    st = _stream()
    shown, deepest = _catch_up(st, behind=12)
    steps = [(b - a) % 256 for a, b in zip(shown, shown[1:])]
    assert steps[0] == 1 and set(steps) == {1} and st.overflowed == 0 and st.dry_runs == 0


def test_without_the_lag_the_catch_up_overflows():
    st = _stream()                                      # (an old hub: no lag in the header) the buffer fills up and
    _catch_up(st, behind=wc.START_BACK_SEC + 5, use_lag=False)   # frames drop, which is what the wall showed
    assert st.overflowed > 0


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
