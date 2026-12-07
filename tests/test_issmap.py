"""The ISS maps (display/modules/issmap.py) and where they play (display/modules/webcam.py): centred on the ISS or
a fixed world with lines carried across the date line, the link to a ground station or through a relay, the small
map keeping off the caption, and the ISS's turn showing the map while its video is unusable."""

import time
from types import SimpleNamespace

import numpy as np
import pytest

from display.modules import issmap, webcam

T0 = 1_790_000_000


def _track(lon0=0.0, lat=0.0, step=10, n=700, dlon=0.6):
    """A made-up track: eastward along a latitude, dlon degrees every step seconds."""
    return {"track": [[T0 + i * step, lat, (lon0 + i * dlon + 180) % 360 - 180, 1] for i in range(n)]}


def _iss_x(img):
    """Columns holding the ISS icon's gold centre pixel."""
    return np.flatnonzero((img == issmap.PAL["G"]).all(axis=2).any(axis=0))


@pytest.fixture(autouse=True)
def _no_hub(monkeypatch):
    monkeypatch.setattr(issmap, "live_from", lambda hub, keys=None: None)       # (no polling the real hub from the tests)


def test_nasa_links_go_through_a_tdrs_relay_to_white_sands_or_guam_and_only_with_the_signal():
    got = issmap.links((33.0, -105.0), issmap.FALLBACK_RELAYS, aos=True, russian=False)
    assert [l["net"] for l in got] == ["nasa"] and got[0]["pts"][-1] == issmap.NASA_GROUND["White Sands"]
    assert issmap.links((33.0, -105.0), issmap.FALLBACK_RELAYS, aos=False, russian=False) == []
    relays = [{"name": "TDRS Z", "net": "tdrs", "lat": 0, "lon": 85.0}, {"name": "Luch-5B", "net": "luch", "lat": 0, "lon": 95.0}]
    got = {l["net"]: l for l in issmap.links((-30.0, 75.0), relays, aos=True)}   # the Indian Ocean
    assert got["nasa"]["via"] == "TDRS Z" and got["nasa"]["pts"][-1] == issmap.NASA_GROUND["Guam"]
    assert got["ru"]["via"] == "Luch-5B" and got["ru"]["pts"][-1] == issmap.RU_GROUND["Shchyolkovo"]


def test_over_russia_the_russian_segment_talks_straight_to_the_ground():
    got = [l for l in issmap.links((55.0, 40.0), [], aos=None) if l["net"] == "ru"]
    assert got and got[0]["via"] == "Shchyolkovo" and len(got[0]["pts"]) == 2


def test_the_signal_is_read_for_the_moment_the_video_shows():
    live = {"at": 1000.0, "connected": True, "signal": [[900.0, 1], [950.0, 0]]}
    assert issmap.signal_at(live, 920) is True and issmap.signal_at(live, 960) is False
    assert issmap.signal_at(live, 800) is None and issmap.signal_at(None, 960) is None


def test_the_map_stays_centred_on_the_iss():
    data = _track()
    for t in (T0 + 3000, T0 + 5000):
        img = issmap.render(448, 192, data, t)[0]
        xs = _iss_x(img)
        assert xs.size and abs(xs.mean() - 224) <= 1


def test_a_fixed_world_lets_the_iss_cross_it_and_carries_its_lines_over_the_date_line():
    data = _track(lon0=-30.0, lat=-40.0)
    t = next(r[0] for r in data["track"] if r[2] >= 175)               # just short of the date line
    img = issmap.render(448, 192, data, t, full=True, fixed=True)[0]
    assert _iss_x(img).mean() > 430                                     # at the right-hand edge, not the middle
    red = (img == issmap.LINK).all(axis=2)
    cols = np.flatnonzero(red.any(axis=0))
    assert cols.min() < 20 and cols.max() > 430                         # the link to TDRS West goes off the right
    assert not red[:, 60:400].any()                                     # … and on from the left, never the long way


