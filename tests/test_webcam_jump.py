"""The Webcams page's jump button: the list plays one webcam now and carries on after it."""

import types

import pytest

from display.gfx import Canvas
from display.main import Screen
from display.modules import webcam as wm
from display.rotation import Rotation

ZONE = (0, 0, 448, 130)
LIST = {"panel": "webcam_full", "advance": "cycles", "cycles": 1, "max_sec": 3600}


class _Stream:
    black_since, error, frame = None, "", 1

    def __init__(self):
        self.loading = False

    def ready(self):
        return not self.loading

    def buffering(self):
        return self.loading

    def down(self, now=None):
        return False


@pytest.fixture
def clock(monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(wm.time, "time", lambda: t[0])
    monkeypatch.setitem(wm._list_pos, "i", -1)
    monkeypatch.setattr(wm, "_jumped", {})
    return t


def _panel(**over):
    webcams = {"cams": {k: {} for k in "abcd"}, "per_turn": "all",
               "playlist": [{"cam": k, "sec": 10} for k in "abcd"], **over}
    p = wm.WebcamPanel(types.SimpleNamespace(modules={"webcams": webcams}))
    st, drawn = _Stream(), []
    p._draw_cam = lambda c, zone, entry, transition, **kw: drawn.append(entry["cam"])
    p._preroll = p._open = lambda *a: st
    p._warm_hub = lambda *a: None
    return p, st, drawn


def _run(p, clock, entry, drawn, sec=200, new=True):
    """Draw one frame a second until the turn is done; returns the webcams in the order they came up."""
    for i in range(sec):
        if p.draw(Canvas(448, 130), ZONE, entry, new and i == 0) == "done":
            break
        clock[0] += 1
    return [k for i, k in enumerate(drawn) if i == 0 or drawn[i - 1] != k]


def test_a_jump_starts_there_and_plays_to_the_end_of_the_list(clock):
    p, _, drawn = _panel()
    assert _run(p, clock, {**LIST, "_play": 1, "_start_cam": "c"}, drawn) == ["c", "d"]
    drawn.clear()                                           # another pass of the same play: the whole list again
    assert _run(p, clock, {**LIST, "_play": 1, "_start_cam": "c"}, drawn) == ["a", "b", "c", "d"]


def test_a_jump_shows_a_webcam_the_list_would_pass_over(clock):
    p, _, drawn = _panel()
    p._bad["b"] = clock[0] + 600
    assert _run(p, clock, {**LIST, "_play": 1, "_start_cam": "b"}, drawn) == ["b", "c", "d"]


def test_its_seconds_start_once_it_plays(clock):
    p, st, drawn = _panel(per_turn=1)
    st.loading = True
    entry = {**LIST, "_play": 1, "_start_cam": "b"}
    for i in range(25):                                     # longer than its 10 s
        assert p.draw(Canvas(448, 130), ZONE, entry, i == 0) is None
        clock[0] += 1
    st.loading = False
    before = clock[0]
    assert _run(p, clock, entry, drawn, new=False) == ["b"]
    assert 9 <= clock[0] - before <= 11


def _screen(p, left=(), right=()):
    s = types.SimpleNamespace(webcam=p, engines={"left": Rotation("left", left), "right": Rotation("right", right)})
    s.takeover_panels, s.tall_panels, s.full_panels = {"wall"}, {"webcam_tall"}, {"webcam_full", "map_full"}
    s._zone_of = lambda panel, side: ZONE if panel != "webcam" else (296, 45, 152, 130)
    return s


def test_jump_goes_to_the_lists_entry_and_the_rotation_goes_on(clock):
    p, _, _ = _panel()
    s = _screen(p, left=[{**LIST, "panel": "webcam"}], right=[{"panel": "a"}, LIST, {"panel": "b"}])
    s.engines["right"].current(clock[0])
    s.engines["left"].entries.insert(0, {"panel": "x", "rules": []})
    assert Screen.webcam_jump(s, "c") == {"ok": True, "side": "right", "list": True, "per_turn": "all",
                                           "waiting": False}
    e = s.engines["right"].current(clock[0])
    assert (e["panel"], e["_start_cam"]) == ("webcam_full", "c")
    assert s.engines["right"].cur["pass_sec"] == 20         # c and d
    s.engines["right"].report("done", True, clock[0])
    nxt = s.engines["right"].current(clock[0])
    assert nxt["panel"] == "b" and "_start_cam" not in nxt


def test_jump_prefers_the_side_showing_the_list(clock):
    p, _, _ = _panel()
    s = _screen(p, left=[{**LIST, "panel": "webcam"}], right=[{"panel": "a"}, LIST])
    for eng in s.engines.values():
        eng.current(clock[0])
    assert Screen.webcam_jump(s, "c")["side"] == "left"
    assert Screen.webcam_jump(s, "c", "right")["side"] == "right"


def test_a_webcam_off_in_the_list_or_too_big_for_it_plays_alone(clock):
    p, _, _ = _panel(cams={"a": {}, "b": {}, "c": {"full_only": True}},
                     playlist=[{"cam": "a"}, {"cam": "b", "on": False, "sec": 25}, {"cam": "c", "sec": 10}])
    s = _screen(p, right=[{**LIST, "panel": "webcam"}])
    assert Screen.webcam_jump(s, "b") == {"ok": True, "side": "right", "list": False, "waiting": False}
    e = s.engines["right"].current(clock[0])
    assert (e["panel"], e["cam"], e["dwell_sec"]) == ("webcam", "b", 25 + wm.LOAD_SEC)
    Screen.webcam_jump(s, "c")
    e = s.engines["right"].current(clock[0])
    assert (e["panel"], e["cam"]) == ("webcam_full", "c")   # never on one side of the wall
    assert "error" in Screen.webcam_jump(s, "zzz")


def test_a_jumped_pass_isnt_remembered_as_the_lists_length():
    r = Rotation("right", [LIST, {"panel": "b"}])
    r._pass_len.clear()
    r.goto(0, now=0.0, start_cam="c", pass_sec=20)
    r.report(None, True, 0.0)
    assert r.upcoming(0.0, ahead=15) is None and r.upcoming(0.0, ahead=30)["panel"] == "b"
    for i in range(1, 41):
        r.report("done" if i == 40 else None, True, i * 0.5)
    assert not r._pass_len


def test_a_covered_side_comes_last_and_says_its_waiting(clock):
    p, _, _ = _panel()
    half = {**LIST, "panel": "webcam"}
    s = _screen(p, left=[half], right=[{"panel": "map_full"}, half])
    for eng in s.engines.values():
        eng.current(clock[0])
    r = Screen.webcam_jump(s, "c")                          # the left's list is under the right's map
    assert (r["side"], r["waiting"]) == ("right", False)
    s = _screen(p, left=[half], right=[{"panel": "map_full"}])
    for eng in s.engines.values():
        eng.current(clock[0])
    r = Screen.webcam_jump(s, "c")
    assert (r["side"], r["waiting"]) == ("left", True)


def test_a_jump_survives_a_one_off_play(clock):
    r = Rotation("right", [LIST])
    r.goto(0, now=0.0, start_cam="c", pass_sec=20)
    r.play({"panel": "x"}, now=1.0)
    assert "_start_cam" not in r.current(1.0)
    r.stop()
    assert r.current(2.0)["_start_cam"] == "c"


def test_a_jumped_turn_never_wraps_to_the_top(clock):
    for bad, want in (("c", ["d"]), ("d", ["c"])):
        p, _, drawn = _panel()
        draw = p._draw_cam
        p._draw_cam = lambda c, z, e, t, **kw: "skip" if e["cam"] == bad else draw(c, z, e, t)
        for i in range(60):
            r = p.draw(Canvas(448, 130), ZONE, {**LIST, "_play": bad, "_start_cam": "c"}, i == 0)
            if r in ("done", "skip"):
                break
            clock[0] += 1
        assert r in ("done", "skip") and list(dict.fromkeys(drawn)) == want


def test_a_config_reload_carries_on_where_the_jumped_turn_was(clock):
    p, _, drawn = _panel()
    entry = {**LIST, "_play": 1, "_start_cam": "b"}
    for i in range(15):
        p.draw(Canvas(448, 130), ZONE, entry, i == 0)
        clock[0] += 1
    assert drawn[-1] == "c"
    p, _, drawn = _panel()
    assert _run(p, clock, entry, drawn, new=False) == ["c", "d"]
