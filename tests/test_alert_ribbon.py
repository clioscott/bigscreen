"""The Here & nearby alert screen: what counts as here, the whole text always shown, and the small maps' framing."""
import math
import time

import numpy as np
import pytest

from display.gfx import Canvas
from display.modules import alert_brief, alert_ribbon as rb, bc_fire, weather_alert
from display.modules.alert_samples import SAMPLES
from hub.bc.common import simplify

HOME = (-123.09, 49.14)


def _box(w, s, e, n):
    return {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}


def test_here_is_the_map_area_not_the_name():
    minimap = pytest.importorskip("hub.weather.minimap")
    pytest.importorskip("shapely")
    assert minimap.covers(minimap.geometry([_box(-123.3, 49.0, -122.9, 49.3)]), HOME) is True
    north = minimap.geometry([_box(-123.3, 49.3, -122.9, 49.5)])
    assert minimap.covers(north, HOME) is False
    assert minimap.direction(north, HOME) == "N"
    assert minimap.covers(None, HOME) is None
    # the hub's answer wins over a zone name that doesn't mention the city, and the other way round
    coast = {"regions": ["Coastline of Metro Vancouver"], "home": True}
    assert alert_brief.covers_home(coast, "Richmond")
    assert not alert_brief.covers_home({"regions": ["Richmond"], "home": False}, "Richmond")
    assert alert_brief.covers_home({"regions": ["Richmond and Delta"]}, "Richmond")


def test_small_map_shows_the_area_and_home():
    minimap = pytest.importorskip("hub.weather.minimap")
    pytest.importorskip("shapely")
    from hub.weather.geo import View
    for w, h, pad in ((minimap.W, minimap.H, minimap.PAD), (*minimap.SMALL, 10)):
        v = View(dict(minimap.frame(minimap.geometry([_box(-123.2, 49.3, -122.9, 49.5)]), HOME, w, h, pad), id="t"), w, h)
        for lon, lat in (HOME, (-123.2, 49.5), (-122.9, 49.3)):
            x, y = v.project(lon, lat)
            assert 0 <= x < w and 0 <= y < h


def _words(parts):
    return " ".join(word for lines in parts for _, line in lines for _, _, _, word in line).split()


def test_every_word_is_shown_at_any_length():
    base = SAMPLES["rain"]["text"]
    for n in (1, 2, 3, 6):
        paras = rb.body("\n\n".join([base] * n))
        dense, parts = rb.fit_text(paras)
        assert _words(parts) == " ".join(paras).split()
        for lines in parts:
            assert lines[-1][0] + 8 <= rb.TEXT_H
            assert all(x + rb.tw(f, w) <= rb.text_w(dense) for _, ln in lines for f, x, _, w in ln)


def test_closing_lines_go_but_the_warning_stays():
    p = rb.body("Heavy rain.\n\nStay away from creeks.\n\nPlease continue to monitor alerts issued by Environment Canada.")
    assert p == ["Heavy rain.", "Stay away from creeks."]


def _wall(theme_alerts, **kw):
    return weather_alert.render_preview("t14", {"updated_utc": time.time(), "alerts": theme_alerts}, 2.0, kw)


def _alert(**kw):
    now = time.time()
    return dict({"type": "warning", "name": "wind warning", "regions": ["Metro Vancouver - southwest including Richmond and Delta"],
                 "text": SAMPLES["wind"]["text"], "published": now - 3600, "valid": now + 3600, "event_end": now + 40000,
                 "expires": now + 50000, "colour": "yellow", "impact": "Moderate", "confidence": "High"}, **kw)


def test_here_is_bright_and_nearby_is_dark():
    here, near = _wall([_alert(home=True)]), _wall([_alert(home=False, home_km=20, home_dir="N")])
    assert here[:, :160].mean() > 2 * near[:, :160].mean()


@pytest.mark.parametrize("kw", [{"valid": None, "event_end": None}, {"event_end": time.time() + 9 * 86400}, {"impact": None, "confidence": None},
                                {"published": None, "valid": None, "event_end": None, "impact": None}, {"colour": None},
                                {"regions": [], "home_km": None}, {"text": ""}, {"text": "word " * 900}, {"name": "extreme cold warning " * 4}])
def test_gaps_and_extremes_in_the_data_still_draw(kw):
    for home in (True, False):
        assert _wall([_alert(home=home, **kw)]).any()


def test_wildfire_samples_draw():
    for key in bc_fire.SAMPLES:
        assert bc_fire.render_preview("ribbon", key).any()


