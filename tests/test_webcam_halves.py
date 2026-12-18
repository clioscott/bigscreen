"""Both sides of the wall playing webcams at once: the hub's feeds share one video engine, so each side prepares
fewer webcams ahead and a warm ask never stops a feed the other side has lined up."""
import time

import pytest

from display.modules import webcam as dw
from hub import webcams as wc


class StubFeed:
    def __init__(self, kind, url, fps=30, refresh=60.0, viewers=0, lined=False, last_view=None):
        self.kind, self.url, self.state = kind, url, "live"
        self.viewers, self._lined = viewers, lined
        self.last_view = time.time() if last_view is None else last_view

    def lined_up(self, now=None):
        return self._lined

    def raise_fps(self, fps):
        pass


@pytest.fixture
def feeds(monkeypatch):
    monkeypatch.setattr(wc, "_feeds", {})
    monkeypatch.setattr(wc, "Feed", lambda kind, url, fps, refresh: StubFeed(kind, url))
    monkeypatch.setattr(wc, "MAX_FEEDS", 3)
    return wc._feeds


def _fill(feeds, *specs):
    now = time.time()
    for i, (viewers, lined) in enumerate(specs):
        url = f"https://www.youtube.com/watch?v=feed{i:07d}"
        feeds[("youtube", url)] = StubFeed("youtube", url, viewers=viewers, lined=lined, last_view=now - 10 + i)


def _src(n):
    return {"type": "youtube", "url": f"https://www.youtube.com/watch?v=new{n:08d}"}


def test_a_warm_ask_stops_a_finished_feed_never_a_lined_up_one(feeds):
    _fill(feeds, (0, True), (1, False), (0, False))                 # lined up, watched, finished (in its grace)
    wc.feed(_src(1))
    assert ("youtube", "https://www.youtube.com/watch?v=feed0000002") not in feeds    # the finished one went
    assert ("youtube", "https://www.youtube.com/watch?v=feed0000000") in feeds        # the lined-up one stays


def test_when_only_lined_up_feeds_are_free_a_warm_ask_waits_and_a_viewer_wins(feeds):
    _fill(feeds, (0, True), (1, False), (0, True))
    with pytest.raises(wc.SourceError):
        wc.feed(_src(2))                                            # a warm ask: refused (it tries again later)
    wc.feed(_src(3), viewer=True)                                   # a stream opening now: takes the oldest
    assert ("youtube", "https://www.youtube.com/watch?v=feed0000000") not in feeds
    assert len([k for k in feeds if "new" in k[1]]) == 1


def test_nothing_is_stopped_while_every_feed_is_watched(feeds):
    _fill(feeds, (1, False), (1, False), (2, False))
    with pytest.raises(wc.SourceError):
        wc.feed(_src(4), viewer=True)


def test_a_side_prerolls_one_webcam_while_the_other_side_plays_webcams():
    p = dw.WebcamPanel.__new__(dw.WebcamPanel)
    p._drawn = {}
    left, right = (0, 0, 224, 192), (224, 0, 224, 192)
    assert p.preroll_streams(left) == dw.PREROLL_STREAMS            # nothing else playing
    p._drawn[left] = time.time()
    assert p.preroll_streams(left) == dw.PREROLL_STREAMS            # its own side doesn't count
    assert p.preroll_streams(right) == 1                            # the other side is on webcams
    p._drawn[left] = time.time() - dw.OTHER_SIDE_SEC - 1
    assert p.preroll_streams(right) == dw.PREROLL_STREAMS           # ... no longer
