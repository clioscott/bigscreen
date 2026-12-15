"""The status bar: its settings (common/status_bar.py), the hub's check of them, its widgets and their layout."""

import datetime

import numpy as np
import pytest

from common import status_bar as sb
from display.config import Config
from display.gfx import Canvas

X, Y, W, H = 88, 178, 278, 14          # where the bar sits on the wall
FONTS = {"bottom_bar": {"file": "fonts/5x7.bdf", "y_offset": -1}, "top_bar": {"file": "fonts/5x7.bdf", "y_offset": -1}}
COLORS = {"default_text": [255, 255, 255], "zone_border": [80, 80, 80]}
TZ = datetime.datetime.now().astimezone().tzinfo
TUE = datetime.datetime(2026, 12, 15, 13, 19, tzinfo=TZ)          # a Tuesday
WED = datetime.datetime(2026, 12, 16, 9, 0, tzinfo=TZ)            # a garbage day
GARBAGE_BROWN = (70, 45, 25)
EXPORT_BLUE = (24, 62, 109)
DARK_RED = (90, 0, 0)
BORDER_RED = (220, 30, 30)


class Loader:
    def __init__(self, data):
        self.data = data

    def get_data(self, name):
        return self.data.get(name)


def ev(title, start, mins=30, **kw):
    end = start + datetime.timedelta(minutes=mins)
    return {"summary": title, "summary_clean": title, "eventType": kw.pop("etype", "default"),
            "start": {"dateTime": start.isoformat()}, "end": {"dateTime": end.isoformat()}, **kw}


def at(h, m=0, s=0.0, day=TUE):
    return day.replace(hour=h, minute=m) + datetime.timedelta(seconds=s)


EXPORT = ev("Acme Law - Export", at(14), 60)
WED_EXPORT = ev("Acme Law - Export", WED.replace(hour=14), 60)


@pytest.fixture
def make(monkeypatch):
    """make(section, events, now) -> a renderer, with the clock and the date frozen at ``now`` (set_now moves it)."""
    from display.modules import status, status_widgets

    def set_now(now):
        monkeypatch.setattr(status_widgets.time, "time", lambda: now.timestamp())
        monkeypatch.setattr(status.time, "time", lambda: now.timestamp())

        class D:
            @staticmethod
            def today():
                return now.date()
        monkeypatch.setattr(status, "date", D)

    def _make(section=None, events=(), now=TUE, calendar=None):
        set_now(now)
        mods = {"calendar": calendar or {"event_processing": {}}}
        if section is not None:
            mods["status_bar"] = section
        cfg = Config({"fonts": FONTS, "colors": COLORS, "modules": mods})
        return status.StatusBarRenderer(cfg, Loader({"calendar": list(events)}))

    _make.set_now = set_now
    return _make


def draw(r, width=W):
    c = Canvas(448, 192)
    r.render(c, X, Y, width, H)
    return c.buf[Y:Y + H, X:X + width]


def cols(strip, rgb):
    return np.flatnonzero((strip == np.array(rgb, dtype=np.uint8)).all(axis=2).any(axis=0))


def has(strip, rgb):
    return len(cols(strip, rgb)) > 0


def lit(strip):
    c = np.flatnonzero(strip.any(axis=(0, 2)))
    return (int(c[0]), int(c[-1])) if len(c) else None


def state(r):
    """The Next meeting widget's (mode, start HH:MM, kind)."""
    import time
    from display.modules.status_widgets import NextMeetingWidget
    w = next(w for _, w in r.widgets if isinstance(w, NextMeetingWidget))
    r.feed.refresh(time.time())
    st = w._pick(time.time())
    return None if st is None else (st[0], datetime.datetime.fromtimestamp(st[1]).strftime("%H:%M"), st[3])


def ctx(now):
    from display.modules import status
    c = status._Ctx()
    c.now, c.today = now.timestamp(), now.date().isoformat()
    return c


# --- settings ------------------------------------------------------------------
def test_defaults_when_the_config_has_no_section():
    st = sb.settings(None)
    assert [(w["type"], w["place"], w["on"]) for w in st["widgets"]] == [
        ("next_meeting", "taskbar", True), ("pickup", "tray", True), ("calendar", "taskbar", False)]
    assert st["widgets"][0]["show"] == "all"
    assert st["idle"]["text"] == "System Online"
    assert st["pickup_schedule"]["2026-12-16"] == ["GARBAGE", "RECYCLE", "GREEN"]


