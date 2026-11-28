"""Space-Track as the satellite layers' source (hub/spacetrack.py, hub/jobs/sats.py): one request for the whole
catalogue, kept to their rules, and each layer picked out of it."""

import json
import os
import time

import pytest

from hub import spacetrack
from hub.jobs import sats

L1 = "1 {n:05d}U 20001A   26332.50000000  .00000000  00000-0  00000-0 0  9990"
L2 = "2 {n:05d}  53.0000 100.0000 0001000  90.0000 270.0000 15.06000000    10"
QUIET = 1_790_000_000 - 1_790_000_000 % 3600 + 15 * 60          # (a quarter past an hour)


def _three(name, n, tag=""):
    return f"0 {name}\n{L1.format(n=n)}{tag}\n{L2.format(n=n)}\n"


def _catalogue(extra=""):
    filler = "".join(_three(f"OBJECT {i}", 60000 + i) for i in range(spacetrack.MIN_OBJECTS))
    return (_three("STARLINK-1008", 44713) + _three("STARLINK-1008 DEB", 44999) + _three("FALCON 9 R/B", 45000)
            + _three("NAVSTAR 54 (USA 177)", 28190, tag="NEW") + _three("ONEWEB-0012", 44057) + extra + filler)


class _Session:
    """Stands in for requests.Session: logs what was asked for and answers from ``pages``."""
    calls, pages = [], {}

    def __init__(self):
        self.headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def _answer(self, url):
        _Session.calls.append(url)
        page = next((v for k, v in _Session.pages.items() if k in url), (200, ""))
        if isinstance(page, Exception):
            raise page
        return type("R", (), {"status_code": page[0], "text": page[1]})()

    def post(self, url, data=None, timeout=None):
        assert set(data) == {"identity", "password"}
        return self._answer(url)

    def get(self, url, timeout=None):
        return self._answer(url)


