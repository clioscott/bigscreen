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
