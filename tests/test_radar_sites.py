"""Radar coverage shading and site markers on the precipitation maps (hub/weather/radarsites.py)."""

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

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


def test_a_bad_dim_value_falls_back_to_the_default(monkeypatch):
    view = View(SOUTH_BC, 224, 134)
    monkeypatch.setattr(tracks.wms, "layer_times", lambda layer: [])
    monkeypatch.setattr(tracks, "_wms_frame", lambda *a: np.zeros((134, 224, 4), np.uint8))
    for bad in (None, "dark"):
        assert tracks._radar_sites({"radar_sites": {"enabled": True, "dim": bad}}, view, lambda m: None)[1] == radarsites.DIM


# --- through render_track -------------------------------------------------------------------------------------------
CFG = {"layout": {}, "modules": {"weather_maps": {"areas": {"pnw": {"center": [49.2, -123.12], "km_per_px": 6.4}}}}}
W, H = 224, 130                                   # the half zone of the default layout
RAIN_COLOUR = (0x11, 0x8a, 0x1e)                  # 3 mm/h on the default rain palette


@pytest.fixture
def render(monkeypatch, tmp_path):
    """render_track with the network and the archive stubbed: a flat grey basemap, steady 3 mm/h rain everywhere,
    GeoMet coverage = the left half of the map. Returns frames (n, h, w, 3) for a track."""
    t0 = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=12)
    times = [t0, t0 + timedelta(minutes=6)]
    rain = np.full((H, W), 3.0, np.float32)
    rain[:, ::2] = 0                              # every other column dry, so the map shows through
    cov = np.zeros((H, W, 4), np.uint8)
    cov[:, : W // 2, 3] = 128
    monkeypatch.setattr(tracks, "ANIM_DIR", tmp_path)
    monkeypatch.setattr(tracks, "render_basemap", lambda view, style: np.full((view.h, view.w, 3), 100, np.uint8))
    monkeypatch.setattr(tracks.carto, "render_overlay", lambda *a, **k: None)
    monkeypatch.setattr(tracks.radar, "archive_times", lambda view: times)
    monkeypatch.setattr(tracks.radar, "load_frame", lambda view, t, crop=None: (
        rain, np.zeros_like(rain), np.full(rain.shape, tracks.wms.PT_NONE, np.uint8)))
    monkeypatch.setattr(tracks.wms, "layer_times", lambda layer: times)
    asked = []

    def wms_frame(layer, view, t, style, scale):
        asked.append(layer)
        return cov

    monkeypatch.setattr(tracks, "_wms_frame", wms_frame)
    monkeypatch.setattr(tracks.forecast, "precip_forecast", lambda view, hours, step: [
        (times[-1] + timedelta(hours=1), rain, np.zeros_like(rain))])
    monkeypatch.setattr(tracks.forecast, "run_times", lambda: [times[-1]])
    monkeypatch.setattr(tracks.forecast, "prune", lambda: None)

    def go(track):
        asked.clear()
        res = tracks.render_track("t", {"area": "pnw", "size": "half", **track}, CFG, log=lambda m: None)
        assert res["ok"], res
        return np.fromfile(tmp_path / "t.bin", np.uint8).reshape(-1, H, W, 3), list(asked)
    return go


LOOP = {"kind": "loop", "layers": [{"type": "radar"}], "window_min": 60, "step_min": 6}


@pytest.mark.parametrize("track", [LOOP, {"kind": "accumulation", "window_hours": 1, "step_min": 6}])
def test_switched_off_the_frames_are_exactly_as_before(render, track):
    plain, asked = render(track)
    off, _ = render({**track, "radar_sites": {"enabled": False}})
    assert (plain == off).all() and radarsites.COVERAGE[0] not in asked


def test_a_loop_is_shaded_outside_geomets_coverage_under_the_rain_with_markers_on_top(render):
    plain, _ = render(LOOP)
    on, asked = render({**LOOP, "radar_sites": {"enabled": True, "dim": 0.5}})
    assert radarsites.COVERAGE[0] in asked and len(on) == len(plain) == 2
    marks = radarsites.markers(View(dict(SOUTH_BC), W, H))[..., 3] > 0
    assert marks.any()
    fr, was = on[-1], plain[-1]
    wet = (was == RAIN_COLOUR).all(axis=2)
    edge_col = W // 2 - 1
    inside = np.zeros((H, W), bool)
    inside[:, :edge_col] = True
    outside = np.zeros((H, W), bool)
    outside[:, W // 2:] = True
    assert (fr[inside & ~marks] == was[inside & ~marks]).all()                  # covered: untouched
    assert (fr[outside & ~wet & ~marks] == 50).all()                            # outside, dry: basemap at half
    assert (fr[outside & wet & ~marks] == RAIN_COLOUR).all()                    # the rain itself is never dimmed
    assert (fr[:, edge_col][~wet[:, edge_col] & ~marks[:, edge_col]] == radarsites.EDGE).all()
    assert (fr[marks] != was[marks]).any(axis=1).all() and not (fr[marks] == RAIN_COLOUR).all(axis=1).any()


def test_forecast_maps_and_loops_without_radar_never_get_it(render):
    for track in ({"kind": "forecast", "window_hours": 2},
                  {"kind": "loop", "layers": [{"type": "wms", "layer": "X", "time": "static"}]}):
        plain, _ = render(track)
        on, asked = render({**track, "radar_sites": {"enabled": True}})
        assert (plain == on).all() and radarsites.COVERAGE[0] not in asked
