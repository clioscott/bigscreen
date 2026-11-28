"""Space-Track as the satellite layers' source (hub/spacetrack.py, hub/jobs/sats.py): one request for the whole
catalogue, kept to their rules whatever goes wrong, and each layer picked out of it."""

import json
import os
import time

import pytest

from hub import spacetrack
from hub.jobs import sats

L1 = "1 {n:05d}U 20001A   26332.50000000  .00000000  00000-0  00000-0 0  9990"
L2 = "2 {n:05d}  53.0000 100.0000 0001000  90.0000 270.0000 15.06000000    10"
QUIET = 1_790_000_000 - 1_790_000_000 % 3600 + 15 * 60          # (a quarter past an hour)
WHO = {"identity": "IDENT-7Q@example.com", "password": "PASSW-9Z"}


def _three(name, n, tag=""):
    return f"0 {name}\n{L1.format(n=n)}{tag}\n{L2.format(n=n)}\n"


def _catalogue(extra=""):
    filler = "".join(_three(f"OBJECT {i}", 60000 + i) for i in range(spacetrack.MIN_OBJECTS))
    return (_three("STARLINK-1008", 44713) + _three("STARLINK-1008 DEB", 44999) + _three("FALCON 9 R/B", 45000)
            + _three("NAVSTAR 54 (USA 177)", 28190, tag="NEW") + _three("ONEWEB-0012", 44057) + extra + filler)


class _Answer:
    def __init__(self, status, text):
        self.status_code, self.text = status, text

    def iter_content(self, n):
        raw = self.text.encode()
        return (raw[i:i + n] for i in range(0, len(raw), n))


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
        if isinstance(page, BaseException):
            raise page
        return _Answer(*page)

    def post(self, url, data=None, timeout=None):
        assert data == WHO
        return self._answer(url)

    def get(self, url, timeout=None, stream=False):
        return self._answer(url)


def _logins():
    return sum("ajaxauth/login" in u for u in _Session.calls)


def _next_run():
    """The job runs as a new process every ten minutes: nothing in memory carries over."""
    spacetrack._tried.clear()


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
    spacetrack._tried.clear()
    sats._by_number.clear()
    _Session.calls, _Session.pages = [], {"login": (200, '""'), "class/gp": (200, _catalogue()), "logout": (200, "")}
    (tmp_path / "secrets" / "spacetrack.json").write_text(json.dumps(WHO))
    return tmp_path


def _everything_written(st):
    return " ".join(p.read_text(errors="replace") for p in (st / "cache").rglob("*") if p.is_file())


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
    assert not spacetrack.down(QUIET)
    _next_run()
    spacetrack.catalog(time.time() + 600)                      # (ten minutes on: the saved one)
    assert len(_Session.calls) == 3


def test_not_at_the_top_or_bottom_of_the_hour(st):
    hour = QUIET - 15 * 60
    for minute in (0, 1, 29, 30, 31, 58, 59):
        assert spacetrack.busy_minute(hour + minute * 60)
        assert spacetrack.catalog(hour + minute * 60) is None
    assert _Session.calls == [] and not spacetrack.busy_minute(hour + 7 * 60) and not spacetrack.busy_minute(QUIET)
    # (a job every ten minutes can't land on them every time)
    assert all(sum(spacetrack.busy_minute(hour + (m0 + 10 * k) * 60) for k in range(6)) <= 2 for m0 in range(10))


@pytest.mark.parametrize("pages,why,hours", [
    ({"login": (200, '{"Login":"Failed"}')}, "login", 24),
    ({"login": (401, "")}, "login", 24),
    ({"login": (503, "")}, "503", 2),
    ({"class/gp": (500, "oops")}, "500", 2),
    ({"class/gp": (200, "<html>You've violated your query rate limit</html>")}, "catalogue", 2),
    ({"class/gp": spacetrack.requests.ConnectTimeout("no answer")}, "ConnectTimeout", 2),
])
def test_anything_but_the_catalogue_and_its_left_alone_for_hours(st, pages, why, hours):
    _Session.pages.update(pages)
    assert spacetrack.catalog(QUIET) is None
    assert spacetrack.down(QUIET) and why in spacetrack.why_down()
    for later in (600, hours * 3600 - 600):                    # (later runs, up to the end of the wait: not asked)
        _next_run()
        assert spacetrack.catalog(QUIET + later) is None and _logins() == 1
    assert not spacetrack.down(QUIET + hours * 3600 + 5)
    written = _everything_written(st)
    assert "IDENT-7Q" not in written and "PASSW-9Z" not in written           # (nothing of the login kept anywhere)


def test_a_fetch_that_never_comes_back_isnt_made_again_by_the_next_runs(st):
    """The job is stopped at its time limit, mid-download: nothing after the request runs. The attempt was written
    down before it was made, so the runs that follow leave Space-Track alone."""
    class Killed(BaseException):
        pass

    _Session.pages["class/gp"] = Killed()
    with pytest.raises(Killed):
        spacetrack.catalog(QUIET)
    assert spacetrack.down(QUIET + 600) and "didn't finish" in spacetrack.why_down()
    _Session.pages["class/gp"] = (200, _catalogue())
    for later in (600, 1200, 3600):
        _next_run()
        assert spacetrack.catalog(QUIET + later) is None
    assert _logins() == 1
    _next_run()
    assert spacetrack.catalog(QUIET + spacetrack.RETRY_AFTER + 600) is not None and _logins() == 2