@pytest.fixture
def st(tmp_path, monkeypatch):
    (tmp_path / "secrets").mkdir()
    (tmp_path / "cache").mkdir()
    monkeypatch.setattr(spacetrack.paths, "SECRETS_DIR", tmp_path / "secrets")
    monkeypatch.setattr(spacetrack.paths, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(spacetrack.requests, "Session", _Session)
    monkeypatch.setattr(sats, "cache_dir", lambda: tmp_path)
    monkeypatch.setattr(sats.requests, "get", lambda *a, **k: pytest.fail("CelesTrak asked"))
    spacetrack._parsed.clear()
    sats._by_number.clear()
    _Session.calls, _Session.pages = [], {"login": (200, '""'), "class/gp": (200, _catalogue()), "logout": (200, "")}
    (tmp_path / "secrets" / "spacetrack.json").write_text(json.dumps({"identity": "me@example.com", "password": "x"}))
    return tmp_path


def test_nothing_is_asked_without_a_login(st):
    (st / "secrets" / "spacetrack.json").unlink()
    assert not spacetrack.configured() and spacetrack.catalog(QUIET) is None and _Session.calls == []
    (st / "secrets" / "spacetrack.json").write_text('{"identity": "", "password": "x"}')
    assert not spacetrack.configured()


def test_the_catalogue_is_one_query_between_a_login_and_a_logout_then_kept(st):
    rows, age = spacetrack.catalog(QUIET)
    assert age == 0 and len(rows) == spacetrack.MIN_OBJECTS + 5 and rows[0][0] == "STARLINK-1008"
    assert [u.split("space-track.org")[1][:14] for u in _Session.calls] == ["/ajaxauth/logi", "/basicspacedat", "/ajaxauth/logo"]
    assert "decay_date/null-val" in _Session.calls[1] and "format/3le" in _Session.calls[1]
    spacetrack.catalog(time.time() + 600)                      # (ten minutes on: the saved one)
    assert len(_Session.calls) == 3


def test_not_at_the_top_or_bottom_of_the_hour(st):
    hour = QUIET - 15 * 60
    for minute in (0, 1, 29, 30, 31, 58, 59):
        assert spacetrack.busy_minute(hour + minute * 60)
        assert spacetrack.catalog(hour + minute * 60) is None
    assert _Session.calls == [] and not spacetrack.busy_minute(hour + 7 * 60) and not spacetrack.busy_minute(QUIET)


@pytest.mark.parametrize("pages,why", [
    ({"login": (200, '{"Login":"Failed"}')}, "login"),
    ({"login": (401, "")}, "login"),
    ({"class/gp": (500, "oops")}, "500"),
    ({"class/gp": (200, "<html>You've violated your query rate limit</html>")}, "catalogue"),
    ({"class/gp": spacetrack.requests.ConnectTimeout("no answer")}, "ConnectTimeout"),
])
def test_anything_but_the_catalogue_and_its_left_alone_for_hours(st, pages, why):
    _Session.pages.update(pages)
    assert spacetrack.catalog(QUIET) is None
    assert spacetrack.down() and why in spacetrack.why_down()
    n = len(_Session.calls)
    assert spacetrack.catalog(QUIET + 600) is None and len(_Session.calls) == n     # not asked again
    assert "x" not in spacetrack.why_down().replace("example", "")                   # (nothing of the login in it)
    mark = st / "cache" / "spacetrack" / "down"
    os.utime(mark, (time.time() - spacetrack.RETRY_AFTER - 5,) * 2)
    assert not spacetrack.down()


def test_an_old_catalogue_is_used_while_space_track_is_away(st):
    spacetrack.catalog(QUIET)
    p = spacetrack.catalog_file()
    old = time.time() - spacetrack.TTL - 60
    os.utime(p, (old, old))
    _Session.pages["class/gp"] = (503, "")
    hour = int(time.time()) - int(time.time()) % 3600
    rows, age = spacetrack.catalog(hour + 15 * 60 + spacetrack.TTL)       # (some quiet minute later)
    assert len(rows) > spacetrack.MIN_OBJECTS and age > spacetrack.TTL and spacetrack.down()


def test_a_growing_network_is_the_satellites_named_for_it(st, monkeypatch):
    monkeypatch.setattr(spacetrack, "busy_minute", lambda now=None: False)
    got = sats.elements("starlink")
    assert [n for n, _a, _b in got] == ["STARLINK-1008"]       # (not its debris, not the rocket)
    assert [n for n, _a, _b in sats.elements("oneweb")] == ["ONEWEB-0012"]
    assert sats.elements("lightspeed") == []                   # (nothing of it in orbit yet: empty, not an error)
    assert sats._tles((st / "starlink.tle").read_text()) == got
    assert len(_Session.calls) == 3                            # one catalogue for all of them


def test_the_other_layers_keep_celestraks_list_and_names_with_fresh_elements(st, monkeypatch):
    monkeypatch.setattr(spacetrack, "busy_minute", lambda now=None: False)
    saved = (f"GPS BIIR-11 (PRN 19)\n{L1.format(n=28190)}\n{L2.format(n=28190)}\n"
             f"GPS GONE (PRN 99)\n{L1.format(n=11111)}\n{L2.format(n=11111)}\n")
    (st / "gps.tle").write_text(saved)
    old = time.time() - 3 * 86400
    os.utime(st / "gps.tle", (old, old))
    got = sats.elements("gps")
    assert [n for n, _a, _b in got] == ["GPS BIIR-11 (PRN 19)", "GPS GONE (PRN 99)"]   # CelesTrak's names and list
    assert got[0][1].endswith("NEW") and not got[1][1].endswith("NEW")     # the catalogue's elements where it has them
    assert "NEW" in (st / "gps.tle").read_text()


def test_a_layer_with_no_list_yet_still_asks_celestrak_for_it(st, monkeypatch):
    monkeypatch.setattr(spacetrack, "busy_minute", lambda now=None: False)
    asked = []

    class R:
        status_code, text = 200, f"GOES 18\n{L1.format(n=51850)}\n{L2.format(n=51850)}\n"

        def raise_for_status(self):
            pass

    monkeypatch.setattr(sats.requests, "get", lambda url, **k: asked.append(url) or R())
    assert [n for n, _a, _b in sats.elements("goes")] == ["GOES 18"] and len(asked) == 1