def test_a_stale_evacuation_never_takes_the_full_wall(tmp_path):
    item = {"id": "e1", "kind": "evac", "status": "Alert", "name": "X", "stale": True}
    from display.modules import bc_kit as k
    scr = bc_fire.Screen({}, k.StaticLoader({}, str(tmp_path)), str(tmp_path))
    scr.all_items = lambda: [item]
    assert scr.live_items("full") == [] and scr.live_items("new") == [] and scr.live_items("half") == [item]
    assert not scr.new_token()
    fresh = {"id": "e2", "kind": "evac", "status": "Order", "name": "Y"}
    scr.all_items = lambda: [item, fresh]
    assert {i["id"] for i, _ in scr._queue({})} == {"e2"}         # a takeover (no phase) leaves it out too


def test_a_long_web_address_is_broken_not_cut():
    url = "https://www2.gov.bc.ca/gov/content/safety/emergency-management/preparedbc/evacuation-recovery/evacuee-resources"
    dense, parts = rb.fit_text(["See " + url + " for help."])
    words = [(f, x, w) for lines in parts for _, ln in lines for f, x, _, w in ln]
    assert "".join(w for _, _, w in words) == "See" + url + "forhelp."
    assert all(x + rb.tw(f, w) <= rb.text_w(dense) for f, x, w in words)


def test_a_changed_level_or_end_is_laid_out_again():
    a = _alert(home=True)
    data = {"updated_utc": time.time(), "alerts": [a]}
    from display.modules import bc_kit as k
    scr = weather_alert.AlertScreen({"theme": "t14", "theme_mode": "fixed"}, k.StaticLoader({"alerts": data}, None))
    c, now = Canvas(rb.W, rb.H), time.time()
    scr.draw(c, (0, 0, rb.W, rb.H), {}, True, now=now)
    before = scr._plan_key
    for kw in ({"colour": "red"}, {"home": False}, {"event_end": now + 99999}, {"mini": {"file": "x"}}):
        th = scr.theme()
        scr._plan_for([dict(a, **kw)], th, scr.family(th))
        assert scr._plan_key != before


def test_holes_in_an_area_are_outside_it():
    minimap = pytest.importorskip("hub.weather.minimap")
    pytest.importorskip("shapely")
    big = [[-123.3, 49.0], [-123.3, 49.3], [-122.9, 49.3], [-122.9, 49.0], [-123.3, 49.0]]
    hole = [[-123.2, 49.1], [-123.0, 49.1], [-123.0, 49.2], [-123.2, 49.2], [-123.2, 49.1]]
    assert minimap.covers(minimap.geometry([big]), HOME)
    assert not minimap.covers(minimap.geometry([big, hole]), HOME)


def test_small_maps_reach_the_pi():
    import inspect
    from hub import sync
    src = inspect.getsource(sync._push_once)
    assert "--include=minimaps/*.bin" in src and "--include=minimaps/*.mask" in src


def test_the_loop_is_cached():
    p = rb.Page({"here": True, "hazard": "rain", "icon": "rain", "colour": (60, 140, 255), "title": "RAINFALL WARNING",
                 "level": ("WARNING", rb.RED), "text": ["Rain."], "map": None}, time.time())
    c = Canvas(rb.W, rb.H)
    for k in range(rb.LOOP):
        p.draw(c, k / rb.FPS)
    built = p.loop
    first = c.buf.copy()
    p.draw(c, (2 * rb.LOOP - 0.5) / rb.FPS)            # the last frame, one loop later
    assert len(built) == rb.LOOP and np.array_equal(first, c.buf)


def test_a_tiny_area_keeps_its_outline():
    ring = [[-121.4, 49.55], [-121.399, 49.55], [-121.399, 49.551], [-121.4, 49.551], [-121.4, 49.55]]
    assert len(simplify(ring, 0.002)) == 5


def test_half_width_header_says_here_or_nearby():
    from display.modules import bc_kit as k
    from display.modules.weather_alert_half import WeatherAlerts
    seen = {}
    for home in (True, False):
        a = _alert(home=home, home_km=20, home_dir="N", id="a1")
        scr = WeatherAlerts(weather_alert.AlertScreen({"theme": "t14"}, k.StaticLoader({"alerts": {"alerts": [a]}}, None)), None)
        spec = scr.half_spec(a, "t14")
        assert spec["look"]["scope"]["here"] is home
        spec["look"] = {**k.HALF_LOOK, **spec["look"]}
        hp, c = k.HalfPanel(scr), Canvas(448, 192)
        hp.pages = [("summary", a, spec, None)]
        hp._header(c, (224, 0, 224, 192), spec, hp.pages[0], time.time())
        seen[home] = c.buf[:18, 224:].mean()
    assert seen[True] > 2 * seen[False]