def test_a_slow_answer_is_given_up_on(st, monkeypatch):
    monkeypatch.setattr(spacetrack, "DEADLINE", -1)
    assert spacetrack.catalog(QUIET) is None and "too long" in spacetrack.why_down()


def test_one_try_a_run_even_when_nothing_can_be_written(st, monkeypatch):
    """A full disk: the catalogue can't be saved, nor the note that says to wait. Eleven layers still make one
    attempt between them, not eleven."""
    def full(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(spacetrack, "_leave_alone", lambda *a, **k: None)
    monkeypatch.setattr(type(spacetrack.catalog_file()), "write_text", full)
    for _layer in range(11):
        assert spacetrack.catalog(QUIET) is None
    assert _logins() == 1


def test_an_old_catalogue_is_used_while_space_track_is_away(st):
    spacetrack.catalog(QUIET)
    p = spacetrack.catalog_file()
    old = time.time() - spacetrack.TTL - 60
    os.utime(p, (old, old))
    _Session.pages["class/gp"] = (503, "")
    _next_run()
    hour = int(time.time()) - int(time.time()) % 3600
    rows, age = spacetrack.catalog(hour + 15 * 60 + spacetrack.TTL)       # (some quiet minute later)
    assert len(rows) > spacetrack.MIN_OBJECTS and age > spacetrack.TTL and spacetrack.down(hour + 15 * 60 + spacetrack.TTL)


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
    assert [n for n, _a, _b in got] == ["GPS BIIR-11 (PRN 19)"]            # CelesTrak's name; the one Space-Track no
    assert got[0][1].endswith("NEW")                                       # longer has isn't shown; fresh elements
    kept = sats._tles((st / "gps.tle").read_text())
    assert [n for n, _a, _b in kept] == ["GPS BIIR-11 (PRN 19)", "GPS GONE (PRN 99)"]   # (but stays on the list)
    assert kept[0][1].endswith("NEW")


def test_celestraks_list_is_asked_for_again_once_a_week_and_only_once(st, monkeypatch):
    monkeypatch.setattr(spacetrack, "busy_minute", lambda now=None: False)
    (st / "gps.tle").write_text(f"GPS BIIR-11 (PRN 19)\n{L1.format(n=28190)}\n{L2.format(n=28190)}\n")
    asked = []

    class R:
        status_code = 200
        text = (f"GPS BIIR-11 (PRN 19)\n{L1.format(n=28190)}\n{L2.format(n=28190)}\n"
                f"GPS NEW ONE (PRN 01)\n{L1.format(n=44713)}\n{L2.format(n=44713)}\n")

        def raise_for_status(self):
            pass

    monkeypatch.setattr(sats.requests, "get", lambda url, **k: asked.append(url) or R())
    assert len(sats.elements("gps")) == 1 and asked == []      # (the list there is will do for the first week)
    stamp = st / "gps.listed"
    os.utime(stamp, (time.time() - sats.LIST_TTL - 60,) * 2)
    assert [n for n, _a, _b in sats.elements("gps")] == ["GPS BIIR-11 (PRN 19)", "GPS NEW ONE (PRN 01)"]
    sats.elements("gps")
    assert len(asked) == 1

    def refuse(url, **k):
        asked.append(url)
        raise sats.requests.ConnectTimeout("no answer")

    monkeypatch.setattr(sats.requests, "get", refuse)          # (a week on, CelesTrak away: one try, the list kept)
    os.utime(stamp, (time.time() - sats.LIST_TTL - 60,) * 2)
    assert len(sats.elements("gps")) == 2 and len(sats.elements("gps")) == 2 and len(asked) == 2


def test_a_layer_with_no_list_yet_still_asks_celestrak_for_it(st, monkeypatch):
    monkeypatch.setattr(spacetrack, "busy_minute", lambda now=None: False)
    asked = []

    class R:
        status_code, text = 200, f"GOES 18\n{L1.format(n=51850)}\n{L2.format(n=51850)}\n"

        def raise_for_status(self):
            pass

    monkeypatch.setattr(sats.requests, "get", lambda url, **k: asked.append(url) or R())
    assert [n for n, _a, _b in sats.elements("goes")] == ["GOES 18"] and len(asked) == 1


def test_the_jobs_summary_says_where_the_elements_came_from(st, monkeypatch):
    monkeypatch.setattr(spacetrack, "busy_minute", lambda now=None: False)
    monkeypatch.setattr(sats, "write_home", lambda cfg: None)
    monkeypatch.setattr(sats, "write", lambda k, tles, now, extra=0: (len(tles), 0))
    monkeypatch.setattr(sats.paths, "DATA_DIR", st / "data")
    cfg = {"modules": {"iss_map": {"map": {"sats": {"starlink": {"on": True}}}}}}
    got = sats.run(cfg)
    assert got["ok"] and got["starlink"] == "1 sats" and got["elements"].startswith("Space-Track's, 0 h") \
        and "degraded" not in got
    os.utime(spacetrack.catalog_file(), (time.time() - spacetrack.TTL - 3600,) * 2)
    _Session.pages["class/gp"] = (503, "")
    _next_run()
    got = sats.run(cfg)
    assert got["ok"] and "Space-Track isn't answering" in got["degraded"] and "503" in got["degraded"]
    written = json.dumps(got) + _everything_written(st)
    assert "IDENT-7Q" not in written and "PASSW-9Z" not in written
