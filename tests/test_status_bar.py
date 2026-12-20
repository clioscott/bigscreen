"""The status bar: its settings (common/status_bar.py), the hub's check of them, its widgets and their layout."""

import datetime

import numpy as np
import pytest

from common import meetings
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
TUE_ORANGE = (0xFF, 0x66, 0x00)    # the weekday, in the clock kanji's Tuesday colour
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
BESIDE = {"type": "next_meeting", "rules": {"day_place": "beside"}}      # TUE 14:00 on one line
BASE = {"widgets": [BESIDE, {"type": "pickup", "place": "tray"}]}     # the layout tests' bar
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
    return None if st is None else (st[0], datetime.datetime.fromtimestamp(st[1]).strftime("%H:%M"), st[3][1])


def ctx(now):
    from display.modules import status
    c = status._Ctx()
    c.now, c.today = now.timestamp(), now.date().isoformat()
    return c


# --- settings ------------------------------------------------------------------
def test_defaults_when_the_config_has_no_section():
    st = sb.settings(None)
    assert [(w["type"], w["place"], w["on"]) for w in st["widgets"]] == [
        ("next_meeting", "taskbar", True), ("alert_icons", "tray", True), ("health", "tray", True),
        ("weather", "taskbar", True), ("pickup", "tray", True), ("sun", "taskbar", True), ("clock", "tray", True),
        ("market", "taskbar", False), ("rooms", "tray", False), ("calendar", "taskbar", False)]
    assert "meetings" in meetings.rules(st["widgets"][0])["include"]
    assert st["idle"]["text"] == "System Online"
    assert st["pickup_schedule"]["2026-12-16"] == ["GARBAGE", "RECYCLE", "GREEN"]


def test_old_default_message_is_the_idle_text():
    assert sb.settings({"default_message": "Hello"})["idle"]["text"] == "Hello"
    assert sb.settings({"default_message": "Hello", "idle": {"text": "New"}})["idle"]["text"] == "New"


def test_unknown_widget_types_are_dropped_and_options_filled():
    st = sb.settings({"widgets": [{"type": "nope"}, {"type": "pickup"}]})
    assert st["widgets"] == [{"type": "pickup", "place": "taskbar", "on": True, "style": "labels", "evening": "on"}]