def test_the_small_map_has_no_stations_relays_or_links():
    img = issmap.render(96, 48, _track(lon0=-110.0, lat=33.0), T0 + 600, full=False)[0]
    for k in ("B", "K", "D"):
        assert not (img == issmap.PAL[k]).all(axis=2).any()
    assert not (img == issmap.LINK).all(axis=2).any()
    assert (img == issmap.PAL["A"]).all(axis=2).any()                   # the tiny ISS


def test_the_small_map_goes_above_a_caption_in_its_corner_and_below_one_on_top():
    w, h = 448, 175
    x, y, sw, sh = issmap.small_box(w, h, "tr")
    assert (x + sw, y) == (w - 4, 4)
    cap = (300, 140, 444, 172)                                          # a caption bottom right
    x, y, sw, sh = issmap.small_box(w, h, "br", cap)
    assert y + sh <= cap[1] - 1
    cap = (4, 2, 200, 30)                                               # top left
    x, y, sw, sh = issmap.small_box(w, h, "tl", cap)
    assert y >= cap[3] + 1
    x, y, sw, sh = issmap.small_box(w, h, "tl", (300, 140, 444, 172))   # someone else's corner: stays put
    assert (x, y) == (4, 4)


def _panel(cam):
    cfg = SimpleNamespace(modules={"webcams": {"cams": {"iss": cam}, "playlist": [{"cam": "iss", "sec": 60}]}})
    p = webcam.WebcamPanel(cfg)
    p._iss = _track()
    p._iss_checked = time.time() + 1e9
    return p


def test_the_iss_with_its_map_is_never_down_and_without_it_skips_the_night():
    now = time.time()
    night = {"track": [[now - 600 + i * 10, 0.0, 0.0, 0] for i in range(200)]}
    p = _panel({"space": "iss", "source": {"type": "youtube", "url": "x"}})
    p._iss = night
    p._health_checked = now + 1e9
    assert not p.is_down("iss", now)
    p = _panel({"space": "iss", "map": {"when_down": False}, "source": {"type": "youtube", "url": "x"}})
    p._iss = night
    p._health_checked = now + 1e9
    assert p.is_down("iss", now)


def test_the_full_map_plays_in_the_turn_while_there_is_no_picture(monkeypatch):
    from display.gfx import Canvas
    cam = {"space": "iss", "label": "ISS", "source": {"type": "youtube", "url": "x"}, "overlay": {"style": "none"}}
    p = _panel(cam)
    fake = SimpleNamespace(showable=lambda now=None: False, buffering=lambda: True, blank_on_screen=lambda now=None: False,
                           black_since=None, error="", frame_t=0.0)
    monkeypatch.setattr(p, "_stream", lambda *a, **k: fake)
    p._iss = {"track": [[time.time() - 6000 + i * 10, 10.0, (i * 0.6) % 360 - 180, 1] for i in range(1300)]}
    c = Canvas(448, 130)
    assert p._draw_cam(c, (0, 0, 448, 130), {"panel": "webcam_full", "cam": "iss"}, True, black_skips=True) is None
    assert (c.buf == issmap.OCEAN).all(axis=2).sum() > 1000 or (c.buf[..., 2] > c.buf[..., 0]).mean() > 0.5


def test_map_settings_are_checked_in_the_config():
    from hub import config
    config._validate_overlay("x", {"minimap": {"on": True, "corner": "bl"}})
    with pytest.raises(config.ConfigError):
        config._validate_overlay("x", {"minimap": {"on": True, "corner": "tc"}})


def _fake_stream(**kw):
    d = dict(showable=lambda now=None: True, buffering=lambda: False, blank_on_screen=lambda now=None: False,
             black_since=None, error="", frame_t=time.time(),
             current=lambda now=None: np.zeros((130, 448, 3), np.uint8))
    d.update(kw)
    return SimpleNamespace(**d)