def test_old_default_message_is_the_idle_text():
    assert sb.settings({"default_message": "Hello"})["idle"]["text"] == "Hello"
    assert sb.settings({"default_message": "Hello", "idle": {"text": "New"}})["idle"]["text"] == "New"


def test_unknown_widget_types_are_dropped_and_options_filled():
    st = sb.settings({"widgets": [{"type": "nope"}, {"type": "next_meeting"}]})
    assert st["widgets"] == [{"type": "next_meeting", "place": "taskbar", "on": True, "show": "all"}]


@pytest.mark.parametrize("section, words", [
    ({"widgets": [{"type": "nope"}]}, "unknown type"),
    ({"widgets": [{"type": "pickup"}, {"type": "pickup"}]}, "twice"),
    ({"widgets": [{"type": "pickup", "place": "middle"}]}, "taskbar or tray"),
    ({"widgets": [{"type": "pickup", "on": "false"}]}, "true or false"),
    ({"widgets": [{"type": "next_meeting", "show": "some"}]}, "show must be one of"),
    ({"widgets": {}}, "must be a list"),
    ({"idle": {"text": "x" * 81}}, "80 characters"),
    ({"pickup_schedule": {"2027-02-30": ["GREEN"]}}, "not a YYYY-MM-DD"),
    ({"pickup_schedule": {"next wed": ["GREEN"]}}, "not a YYYY-MM-DD"),
    ({"pickup_schedule": {"2027-02-03": []}}, "bins must be"),
    ({"pickup_schedule": {"2027-02-03": ["COMPOST"]}}, "bins must be"),
    ({"pickup_schedule": {"2027-02-03": ["RECYCLE", "RECYCLE"]}}, "each once"),
])
def test_problems(section, words):
    probs = sb.problems(section)
    assert probs and words in probs[0]


def test_defaults_and_old_section_have_no_problems():
    assert sb.problems(None) == []
    assert sb.problems(sb.defaults()) == []
    assert sb.problems({"default_message": "System Online", "enabled": True, "display_mode": "static",
                        "animation": {"type": "typewriter"}}) == []


def test_hub_refuses_a_bad_status_bar():
    from hub import config
    cfg = {"system": {}, "layout": {}, "modules": {"status_bar": {"widgets": [{"type": "nope"}]}}}
    with pytest.raises(config.ConfigError, match="unknown type"):
        config.validate(cfg)
    cfg["modules"]["status_bar"] = sb.defaults()
    config.validate(cfg)


# --- next meeting --------------------------------------------------------------
def test_next_call_skips_process_prep_and_other_blocks(make):
    events = [ev("⚙️ Process (S): Acme Law", at(13, 45), 15),
              ev("→☎️ Acme Law", at(13, 50), 10),
              ev("\U0001f4c5☎️ Book Acme", at(13, 30), 5),
              ev("Placeholder", at(13, 40), 10, transparency="transparent"),
              ev("Declined thing", at(13, 35), 10, attendees=[{"self": True, "responseStatus": "declined"}]),
              ev("Focus", at(13, 30), 60, etype="focusTime"),
              ev("Home", at(13, 30), 60, etype="workingLocation"),
              EXPORT]
    assert state(make(None, events)) == ("next", "14:00", "Export")


def test_next_meeting_now_and_calls_only(make):
    events = [ev("Team sync", at(13, 30), 30), EXPORT]
    assert state(make(None, events)) == ("next", "13:30", None)
    assert state(make(None, events, now=at(13, 40))) == ("now", "13:30", None)
    calls = {"widgets": [{"type": "next_meeting", "show": "calls"}]}
    assert state(make(calls, events, now=at(13, 40))) == ("next", "14:00", "Export")


def test_nothing_further_than_a_week(make):
    assert state(make(None, [ev("Far - Export", at(14) + datetime.timedelta(days=8))])) is None


def test_start_alert_window(make):
    assert state(make(None, [EXPORT], now=at(13, 59, 49)))[0] == "next"       # 11 s before: not yet
    for s in (-10, 0, 29, 31, 120):
        assert state(make(None, [EXPORT], now=at(14, 0, s)))[0] == "alert", s
    assert state(make(None, [EXPORT], now=at(14, 2, 1)))[0] == "now"


