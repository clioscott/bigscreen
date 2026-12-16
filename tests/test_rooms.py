"""The status bar's Rooms widget: Home Assistant's states read by hub/jobs/indoor.py, labels and icons
(common/rooms.py), the check of its settings and how the widget draws."""

import time

import numpy as np
import pytest

from common import rooms
from common import status_bar as sb
from display.config import Config
from display.gfx import Canvas

FONTS = {"bottom_bar": {"file": "fonts/5x7.bdf", "y_offset": -1}, "top_bar": {"file": "fonts/5x7.bdf", "y_offset": -1}}
COLORS = {"default_text": [255, 255, 255], "zone_border": [80, 80, 80]}
FLAME = (255, 122, 26)
NOW = 1_800_000_000.0                  # on a 6-s dwell boundary: 1.8e9 / 6 is whole


def states():
    return [
        {"entity_id": "climate.office_thermostat", "state": "heat",
         "attributes": {"friendly_name": "Office thermostat", "current_temperature": 21.5, "temperature": 21,
                        "heat_level": 40}},
        {"entity_id": "climate.kitchen_thermostat", "state": "heat",
         "attributes": {"friendly_name": "Kitchen thermostat", "current_temperature": 19, "temperature": 18,
                        "hvac_action": "idle", "heat_level": 0}},
        {"entity_id": "climate.unavailable", "state": "unavailable", "attributes": {"friendly_name": "Gone"}},
        {"entity_id": "sensor.garage_temperature", "state": "50",
         "attributes": {"friendly_name": "Garage", "device_class": "temperature", "unit_of_measurement": "°F"}},
        {"entity_id": "sensor.garage_humidity", "state": "60",
         "attributes": {"friendly_name": "Garage humidity", "device_class": "humidity"}},
        {"entity_id": "light.lamp", "state": "on", "attributes": {}},
    ]


def test_rooms_from_home_assistant_states():
    from hub.jobs import indoor
    got = indoor.rooms_of(states())
    assert [r["id"] for r in got] == ["climate.kitchen_thermostat", "climate.office_thermostat",
                                      "sensor.garage_temperature"]
    kitchen, office, garage = got
    assert office == {"id": "climate.office_thermostat", "name": "Office thermostat", "temp": 21.5,
                      "setpoint": 21.0, "heating": True, "heat_pct": 40, "humidity": None}   # neviweb130's heat level
    assert kitchen["heating"] is False and kitchen["heat_pct"] == 0
    # neviweb130 says "idle" while a baseboard runs at part output: the output wins
    s = [{"entity_id": "climate.x", "attributes": {"current_temperature": 20, "hvac_action": "idle", "heat_level": 60}}]
    assert indoor.rooms_of(s)[0]["heating"] is True and indoor.rooms_of(s)[0]["heat_pct"] == 60
    s = [{"entity_id": "climate.x", "attributes": {"current_temperature": 20, "hvac_action": "heating"}}]
    assert indoor.rooms_of(s)[0]["heating"] is True and indoor.rooms_of(s)[0]["heat_pct"] is None
    assert garage["temp"] == 10.0 and garage["heating"] is None                 # °F sensor in °C


def test_a_fahrenheit_home_assistant_is_converted():
    from hub.jobs import indoor
    s = [{"entity_id": "climate.den", "attributes": {"current_temperature": 68, "temperature": 70}}]
    assert indoor.rooms_of(s, fahrenheit=True)[0]["temp"] == 20.0


def test_no_token_skips_unless_the_widget_is_on(monkeypatch, tmp_path):
    from hub import paths
    from hub.jobs import indoor
    monkeypatch.setattr(paths, "SECRETS_DIR", tmp_path)
    assert "skipped" in indoor.run({})["message"]
    on = {"modules": {"status_bar": {"widgets": [{"type": "rooms", "on": True}]}}}
    with pytest.raises(RuntimeError, match="token"):
        indoor.run(on)