def test_every_design_uses_the_level_colour_eccc_gave():
    from display.modules import bc_kit as k
    for colour, want in (("yellow", rb.YELLOW), ("red", rb.RED)):
        scr = weather_alert.AlertScreen({"theme": "t01", "theme_mode": "fixed"}, k.StaticLoader({"alerts": {"alerts": []}}, None))
        th = scr.theme()
        assert scr._plan_for([_alert(colour=colour)], th, scr.family(th))["segs"][0]["ctx"].level == want


def test_the_level_ladder_lights_in_the_alerts_own_colour():
    from types import SimpleNamespace
    from display.modules import alert_parts

    class Boxes(list):
        def FillRect(self, x, y, w, h, col):
            self.append((col.red, col.green, col.blue))
    font = SimpleNamespace(h=5, width=lambda s: 0, draw=lambda *a: None)
    got = Boxes()
    alert_parts.severity_ladder(got, SimpleNamespace(b={"kind": "warning"}, level=rb.YELLOW), 0, 0, 80, 80, font, t=math.pi / 8)
    assert max(abs(a - b) for a, b in zip(got[0], rb.YELLOW)) <= 1 and len(got) == 4


def test_no_home_icon_on_the_map(tmp_path):
    w, h = 162, 82
    np.zeros((h, w, 3), np.uint8).tofile(tmp_path / "m.bin")
    np.zeros((h, w), np.uint8).tofile(tmp_path / "m.mask")
    size = {"file": "m.bin", "mask": "m.mask", "w": w, "h": h, "towns": [], "home": [80, 40]}
    mini = dict(size, small=dict(size))
    for home in (True, False):
        f = _wall([_alert(home=home, mini=mini, text="Wind.")], _data_dir=str(tmp_path))
        area = f[rb.BODY + 1:rb.BODY + 1 + h, :w].astype(int)
        assert (area.max(axis=2) - area.min(axis=2)).max() == 0      # nothing coloured: at most the grey rings
        assert area.any() == home


def test_no_home_icon_on_the_area_maps(tmp_path, monkeypatch):
    """The full-wall area map and the half-width map page: drawn, without the townhouse."""
    from display.modules import bc_kit as k, pixel_icons
    from display.modules.weather_alert_half import WeatherAlerts
    np.zeros((192, 448, 3), np.uint8).tofile(tmp_path / "a.bin")
    np.full((192, 448), 255, np.uint8).tofile(tmp_path / "a.mask")
    meta = {"file": "a.bin", "mask": "a.mask", "w": 448, "h": 192, "home_px": [200, 100], "area": "Test"}
    data = {"updated_utc": time.time(), "alerts": [], "sample_map": meta, "sample_maps": {}}
    d, now = str(tmp_path), time.time()
    icons, areas = [], []
    monkeypatch.setattr(pixel_icons, "draw_home", lambda c, x, y, outline=(0, 0, 0): icons.append(y) or 16)
    draw_map = weather_alert.AlertScreen._draw_map

    def spy(self, *a):
        n = len(icons)
        if draw_map(self, *a):
            areas.append(len(icons) - n)
        return True
    monkeypatch.setattr(weather_alert.AlertScreen, "_draw_map", spy)
    c = Canvas(448, 192)
    scr = weather_alert.AlertScreen({"theme": "t01", "theme_mode": "fixed"}, k.StaticLoader({"alerts": data}, d))
    for i in range(120):
        scr.draw(c, (0, 0, 448, 192), {"test": True}, i == 0, now=now + i * .5)
    assert areas and not any(areas)

    half = WeatherAlerts(weather_alert.AlertScreen({}, k.StaticLoader({"alerts": data}, d)), d)
    hp, zone, entry = k.HalfPanel(half), (225, 41, 223, 134), {"sample": "rain", "page_sec": 10 ** 6, "theme": "t14"}
    hp.draw(c, zone, entry, True, now=now)
    assert len(hp.pages) > 1
    hp.idx, hp.t0 = len(hp.pages) - 1, now                          # the map is the last page
    icons.clear()
    c.buf[:] = 0
    hp.draw(c, zone, entry, False, now=now + 1)
    assert c.buf[80:150, 240:430].any(axis=2).mean() > .9           # the tinted area fills it
    assert all(y < 41 + 18 for y in icons)                          # only the HERE badge's house, in the header
