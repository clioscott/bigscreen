"""The maps job keeps going when GeoMet is down or overloaded."""

import pytest
import requests

from hub.weather import radar, wms


class _Resp:
    status_code = 200


def test_breaker_opens_after_repeated_failures(monkeypatch):
    s = wms._Session()
    calls = []

    def boom(self, *a, **kw):
        calls.append(1)
        raise requests.ConnectionError("refused")

    monkeypatch.setattr(requests.Session, "request", boom)
    for _ in range(s.BREAK_AFTER):
        with pytest.raises(requests.ConnectionError):
            s.get("https://example.invalid")
    with pytest.raises(wms.GeoMetDown):
        s.get("https://example.invalid")
    assert len(calls) == s.BREAK_AFTER          # the last call never reached the network


def test_breaker_resets_on_success(monkeypatch):
    s = wms._Session()
    outcomes = iter([requests.Timeout("slow")] * (s.BREAK_AFTER - 1) + [None] + [requests.Timeout("slow")] * 2)

    def flaky(self, *a, **kw):
        e = next(outcomes)
        if e:
            raise e
        return _Resp()

    monkeypatch.setattr(requests.Session, "request", flaky)
    for _ in range(s.BREAK_AFTER - 1):
        with pytest.raises(requests.Timeout):
            s.get("x")
    assert s.get("x").status_code == 200
    assert s.fails == 0
    for _ in range(2):
        with pytest.raises(requests.Timeout):
            s.get("x")                           # not GeoMetDown: the count restarted


def test_archive_survives_missing_time_list(monkeypatch, tmp_path):
    monkeypatch.setattr(radar, "ARCHIVE", tmp_path)

    def down(layer, max_age=120):
        raise requests.ConnectionError("Connection refused")

    monkeypatch.setattr(wms, "layer_times", down)
    view = type("V", (), {"key": "k"})()
    added, errors = radar.update_archive(view, 48)
    assert added == 0
    assert errors and "radar times" in errors[0]


def test_archive_never_saves_a_frame_missing_layers(monkeypatch, tmp_path):
    from datetime import datetime, timezone

    import numpy as np

    monkeypatch.setattr(radar, "ARCHIVE", tmp_path)
    monkeypatch.setattr(wms, "layer_times", lambda layer, max_age=120: [datetime.now(timezone.utc)])

    def get_map(layer, view, when=None, style="", **kw):
        if layer != wms.RAIN[0]:
            raise wms.GeoMetDown("down")
        return np.zeros((2, 2, 4), np.uint8)

    monkeypatch.setattr(wms, "get_map", get_map)
    monkeypatch.setattr(wms, "decoder", lambda kind: type("D", (), {"decode": lambda self, a: np.zeros(a.shape[:2])})())
    view = type("V", (), {"key": "k"})()
    added, errors = radar.update_archive(view, 48)
    assert added == 0 and errors
    assert not list((tmp_path / "k").glob("*.npz"))


def test_point_values_do_not_turn_into_zeros_when_geomet_is_down(monkeypatch):
    from hub.weather import alert_data, alert_pages

    def down(*a, **kw):
        raise wms.GeoMetDown("down")

    monkeypatch.setattr(wms, "point_value", down)
    with pytest.raises(wms.GeoMetDown):
        alert_data._point("L", 0, 0, None)
    with pytest.raises(wms.GeoMetDown):
        alert_pages._value({"none": 0}, "L", 0, 0, None)