@pytest.mark.parametrize("name, entity, label, icon", [
    ("Office thermostat", "climate.office_thermostat", "OFFICE", "desk"),
    ("Kid's bedroom", "climate.kids_bedroom", "KID", "bed"),
    ("neviweb130 climate 2F Office T/S", "climate.office_thermostat", "OFFICE", "desk"),
    ("Living room thermostat", "climate.living_room_thermostat", "LIVING", "sofa"),
    ("", "sensor.basement_temperature", "BASEMENT", "house"),
    ("Thermostat", "climate.x", "X", ""),
])
def test_automatic_labels_and_icons(name, entity, label, icon):
    assert rooms.auto_label(name, entity) == label
    assert rooms.auto_icon(name, entity) == icon


def test_colour_icons_fit_the_bar_and_their_palette():
    for name, ic in rooms.COLOUR_ICONS.items():
        rows = ic["rows"]
        assert len(rows) <= 14 and len({len(r) for r in rows}) == 1 and len(rows[0]) <= 16, name
        assert set("".join(rows)) <= {".", *ic["palette"]}, name
        assert all(sb.hex_rgb(c) for c in ic["palette"].values()), name
    ok = {"widgets": [{"type": "rooms", "rooms": [{"id": "climate.office_thermostat", "icon": "townhouse"}]}]}
    assert sb.problems(ok) == []


def test_a_colour_icon_draws_in_its_own_colours():
    b = draw(bar({"show": "all", "rooms": [{"id": "climate.office_thermostat", "label": "", "icon": "townhouse"}]}))
    pal = rooms.COLOUR_ICONS["townhouse"]["palette"]
    assert has(b, sb.hex_rgb(pal["B"])) and has(b, sb.hex_rgb(pal["H"])) and has(b, sb.hex_rgb(pal["L"]))


def grid_data(**heat):
    """Four rooms: (temp, heating, heat %) each."""
    vals = {"climate.scotts_bedroom": (20.5, False, 0), "climate.office": (23.0, True, 40),
            "climate.living_room": (20.0, False, 0), "climate.kitchen": (19.0, True, 100), **heat}
    return {"_fetched_utc": NOW, "unit": "C",
            "rooms": [{"id": k, "name": k, "temp": t, "setpoint": 20, "heating": h, "heat_pct": p}
                      for k, (t, h, p) in vals.items()]}


GRID = [{"id": i, "label": "", "icon": ""} for i in
        ("climate.scotts_bedroom", "climate.office", "climate.living_room", "climate.kitchen")]


def test_heat_level_from_the_heaters_output():
    from display.modules.status_widgets import heat_level
    assert [heat_level(p) for p in (1, 20, 21, 40, 60, 99, 100, 0)] == [1, 1, 2, 2, 3, 5, 5, 1]
    assert heat_level(None) == 5                         # heating, no figure: full


def test_grid_puts_four_rooms_two_up_two_down():
    from display.modules.status_widgets import RoomsWidget
    r = bar({"show": "grid", "rooms": GRID}, grid_data())
    b = draw(r)
    w = next(x for _, x in r.widgets if isinstance(x, RoomsWidget))
    assert [c["full"] for c in w.cells] == ["20.5", "23.0", "20.0", "19.0"]
    pal = rooms.COLOUR_ICONS["townhouse"]["palette"]
    assert has(b, sb.hex_rgb(pal["B"]))                                   # the townhouse first
    top, bottom = b[:7], b[7:]
    assert (top != 0).any() and (bottom != 0).any()
    # gauges: the office's (40 %: 2 px) upstairs right, the kitchen's (100 %: 5 px) downstairs right
    flame_rows = lambda part: int((part == np.array(FLAME, np.uint8)).all(axis=2).sum())
    assert flame_rows(top) == 2 and flame_rows(bottom) == 5


def test_grid_keeps_places_for_a_room_not_reported():
    from display.modules.status_widgets import RoomsWidget
    d = grid_data()
    d["rooms"] = [x for x in d["rooms"] if x["id"] != "climate.office"]
    r = bar({"show": "grid", "rooms": GRID}, d)
    draw(r)
    w = next(x for _, x in r.widgets if isinstance(x, RoomsWidget))
    assert w.cells[1] is None and w.cells[2]["full"] == "20.0"