@pytest.mark.parametrize("why", ["blank arrived early", "stalled"])
def test_in_the_list_a_blank_or_stalled_iss_shows_its_map_instead_of_ending_the_turn(monkeypatch, why):
    from display.gfx import Canvas
    now = time.time()
    cam = {"space": "iss", "label": "ISS", "source": {"type": "youtube", "url": "x"}, "overlay": {"style": "none"}}
    p = _panel(cam)
    p._iss = {"track": [[now - 6000 + i * 10, 10.0, (i * 0.6) % 360 - 180, 1] for i in range(1300)]}
    if why == "stalled":
        st = _fake_stream(frame_t=now - webcam.GIVE_UP_SEC - 5)          # nothing new for a while
    else:                                              # black by arrival (BLACK_SEC ago), not yet on screen
        st = _fake_stream(black_since=now - webcam.BLACK_SEC - 1)
    monkeypatch.setattr(p, "_stream", lambda *a, **k: st)
    c = Canvas(448, 130)
    r = p._draw_cam(c, (0, 0, 448, 130), {"panel": "webcam_full", "cam": "iss"}, True, black_skips=True)
    assert r is None and not p._bad
    if why == "stalled":
        assert c.buf.any()                             # the map, not the frozen (here black) frame


def test_the_small_map_draws_only_the_big_land_simply_and_can_be_seen_through():
    from display.gfx import Canvas
    from hub import config
    coast = issmap.world_lines()["coast"]
    simple = issmap.simple_coast(coast, 96 / 360.0, 48 / 180.0)
    assert 5 <= len(simple) < len(coast) / 4                       # the continents, not every island
    assert sum(len(p) for p in simple) < sum(len(p) for p in coast) / 10
    assert all(p[:, 1].max() > issmap.SMALL_SOUTH for p in simple)  # no Antarctica
    solid, half = Canvas(448, 192), Canvas(448, 192)
    solid.buf[:] = half.buf[:] = 200
    issmap.draw_small(solid, (0, 0, 448, 192), _track(), T0 + 600)
    issmap.draw_small(half, (0, 0, 448, 192), _track(), T0 + 600, opacity=0.5)
    x, y, sw, sh = issmap.small_box(448, 192, "tr")
    assert (solid.buf[y - 1, x - 1] == issmap.FRAME).all()
    assert 95 <= int(half.buf[y - 1, x - 1, 0]) <= 105             # the frame, half over the video
    assert (half.buf[y - 2, x - 2] == 200).all()                   # nothing outside it
    assert (half.buf != solid.buf).any() and (half.buf[:y - 1] == solid.buf[:y - 1]).all()
    config._validate_overlay("x", {"minimap": {"on": True, "corner": "bl", "opacity": 0.4}})
    with pytest.raises(config.ConfigError):
        config._validate_overlay("x", {"minimap": {"on": True, "opacity": 3}})


def test_the_small_map_stays_inside_small_zones_or_is_left_out():
    from display.gfx import Canvas
    c = Canvas(448, 192)
    issmap.draw_small(c, (296, 100, 40, 20), _track(), T0 + 600)
    out = c.buf.copy()
    out[100:120, 296:336] = 0
    assert not out.any()
    for w, h in ((152, 130), (60, 40), (448, 192)):
        x, y, sw, sh = issmap.small_box(w, h, "br")
        assert sw == 0 or (x >= 1 and y >= 1 and x + sw < w and y + sh < h)
    assert issmap.render(0, 0, _track(), T0)[0].shape == (0, 0, 3)


@pytest.mark.parametrize("w,h", [(448, 192), (448, 175), (448, 134), (448, 130), (295, 130), (152, 130)])
@pytest.mark.parametrize("reserve", [(0, 34), (0, 50), (30, 0)])
def test_the_iss_band_stays_clear_of_the_caption(w, h, reserve):
    for follow in (True, False):
        v = issmap.View(w, h, follow=follow, reserve=reserve)
        top, bot = float(v.y(issmap.ISS_LAT)), float(v.y(-issmap.ISS_LAT))
        assert top - 3 >= reserve[0] and bot + 3 <= h - reserve[1]
        assert v.y0 + v.mh >= h - 1 or v.bot == -90.0                       # the map runs on under the caption


