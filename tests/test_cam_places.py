"""The Intersections screen: chosen intersections, a page each, one view large and the next ones beside it."""

import io
import json

import numpy as np
import pytest

from display.gfx import Canvas
from display.modules import cam_places as cp
from display.modules import webcam as wm


def _src(k):
    return {"type": "image", "url": f"https://x.example/{k}.jpg"}


def _place(name, city, words):
    return {"name": name, "city": city, "views": [{"name": f"{name} - {w}", "source": _src(name[:3] + w)} for w in words]}


PLACES = {"view_sec": 4, "list": [
    _place("No. 3 Road at Westminster Highway", "Richmond", ["Northbound", "Eastbound", "Southbound", "Westbound"]),
    _place("Cambie St and W Broadway", "Vancouver", ["North", "East"]),
    _place("Cambie Bridge", "Vancouver", ["North"]),
]}
WALL = (0, 0, 448, 192)


def _batch(scr, w, h, down=()):
    """A tile for every view at every size the zone needs: each view its own flat colour (10 × its number + place)."""
    batch = {}
    for (tw, th), keys in scr.needs(w, h).items():
        for pi, vi in keys:
            if (pi, vi) not in down:
                batch[(pi, vi, tw, th)] = np.full((th, tw, 3), 40 + 50 * pi + 10 * vi, np.uint8)
    return batch


def test_layout_gives_the_large_view_the_rest_of_the_zone():
    lay = cp.Intersections.layout
    assert lay(448, 192, 4) == ((319, 192), 320, (128, 63), [0, 64, 129])
    assert lay(448, 192, 6) == lay(448, 192, 4)                       # never more than three beside it
    assert lay(448, 192, 2) == ((319, 192), 320, (128, 192), [0])
    assert lay(448, 192, 1) == ((448, 192), 448, (0, 0), [])
    assert lay(152, 130, 4) == ((152, 130), 152, (0, 0), [])          # the right side: the large view only
    big, sx, small, tops = lay(448, 130, 3)
    assert big[0] + 1 + small[0] == 448 and tops[-1] + small[1] == 130