def test_grid_without_heating_shows_no_gauges_and_is_narrower():
    on = bar({"show": "grid", "rooms": GRID}, grid_data())
    off = bar({"show": "grid", "rooms": GRID, "heating": "off"}, grid_data())
    assert not has(draw(off), FLAME)
    assert width_of(draw(off)) == width_of(draw(on)) - 6                  # two gauge columns


def test_grid_compact_form_is_whole_degrees():
    from display.modules.status_widgets import RoomsWidget
    r = bar({"show": "grid", "rooms": GRID}, grid_data())
    draw(r)
    w = next(x for _, x in r.widgets if isinstance(x, RoomsWidget))
    full, compact = w.forms(type("C", (), {"now": NOW})())
    assert compact < full and [c["short"] for c in w.cells] == ["20", "23", "20", "19"]


def test_a_room_can_have_an_outline():
    rooms_ = [dict(r) for r in GRID]
    rooms_[1]["outline"] = "#00ff00"
    b = draw(bar({"show": "grid", "rooms": rooms_}, grid_data()))
    green = np.flatnonzero((b == np.array([0, 255, 0], np.uint8)).all(axis=2).any(axis=0))
    plain = draw(bar({"show": "grid", "rooms": GRID}, grid_data()))
    assert len(green) and not has(plain, (0, 255, 0))
    right_half = green.min() > width_of(plain) // 2                         # only the office, top right
    assert right_half and not (b[8:] == np.array([0, 255, 0], np.uint8)).all(axis=2).any()
    bad = {"widgets": [{"type": "rooms", "rooms": [{"id": "climate.office_thermostat", "outline": "green"}]}]}
    assert any("outline" in p for p in sb.problems(bad))


def test_icons_fit_the_bar():
    for name, art in rooms.ROOM_ICONS.items():
        assert len(art) <= 7 and len({len(r) for r in art}) == 1 and len(art[0]) <= 9, name
        assert set("".join(art)) <= {"#", "."}, name


@pytest.mark.parametrize("bad, msg", [
    ("x", "must be a list"),
    ([{"id": "light.lamp"}], "entity id"),
    ([{"id": "climate.a"}, {"id": "climate.a"}], "listed twice"),
    ([{"id": "climate.a", "label": "TOOLONGLABEL"}], "characters"),
    ([{"id": "climate.a", "icon": "rocket"}], "unknown icon"),
])
def test_room_list_problems(bad, msg):
    probs = sb.problems({"widgets": [{"type": "rooms", "rooms": bad}]})
    assert any(msg in p for p in probs), probs


def test_rooms_widget_settings_are_fine():
    section = {"widgets": [{"type": "rooms", "show": "all", "decimals": "none", "heating": "off",
                            "rooms": [{"id": "climate.office_thermostat", "label": "OFC", "icon": "desk"},
                                      {"id": "sensor.garage_temperature", "label": "", "icon": ""}]}]}
    assert sb.problems(section) == []
    assert any(w["type"] == "rooms" and not w["on"] for w in sb.defaults()["widgets"])


# --- the widget ---------------------------------------------------------------------------------------------------
class Loader:
    def __init__(self, data):
        self.data = data

    def get_data(self, name):
        return self.data.get(name)


def indoor_data(fetched=NOW):
    from hub.jobs import indoor
    return {"_fetched_utc": fetched, "unit": "C", "rooms": indoor.rooms_of(states())}


def bar(widget, data=None):
    from display.modules.status import StatusBarRenderer
    cfg = Config({"fonts": FONTS, "colors": COLORS, "modules": {
        "status_bar": {"widgets": [{"type": "rooms", **widget}], "idle": {"look": "blank"}}}})
    return StatusBarRenderer(cfg, Loader({"indoor": indoor_data() if data is None else data}))


def draw(r, now=NOW, width=278):
    c = Canvas(width, 14)
    r.render(c, 0, 0, width, 14, now=now)
    return c.buf


def width_of(buf):
    cols = np.flatnonzero(buf.any(axis=(0, 2)))
    return 0 if not len(cols) else int(cols[-1] - cols[0] + 1)


def has(buf, rgb):
    return bool((buf == np.array(rgb, np.uint8)).all(axis=2).any())


