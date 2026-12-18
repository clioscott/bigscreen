"""The hub keeps every webcam at full rate: one exact ffmpeg output per zone, runs that carry on seamlessly, and a
config that isn't parsed again on every poll."""
import collections
import json
import os
import threading
import time

import numpy as np

from hub import webcams as wc


def _feed_shell():
    f = wc.Feed.__new__(wc.Feed)
    f.kind, f.url, f.fps = "youtube", "u", 30
    f._lock = threading.Lock()
    f._cond = threading.Condition(f._lock)
    f.decoded = collections.deque(maxlen=181)
    f.consumers = {}
    f.source, f.hi, f.extra = {"w": 1920, "h": 1080, "dash": False}, None, []
    f.error = ""
    f.dseq = 0
    return f


LEFT = (224, 134, {"x": 0.03, "y": 0.0, "w": 0.94})
RIGHT = (223, 134, {"x": 0.03, "y": 0.0, "w": 0.94})     # the same crop, one pixel narrower: a different cut


def test_two_zones_each_get_their_own_exact_picture_not_one_shared_region():
    ps = wc.plans(1920, 1080, [LEFT, RIGHT], force=True)
    assert len(ps) == 2 and all(p["exact"] for p in ps)
    assert [(p["out_w"], p["out_h"]) for p in ps] == [(224, 134), (223, 134)]
    assert wc.covers(ps[0], 1920, 1080, LEFT) and not wc.covers(ps[0], 1920, 1080, RIGHT)
    assert wc.covers(ps[1], 1920, 1080, RIGHT)
    # before: one region of most of the frame at full size, scaled here (1080p RGB into Python every frame)
    old = wc.plan(1920, 1080, [LEFT, RIGHT], force=True)
    assert not old.get("exact") and old["out_w"] * old["out_h"] > 1_500_000


def test_one_zone_is_planned_as_before_and_too_many_share_a_region():
    assert wc.plans(1920, 1080, [LEFT], force=True) == [wc.plan(1920, 1080, [LEFT], force=True)]
    assert wc.plans(1280, 720, [(448, 175, None)]) == []                    # the lo picture is enough
    many = [(200 + i, 134, {"x": 0.03, "y": 0.0, "w": 0.94}) for i in range(wc.MAX_HI_OUTS + 1)]
    assert len(wc.plans(1920, 1080, many, force=True)) == 1


def test_a_run_with_two_zones_puts_each_on_its_own_pipe():
    f = _feed_shell()
    f.hi, *f.extra = wc.plans(1920, 1080, [LEFT, RIGHT], force=True)
    for gpu in (False, True):
        args = f._args("https://v/1080.ts", hi_fd=[7, 8], hw=True, piped="ts", gpu=gpu)
        graph = args[args.index("-filter_complex") + 1]
        split = "split=2[a][h];[h]hwmap=derive_device=vulkan,split=2[b][b1];" if gpu else "split=3[a][b][b1];"
        assert split in graph and graph.count("[lo]") == 1
        assert "[hi]" in graph and "[hi1]" in graph
        assert args.count("-map") == 3 and "pipe:1" in args and "pipe:7" in args and "pipe:8" in args
    one = _feed_shell()
    one.hi = wc.plan(1920, 1080, [LEFT], force=True)
    single = one._args("https://v/1080.ts", hi_fd=7, hw=True, piped="ts", gpu=True)
    assert "split=2[a][h];" in single[single.index("-filter_complex") + 1] and "pipe:8" not in single


def test_each_hi_reader_makes_only_the_zones_it_covers():
    f = _feed_shell()
    p_left, p_right = wc.plans(1920, 1080, [LEFT, RIGHT], force=True)
    f.hi, f.extra = p_left, [p_right]
    left, right = f.consumer(*LEFT), f.consumer(*RIGHT)
    lo = np.zeros((360, 640, 3), np.uint8)
    # the first reader (with lo): the left zone from its hi picture; the right one is the other reader's
    f._render_consumers(lo, 1, hi=np.full((134, 224, 3), 200, np.uint8), run=(p_left, f.source), others=[p_right])
    assert left.after(0)[0] == 1 and right.after(0) is None
    f._render_consumers(None, 1, hi=np.full((134, 223, 3), 100, np.uint8), run=(p_right, f.source), others=[p_left])
    d, fr = right.after(0)
    assert d == 1 and fr.shape == (134, 223, 3) and int(fr[60, 100, 0]) > 50   # from its hi picture, not lo (black)


def test_a_run_started_for_more_detail_carries_on_from_the_segment_in_flight():
    f = _feed_shell()
    f.fps = 30
    prev = {"base": 1000, "fps": 30, "fed": [(500, 0.0, 5.0), (501, 5.0, 5.0), (502, 10.0, 5.0)]}
    f.dseq = 1000 + 7 * 30                                     # 7 s shown: 2 s into segment 501
    assert f._resume_point(prev) == (501, 60)                  # feed 501 again and drop its first 2 s
    f.dseq = 1000 + 10 * 30 + 1                                # one frame of 502 shown
    assert f._resume_point(prev) == (502, 1)
    f.dseq = 1000                                              # nothing came out: start as usual
    assert f._resume_point(prev) is None
    assert f._resume_point(None) is None and f._resume_point({"base": 0, "fps": 30, "fed": []}) is None
    f.dseq = 1000 + 40 * 30                                    # far past what was fed: start as usual
    assert f._resume_point(prev) is None
    # a run that was itself resumed (dropped 1 s of segment 101 first), then kicked again after 4 s shown: it is
    # 5 s into its timeline, the start of 102, not 4 s (which would replay the second it dropped)
    resumed = {"base": 2000, "fps": 30, "skip": 30, "fed": [(101, 0.0, 5.0), (102, 5.0, 5.0)]}
    f.dseq = 2000 + 4 * 30
    assert f._resume_point(resumed) == (102, 0)


def test_the_shared_config_is_parsed_once_per_change(tmp_path, monkeypatch):
    from hub import config, paths
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"revision": 1}))
    monkeypatch.setattr(paths, "CONFIG_PATH", path)
    monkeypatch.setitem(config._shared, "key", None)
    calls = []
    real = config.load
    monkeypatch.setattr(config, "load", lambda: calls.append(1) or real())
    a, b = config.load_shared(), config.load_shared()
    assert a is b and a["revision"] == 1 and len(calls) == 1
    path.write_text(json.dumps({"revision": 22}))
    os.utime(path, ns=(time.time_ns() + 10**9, time.time_ns() + 10**9))
    assert config.load_shared()["revision"] == 22 and len(calls) == 2