def test_the_iss_is_never_drawn_under_the_caption():
    from display.gfx import Canvas
    cam = {"space": "iss", "label": "International Space Station", "overlay": {"font": "medium"}}
    data = {"track": [[time.time() - 6000 + i * 10, -51.5 + 103 * abs(((i / 553) % 2) - 1), (i * 0.6) % 360 - 180, 1]
                      for i in range(1300)]}
    img = webcam.render_preview(cam, None, (448, 134), elapsed=30, extra={"space": data}, show_map=True)
    from display.modules.webcam_caption import draw_caption
    box = draw_caption(Canvas(448, 134), (0, 0, 448, 134), cam, 30, webcam._preview_font, extra={"space": data})
    assert box
    gold = (img == issmap.PAL["G"]).all(axis=2)
    ys = np.flatnonzero(gold.any(axis=1))
    assert ys.size and ys.max() < box[1]                                   # the ISS is above the caption box


def test_map_extras_are_checked_in_the_config():
    from hub import config
    config._validate_map_extras("x", {"flow": {"on": True, "speed": "fast", "direction": "up"},
                                      "telemetry": {"rows": ["o2", "arrays"], "corner": "tl"},
                                      "lights": {"strength": 0.5}, "ahead": {"minutes": 30}})
    for bad in ({"nope": {}}, {"flow": {"speed": "warp"}}, {"telemetry": {"rows": ["o2", "o2"]}},
                {"lights": {"strength": 3}}, {"tiangong": {"trail": "yes"}}, {"docked": {"corner": "bl"}}):
        with pytest.raises(config.ConfigError):
            config._validate_map_extras("x", bad)


def _all_off(**on):
    ex = issmap.extras_of(None)
    for k in ex:
        ex[k]["on"] = k in on
    for k, v in on.items():
        ex[k].update(v)
    return ex


def test_each_extra_is_its_own_switch():
    data = {**_track(lon0=40.0, lat=-30.0),
            "css": [[T0 + i * 20, 20.0, (i * 1.2) % 360 - 180, 1] for i in range(350)],
            "docked": [{"name": "Crew-13 Dragon", "flag": "us", "docked": T0 - 86400 * 3}],
            "relays": [{"name": "TDRS Z", "net": "tdrs", "lat": 0, "lon": 85.0}]}
    t = T0 + 3000
    live = {"at": t + 40, "connected": True, "signal": [[t - 100, 1]],
            "values": {"o2": {"v": "165.8"}, "gyros": {"v": "4"}}}
    count = lambda img, rgb: int((img == rgb).all(axis=2).sum())
    plain = issmap.render(448, 134, data, t, extras=_all_off(), live=live)[0]
    tg = issmap.render(448, 134, data, t, extras=_all_off(tiangong={}), live=live)[0]
    assert count(tg, issmap.PAL["R"]) > count(plain, issmap.PAL["R"])
    sig = issmap.render(448, 134, data, t, extras=_all_off(signal={}), live=live)[0]
    assert count(sig, issmap.AOS_C) > 0 and count(plain, issmap.AOS_C) == 0
    tel = issmap.render(448, 134, data, t, extras=_all_off(telemetry={"rows": ["o2", "gyros"]}), live=live)[0]
    assert count(tel, issmap.TXT) > 10 and count(plain, issmap.TXT) == 0
    assert [a for a, _ in issmap.telemetry_lines(live, ["o2", "gyros", "water"])] == ["O2", "GYROS", "WATER"]
    assert issmap.telemetry_lines(live, ["o2", "water"])[1][1] == "--"


def test_data_moves_along_the_links_only_while_nasa_has_the_signal():
    data = {**_track(lon0=40.0, lat=-30.0), "relays": [{"name": "TDRS Z", "net": "tdrs", "lat": 0, "lon": 85.0}]}
    t = T0 + 500                                                         # over 70°E: TDRS Z sees it
    ex = _all_off(signal={}, flow={"direction": "down"})
    for aos, want in ((1, True), (0, False)):
        live = {"at": t + 40, "connected": True, "signal": [[t - 100, aos]]}
        img, paths = issmap.render(448, 134, data, t, extras=ex, live=live)
        assert bool(paths) == want
        buf = img.copy()
        issmap.flow(buf, paths, 1000.0, ex, True)
        assert (buf != img).any() == want


