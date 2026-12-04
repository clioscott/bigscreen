"""Radar coverage shading and site markers on the precipitation maps (hub/weather/radarsites.py)."""

import numpy as np

from hub.weather import radarsites, tracks
from hub.weather.geo import View

SOUTH_BC = {"id": "pnw", "center": [49.2, -123.12], "km_per_px": 6.4}
ALDERGROVE = {"id": "CASAG", "name": "Aldergrove", "lat": 49.0166, "lon": -122.487, "net": "ca"}
SEATTLE = {"id": "KATX", "name": "Seattle", "lat": 48.1946, "lon": -122.4957, "net": "us"}


def test_the_site_list_has_both_networks_and_no_duplicates():
    sites = radarsites.load_sites()
    ids = [s["id"] for s in sites]
    assert len(ids) == len(set(ids))
    assert {"CASAG", "CASHP", "CASSS", "KATX", "KLGX"} <= set(ids)
    assert {s["net"] for s in sites} == {"ca", "us"}
    assert all(-90 <= s["lat"] <= 90 and -180 <= s["lon"] <= 180 for s in sites)


def test_only_sites_inside_the_view_get_a_marker():
    view = View(SOUTH_BC, 224, 134)
    far = {"id": "KXXX", "name": "Far away", "lat": 30.0, "lon": -90.0, "net": "us"}
    found = radarsites.sites_in_view(view, [ALDERGROVE, far])
    assert [s["id"] for s, _, _ in found] == ["CASAG"]
    layer = radarsites.markers(view, [ALDERGROVE, far])
    _, x, y = found[0]
    assert tuple(layer[y, x]) == (255, 255, 255, 255)                     # white centre
    assert tuple(layer[y, x + 1]) == (*radarsites.MARK["ca"], 255)        # network colour
    assert tuple(layer[y, x + 2]) == (0, 0, 0, 255)                       # black rim
    assert int((layer[..., 3] > 0).sum()) == 13                           # one 5-px diamond, nothing else


def test_a_marker_at_the_edge_of_the_view_is_clipped_not_wrapped():
    view = View(SOUTH_BC, 224, 134)
    lon, lat = view.lonlat_grid()
    corner = {"id": "KCRN", "name": "Corner", "lat": float(lat[0, 0]), "lon": float(lon[0, 0]), "net": "us"}
    layer = radarsites.markers(view, [corner])
    ys, xs = np.nonzero(layer[..., 3])
    assert len(xs) == 6 and xs.max() <= 2 and ys.max() <= 2


def test_nominal_coverage_is_each_networks_range_around_its_sites():
    view = View(SOUTH_BC, 224, 134)
    cov = radarsites.nominal_coverage(view, [ALDERGROVE])
    lon, lat = view.lonlat_grid()
    d = radarsites.dist_km(lon, lat, ALDERGROVE["lon"], ALDERGROVE["lat"])
    assert cov[d < 230].all() and not cov[d > 250].any()
    both = radarsites.nominal_coverage(view, [ALDERGROVE, SEATTLE])
    assert both.sum() > cov.sum() and both[cov].all()
    assert not radarsites.nominal_coverage(view, []).any()


def test_shading_darkens_only_outside_the_coverage_and_lines_its_edge():
    img = np.full((10, 20, 3), 200, np.uint8)
    cov = np.zeros((10, 20), bool)
    cov[:, :10] = True
    out = radarsites.shade(img, cov, 0.5)
    assert (out[:, :9] == 200).all()                                      # covered: untouched
    assert (out[:, 9] == radarsites.EDGE).all()                           # the coverage's last column: the line
    assert (out[:, 10:] == 100).all()                                     # outside: half as bright
    assert (img == 200).all()                                             # the frame passed in is not modified


def test_full_coverage_draws_no_edge_along_the_views_border():
    img = np.full((10, 20, 3), 200, np.uint8)
    assert (radarsites.shade(img, np.ones((10, 20), bool)) == 200).all()


def test_a_track_without_the_option_gets_no_overlay():
    view = View(SOUTH_BC, 224, 134)
    assert tracks._radar_sites({}, view) is None
    assert tracks._radar_sites({"radar_sites": {"enabled": False}}, view) is None


def test_coverage_falls_back_to_nominal_ranges_when_geomet_fails(monkeypatch):
    view = View(SOUTH_BC, 224, 134)

    def down(*a, **k):
        raise OSError("GeoMet unreachable")
    monkeypatch.setattr(tracks.wms, "layer_times", down)
    logged = []
    cov, dim, marks = tracks._radar_sites({"radar_sites": {"enabled": True, "dim": 0.3}}, view, logged.append)
    assert (cov == radarsites.nominal_coverage(view)).all() and cov.any() and not cov.all()
    assert dim == 0.3 and marks.shape == (134, 224, 4) and marks[..., 3].any()
    assert logged and "GeoMet unreachable" in logged[0]


def test_an_empty_coverage_answer_does_not_black_the_map_out(monkeypatch):
    view = View(SOUTH_BC, 224, 134)
    monkeypatch.setattr(tracks.wms, "layer_times", lambda layer: [])
    monkeypatch.setattr(tracks, "_wms_frame", lambda *a: np.zeros((134, 224, 4), np.uint8))
    cov, _, _ = tracks._radar_sites({"radar_sites": {"enabled": True}}, view)
    assert cov.any()