def test_every_view_takes_its_turn_as_the_large_one_then_done(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(cp.time, "time", lambda: clock[0])
    scr = cp.Intersections("http://127.0.0.1:1", PLACES)
    scr.tiles[(448, 192)] = {"at": clock[0], "batch": _batch(scr, 448, 192), "busy": False}
    seen, entry = [], {"_play": 1}
    for _ in range(40):
        c = Canvas(448, 192)
        r = scr.draw(c, WALL, entry, False)
        # (y 60: clear of the tags and the band; x 380: the small views' column)
        seen.append((int(c.buf[60, 100, 0]), int(c.buf[30, 380, 0]), int(c.buf[100, 380, 0]), int(c.buf[160, 380, 0])))
        if r == "done":
            break
        clock[0] += 4
    assert r == "done"
    # No. 3 Rd: each view large in turn, the next three beside it in the order they come up
    assert seen[:4] == [(40, 50, 60, 70), (50, 60, 70, 40), (60, 70, 40, 50), (70, 40, 50, 60)]
    # Cambie & Broadway (two views): the other one fills the column; Cambie Bridge (one): the whole zone
    assert seen[4:7] == [(90, 100, 100, 100), (100, 90, 90, 90), (140, 140, 140, 140)]
    assert len(seen) == 8                                             # 7 views, then the pass ends on the last one


def test_views_that_are_down_are_left_out_and_an_empty_intersection_is_skipped():
    scr = cp.Intersections("http://127.0.0.1:1", PLACES)
    batch = _batch(scr, 448, 192, down={(0, 1), (1, 0), (1, 1)})
    steps = scr.steps(batch, 448, 192)
    assert [(pi, up[k]) for pi, up, k in steps] == [(0, 0), (0, 2), (0, 3), (2, 0)]
    c = Canvas(448, 192)
    scr.draw_page(c, WALL, batch, *steps[0])
    assert int(c.buf[30, 380, 0]) == 60 and int(c.buf[100, 380, 0]) == 70 and int(c.buf[160, 380, 0]) == 0
    assert scr.steps({}, 448, 192) == []


def test_no_intersections_and_no_tiles_skip(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(cp.time, "time", lambda: clock[0])
    scr = cp.Intersections("http://127.0.0.1:1", {})
    assert scr.draw(Canvas(448, 192), WALL, {"_play": 1}, False) is None
    clock[0] += 5
    assert scr.draw(Canvas(448, 192), WALL, {"_play": 1}, False) == "skip"


@pytest.mark.parametrize("size", [(448, 192), (448, 175), (448, 130), (295, 130), (152, 130)])
def test_every_size_draws_its_streets_inside_the_large_view(size):
    w, h = size
    long = {"list": [_place("Steveston Highway at Shell Road Overpass Connector", "Richmond",
                            ["Northbound", "Eastbound", "Southbound", "Westbound"])]}
    scr = cp.Intersections("http://127.0.0.1:1", long)
    batch = _batch(scr, w, h)
    c = Canvas(w, h)
    scr.draw_page(c, (0, 0, w, h), batch, *scr.steps(batch, w, h)[0])
    big = scr.layout(w, h, 4)[0]
    band = c.buf[h - 12:h, :big[0]]
    assert (band == 240).all(axis=2).any()                            # the streets are there, in white
    lines, font = scr._streets(0, scr.places[0], big[0] - 8)
    assert all(cp._tw(scr._font(font), s) <= big[0] - 8 for s in lines)
    assert lines[0].startswith("Steveston Hwy")


def test_tiles_come_from_the_hub_once_per_size(monkeypatch):
    asked = []

    class Conn:
        def __init__(self, *a, **kw):
            pass

        def request(self, method, path, body=None, headers=None):
            self.q = json.loads(body)
            asked.append((path, self.q["w"], self.q["h"], len(self.q["grid"]["cams"])))

        def getresponse(self):
            q, cams = self.q, self.q["grid"]["cams"]
            up = [c for c in cams if c["name"] != "0:1"]                 # one view is down: the hub leaves it out
            body = wm.pack_grid([np.zeros((q["h"], q["w"], 3), np.uint8)] * len(up), q["w"], q["h"],
                                [c["name"] for c in up])
            return type("R", (), {"status": 200, "read": lambda self: body})()

        def close(self):
            pass

    monkeypatch.setattr(cp.http.client, "HTTPConnection", Conn)
    scr = cp.Intersections("http://hub.example:8800", PLACES)
    got = {"at": 0.0, "batch": None, "busy": True}
    scr._fetch((448, 192), got)
    assert sorted(asked) == [("/api/webcams/grid.bin", 128, 63, 4), ("/api/webcams/grid.bin", 128, 192, 2),
                             ("/api/webcams/grid.bin", 319, 192, 6), ("/api/webcams/grid.bin", 448, 192, 1)]
    assert len(got["batch"]) == 4 + 2 + 6 + 1 - 2 and (0, 1, 319, 192) not in got["batch"]
    assert got["busy"] is False and got["at"] > 0


def test_hub_preview_draws_the_chosen_page(monkeypatch):
    from PIL import Image

    from hub import app as hub_app
    monkeypatch.setattr(hub_app, "_grid_cache", {})
    monkeypatch.setattr(hub_app, "_webcam_zones", lambda: {"wall": [448, 192], "full": [448, 130]})
    shade = {"Nor": 60, "Eas": 120, "Sou": 180, "Wes": 240}
    monkeypatch.setattr(hub_app, "_grid_still",
                        lambda src: np.full((90, 160, 3), shade.get(src["url"].rsplit("/", 1)[-1][3:6], 30), np.uint8))
    r = hub_app.webcams_places_preview({"places": PLACES, "shape": "wall", "scale": 1, "place": 0, "view": 2})
    im = np.asarray(Image.open(io.BytesIO(r.body)).convert("RGB"))
    assert im.shape == (192, 448, 3)
    assert int(im[60, 100, 0]) == 180 and int(im[30, 380, 0]) == 240          # the third view large, the fourth next
    assert hub_app.webcams_places_preview({"places": {}, "shape": "full", "scale": 2}).body[:4] == b"\x89PNG"
    odd = {"places": PLACES, "shape": [1], "scale": "big", "place": "x", "view": [2]}        # nonsense: the defaults
    assert hub_app.webcams_places_preview(odd).body[:4] == b"\x89PNG"


def test_places_validate():
    from hub import config
    cfg = lambda places: {"system": {}, "layout": {}, "modules": {"webcams": {"cams": {}, "places": places}}}
    config.validate(cfg(PLACES))
    config.validate(cfg({"list": []}))
    video = {"name": "X", "views": [{"name": "X", "source": {"type": "youtube", "url": "https://youtube.com/x"}}]}
    numbered = {"name": "X", "views": [{"name": 5, "source": _src("x")}]}
    assert cp.places_of({"list": [numbered]})[0]["views"][0]["name"] == "5"          # (the display copes all the same)
    for bad in ({"list": "x"}, {"view_sec": 5}, {"list": [numbered]}, {"list": [{"name": "X", "views": []}]}, {"list": [video]},
                {**PLACES, "view_sec": 0}, {"list": [PLACES["list"][2]] * 25}):
        with pytest.raises(config.ConfigError):
            config.validate(cfg(bad))