def test_the_live_feed_decodes_lightstreamer_fields():
    from hub import iss_live
    assert iss_live.decode("758.1|24|758.10", []) == ["758.1", "24", "758.10"]
    assert iss_live.decode("759||", ["758", "24", "x"]) == ["759", "24", "x"]          # empty: unchanged
    assert iss_live.decode("#|$|a%7Cb", ["1", "2", "3"]) == [None, "", "a|b"]
    assert iss_live.decode("7|^2", ["1", "24", "c"]) == ["7", "24", "c"]


def test_an_old_live_snapshot_is_not_used(monkeypatch):
    monkeypatch.undo()                                                  # (the real live_from, without polling)
    monkeypatch.setattr(issmap.threading, "Thread", lambda **k: SimpleNamespace(start=lambda: None, is_alive=lambda: True))
    monkeypatch.setitem(issmap._live, "data", {"signal": [[0, 1]], "connected": True})
    monkeypatch.setitem(issmap._live, "got", time.time() - 60)
    assert issmap.live_from("http://hub") is None
    monkeypatch.setitem(issmap._live, "got", time.time())
    assert issmap.live_from("http://hub") is not None


def test_odd_data_from_the_hub_never_breaks_the_map():
    data = {**_track(), "relays": [{"net": "tdrs"}, {"net": "luch", "lon": "x"}, "nope"],
            "docked": [{"name": "X", "docked": "soon"}, 5], "css": None}
    img, _ = issmap.render(448, 134, data, T0 + 3000, live="not a dict")
    assert img.shape == (134, 448, 3)


def test_a_quiet_feed_during_los_still_counts_as_connected(monkeypatch):
    from hub import iss_live
    now = time.time()
    monkeypatch.setitem(iss_live.state, "connected", True)
    monkeypatch.setitem(iss_live.state, "last", now - 600)          # no updates for 10 min (LOS)
    monkeypatch.setitem(iss_live.state, "heard", now - 3)           # but keepalives
    monkeypatch.setattr(iss_live, "signal", __import__("collections").deque([(now - 600, 0)]))
    snap = iss_live.snapshot()
    assert snap["connected"] and issmap.signal_at(snap, now - 35) is False
    monkeypatch.setitem(iss_live.state, "heard", now - 120)         # the session itself gone quiet: unknown
    assert issmap.signal_at(iss_live.snapshot(), now - 35) is None


def test_the_iss_has_a_black_outline_round_it():
    rgb, mask = issmap._sprite_arrays(issmap.ISS_ART, outline=True)
    assert mask.shape == (len(issmap.ISS_ART) + 2, len(issmap.ISS_ART[0]) + 2)
    edge = mask & ~np.pad(issmap._sprite_arrays(issmap.ISS_ART)[1], 1)
    assert edge[0].any() and edge[-1].any() and edge[:, 0].any() and edge[:, -1].any()
    assert (rgb[edge] == 0).all()
    img = np.full((134, 448, 3), 200, np.uint8)
    v = issmap.View(448, 134)
    issmap._sprite(img, issmap.ISS_ART, 100.0, 60.0, v, 0.0, outline=True)
    ys, xs = np.nonzero((img == 0).all(axis=2))
    assert xs.min() == 93 and xs.max() == 107 and ys.min() == 60 - 3 and ys.max() == 60 + 3   # 1 px all round