@pytest.mark.parametrize("section, words", [
    ({"widgets": [{"type": "nope"}]}, "unknown type"),
    ({"widgets": [{"type": "pickup"}, {"type": "pickup"}]}, "twice"),
    ({"widgets": [{"type": "pickup", "place": "middle"}]}, "taskbar or tray"),
    ({"widgets": [{"type": "pickup", "on": "false"}]}, "true or false"),
    ({"widgets": [{"type": "pickup", "style": "some"}]}, "look must be one of"),
    ({"widgets": [{"type": "next_meeting", "rules": {"free": "maybe"}}]}, "free must be one of"),
    ({"widgets": [{"type": "next_meeting", "rules": {"lookahead_days": 90}}]}, "from 1 to 31"),
    ({"widgets": [{"type": "next_meeting", "rules": {"from": "8am"}}]}, "time like 08:30"),
    ({"widgets": [{"type": "next_meeting", "rules": {"alert": {"before_s": -1}}}]}, "alert before_s"),
    ({"widgets": [{"type": "next_meeting", "rules": {"skip_words": "x"}}]}, "list of text"),
    ({"widgets": [{"type": "next_meeting", "rules": {"colour": 1}}]}, "unknown setting"),
    ({"widgets": [{"type": "next_meeting", "rules": {"skip_prefixes": [" "]}}]}, "blank entry"),
    ({"widgets": [{"type": "next_meeting", "rules": {"skip_words": ["\ufe0f"]}}]}, "blank entry"),
    ({"widgets": [{"type": "next_meeting", "rules": {"from": "09:00", "to": "09:00"}}]}, "same time"),
    ({"widgets": [{"type": "next_meeting", "rules": {"min_minutes": 60, "max_minutes": 30}}]}, "longer than longest"),
    ({"widgets": [{"type": "next_meeting", "rules": {"lookahead_days": 1.9}}]}, "whole number"),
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
    assert state(make(BASE, events)) == ("next", "14:00", "Export")


def test_next_meeting_now_and_calls_only(make):
    events = [ev("Team sync", at(13, 30), 30), EXPORT]
    assert state(make(BASE, events)) == ("next", "13:30", None)
    assert state(make(BASE, events, now=at(13, 40))) == ("now", "13:30", None)
    calls = {"widgets": [{"type": "next_meeting", "show": "calls"}]}  # noqa
    assert state(make(calls, events, now=at(13, 40))) == ("next", "14:00", "Export")


def test_nothing_further_than_a_week(make):
    assert state(make(BASE, [ev("Far - Export", at(14) + datetime.timedelta(days=8))])) is None


def test_start_alert_window(make):
    assert state(make(BASE, [EXPORT], now=at(13, 59, 49)))[0] == "next"       # 11 s before: not yet
    for s in (-10, 0, 29, 31, 120):
        assert state(make(BASE, [EXPORT], now=at(14, 0, s)))[0] == "alert", s
    assert state(make(BASE, [EXPORT], now=at(14, 2, 1)))[0] == "now"


@pytest.mark.parametrize("s, burst", [(-5, False), (1, True), (28, True), (35, False), (100, False)])
def test_start_alert_cadence(make, s, burst):
    r = make(BASE, [EXPORT], now=at(14, 0, s))
    frames = []
    for dt in (0.01, 0.06, 0.51):
        make.set_now(at(14, 0, s + dt))
        frames.append(has(draw(r), DARK_RED))
    if burst:
        assert frames[0] != frames[1]                              # 20 Hz for the first 30 s after the start
    else:
        assert frames[0] == frames[1] != frames[2]                 # otherwise every 0.5 s


def test_suppressed_events_dont_alert(make):
    r = make(BASE, [EXPORT], now=at(14, 0, 5),
             calendar={"event_processing": {"suppress_alerts_containing": ["Acme"]}})
    assert state(r)[0] == "now"


def test_start_alert_fills_the_free_room(make):
    red = cols(draw(make(BASE, [EXPORT], now=at(14, 0, 40))), BORDER_RED)
    assert red[0] == 0 and red[-1] == W - 1


def test_start_alert_covers_the_tray_too(make):
    strip = draw(make(BASE, [WED_EXPORT], now=WED.replace(hour=14, second=40)))
    red = cols(strip, BORDER_RED)
    assert red[0] == 0 and red[-1] == W - 1 and not has(strip, GARBAGE_BROWN)


def _alert_span(make, events, t):
    strip = draw(make(BASE, events, now=t))
    red = cols(strip, BORDER_RED)
    return (int(red[0]), int(red[-1])) if len(red) else None


def test_start_alert_grows_out_of_the_widget_and_shrinks_back(make):
    """10 s before the start the alert grows from the widget's own box to the whole bar, and in the last 0.7 s of
    the window (120 s after) it shrinks back into the widget (by then showing NOW)."""
    first = _alert_span(make, [WED_EXPORT], WED.replace(hour=13, minute=59, second=50))
    mid = _alert_span(make, [WED_EXPORT], WED.replace(hour=13, minute=59, second=50) + datetime.timedelta(seconds=0.35))
    full = _alert_span(make, [WED_EXPORT], WED.replace(hour=13, minute=59, second=51))
    assert first == (0, 72)                                         # starts as the widget's own 73-px box
    assert first[1] < mid[1] < W - 1                                # growing
    assert full == (0, W - 1)
    end = WED.replace(hour=14, minute=2)
    assert _alert_span(make, [WED_EXPORT], end - datetime.timedelta(seconds=1)) == (0, W - 1)
    late = _alert_span(make, [WED_EXPORT], end - datetime.timedelta(seconds=0.3))
    assert late[1] < W - 1                                          # shrinking back
    strip = draw(make(BASE, [WED_EXPORT], now=end + datetime.timedelta(seconds=1)))
    assert not has(strip, BORDER_RED) and has(strip, GARBAGE_BROWN)


def _span_at(make, r, t):
    make.set_now(t)
    red = cols(draw(r), BORDER_RED)
    return (int(red[0]), int(red[-1])) if len(red) else None


def test_takeover_starts_and_ends_on_the_frame(make):
    """One renderer drawn frame after frame: the state cache never delays the alert's start or keeps it after."""
    open_ = WED.replace(hour=13, minute=59, second=50)
    end = WED.replace(hour=14, minute=2)
    r = make(BASE, [WED_EXPORT], now=open_ - datetime.timedelta(seconds=0.05))
    assert _span_at(make, r, open_ - datetime.timedelta(seconds=0.05)) is None
    assert _span_at(make, r, open_ + datetime.timedelta(seconds=0.01)) == (0, 72)
    _span_at(make, r, end - datetime.timedelta(seconds=0.05))
    assert _span_at(make, r, end + datetime.timedelta(seconds=0.02)) is None


def test_takeover_shrinks_into_the_widgets_last_box(make):
    """A 1-minute meeting with nothing after it: under the alert's end the widget has nothing to show, so the
    alert shrinks back to where the widget was rather than to the bar's left edge."""
    short = ev("Acme Law - Export", WED.replace(hour=14), 1)
    r = make(BASE, [short], now=WED.replace(hour=13, minute=59, second=51))
    _span_at(make, r, WED.replace(hour=13, minute=59, second=51))
    late = _span_at(make, r, WED.replace(hour=14, minute=2) - datetime.timedelta(seconds=0.1))
    assert late[0] == 0 and 60 < late[1] < 90


def test_back_to_back_alerts_stay_across_the_bar(make):
    """A started 1:55 ago, B starts in 5 s: the windows overlap, so the bar stays covered (no shrink and regrow)."""
    a = ev("Acme Law - Export", WED.replace(hour=13, minute=58), 2)
    b = ev("Beta Law - Export", WED.replace(hour=14), 30)
    for s in (54.8, 55.0, 55.4, 56.0):
        t = WED.replace(hour=13, minute=59) + datetime.timedelta(seconds=s)
        assert _alert_span(make, [a, b], t) == (0, W - 1), s


# --- layout --------------------------------------------------------------------
def test_idle_message_only_when_nothing_shows(make):
    assert lit(draw(make(BASE, [])))[0] == 2
    strip = draw(make(BASE, [EXPORT]))
    assert has(strip, EXPORT_BLUE) and not strip[:, 120:].any()


def test_empty_idle_message_leaves_the_bar_dark(make):
    assert lit(draw(make({**BASE, "idle": {"text": ""}}, []))) is None


def test_pickup_in_the_tray_sits_at_the_right(make):
    first, last = lit(draw(make(BASE, [], now=WED)))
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
    r = make(BASE, [WED_EXPORT], now=WED)
    full, narrow = draw(r), draw(r, 190)               # the labels (lowest priority) go tiny first
    assert len(cols(narrow, GARBAGE_BROWN)) < len(cols(full, GARBAGE_BROWN))
    assert len(cols(narrow, EXPORT_BLUE)) == len(cols(full, EXPORT_BLUE))
    narrower = draw(r, 170)                            # then EXP instead of EXPORT
    assert has(narrower, GARBAGE_BROWN) and len(cols(narrower, EXPORT_BLUE)) < len(cols(full, EXPORT_BLUE))
    tiny = draw(r, 100)                                # the labels don't fit even alone: left out
    assert has(tiny, EXPORT_BLUE) and not has(tiny, GARBAGE_BROWN)


def test_shared_slot_takes_turns(make):
    from display.modules import status
    r = make(BASE, [WED_EXPORT], now=WED)
    r.feed.refresh(WED.timestamp())
    items, slot, _filler, need = r.layout(ctx(WED), 150)
    assert len(slot) == 2 and need <= 150
    seen = set()
    for t in (0.1, r.dwell + 0.1):
        make.set_now(WED + datetime.timedelta(seconds=t))
        s = draw(r, 150)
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

# --- weather, sun, clocks ------------------------------------------------------
def weather(**cur):
    now = TUE.timestamp()
    c = {"temp_c": 7.6, "icon_code": 0, "is_night": False, "weather_text": "Sunny", **cur}
    return {"_fetched_utc": now - 600, "current": c, "daily": [{"hi": 8, "lo": 2}],
            "px": {"utc_offset_h": -7.0, "sunrise_min": 541, "sunset_min": 1034,
                   "hours": [{"t": now + 3600 * k, "code": 12 if k == 3 else 0, "pop": 70 if k == 3 else 0}
                             for k in range(1, 8)]}}


def widget(make, kind, data, now=TUE, **opts):
    from display.modules import status
    r = make({"widgets": [{"type": kind, **opts}]}, [], now=now)
    r.loader.data.update(data)
    return r, next(w for _, w in r.widgets)


def test_weather_text_and_forms(make):
    r, w = widget(make, "weather", {"weather": weather()})
    forms = w.forms(ctx(TUE))
    assert len(forms) == 2 and forms[0] > forms[1]
    hh = (TUE + datetime.timedelta(hours=3)).hour
    assert w.data["temp"] == "8" and w.data["l1"] == f"RAIN {hh % 12 or 12}{'AM' if hh < 12 else 'PM'}"
    assert w.data["l2"] == "H8 L2"
    assert lit(draw(r)) is not None
    r, w = widget(make, "weather", {"weather": weather()}, text="temp")
    assert len(w.forms(ctx(TUE))) == 1


def test_weather_hidden_when_stale_or_missing(make):
    old = weather()
    old["_fetched_utc"] -= 4 * 3600
    for data in ({"weather": old}, {}, {"weather": {"current": {}}}):
        r, w = widget(make, "weather", data)
        assert w.forms(ctx(TUE)) == []


def test_weather_icon_moves(make):
    from display.modules.status_widgets import anim_frames
    for kind, night in (("clear", False), ("clear", True), ("rain", False), ("snow", False), ("cloudy", False),
                        ("heavy", False), ("mix", False), ("thunder", False), ("flurries", False)):
        frames = anim_frames(kind, night)
        assert len(frames) >= 2
        assert any(not np.array_equal(frames[0][0], f[0]) for f in frames[1:]), kind
        if kind in ("rain", "snow", "heavy", "mix", "flurries"):            # a seamless loop: no frame repeats
            for i in range(len(frames)):
                assert not np.array_equal(frames[i][1], frames[(i + 1) % len(frames)][1]), (kind, i)


def test_mixed_rain_and_snow_both_fall():
    from display.modules import wx_icons
    from display.modules.status_widgets import anim_frames
    f0, f1 = anim_frames("mix", False)[:2]
    for colour in (wx_icons.RAIN, wx_icons.SNOW):
        sel = [(p == np.array(colour, np.uint8)).all(axis=2) & k for p, k in (f0, f1)]
        assert sel[0].any() and not np.array_equal(sel[0], sel[1]), colour


def test_cloud_drift_keeps_every_column():
    from display.modules.status_widgets import anim_frames
    frames = anim_frames("cloudy", False)
    assert len({int(k.sum()) for _, k in frames}) == 1


def test_rain_this_hour_counts(make):
    data = weather()
    now = TUE.timestamp()
    data["px"]["hours"] = [{"t": now - 1200, "code": 12, "pop": 80}]           # began 20 min ago
    r, w = widget(make, "weather", {"weather": data})
    w.forms(ctx(TUE))
    assert w.data["l1"].startswith("RAIN")


def test_no_icon_code_is_a_cloud(make):
    r, w = widget(make, "weather", {"weather": weather(icon_code=None)})
    w.forms(ctx(TUE))
    assert w.data["kind"] == "cloudy"


def test_sun_hidden_when_the_weather_is_stale(make):
    old = weather()
    old["_fetched_utc"] -= 4 * 3600
    r, w = widget(make, "sun", {"weather": old})
    assert w.forms(ctx(TUE)) == []


@pytest.mark.parametrize("minute, which, time_", [(13 * 60, "SET", "17:14"), (18 * 60, "RISE", "09:01"),
                                                  (8 * 60, "RISE", "09:01")])
def test_sun_next_rise_or_set(make, minute, which, time_):
    now = datetime.datetime(2026, 12, 15, minute // 60, minute % 60, tzinfo=datetime.timezone(datetime.timedelta(hours=-7)))
    data = weather()
    data["_fetched_utc"] = now.timestamp() - 600
    r, w = widget(make, "sun", {"weather": data}, now=now)
    w.forms(ctx(now))
    assert w.data == (which, time_)


def test_second_clock(make):
    r, w = widget(make, "clock", {}, zone="london")
    forms = w.forms(ctx(TUE))
    assert w.text == TUE.astimezone(datetime.timezone.utc).strftime("%H:%M") and len(forms) == 1


@pytest.mark.parametrize("ny, expect", [
    ((2026, 12, 15, 10, 0), (True, "BELL 6:00")),
    ((2026, 12, 15, 9, 0), (False, "OPENS 0:30")),
    ((2026, 12, 15, 17, 0), (False, "OPENS WED")),        # more than 12 h away: the day
    ((2026, 12, 18, 17, 0), None),                        # Friday evening: Monday
])
def test_market_clock(make, ny, expect):
    from zoneinfo import ZoneInfo
    now = datetime.datetime(*ny, tzinfo=ZoneInfo("America/New_York"))
    r, w = widget(make, "market", {}, now=now)
    w.forms(ctx(now))
    if expect is None:
        assert w.data == (False, "OPENS MON")
    else:
        assert w.data == expect


def test_market_hidden_at_weekends_unless_asked(make):
    from zoneinfo import ZoneInfo
    sat = datetime.datetime(2026, 12, 19, 12, tzinfo=ZoneInfo("America/New_York"))
    r, w = widget(make, "market", {}, now=sat)
    assert w.forms(ctx(sat)) == []
    r, w = widget(make, "market", {}, now=sat, weekends="show")
    w.forms(ctx(sat))
    assert w.data == (False, "OPENS MON")


def test_the_default_bar_fits_with_everything_on(make):
    """The defaults on a garbage day with a call coming, weather and the sun: all of it on the bar at once."""
    r = make(None, [WED_EXPORT], now=WED)
    r.loader.data["weather"] = weather()
    r.loader.data["weather"]["_fetched_utc"] = WED.timestamp()
    c = ctx(WED)
    r.feed.refresh(c.now)
    items, slot, filler, need = r.layout(c, W)
    assert need <= W and len(items) == 5


def test_room_freed_goes_back_to_full_forms(make):
    """A crowded garbage day: whatever ends up shown is as full as the room allows, highest priority first."""
    r = make(None, [WED_EXPORT], now=WED)
    r.loader.data["weather"] = weather()
    r.loader.data["weather"]["_fetched_utc"] = WED.timestamp()
    c = ctx(WED)
    r.feed.refresh(c.now)
    items, slot, _f, need = r.layout(c, W)
    for it in items:
        if it["form"] > 0:                              # it couldn't be any wider
            it["form"] -= 1
            assert r.layout.__self__ is r and _need(items, slot) > W
            it["form"] += 1


def _need(items, slot):
    SEP = 7                                  # the default gap: 3 + line + 3
    shown = [it for it in items if it not in slot]
    n = len(shown) + (1 if slot else 0)
    return sum(it["forms"][it["form"]] for it in shown) + SEP * (n - 1) + (max(it["forms"][it["form"]] for it in slot) if slot else 0)


# --- garbage evening before, alert icons, health ------------------------------
TUE_EVE = datetime.datetime(2026, 12, 15, 17, 30, tzinfo=TZ)        # the evening before a Wednesday pickup


def test_garbage_shows_tomorrow_from_the_evening_before(make):
    sec = {"widgets": [{"type": "pickup"}]}
    r, w = make(sec, [], now=TUE_EVE), None
    w = r.widgets[0][1]
    assert w.forms(ctx(TUE_EVE)) and w._tmrw
    assert has(draw(r), GARBAGE_BROWN)
    afternoon = TUE_EVE.replace(hour=16)
    r = make(sec, [], now=afternoon)
    assert r.widgets[0][1].forms(ctx(afternoon)) == []
    r = make({"widgets": [{"type": "pickup", "evening": "off"}]}, [], now=TUE_EVE)
    assert r.widgets[0][1].forms(ctx(TUE_EVE)) == []


def test_garbage_bin_icons(make):
    r = make({"widgets": [{"type": "pickup", "style": "icons"}]}, [], now=WED)
    w = r.widgets[0][1]
    assert w.forms(ctx(WED)) == [9 + 11 + 9 + 2 * 2]       # garbage cart, Blue Box, Green Cart
    strip = draw(r)
    assert not has(strip, GARBAGE_BROWN)
    for rgb in ((0x9a, 0x9e, 0xa3), (0x28, 0x78, 0xf0), (0x28, 0xb4, 0x50)):
        assert has(strip, rgb)
    r = make({"widgets": [{"type": "pickup", "style": "icons", "colors": {"recycle_icon": "#ff0000"}}]}, [], now=WED)
    assert has(draw(r), (255, 0, 0))                          # the colour setting still recolours a bin
    r = make({"widgets": [{"type": "pickup", "style": "icons"}],
              "pickup_schedule": {"2026-12-16": ["GARBAGE", "BULKY"]}}, [], now=WED)
    assert r.widgets[0][1].forms(ctx(WED)) == [9]           # a bin with no art takes no room


class FakeScreen:
    def __init__(self, live):
        class S:
            def __init__(self, on):
                self.on = on

            def active(self, phase=None):
                return self.on
        self.bc = {k: S(k in live) for k in ("naad", "roads", "quakes", "tsunami", "wildfire")}
        self.weather_alerts = S("weather" in live)


def test_alert_icons_only_when_active(make):
    sec = {"widgets": [{"type": "alert_icons"}]}
    r = make(sec, [])
    w = r.widgets[0][1]
    assert w.forms(ctx(TUE)) == []                      # no screen yet (tests, or before the display is built)
    r.screen = FakeScreen({"wildfire", "quakes"})
    w._at = -10
    assert w.forms(ctx(TUE)) == [9 + 3 + 9]
    assert has(draw(r), (255, 100, 0))                  # the flame
    r = make({"widgets": [{"type": "alert_icons", "show": "always"}]}, [])
    r.screen = FakeScreen(set())
    assert r.widgets[0][1].forms(ctx(TUE)) == [6 * 9 + 5 * 3]
    assert has(draw(r), (45, 45, 45)) and not has(draw(r), (255, 100, 0))


def test_alert_icons_survive_a_failing_screen(make):
    r = make({"widgets": [{"type": "alert_icons"}]}, [])

    class Bad:
        bc = {"wildfire": None}

        @property
        def weather_alerts(self):
            raise RuntimeError("x")
    r.screen = Bad()
    assert r.widgets[0][1].forms(ctx(TUE)) == []


def test_health_quiet_when_fine_and_says_what_is_wrong(make, monkeypatch):
    from display import pihealth
    monkeypatch.setattr(pihealth, "snapshot", lambda: {"temp_c": 50, "undervoltage_now": False})
    now = TUE.timestamp()
    r = make({"widgets": [{"type": "health"}]}, [])
    r.loader.mtimes = {"calendar": now - 30, "weather": now - 600}
    w = r.widgets[0][1]
    assert w.forms(ctx(TUE)) == []
    r.loader.mtimes = {"calendar": now - 30, "weather": now - 3 * 3600}
    w._at = -100
    assert w.forms(ctx(TUE)) and w.problems[0][0] == "WX 3H"
    r.loader.mtimes = {"calendar": now - 14 * 60, "weather": now - 3 * 3600}
    w._at = -100
    w.forms(ctx(TUE))
    assert [t for t, _ in w.problems] == ["SYNC 14M"]   # the weather is only late because nothing is arriving
    monkeypatch.setattr(pihealth, "snapshot", lambda: {"temp_c": 79.4, "undervoltage_now": True})
    r.loader.mtimes = {"calendar": now - 30}
    w._at = -100
    w.forms(ctx(TUE))
    assert [t for t, _ in w.problems] == ["PWR", "HOT 79"]
    assert lit(draw(r)) is not None


def test_health_always_shows_ok(make, monkeypatch):
    from display import pihealth
    monkeypatch.setattr(pihealth, "snapshot", lambda: {})
    r = make({"widgets": [{"type": "health", "show": "always"}]}, [])
    assert r.widgets[0][1].forms(ctx(TUE))
    assert has(draw(r), (0, 170, 60))


# --- idle looks ----------------------------------------------------------------
def test_idle_look_settings_and_checks():
    assert sb.settings(None)["idle"] == {"look": "message", "text": "System Online"}
    assert sb.settings({"idle": {"look": "stars"}})["idle"] == {"look": "stars", "text": "System Online"}
    assert sb.settings({"idle": {"look": "disco"}})["idle"]["look"] == "message"
    assert sb.settings({"default_message": "Hi"})["idle"] == {"look": "message", "text": "Hi"}
    assert any("look" in p for p in sb.problems({"idle": {"look": "disco"}}))
    assert not sb.problems({"idle": {"look": "blank", "text": ""}})


def test_idle_stars_and_cat(make):
    sec = {"widgets": [], "idle": {"look": "stars"}}
    r = make(sec, [])
    a = draw(r)
    assert has(a, (210, 140, 70))                                # the cat
    make.set_now(TUE + datetime.timedelta(seconds=10))
    b = draw(r)
    assert cols(a, (210, 140, 70)).min() != cols(b, (210, 140, 70)).min()      # it walked
    assert not has(a, (255, 255, 255))                          # no message


def test_idle_cat_walks_both_ways_and_sits():
    from display.modules.status_widgets import IdleStars
    st = IdleStars()
    run = (278 - 12) / st.WALK_PX_S
    seen = {st.cat_at(t, 278)[1:3] for t in np.arange(0, 2 * (run + st.SIT_SEC), 0.5)}
    assert seen == {(True, False), (True, True), (False, False), (False, True)}
    assert all(0 <= st.cat_at(t, 278)[0] <= 278 - 12 for t in np.arange(0, 200, 0.37))


def test_idle_blank_is_dark(make):
    assert lit(draw(make({"widgets": [], "idle": {"look": "blank", "text": "System Online"}}, []))) is None


# --- PR 170 review fixes -------------------------------------------------------
def test_health_keeps_a_recent_power_sag(make, monkeypatch):
    from display import pihealth
    now = TUE.timestamp()
    monkeypatch.setattr(pihealth, "snapshot", lambda: {"undervoltage_now": False, "undervoltage_last": now - 120})
    r = make({"widgets": [{"type": "health"}]}, [])
    r.loader.mtimes = {"calendar": now - 30}
    w = r.widgets[0][1]
    w.forms(ctx(TUE))
    assert [t for t, _ in w.problems] == ["PWR"]
    monkeypatch.setattr(pihealth, "snapshot", lambda: {"undervoltage_now": False, "undervoltage_last": now - 3600})
    w._at = -100
    assert w.forms(ctx(TUE)) == []


def test_health_says_when_nothing_ever_arrived(make, monkeypatch):
    from display import pihealth
    monkeypatch.setattr(pihealth, "snapshot", lambda: {})
    r = make({"widgets": [{"type": "health"}]}, [])
    r.loader.mtimes = {}
    w = r.widgets[0][1]
    w.born = TUE.timestamp() - 60
    assert w.forms(ctx(TUE)) == []                       # just started: give the hub a moment
    w.born, w._at = TUE.timestamp() - 600, -100
    w.forms(ctx(TUE))
    assert [t for t, _ in w.problems] == ["NO DATA"]


@pytest.mark.parametrize("width", [8, 20, 60, 278])
def test_idle_stars_stay_on_the_bar(make, width):
    r = make({"widgets": [], "idle": {"look": "stars"}}, [])
    c = Canvas(448, 192)
    for s in (0, 3.3, 40, 77):
        make.set_now(TUE + datetime.timedelta(seconds=s))
        r.render(c, X, Y, width, H)
    outside = c.buf.copy()
    outside[Y:Y + H, X:X + width] = 0
    assert not outside.any()


# --- Next meeting rules (common/meetings.py) -----------------------------------
def nm(rules=None, **spec):
    return {"widgets": [{"type": "next_meeting", **({"rules": rules} if rules is not None else {}), **spec}]}


def judged(e, **rules):
    r = meetings.rules({"rules": rules})
    return meetings.judge(e, r, meetings.Context({"event_processing": {}}))


def test_old_calls_only_setting_still_works(make):
    events = [ev("Team sync", at(13, 30), 30), EXPORT]
    assert state(make(nm(show="calls"), events)) == ("next", "14:00", "Export")


@pytest.mark.parametrize("event, rules, reason", [
    (ev("Acme Law - Export", at(14)), {"include": ["Consult", "Review", "meetings"]}, "Export calls not counted"),
    (ev("Team sync", at(14)), {"include": ["Export"]}, "meetings not counted"),
    (ev("Acme Law - Export", at(14), _source_calendar="work"), {"skip_calendars": ["work"]}, "calendar skipped"),
    (ev("Lunch with Bo", at(14)), {"skip_words": ["lunch"]}, "title has 'lunch'"),
    (ev("Team sync", at(14)), {"only_words": ["export", "review"]}, "none of the words"),
    (ev("Team sync", at(14), attendees=[{"self": True, "responseStatus": "needsAction"}]), {"tentative": "skip"},
     "not accepted"),
    (ev("Hold", at(14), transparency="transparent"), {}, "marked free"),
    (ev("Team sync", at(14)), {"video_only": True}, "no video link"),
    (ev("Quick", at(14), 10), {"min_minutes": 15}, "shorter than 15"),
    (ev("Day block", at(9), 300), {"max_minutes": 240}, "longer than 240"),
    (ev("Late", at(19)), {"to": "18:00"}, "outside the hours"),
    (ev("Early", at(7)), {"from": "08:00"}, "outside the hours"),
    (ev("Acme Law - Export", at(14), _status_overlay={"name": "Postponed"}), {}, "marked Postponed"),
    (ev("Prep thing", at(14)), {"skip_prefixes": ["Prep"]}, "starts with Prep"),
])
def test_rules_say_why_an_event_doesnt_count(event, rules, reason):
    j = judged(event, **rules)
    assert not j[4] and reason in j[5]


def test_rules_count_what_they_should():
    assert judged(ev("Team sync", at(14), transparency="transparent"), free="count")[4]
    assert judged(ev("Acme Law - Export", at(14), _status_overlay={"name": "Postponed"}), markers=[])[4]
    assert judged(ev("Team sync", at(14), conferenceData={"x": 1}), video_only=True)[4]
    assert judged(ev("Team sync", at(14), attendees=[{"self": True, "responseStatus": "tentative"}]))[4]
    assert judged(ev("Late", at(17, 59)), to="18:00")[4]


def test_other_call_types_follow_their_switch():
    ctx = meetings.Context({"event_processing": {"client_call_title_suffixes": [" - Export", " - Intake"]}})
    e = ev("Acme Law - Intake", at(14))
    assert meetings.judge(e, meetings.rules({}), ctx)[4]
    r = meetings.rules({"rules": {"include": ["Export", "meetings"]}})
    assert meetings.judge(e, r, ctx)[5] == "Intake calls not counted"


def test_switch_to_the_next_one_part_way_through(make):
    events = [ev("Acme Law - Export", at(13), 60), ev("Beta Co - Review", at(15))]
    assert state(make(nm({"switch_after_min": 10}), events, now=at(13, 5))) == ("now", "13:00", "Export")
    assert state(make(nm({"switch_after_min": 10}), events, now=at(13, 15))) == ("next", "15:00", "Review")


def test_lookahead_days(make):
    far = ev("Acme Law - Export", at(14) + datetime.timedelta(days=3))
    assert state(make(nm({"lookahead_days": 2}), [far])) is None
    assert state(make(nm({"lookahead_days": 4}), [far])) is not None


def test_alert_settings(make):
    assert state(make(nm({"alert": {"on": False}}), [EXPORT], now=at(14, 0, 5)))[0] == "now"
    assert state(make(nm({"alert": {"before_s": 60}}), [EXPORT], now=at(13, 59, 10)))[0] == "alert"
    assert state(make(nm({"alert": {"after_s": 30}}), [EXPORT], now=at(14, 0, 40)))[0] == "now"


@pytest.mark.parametrize("weekday, when, day", [
    ("always", at(14), "TUE"), ("not_today", at(14), ""), ("relative", at(14), "TODAY"),
    ("relative", at(14) + datetime.timedelta(days=1), "TMRW"), ("relative", at(14) + datetime.timedelta(days=2), "THU"),
    ("not_today", at(14) + datetime.timedelta(days=1), "WED"),
])
def test_weekday_label(make, weekday, when, day):
    r = make(nm({"weekday": weekday}), [ev("Acme Law - Export", when)])
    from display.modules.status_widgets import NextMeetingWidget
    w = next(w for _, w in r.widgets if isinstance(w, NextMeetingWidget))
    assert w._when(when.timestamp(), TUE.timestamp())[0] == day
    assert lit(draw(r)) is not None


# --- hub: the panel's endpoints -----------------------------------------------
@pytest.fixture
def hub(monkeypatch, tmp_path):
    import json as _json
    from hub import app, paths
    now = datetime.datetime.now().astimezone().replace(microsecond=0)
    soon = now + datetime.timedelta(hours=1)
    events = [ev("Acme Law - Export", soon, 30, _source_calendar="work"),
              ev("⚙️ Process (S): Acme Law", soon - datetime.timedelta(minutes=20), 15, _source_calendar="work"),
              ev("Team sync", soon + datetime.timedelta(hours=1), 30, _source_calendar="home")]
    (tmp_path / "calendar.json").write_text(_json.dumps(events), encoding="utf-8")
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    cfg = {"fonts": FONTS, "colors": COLORS, "modules": {"calendar": {"event_processing": {}, "calendars": ["work"]}}}
    monkeypatch.setattr(app.config, "load", lambda: cfg)
    return app, soon


def test_meta_lists_calendars_and_markers(hub):
    app, _ = hub
    m = app.status_bar_meta()
    assert m["calendars"] == ["work", "home"] and "Postponed" in m["markers"]
    assert m["rules_defaults"]["alert"]["before_s"] == 10


def test_meetings_endpoint_says_what_counts(hub):
    app, soon = hub
    d = app.status_bar_meetings({"rules": {}})
    rows = [(r["title"], r["counts"], r["reason"]) for r in d["events"]]
    assert rows[0][1] is False and "starts with" in rows[0][2]
    assert rows[1] == ("Acme Law - Export", True, "")
    assert d["picked"]["start"] == soon.timestamp() and d["picked"]["mode"] == "next"
    d = app.status_bar_meetings({"rules": {"skip_calendars": ["work"]}})
    assert d["picked"]["kind"] is None                                  # only the home meeting is left
    with pytest.raises(Exception):
        app.status_bar_meetings({"rules": {"free": "maybe"}})


def test_preview_draws_the_unsaved_section(hub):
    app, soon = hub
    import io as _io
    from PIL import Image
    r = app.status_bar_preview({"section": {"widgets": [{"type": "next_meeting"}]}, "scale": 1, "width": 200})
    img = np.array(Image.open(_io.BytesIO(r.body)).convert("RGB"))
    assert img.shape == (16, 200, 3) and has(img, EXPORT_BLUE)
    r = app.status_bar_preview({"section": {"widgets": [{"type": "next_meeting"}]}, "scale": 1, "width": 200,
                                "time": soon.timestamp() - 3})
    img = np.array(Image.open(_io.BytesIO(r.body)).convert("RGB"))
    assert has(img, BORDER_RED)                                        # the start alert at that moment


def test_overnight_hours():
    assert judged(ev("Late", at(19)), **{"from": "18:00", "to": "08:00"})[4]
    assert judged(ev("Early", at(7)), **{"from": "18:00", "to": "08:00"})[4]
    assert "outside" in judged(ev("Noon", at(12)), **{"from": "18:00", "to": "08:00"})[5]


def test_blank_entries_never_match_everything():
    r = meetings.rules({"rules": {"skip_prefixes": [" ", "\ufe0f"], "skip_words": [" "], "only_words": [" "]}})
    assert r["skip_prefixes"] == [] and r["skip_words"] == [] and r["only_words"] == []
    assert judged(ev("Team sync", at(14)), skip_words=[" "])[4]


def test_preview_refuses_bad_numbers(hub):
    app, _ = hub
    from fastapi import HTTPException
    for bad in ({"width": "x"}, {"time": "nan"}, {"time": 1e20}, {"scale": "big"}):
        with pytest.raises(HTTPException) as e:
            app.status_bar_preview({"section": {}, **bad})
        assert e.value.status_code == 400


def test_only_one_row_is_marked_shown(hub, monkeypatch, tmp_path):
    import json as _json
    app, soon = hub
    two = [ev("Acme Law - Export", soon, 30), ev("Beta Co - Export", soon, 30)]
    (tmp_path / "calendar.json").write_text(_json.dumps(two), encoding="utf-8")
    d = app.status_bar_meetings({"rules": {}})
    assert d["picked"]["row"] == 0


# --- the look: fonts, colours, spacing -----------------------------------------
ALL = [{"type": t, "on": True} for t in sb.WIDGET_TYPES]


def test_default_fonts_are_centred_on_the_clock(make):
    fs = make(BASE).fs
    assert (fs.base, fs.tbase, fs.chip_top, fs.chip_h, fs.schip_top, fs.schip_h) == (10, 10, 1, 12, 3, 9)
    assert (fs.l1, fs.l2, fs.deg_top, fs.two_lines) == (6, 13, 4, True)


def test_colours_and_background(make):
    ws = [{"type": "next_meeting", "colors": {"export": "#ff00ff"}}, {"type": "clock"}]
    sec = {"widgets": ws, "style": {"background": "#102030", "separator": "#00ff00"}}
    s = draw(make(sec, [EXPORT]))
    assert has(s, (255, 0, 255)) and not has(s, EXPORT_BLUE)
    assert has(s, (16, 32, 48)) and has(s, (0, 255, 0))
    s = draw(make({"widgets": ws, "style": {"separators": False}}, [EXPORT]))
    assert not has(s, (45, 45, 45))
    assert has(draw(make({"widgets": ws}, [EXPORT])), (45, 45, 45))


def test_gap_changes_the_spacing(make):
    ws = [{"type": "next_meeting"}, {"type": "clock"}]
    a = make({"widgets": ws, "style": {"gap": 1}}, [EXPORT])
    b = make({"widgets": ws}, [EXPORT])
    assert a.sep == 3 and b.sep == 7
    for r in (a, b):
        r.feed.refresh(TUE.timestamp())
    assert a.layout(ctx(TUE), W)[3] == b.layout(ctx(TUE), W)[3] - 4


def _laid_out(make, ws, style=None):
    r = make({"widgets": ws, **({"style": style} if style else {})}, [EXPORT])
    r.feed.refresh(TUE.timestamp())
    return r, r.layout(ctx(TUE), W)[3]


def test_gap_after_one_widget(make):
    base = [{"type": "next_meeting"}, {"type": "clock"}, {"type": "sun"}]
    _, used = _laid_out(make, base)
    _, wider = _laid_out(make, [{"type": "next_meeting", "gap_after": 6}, *base[1:]])
    _, none = _laid_out(make, [{"type": "next_meeting", "gap_after": 0}, *base[1:]])
    assert wider == used + 2 * (6 - 3) and none == used - 2 * 3     # only that one boundary changes


def test_line_after_one_widget(make):
    ws = [{"type": "next_meeting"}, {"type": "clock"}]
    s = draw(make({"widgets": [{**ws[0], "line_after": False}, ws[1]]}, [EXPORT]))
    assert not has(s, (45, 45, 45))                                      # this widget's line off
    s = draw(make({"widgets": [{**ws[0], "line_after": True}, ws[1]], "style": {"separators": False}}, [EXPORT]))
    assert has(s, (45, 45, 45))                                          # on, with the bar's lines off


def test_line_sits_in_the_widgets_own_gap(make):
    ws = [{"type": "next_meeting", "gap_after": 5}, {"type": "clock"}]
    r = make({"widgets": ws}, [EXPORT])
    s = draw(r)
    nm_w = r.layout(ctx(TUE), W)[0][0]["forms"][0]
    assert cols(s, (45, 45, 45)) == [nm_w + 5]


def test_tray_spacing_uses_the_left_widget(make):
    ws = [{"type": "next_meeting", "place": "tray", "gap_after": 6}, {"type": "clock", "place": "tray"}]
    r = make({"widgets": ws}, [EXPORT])
    s = draw(r)
    items = r.layout(ctx(TUE), W)[0]
    clock = next(it for it in items if it["w"].__class__.__name__ == "ClockWidget")
    assert cols(s, (45, 45, 45)) == [W - clock["forms"][clock["form"]] - 6 - 1]


@pytest.mark.parametrize("w, msg", [
    ({"type": "sun", "gap_after": 9}, "space after"), ({"type": "sun", "gap_after": True}, "space after"),
    ({"type": "sun", "line_after": "yes"}, "line after"),
])
def test_after_problems(w, msg):
    assert any(msg in p for p in sb.problems({"widgets": [w]}))
    assert not sb.problems({"widgets": [{"type": "sun", "gap_after": 0, "line_after": False}]})


def test_a_missing_font_falls_back(make):
    r = make({"widgets": [{"type": "next_meeting", "font": "nope/none.bdf"}], "style": {"small_font": "x.bdf"}}, [EXPORT])
    assert r.widgets[0][1].fs.main is r.font and r.tiny is not None
    assert lit(draw(r)) is not None


# fonts of each shape the bar can get: (path, height) from 5 to 14 px, baselines 5 to 11
SHAPES = [("5x7.bdf", 7), ("tom-thumb.bdf", 6), ("alert/spleen-5x8.bdf", 8), ("alert/6x12.bdf", 12),
          ("alert/7x13B.bdf", 13), ("alert/Tamzen7x14r.bdf", 14), ("candidates/micro.bdf", 5),
          ("alert/cherry-11-r.bdf", 11), ("alert/profont11.bdf", 10), ("alert/font_tiny5.bdf", 7),
          ("candidates/retro-pixel-petty-5h.bdf", 9)]


@pytest.mark.parametrize("rel, h", SHAPES)
def test_fonts_of_every_shape_draw(make, rel, h):
    """As the main font (and the small one when it's short enough), with every widget on and the start alert."""
    style = {"font": rel, **({"small_font": rel} if h <= 7 else {})}
    for now in (WED, WED.replace(hour=13, minute=59, second=55)):
        r = make({"widgets": ALL, "style": style}, [WED_EXPORT], now=now)
        r.loader.data.update(weather())
        r._failed = lambda w: pytest.fail(f"{type(w).__name__} failed with {rel}")
        assert lit(draw(r)) is not None
        fs = r.fs
        assert fs.main.height == h and 0 <= fs.chip_top and fs.chip_top + fs.chip_h <= 14 and fs.base <= 14


@pytest.mark.parametrize("section, msg", [
    ({"style": {"text": "red"}}, "colour like"),
    ({"style": {"gap": 30}}, "gap must be from 0 to 8"),
    ({"style": {"font": "../secret.bdf"}}, "bdf path"),
    ({"style": {"wobble": 1}}, "unknown setting"),
    ({"widgets": [{"type": "sun", "colors": {"sunset": "#12"}}]}, "colour sunset"),
    ({"widgets": [{"type": "sun", "colors": {"moon": "#123456"}}]}, "unknown colour"),
    ({"widgets": [{"type": "sun", "font": "a b.bdf"}]}, "font must be"),
])
def test_look_problems(section, msg):
    assert any(msg in p for p in sb.problems(section)), sb.problems(section)


def test_idle_message_keeps_the_wall_colour_after_a_save(make):
    """The panel saves the default style; the message stays in the wall's text colour (white) until one is chosen."""
    s = draw(make({"widgets": [], "style": dict(sb.STYLE_DEFAULTS)}))
    assert has(s, (255, 255, 255)) and not has(s, (235, 235, 235))
    s = draw(make({"widgets": [], "style": {"text": "#00ff00"}}))
    assert has(s, (0, 255, 0))


@pytest.mark.parametrize("rel, h", SHAPES)
def test_idle_message_stays_in_the_strip(make, rel, h):
    s = draw(make({"widgets": [], "style": {"font": rel}, "idle": {"text": "Sys gjpqy"}}))
    rows = np.flatnonzero(s.any(axis=(1, 2)))
    assert len(rows) and rows[0] >= 0 and rows[-1] <= 13


def test_bad_widget_fonts_dont_take_the_bar_down(make):
    r = make({"widgets": [{"type": "next_meeting", "font": ["x"], "small_font": "../../etc/passwd"}]}, [EXPORT])
    assert r.widgets[0][1].fs is r.fs and lit(draw(r)) is not None


# --- Next meeting kinds: labels, icons, colours ----------------------------------
from common import meeting_kinds as mk  # noqa: E402
from common.meeting_icons import ICONS  # noqa: E402


def test_icons_are_rectangular_and_fit_a_chip():
    for name, rows in ICONS.items():
        assert len(rows) <= 8 and len({len(r) for r in rows}) == 1 and len(rows[0]) <= 9, name
        assert set("".join(rows)) <= {"#", "."}, name


def kinds_section(kinds, **extra):
    return {"widgets": [{"type": "next_meeting", "kinds": kinds, **extra}]}


def test_own_kinds_match_title_words(make):
    ks = [{"id": "k1", "name": "Standup", "words": ["standup"], "label": "SU", "color": "#6a3d9a"}]
    s = draw(make(kinds_section(ks), [ev("Team standup", at(14))]))
    assert has(s, (106, 61, 154)) and not has(s, (70, 70, 70))
    s = draw(make(kinds_section(ks), [EXPORT]))
    assert has(s, EXPORT_BLUE)


def test_labels_drop_to_icon_then_short(make):
    from display.modules.status_widgets import NextMeetingWidget
    r = make(kinds_section([{"id": "Export", "icon": "export"}]), [EXPORT])
    w = next(x for _, x in r.widgets if isinstance(x, NextMeetingWidget))
    vs = w._variants(("Export", "Export"))
    assert [(v[1], v[2]) for v in vs] == [("export", "EXPORT"), ("export", "EXP"), ("export", "")]
    assert vs[0][3] > vs[1][3] > vs[2][3]
    r.feed.refresh(TUE.timestamp())
    assert len(w.forms(ctx(TUE))) == 3


@pytest.mark.parametrize("form, icon, want", [
    ("full", "export", [("", "EXPORT"), ("", "EXP"), ("export", "")]),
    ("short", "export", [("", "EXP"), ("export", "")]),
    ("icon", "export", [("export", "")]),
    ("icon", "", [("", "EXP")]),                         # no icon on the kind: the short text
    ("full", "", [("", "EXPORT"), ("", "EXP")]),
    ("icon_full", "export", [("export", "EXPORT"), ("export", "EXP"), ("export", "")]),
    ("icon_full", "", [("", "EXPORT"), ("", "EXP")]),     # no icon on the kind: just the label
])
def test_label_setting_picks_the_form(make, form, icon, want):
    from display.modules.status_widgets import NextMeetingWidget
    r = make(kinds_section([{"id": "Export", "icon": icon}], rules={"label": form}), [EXPORT])
    w = next(x for _, x in r.widgets if isinstance(x, NextMeetingWidget))
    assert [(v[1], v[2]) for v in w._variants(("Export", "Export"))] == want


def test_label_setting_is_checked():
    assert meetings.rules({"rules": {"label": "huge"}})["label"] == "auto"
    assert meetings.problems({"label": "huge"}) and not meetings.problems({"label": "icon"})


def test_icon_only_plain_and_swatch(make):
    from display.modules.status_widgets import NextMeetingWidget
    r = make(kinds_section([{"id": "Export", "icon": "export", "label": "", "short": "", "look": "plain", "color": "#00ff00"},
                            {"id": "meeting", "label": "", "short": ""}]), [EXPORT])
    s = draw(r)
    assert has(s, (0, 255, 0)) and not has(s, EXPORT_BLUE)        # plain: the icon in the kind's colour, no box
    w = next(x for _, x in r.widgets if isinstance(x, NextMeetingWidget))
    assert w._variants(("meeting", None))[0][3] == 6                # nothing set: a small swatch


def test_old_chip_colours_still_apply():
    ks = mk.kinds({"colors": {"export": "#123456"}})
    assert next(k for k in ks if k["id"] == "Export")["color"] == "#123456"
    assert not sb.problems({"widgets": [{"type": "next_meeting", "colors": {"export": "#123456"}}]})


def test_other_call_types_use_their_own_name():
    k = mk.classify("Acme - Intake", "Intake", mk.kinds({}))
    assert k["id"] == "other" and mk.texts(k, "Intake") == ("INTAKE", "INT")


@pytest.mark.parametrize("kinds, msg", [
    ("x", "must be a list"),
    ([{"id": "Party"}], "id must be"),
    ([{"id": ["x"]}], "id must be"),
    ([{"id": "Export", "icon": {"a": 1}}], "unknown icon"),
    ([{"id": "Export", "icon": "rocket"}], "unknown icon"),
    ([{"id": "Export", "label": "A" * 13}], "12 characters"),
    ([{"id": "Export", "look": "neon"}], "chip or plain"),
    ([{"id": "Export", "text": "white"}], "text must be a colour"),
    ([{"id": "Export"}, {"id": "Export"}], "listed twice"),
    ([{"id": "k1", "words": [" "]}], "no blanks"),
])
def test_kind_problems(kinds, msg):
    assert any(msg in p for p in sb.problems(kinds_section(kinds))), sb.problems(kinds_section(kinds))


def test_kinds_preview_and_coming_up_labels(hub):
    app, _ = hub
    import io as _io
    from PIL import Image
    ks = [{"id": "k1", "name": "Sync", "words": ["sync"], "icon": "people", "label": "", "short": ""}]
    r = app.status_bar_kinds_preview({"widget": {"kinds": ks}, "scale": 1})
    img = np.array(Image.open(_io.BytesIO(r.body)).convert("RGB"))
    assert img.shape[0] == 16 * 6
    d = app.status_bar_meetings({"rules": {}, "kinds": ks})
    ids = {e["title"]: e["shows_as"]["id"] for e in d["events"]}
    assert ids["Team sync"] == "k1" and ids["Acme Law - Export"] == "Export"


def test_odd_kinds_never_crash():
    ks = mk.kinds({"kinds": [{"id": ["x"]}, {"id": {"a": 1}}, {"id": "Export", "icon": ["x"]}, 5, {"id": "k1", "words": []}]})
    assert [k["id"] for k in ks][:2] == ["Export", "k1"] and ks[0]["icon"] == ""
    assert mk.classify("anything", None, ks)["id"] == "meeting"        # a kind with no words matches nothing


def test_kinds_preview_bad_input(hub):
    app, _ = hub
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        app.status_bar_kinds_preview({"widget": {}, "scale": "big"})
    assert e.value.status_code == 400
    assert app.status_bar_kinds_preview({"widget": {"on": False}, "scale": 1}).status_code == 200


# -- margins, padding, nudges and the gaps inside widgets -----------------------------------------------------------
def test_bar_margins_move_both_ends(make):
    ws = [{"type": "next_meeting"}, {"type": "pickup", "place": "tray"}]
    plain = lit(draw(make({"widgets": [ws[0]]}, [EXPORT])))
    edged = lit(draw(make({"widgets": [ws[0]], "style": {"edge_left": 5}}, [EXPORT])))
    assert edged[0] == plain[0] + 5
    r = make({"widgets": [{"type": "clock", "place": "tray"}], "style": {"edge_right": 7}})
    assert lit(draw(r))[1] <= W - 1 - 7


def test_line_inset(make):
    ws = [{"type": "next_meeting"}, {"type": "clock"}]
    s = draw(make({"widgets": ws, "style": {"line_inset": 0}}, [EXPORT]))
    x = cols(s, (45, 45, 45))[0]
    assert (s[:, x] == 45).all(axis=1).sum() == H
    s = draw(make({"widgets": ws}, [EXPORT]))
    assert (s[:, cols(s, (45, 45, 45))[0]] == 45).all(axis=1).sum() == H - 4


def test_padding_widens_a_widget_and_moves_its_drawing(make):
    base = [{"type": "next_meeting"}, {"type": "clock"}]
    _, used = _laid_out(make, base)
    _, padded = _laid_out(make, [{"type": "next_meeting", "pad_left": 4, "pad_right": 2}, base[1]])
    assert padded == used + 6
    a = lit(draw(make({"widgets": [base[0]]}, [EXPORT])))
    b = lit(draw(make({"widgets": [{"type": "next_meeting", "pad_left": 4}]}, [EXPORT])))
    assert b[0] == a[0] + 4


def test_nudges_move_what_a_widget_draws(make):
    a = draw(make({"widgets": [{"type": "next_meeting"}]}, [EXPORT]))
    r = draw(make({"widgets": [{"type": "next_meeting", "nudge_x": 2, "pad_left": 2}]}, [EXPORT]))
    d = draw(make({"widgets": [{"type": "next_meeting", "nudge_y": 1}]}, [EXPORT]))
    assert lit(r)[0] == lit(a)[0] + 4
    rows = lambda s: np.flatnonzero(s.any(axis=(1, 2)))
    assert rows(d)[0] == rows(a)[0] + 1 and rows(d)[-1] == min(H - 1, rows(a)[-1] + 1)


def test_inner_gaps_change_the_widths(make):
    _, used = _laid_out(make, [BESIDE])
    _, wider = _laid_out(make, [{**BESIDE, "spacing": {"label_gap": 7}}])
    assert wider == used + 4
    _, tight = _laid_out(make, [{**BESIDE, "spacing": {"day_time_extra": -2}}])
    assert tight == used - 2


def test_defaults_draw_the_bar_as_before(make):
    ws = [{"type": "next_meeting"}, {"type": "clock"}, {"type": "sun"}, {"type": "pickup", "place": "tray"}]
    spelled = {k: d for k, (d, *_r) in sb.SPACING["next_meeting"].items()}
    a = draw(make({"widgets": ws}, [EXPORT]))
    b = draw(make({"widgets": [{**ws[0], "spacing": spelled, "pad_left": 0, "nudge_y": 0}, *ws[1:]],
                   "style": {"edge_left": 0, "line_inset": 2}}, [EXPORT]))
    assert (a == b).all()


@pytest.mark.parametrize("w, msg", [
    ({"type": "sun", "pad_left": 30}, "padding left"), ({"type": "sun", "nudge_y": 1.5}, "nudge down"),
    ({"type": "sun", "spacing": {"icon_gap": 40}}, "Icon → RISE/SET"), ({"type": "sun", "spacing": {"wat": 1}}, "unknown spacing"),
    ({"type": "sun", "spacing": 3}, "spacing must be"),
])
def test_spacing_problems(w, msg):
    assert any(msg in p for p in sb.problems({"widgets": [w]})), sb.problems({"widgets": [w]})


def test_padding_stays_clear_even_when_a_widget_is_nudged_into_it(make):
    s = draw(make({"widgets": [{"type": "next_meeting", "pad_left": 4, "nudge_x": -4}]}, [EXPORT]))
    assert not s[:, :4].any()                                   # what was nudged into the padding is cut off
    plain = lit(draw(make({"widgets": [{"type": "next_meeting"}]}, [EXPORT])))
    assert lit(s)[0] == plain[0] + 4


def test_weather_degree_gap_adds_its_full_value():
    from display.modules.status_widgets import WeatherWidget
    class Bar:
        def fontset(self, spec): return None
        def colours(self, spec): return {}
    w0 = WeatherWidget(Bar(), {"type": "weather"})
    w2 = WeatherWidget(Bar(), {"type": "weather", "spacing": {"deg_gap": 2}})
    assert w0.sp["deg_gap"] == 0 and w2.sp["deg_gap"] == 2


# -- alignment on the wall, and moving any part -----------------------------------------------------------------------
def rows_of(strip, rgb):
    r = np.flatnonzero((strip == np.array(rgb, np.uint8)).all(axis=2).any(axis=1))
    return (int(r[0]), int(r[-1])) if len(r) else None


AUTO = {"type": "next_meeting", "rules": {"label": "auto", "day_place": "beside"}, "kinds": [{"id": "Export", "icon": "export"}]}


def test_text_chips_and_small_text_share_the_clocks_centre(make):
    # in the bar's 14 rows (wall rows 177-190): the clock's digits are on bar rows 2-11, centre 6.5
    s = draw(make({"widgets": [AUTO]}, [EXPORT]))
    assert rows_of(s, EXPORT_BLUE) == (1, 12)                 # the chip, 3 rows clear of the text each side
    assert rows_of(s, TUE_ORANGE) == (5, 9)                   # TUE, on the time's baseline
    t = s[:, lit(s)[1] - 20:]
    assert rows_of(t, (235, 235, 235)) == (5, 9)              # 14:00, in TUE's font
    s = draw(make({"widgets": [{"type": "pickup", "style": "labels"}]}, now=WED))
    assert rows_of(s, GARBAGE_BROWN) == (1, 12) and rows_of(s, (235, 235, 235)) == (4, 9)


NUDGED = [("next_meeting", AUTO, k, [EXPORT], TUE) for k in ("chip_y", "icon_y", "label_y", "day_y", "time_y")] + [
    ("pickup", {"type": "pickup", "style": s}, k, [], WED) for s, k in (("labels", "labels_y"), ("icons", "bins_y"))] + [
    ("clock", {"type": "clock"}, k, [], TUE) for k in ("label_y", "time_y")]


@pytest.mark.parametrize("t, w, key, events, now", NUDGED)
def test_each_part_can_be_nudged(make, t, w, key, events, now):
    assert key in sb.SPACING[t] and sb.SPACING[t][key][:3] == (0, -4, 4)
    plain = draw(make({"widgets": [w]}, events, now=now))
    for v in (1, -1):
        moved = draw(make({"widgets": [{**w, "spacing": {key: v}}]}, events, now=now))
        assert not (moved == plain).all(), (key, v)
        assert lit(moved) == lit(plain)                        # up and down only


def test_a_part_nudge_moves_only_that_part(make):
    plain = draw(make({"widgets": [AUTO]}, [EXPORT]))
    down = draw(make({"widgets": [{**AUTO, "spacing": {"label_y": 1}}]}, [EXPORT]))
    assert rows_of(down, EXPORT_BLUE) == rows_of(plain, EXPORT_BLUE)          # the chip stays
    assert rows_of(down, TUE_ORANGE) == rows_of(plain, TUE_ORANGE)  # and so does TUE
    chip = slice(*cols(plain, EXPORT_BLUE)[[0, -1]] + [0, 1])
    a, b = rows_of(plain[:, chip], (235, 235, 235)), rows_of(down[:, chip], (235, 235, 235))
    assert b[1] == a[1] + 1                                   # the label's bottom moved a row down


def test_every_part_nudge_is_checked():
    for t, parts in sb.NUDGES.items():
        for k in parts:
            assert sb.problems({"widgets": [{"type": t, "spacing": {k: 4}}]}) == []
            assert sb.problems({"widgets": [{"type": t, "spacing": {k: 5}}]})
            assert sb.spacing({"type": t})[k] == 0


def test_clock_kanji_and_date_nudges_are_style_settings():
    st = sb.style({"style": {"clock_x": 3, "date_y": -2, "kanji_y": 9}})
    assert (st["clock_x"], st["date_y"], st["kanji_y"], st["idle_y"]) == (3, -2, 3, 0)
    assert any("kanji_y" in p for p in sb.problems({"style": {"kanji_y": 9}}))


def test_date_nudge_moves_the_date():
    from display.modules.date_display import DateRenderer
    cfg = Config({"fonts": {"clock": {"file": "fonts/8x13B.bdf"}}, "colors": COLORS, "modules": {}})
    d = DateRenderer(cfg)
    def box(**kw):
        c = Canvas(448, 192)
        d.render(c, 360, 178, 88, 14, **kw)
        return lit(c.buf[176:192]), np.flatnonzero(c.buf[176:192].any(axis=(1, 2)))[[0, -1]].tolist()
    (x0, x1), (r0, r1) = box()
    assert box(nudge_x=-2, nudge_y=1) == ((x0 - 2, x1 - 2), [r0 + 1, r1 + 1])


def test_idle_message_nudge_stays_inside_the_bar(make):
    plain = draw(make({"widgets": [], "idle": {"look": "message", "text": "System Online"}}))
    up = draw(make({"widgets": [], "idle": {"look": "message", "text": "System Online"}, "style": {"idle_y": -4}}))
    rows = lambda s: np.flatnonzero(s.any(axis=(1, 2)))
    assert rows(up)[0] == max(0, rows(plain)[0] - 4) and rows(up)[-1] == rows(plain)[-1] - 4
    c = Canvas(448, 192)
    make({"widgets": [], "style": {"idle_y": -4}}).render(c, X, Y, W, H)
    assert not c.buf[:Y].any()                                # nothing above the bar


def test_weekday_stacked_over_the_time_by_default(make):
    stacked = {**AUTO, "rules": {"label": "auto"}}
    s = draw(make({"widgets": [stacked]}, [EXPORT]))
    s = s[:, cols(s, EXPORT_BLUE)[-1] + 1:]                   # right of the chip
    day, at = rows_of(s, TUE_ORANGE), rows_of(s, (235, 235, 235))
    assert day[1] < at[0]                                      # TUE above 14:00
    day_cols, at_cols = cols(s, TUE_ORANGE), cols(s, (235, 235, 235))
    assert at_cols[0] <= day_cols[0] and day_cols[-1] <= at_cols[-1]      # TUE centred over the wider time
    _, beside = _laid_out(make, [AUTO])
    _, used = _laid_out(make, [stacked])
    assert used < beside
    today = {**stacked, "rules": {"label": "auto", "weekday": "not_today"}}    # no weekday: the time on the one line
    t = draw(make({"widgets": [today]}, [EXPORT]))
    assert rows_of(t[:, cols(t, EXPORT_BLUE)[-1] + 1:], (235, 235, 235)) == (5, 9)


# -- the countdown (T-h:mm) -----------------------------------------------------------------------------------------
CD_GREY = (0xB4, 0xB4, 0xB4)


def nm_widget(r):
    from display.modules.status_widgets import NextMeetingWidget
    return next(w for _, w in r.widgets if isinstance(w, NextMeetingWidget))


def test_countdown_text_rounds_up_to_the_minute_and_keeps_to_its_window(make):
    w = nm_widget(make(nm({"countdown": "beside"}), [EXPORT]))
    start = at(14).timestamp()
    assert w._countdown(start, at(13, 19).timestamp()) == "T-0:41"
    assert w._countdown(start, at(13, 59, 59.5).timestamp()) == "T-0:01"
    assert w._countdown(start, at(11, 45).timestamp()) == "T-2:15"
    assert w._countdown(start, at(14).timestamp()) == ""                         # started: NOW / the alert
    assert w._countdown(start, start - 24 * 3600 - 60) == ""                     # over 24 h off (the default)
    w = nm_widget(make(nm({"countdown": "beside", "countdown_hours": 0}), [EXPORT]))
    assert w._countdown(start, start - 27 * 3600 - 15 * 60) == "T-27:15"        # 0: always
    assert nm_widget(make(nm(), [EXPORT]))._countdown(start, at(13).timestamp()) == ""   # off by default


def test_countdown_beside_goes_after_the_time_and_instead_replaces_it(make):
    plain = draw(make(nm({"day_place": "beside"}), [EXPORT]))
    assert not has(plain, CD_GREY)
    beside = draw(make(nm({"day_place": "beside", "countdown": "beside"}), [EXPORT]))
    assert has(beside, TUE_ORANGE) and has(beside, CD_GREY)
    assert cols(beside, CD_GREY)[0] > cols(beside, (235, 235, 235))[-1]         # T-0:41 right of 14:00
    assert lit(beside)[1] > lit(plain)[1]                                        # the widget grows by it
    stacked = draw(make(nm({"countdown": "beside"}), [EXPORT]))
    assert cols(stacked, CD_GREY)[0] > cols(stacked, TUE_ORANGE)[-1]           # beside the stacked TUE / 14:00
    instead = draw(make(nm({"countdown": "instead"}), [EXPORT]))
    assert has(instead, CD_GREY) and not has(instead, TUE_ORANGE)
    far = draw(make(nm({"countdown": "instead", "countdown_hours": 0}), [ev("Acme Law - Export", WED.replace(hour=20), 60)]))
    assert has(far, CD_GREY)
    later = draw(make(nm({"countdown": "instead"}), [ev("Acme Law - Export", at(14) + datetime.timedelta(days=3), 60)]))
    assert not has(later, CD_GREY) and has(later, (0xFF, 0xD7, 0x00))          # outside 24 h: FRI 14:00 as usual


@pytest.mark.parametrize("rules, msg", [({"countdown": "yes"}, "off, beside, instead"),
                                         ({"countdown_hours": 200}, "from 0 to 168")])
def test_countdown_rules_are_checked(rules, msg):
    assert any(msg in p for p in meetings.problems(rules))

def test_countdown_is_the_first_to_go_when_the_bar_is_short(make):
    rules = {"day_place": "beside", "countdown": "beside"}
    roomy = draw(make(nm(rules), [EXPORT]))
    base = draw(make(nm({"day_place": "beside"}), [EXPORT]))
    assert has(roomy, CD_GREY)
    edge = lit(base)[1] + 1                                     # just wide enough for EXPORT TUE 14:00
    tight = draw(make(nm(rules), [EXPORT]), edge + 3)
    assert not has(tight, CD_GREY)
    assert (tight[:, :edge] == base[:, :edge]).all()            # the label and time as they were: nothing shrank


def test_countdown_gives_way_to_what_is_in_progress(make):
    rules = {"day_place": "beside", "countdown": "beside"}
    section = {"widgets": [{"type": "next_meeting", "rules": rules}, {"type": "calendar"}]}
    focus = lambda title: ev(title, at(13), 120, etype="focusTime")    # noqa: E731
    short = draw(make(section, [EXPORT, focus("Focus")]))
    assert has(short, CD_GREY)                                   # its title fits with room to spare
    long_title = "Focus: drafting the quarterly report for the whole team, with notes and every appendix"
    busy = draw(make(section, [EXPORT, focus(long_title)]))
    assert has(busy, TUE_ORANGE) and not has(busy, CD_GREY)     # the title wants the room: no countdown

# -- the event's name (title: under) --------------------------------------------------------------------------------
NAME_GREY = (0xC8, 0xC8, 0xC8)
UNDER = {"countdown": "beside", "title": "under"}


def test_title_rule_is_checked_and_off_by_default():
    assert meetings.rules({})["title"] == "off"
    assert meetings.rules({"rules": {"title": "under"}})["title"] == "under"
    assert any("off, under" in p for p in meetings.problems({"title": "beside"}))


def test_counted_titles_drop_the_call_type_suffix():
    ctx = meetings.Context({"event_processing": {}})
    got = meetings.counted([EXPORT, ev("Team standup", at(15))], meetings.rules({}), ctx, titles=True)
    assert [m[4] for m in got] == ["Acme Law", "Team standup"]
    assert meetings.pick(got, meetings.rules({}), at(13).timestamp())[5] == "Acme Law"
    assert meetings.pick(meetings.counted([EXPORT], meetings.rules({}), ctx), meetings.rules({}),
                         at(13).timestamp())[5] == ""                       # no titles asked for


def test_name_sits_under_the_countdown_in_the_spare_room(make):
    plain = draw(make(nm({"countdown": "beside"}), [EXPORT]))
    under = draw(make(nm(UNDER), [EXPORT]))
    assert not has(plain, NAME_GREY) and has(under, NAME_GREY)
    cd, name = cols(under, CD_GREY), cols(under, NAME_GREY)
    assert name[0] == cd[0]                                                   # the same column
    rows = lambda rgb: np.flatnonzero((under == np.array(rgb, np.uint8)).all(axis=2).any(axis=1))   # noqa: E731
    assert rows(NAME_GREY)[0] > rows(CD_GREY)[-1]                             # under it
    assert lit(under)[1] > lit(plain)[1]                                      # the widget grows by it


def test_long_name_is_cut_to_the_room_there_is(make):
    long_name = ev("Quarterly planning review with finance and the whole leadership team", at(14))
    roomy = draw(make(nm(UNDER), [long_name]))
    assert has(roomy, NAME_GREY)
    assert cols(roomy, NAME_GREY)[-1] < W - 1                                 # inside the bar
    w = nm_widget(make(nm(UNDER), [long_name]))
    assert w._fit(w.fs.small, "Quarterly planning review", 40).endswith("..")
    assert w._fit(w.fs.small, "Team", 40) == "Team"


def test_name_without_a_countdown_sits_on_the_middle_line(make):
    far = ev("Team standup", at(14) + datetime.timedelta(days=3))           # past countdown_hours: no T-
    s = draw(make(nm(UNDER), [far]))
    assert has(s, NAME_GREY) and not has(s, CD_GREY)


def test_name_takes_turns_with_the_time_when_the_bar_has_no_room(make):
    rules = {"day_place": "beside", "countdown": "beside", "title": "under"}
    base = draw(make(nm({"day_place": "beside"}), [EXPORT]))
    edge = lit(base)[1] + 1                                                   # just wide enough for EXPORT TUE 14:00
    r = make(nm(rules), [EXPORT], now=at(13, 19))
    first = draw(r, edge + 3)
    assert has(first, TUE_ORANGE) and not has(first, NAME_GREY)              # the weekday and time's turn
    make.set_now(at(13, 19) + datetime.timedelta(seconds=r.dwell + r.dwell / 2))
    second = draw(r, edge + 3)
    assert has(second, NAME_GREY) and not has(second, TUE_ORANGE)            # the name's turn, in the same box
    assert (second[:, :12] == first[:, :12]).all()                           # the label stays put


def test_name_is_left_out_with_the_option_off(make):
    s = draw(make(nm({"countdown": "beside"}), [ev("Team standup", at(14))]))
    assert not has(s, NAME_GREY)


def test_name_takes_turns_in_the_shared_slot_too(make):
    from display.gfx import Canvas as Cv
    r = make(nm({"day_place": "beside", "title": "under"}), [ev("Team standup", at(14))], now=at(13, 19))
    w = nm_widget(r)
    c = ctx(at(13, 19))
    r.feed.refresh(c.now)
    seen = []
    for turn in range(4):                                     # the slot gives it alternate turns: 0, 2, 4, 6
        fw = w.forms(c)[0]                                    # its own width: no spare room in the slot
        w.slot_turn = turn
        s = Cv(160, 14)
        w.draw(s, 0, 0, fw, 14, c, 0)
        seen.append(has(s.buf, NAME_GREY))
    assert seen == [False, True, False, True]


def test_roll_is_announced_before_it_starts(make):
    rules = {"day_place": "beside", "countdown": "beside", "title": "under"}
    base = draw(make(nm({"day_place": "beside"}), [EXPORT]))
    edge = lit(base)[1] + 1
    r = make(nm(rules), [EXPORT], now=at(13, 19))
    draw(r, edge + 3)                                         # taking turns now
    w = nm_widget(r)
    dwell, slide = r.dwell, r.slide
    t0 = at(13, 19).timestamp()
    start = t0 - (t0 % (2 * dwell))                           # a name that fits: turns of dwell each
    w.forms(ctx(datetime.datetime.fromtimestamp(start + dwell - slide - 0.5, TZ)))
    assert w.is_animating                                     # ahead of the roll: full rate already
    w.forms(ctx(datetime.datetime.fromtimestamp(start + 2.0, TZ)))
    assert not w.is_animating                                 # mid-turn: no need


def test_tail_slides_off_the_left_edge_without_vanishing(make):
    from display.gfx import Canvas as Cv
    r = make(nm({"day_place": "beside", "title": "under"}), [ev("Team standup", at(14))], now=at(13, 19))
    w = nm_widget(r)
    c = ctx(at(13, 19))
    r.feed.refresh(c.now)
    fw = w.forms(c)[0]
    s = Cv(fw, 14)
    w.draw(s, -20, 0, fw, 14, c, 0)                           # part of the box left of the strip (a slot sliding)
    assert s.buf[:, fw - 30:].any()                           # its tail still drawn