def test_one_room_at_a_time_takes_turns():
    r = bar({"show": "cycle"})
    first, later = draw(r, NOW + 1), draw(r, NOW + 7)
    assert width_of(first) and not np.array_equal(first, later)
    assert np.array_equal(first, draw(r, NOW + 1 + 6 * 3))           # three rooms: back to the first


def test_side_by_side_is_wider_than_one_room():
    assert width_of(draw(bar({"show": "all"}))) > width_of(draw(bar({"show": "cycle"}))) * 2


def test_flame_only_while_heating():
    office = [{"id": "climate.office_thermostat"}]
    kitchen = [{"id": "climate.kitchen_thermostat"}]
    assert has(draw(bar({"rooms": office})), FLAME)
    assert not has(draw(bar({"rooms": kitchen})), FLAME)
    assert not has(draw(bar({"rooms": office, "heating": "off"})), FLAME)


def test_chosen_rooms_in_order_and_missing_ones_left_out():
    r = bar({"show": "all", "rooms": [{"id": "sensor.garage_temperature", "label": "GAR"},
                                      {"id": "climate.not_there"}, {"id": "climate.office_thermostat"}]})
    r.render(Canvas(278, 14), 0, 0, 278, 14, now=NOW)
    w = next(w for _, w in r.widgets)
    assert [x["label"] for x in w.rooms] == ["GAR", "OFFICE"]
    assert [x["full"] for x in w.rooms] == ["10.0", "21.5"]


def test_whole_degrees_and_compact_form():
    r = bar({"rooms": [{"id": "climate.office_thermostat"}], "decimals": "none"})
    r.render(Canvas(278, 14), 0, 0, 278, 14, now=NOW)
    w = next(w for _, w in r.widgets)
    assert w.rooms[0]["full"] == "22"
    full, compact = w.forms(type("C", (), {"now": NOW})())
    assert compact < full                                            # the label goes, the icon stays


def test_stale_or_missing_data_shows_nothing():
    assert width_of(draw(bar({}, indoor_data(NOW - 3600)))) == 0
    assert width_of(draw(bar({}, {}))) == 0


def test_preview_and_meta(monkeypatch, tmp_path):
    from hub import app, paths
    from hub.util import atomic_write_json
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    monkeypatch.setattr(paths, "SECRETS_DIR", tmp_path)
    monkeypatch.setattr(app.config, "load", lambda: {"fonts": FONTS, "colors": COLORS, "modules": {}})
    atomic_write_json(tmp_path / "indoor.json", indoor_data(time.time()))
    meta = app.status_bar_meta()
    assert "bed" in meta["room_icons"] and meta["types"]["rooms"]["rooms"] and meta["ha_token"] is False
    office = next(r for r in meta["rooms"] if r["id"] == "climate.office_thermostat")
    assert (office["auto_label"], office["auto_icon"]) == ("OFFICE", "desk")
    resp = app.status_bar_preview({"section": {"widgets": [{"type": "rooms", "show": "all"}]}, "scale": 1})
    from io import BytesIO
    from PIL import Image
    img = np.asarray(Image.open(BytesIO(resp.body)).convert("RGB"))
    assert width_of(img) > 60                                        # three rooms drawn


def test_an_empty_room_list_shows_nothing():
    assert width_of(draw(bar({"rooms": []}))) == 0


def test_in_the_shared_slot_every_room_gets_a_turn():
    from display.modules.status import StatusBarRenderer
    cfg = Config({"fonts": FONTS, "colors": COLORS, "modules": {"status_bar": {"widgets": [
        {"type": "clock", "place": "tray"}, {"type": "rooms", "show": "cycle"}], "idle": {"look": "blank"}}}})
    r = StatusBarRenderer(cfg, Loader({"indoor": indoor_data(NOW)}))
    w = next(w for _, w in r.widgets if w.__class__.__name__ == "RoomsWidget")
    seen = []
    real = w._draw_room
    w._draw_room = lambda canvas, x, y, room, form: (seen.append(room["label"]), real(canvas, x, y, room, form))
    for k in range(12):                                              # mid-period, no slide: one widget a frame
        r.render(Canvas(50, 14), 0, 0, 50, 14, now=NOW + k * 6 + 2)
    assert set(seen) == {"KITCHEN", "OFFICE", "GARAGE"}
