"""The status bar: its settings (common/status_bar.py), the hub's check of them, and the widget layout on the wall."""

import datetime

import numpy as np
import pytest

from common import status_bar as sb
from display.config import Config
from display.gfx import Canvas

X, Y, W, H = 88, 178, 278, 14          # where the bar sits on the wall
FONTS = {"bottom_bar": {"file": "fonts/5x7.bdf", "y_offset": -1}, "top_bar": {"file": "fonts/5x7.bdf", "y_offset": -1}}
COLORS = {"default_text": [255, 255, 255], "zone_border": [80, 80, 80]}


def bar(section, day="2026-12-15", monkeypatch=None):
    from display.modules import status

    class D:
        @staticmethod
        def today():
            return datetime.date.fromisoformat(day)
    monkeypatch.setattr(status, "date", D)
    cfg = {"fonts": FONTS, "colors": COLORS, "modules": {}}
    if section is not None:
        cfg["modules"]["status_bar"] = section
    return status.StatusBarRenderer(Config(cfg))


def draw(r, *args):
    c = Canvas(448, 192)
    r.render(c, X, Y, W, H, *args)
    return c.buf[Y:Y + H, X:X + W]


def lit_columns(strip):
    cols = np.flatnonzero(strip.any(axis=(0, 2)))
    return (int(cols[0]), int(cols[-1])) if len(cols) else None


GARBAGE_BROWN = (70, 45, 25)


def has_colour(strip, rgb):
    return bool((strip == np.array(rgb, dtype=np.uint8)).all(axis=2).any())


# --- settings ------------------------------------------------------------------
def test_defaults_when_the_config_has_no_section():
    st = sb.settings(None)
    assert [w["type"] for w in st["widgets"]] == ["pickup", "calendar"]
    assert st["idle"]["text"] == "System Online"
    assert st["pickup_schedule"]["2026-12-16"] == ["GARBAGE", "RECYCLE", "GREEN"]


def test_old_default_message_is_the_idle_text():
    assert sb.settings({"default_message": "Hello"})["idle"]["text"] == "Hello"
    assert sb.settings({"default_message": "Hello", "idle": {"text": "New"}})["idle"]["text"] == "New"


def test_unknown_widget_types_are_dropped_and_options_filled():
    st = sb.settings({"widgets": [{"type": "nope"}, {"type": "pickup"}]})
    assert st["widgets"] == [{"type": "pickup", "place": "taskbar", "on": True}]


@pytest.mark.parametrize("section, words", [
    ({"widgets": [{"type": "nope"}]}, "unknown type"),
    ({"widgets": [{"type": "pickup"}, {"type": "pickup"}]}, "twice"),
    ({"widgets": [{"type": "pickup", "place": "middle"}]}, "taskbar or tray"),
    ({"widgets": {}}, "must be a list"),
    ({"idle": {"text": "x" * 81}}, "80 characters"),
    ({"pickup_schedule": {"2027-02-30": ["GREEN"]}}, "not a YYYY-MM-DD"),
    ({"pickup_schedule": {"next wed": ["GREEN"]}}, "not a YYYY-MM-DD"),
    ({"pickup_schedule": {"2027-02-03": []}}, "bins must be"),
    ({"pickup_schedule": {"2027-02-03": ["COMPOST"]}}, "bins must be"),
    ({"pickup_schedule": {"2027-02-03": ["RECYCLE", "RECYCLE"]}}, "each once"),
    ({"widgets": [{"type": "pickup", "on": "false"}]}, "true or false"),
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


# --- layout on the wall --------------------------------------------------------
def test_idle_message_without_pickup(monkeypatch):
    strip = draw(bar(None, "2026-12-15", monkeypatch))
    first, _ = lit_columns(strip)
    assert first == 2                              # "System Online" 2 px in
    assert not has_colour(strip, GARBAGE_BROWN)


def test_pickup_labels_then_the_idle_message(monkeypatch):
    strip = draw(bar(None, "2026-12-16", monkeypatch))
    assert has_colour(strip, GARBAGE_BROWN)
    assert lit_columns(strip)[0] == 0              # labels start at the bar's left edge


def test_pickup_schedule_comes_from_the_config(monkeypatch):
    sec = {"pickup_schedule": {"2027-02-03": ["GARBAGE"]}}
    assert has_colour(draw(bar(sec, "2027-02-03", monkeypatch)), GARBAGE_BROWN)
    assert not has_colour(draw(bar(sec, "2026-12-16", monkeypatch)), GARBAGE_BROWN)   # not in this schedule


def test_pickup_switched_off(monkeypatch):
    sec = {"widgets": [{"type": "pickup", "on": False}, {"type": "calendar"}]}
    assert not has_colour(draw(bar(sec, "2026-12-16", monkeypatch)), GARBAGE_BROWN)


def test_pickup_in_the_tray_sits_at_the_right(monkeypatch):
    sec = {"widgets": [{"type": "pickup", "place": "tray"}, {"type": "calendar"}], "idle": {"text": ""}}
    strip = draw(bar(sec, "2026-12-16", monkeypatch))
    first, last = lit_columns(strip)
    assert last == W - 1 and first > W // 3


def test_calendar_alert_fills_the_room_after_the_labels(monkeypatch):
    r = bar(None, "2026-12-16", monkeypatch)
    strip = draw(r, True, True, "14:00 Export", [])
    flash = np.flatnonzero((strip == np.array((100, 0, 0), dtype=np.uint8)).all(axis=2).any(axis=0))
    labels = np.flatnonzero((strip == np.array((0, 70, 35), dtype=np.uint8)).all(axis=2).any(axis=0))
    assert flash[0] == labels[-1] + 2              # one dark column between the last label and the flash
    assert flash[-1] == W - 1


def test_calendar_off_shows_the_idle_message_during_an_alert(monkeypatch):
    sec = {"widgets": [{"type": "pickup"}, {"type": "calendar", "on": False}]}
    strip = draw(bar(sec, "2026-12-15", monkeypatch), True, True, "14:00 Export", [])
    assert not has_colour(strip, (100, 0, 0))
    assert lit_columns(strip)[0] == 2


def test_empty_idle_message_leaves_the_bar_dark(monkeypatch):
    assert lit_columns(draw(bar({"idle": {"text": ""}}, "2026-12-15", monkeypatch))) is None


def test_a_widget_too_wide_for_the_bar_is_left_out(monkeypatch):
    r = bar(None, "2026-12-16", monkeypatch)
    c = Canvas(448, 192)
    r.render(c, X, Y, 40, H)                        # far too narrow for three labels
    assert not has_colour(c.buf[Y:Y + H, X:X + 40], GARBAGE_BROWN)


def test_calendar_text_stops_at_the_tray(monkeypatch):
    sec = {"widgets": [{"type": "pickup", "place": "tray"}, {"type": "calendar"}]}
    strip = draw(bar(sec, "2026-12-16", monkeypatch), False, False, "", ["09:00 " + "LONG EVENT TITLE " * 6])
    brown = np.flatnonzero((strip == np.array(GARBAGE_BROWN, dtype=np.uint8)).all(axis=2).any(axis=0))
    gap = strip[:, brown[0] - 1]
    assert not gap.any()                           # the column between the calendar and the labels stays dark
    white_in_labels = (strip[:, brown[0]:] == 255).all(axis=1)
    label_text = draw(bar(sec, "2026-12-16", monkeypatch))[:, brown[0]:]
    assert np.array_equal(white_in_labels, (label_text == 255).all(axis=1))   # the labels look as they do alone