@pytest.mark.parametrize("s, burst", [(-5, False), (1, True), (28, True), (35, False), (100, False)])
def test_start_alert_cadence(make, s, burst):
    r = make(None, [EXPORT], now=at(14, 0, s))
    frames = []
    for dt in (0.01, 0.06, 0.51):
        make.set_now(at(14, 0, s + dt))
        frames.append(has(draw(r), DARK_RED))
    if burst:
        assert frames[0] != frames[1]                              # 20 Hz for the first 30 s after the start
    else:
        assert frames[0] == frames[1] != frames[2]                 # otherwise every 0.5 s


def test_suppressed_events_dont_alert(make):
    r = make(None, [EXPORT], now=at(14, 0, 5),
             calendar={"event_processing": {"suppress_alerts_containing": ["Acme"]}})
    assert state(r)[0] == "now"


def test_start_alert_fills_the_free_room(make):
    red = cols(draw(make(None, [EXPORT], now=at(14, 0, 40))), BORDER_RED)
    assert red[0] == 0 and red[-1] == W - 1


def test_start_alert_leaves_the_tray_alone(make):
    strip = draw(make(None, [WED_EXPORT], now=WED.replace(hour=14, second=40)))
    red, brown = cols(strip, BORDER_RED), cols(strip, GARBAGE_BROWN)
    assert len(brown) and red[-1] < brown[0] - 3                   # the labels keep their place, a line between


# --- layout --------------------------------------------------------------------
def test_idle_message_only_when_nothing_shows(make):
    assert lit(draw(make(None, [])))[0] == 2
    strip = draw(make(None, [EXPORT]))
    assert has(strip, EXPORT_BLUE) and not strip[:, 120:].any()


def test_empty_idle_message_leaves_the_bar_dark(make):
    assert lit(draw(make({"idle": {"text": ""}}, []))) is None


def test_pickup_in_the_tray_sits_at_the_right(make):
    first, last = lit(draw(make(None, [], now=WED)))
    assert last == W - 1 and first > W // 3


def test_pickup_schedule_comes_from_the_config(make):
    sec = {"pickup_schedule": {"2027-02-03": ["GARBAGE"]}}
    assert has(draw(make(sec, [], now=datetime.datetime(2027, 2, 3, 9, tzinfo=TZ))), GARBAGE_BROWN)
    assert not has(draw(make(sec, [], now=WED)), GARBAGE_BROWN)


def test_switched_off_widgets_dont_show(make):
    sec = {"widgets": [{"type": "next_meeting", "on": False}, {"type": "pickup", "place": "tray", "on": False}]}
    assert lit(draw(make(sec, [WED_EXPORT], now=WED)))[0] == 2      # the idle message


def test_a_line_between_neighbours(make):
    sec = {"widgets": [{"type": "next_meeting"}, {"type": "pickup"}]}         # both on the taskbar
    strip = draw(make(sec, [WED_EXPORT], now=WED))
    assert has(strip, (45, 45, 45))


def test_compact_form_then_left_out_when_space_is_short(make):
    r = make(None, [WED_EXPORT], now=WED)
    full, narrow = draw(r), draw(r, 190)                           # labels + a full Export chip won't fit in 190
    assert has(narrow, GARBAGE_BROWN) and has(narrow, EXPORT_BLUE)
    assert len(cols(narrow, EXPORT_BLUE)) < len(cols(full, EXPORT_BLUE))      # EXP instead of EXPORT
    tiny = draw(r, 100)                                            # the labels don't fit even alone: left out
    assert has(tiny, EXPORT_BLUE) and not has(tiny, GARBAGE_BROWN)


def test_shared_slot_takes_turns(make):
    from display.modules import status
    r = make(None, [WED_EXPORT], now=WED)
    r.feed.refresh(WED.timestamp())
    items, slot, _filler, need = r.layout(ctx(WED), 165)
    assert len(slot) == 2 and need <= 165
    seen = set()
    for t in (0.1, status.DWELL_SEC + 0.1):
        make.set_now(WED + datetime.timedelta(seconds=t))
        s = draw(r, 165)
        seen.add((has(s, EXPORT_BLUE), has(s, GARBAGE_BROWN)))
    assert seen == {(True, False), (False, True)}


def test_in_progress_text_stops_at_the_tray(make):
    sec = {"widgets": [{"type": "pickup", "place": "tray"}, {"type": "calendar"}]}
    strip = draw(make(sec, [ev("LONG EVENT TITLE " * 6, WED, 60)], now=WED.replace(minute=10)))
    assert has(strip, (0, 0, 100))
    brown = cols(strip, GARBAGE_BROWN)
    gap = strip[:, brown[0] - 7:brown[0]]
    assert not (gap == 255).all(axis=2).any() and not has(gap, (0, 0, 100))  # nothing of the event in the gap