@pytest.mark.parametrize("place", [p for p in issmap.TAG_PLACES if p != "auto"])
def test_the_aos_los_tag_goes_where_it_is_asked_clear_of_the_iss(place):
    art, IX, IY, tw = issmap.ISS_BIG, 200, 60, 16
    X, Y = issmap.tag_xy(place, IX, IY, art, tw, 448, 134)
    box = (X - 1, Y, X + tw, Y + 7)                              # the backdrop
    L, T = IX - len(art[0]) // 2 - 1, IY - len(art) // 2 - 1     # the icon with its outline
    R, B = L + len(art[0]) + 2, T + len(art) + 2
    assert box[2] <= L or box[0] >= R or box[3] <= T or box[1] >= B          # never on the ISS
    if "right" in place:
        assert box[0] >= R
    if "left" in place:
        assert box[2] <= L
    if "above" in place:
        assert box[3] <= T
    if "below" in place:
        assert box[1] >= B
    if place in ("above", "below"):
        assert abs((box[0] + box[2]) / 2 - IX) <= 1
    for ix, iy in ((8, 5), (440, 5), (8, 129), (440, 129), (224, 3), (224, 131), (5, 67), (443, 67)):   # at the edges
        X, Y = issmap.tag_xy(place, ix, iy, art, tw, 448, 134)
        box = (X - 1, Y, X + tw, Y + 7)
        L, T = ix - len(art[0]) // 2 - 1, iy - len(art) // 2 - 1
        R, B = L + len(art[0]) + 2, T + len(art) + 2
        assert 0 <= box[0] and box[2] <= 448 and 0 <= box[1] and box[3] <= 134          # kept on the map
        assert box[2] <= L or box[0] >= R or box[3] <= T or box[1] >= B, (ix, iy)     # flipped, not over the ISS


def test_the_tag_place_is_checked_in_the_config():
    from hub import config
    config._validate_map_extras("x", {"signal": {"place": "below_left"}})
    with pytest.raises(config.ConfigError):
        config._validate_map_extras("x", {"signal": {"place": "sideways"}})


def test_the_iss_label_has_a_globe_or_the_partners_flags_each_where_asked():
    from display.modules.flags import flag_char
    from display.modules.maplabels import labels_of
    L = labels_of({}, "iss")
    assert (L["flag"], L["pos"], L["text"]) == ("globe", "right", "ISS")
    assert issmap.iss_flags(L) == ([], flag_char("world"), {})
    assert labels_of({"labels": {"iss": {"flag": True}}}, "iss")["flag"] == "globe"   # (saved before)
    beside, inline, pad = issmap.iss_flags({"flag": "partners", "us_at": "left", "ru_at": "label"})
    assert beside == [("us", "left")] and inline == flag_char("ru") and pad == {"left": issmap.FLAG_W + 2}
    both = issmap.iss_flags({"flag": "partners", "us_at": "above", "ru_at": "above"})[0]
    (c1, x1, y1), (c2, x2, y2) = issmap._flag_boxes(both, 200, 60, issmap.ISS_BIG)
    assert y1 == y2 and y1 + issmap.FLAG_H + 1 < 60 - 3 and x2 == x1 + issmap.FLAG_W + 2   # side by side, clear above
    assert abs((x1 + x2 + issmap.FLAG_W) / 2 - 200) <= 1


def test_the_iss_label_text_fills_in_the_expedition_and_crew():
    data = {"mission": {"name": "Expedition 75"}}
    assert issmap.iss_text("ISS: EXP {exp}", data, 7) == "ISS: EXP 75"
    assert issmap.iss_text("{crew} ABOARD", {}, 7) == "7 ABOARD"
    assert issmap.iss_text("", data, None) == "ISS"


def test_the_aos_los_tag_can_be_a_signal_icon():
    data = {**_track(lon0=40.0, lat=-30.0), "relays": [{"name": "TDRS Z", "net": "tdrs", "lat": 0, "lon": 85.0}]}
    t = T0 + 500
    live = {"at": t + 40, "connected": True, "signal": [[t - 100, 1]]}
    img = issmap.render(448, 134, data, t, extras=_all_off(signal={"style": "icon"}), live=live)[0]
    assert (img == issmap.PAL["V"]).all(axis=2).sum() == sum(r.count("V") for r in issmap.AOS_ART)   # (no text)