# --- review fixes --------------------------------------------------------------
@pytest.mark.parametrize("bad", [
    {"events": None}, {"events": "x"}, 42,
    [ev("A - Export", at(14)) | {"start": {"dateTime": None}, "end": {"dateTime": None}}],
    [ev("A - Export", at(14)) | {"summary": 7, "summary_clean": ["x"]}],
    [ev("A - Export", at(14)) | {"attendees": "nobody"}, {"start": "x"}, None],
])
def test_a_malformed_calendar_never_breaks_the_bar(make, bad):
    r = make(None, [])
    r.loader.data["calendar"] = bad
    draw(r)                                                       # no exception


def test_a_widget_that_raises_is_left_off(make):
    r = make({"widgets": [{"type": "next_meeting"}]}, [EXPORT])

    class Boom:
        def forms(self, ctx):
            raise RuntimeError("boom")
    r.widgets.insert(0, ("taskbar", Boom()))
    assert has(draw(r), EXPORT_BLUE)


def test_calls_only_has_no_alert_for_a_plain_meeting(make):
    calls = {"widgets": [{"type": "next_meeting", "show": "calls"}]}
    assert state(make(calls, [ev("Team sync", at(14), 30)], now=at(14, 0, 5))) is None
    assert state(make(calls, [EXPORT], now=at(14, 0, 5)))[0] == "alert"


def test_fast_flashing_while_any_start_is_recent(make):
    """A started 20 s ago, B starts in 5 s: still 20 Hz, as the old calendar alert did."""
    a = ev("Acme Law - Export", at(14), 30)
    b = ev("Beta Co - Review", at(14, 0, 25), 30)
    r = make(None, [a, b], now=at(14, 0, 20))
    frames = []
    for dt in (0.01, 0.06):
        make.set_now(at(14, 0, 20 + dt))
        frames.append(has(draw(r), DARK_RED))
    assert frames[0] != frames[1]


def test_calls_marked_off_are_skipped(make):
    off = ev("Acme Law - Export", at(14), 60, _status_overlay={"name": "Postponed", "label_text": "POSTPONED"})
    later = ev("Beta Co - Review", at(15), 60)
    assert state(make(None, [off, later])) == ("next", "15:00", "Review")
    delayed = ev("Acme Law - Export", at(14), 60, _status_overlay={"name": "Delayed"})
    assert state(make(None, [delayed])) == ("next", "14:00", "Export")


def test_a_new_call_type_still_counts_as_a_call(make):
    cal = {"event_processing": {"client_call_title_suffixes": [" - Export", " - Intake"]}}
    calls = {"widgets": [{"type": "next_meeting", "show": "calls"}]}
    r = make(calls, [ev("Acme Law - Intake", at(14), 30)], calendar=cal)
    assert state(r) == ("next", "14:00", "Intake")
    assert lit(draw(r)) is not None


def test_the_filler_is_dropped_first_when_it_is_lowest_priority(make):
    """Next meeting, Garbage day, In progress (lowest): In progress goes before Next meeting does."""
    sec = {"widgets": [{"type": "next_meeting"}, {"type": "pickup"}, {"type": "calendar", "on": True}]}
    r = make(sec, [ev("Team sync", at(9), 60, day=WED), WED_EXPORT], now=WED.replace(hour=9, minute=10))
    from display.modules.status import _Ctx
    c = _Ctx()
    c.now, c.today = WED.replace(hour=9, minute=10).timestamp(), WED.date().isoformat()
    r.feed.refresh(c.now)
    items, slot, filler, need = r.layout(c, 90)
    kinds = [type(it["w"]).__name__ for it in items]
    assert "NextMeetingWidget" in kinds and "InProgressWidget" not in kinds


def test_the_start_alert_takes_the_room_even_below_in_progress(make):
    sec = {"widgets": [{"type": "calendar", "on": True}, {"type": "next_meeting"}]}
    r = make(sec, [ev("Team sync", at(13, 30), 60), EXPORT], now=at(14, 0, 5))
    strip = draw(r)
    red = cols(strip, BORDER_RED)
    assert red.max() - red.min() > 150                            # the alert box spans most of the bar
