"""Space-Track as the satellite layers' source (hub/spacetrack.py, hub/jobs/sats.py): one request for the whole
catalogue, kept to their rules whatever goes wrong, and each layer picked out of it."""

import json
import os
import time

import pytest

from hub import gcat, spacetrack
from hub.jobs import iss, sats

L1 = "1 {n:05d}U 20001A   26332.50000000  .00000000  00000-0  00000-0 0  9990"
L2 = "2 {n:05d}  53.0000 100.0000 0001000  90.0000 270.0000 15.06000000    10"
QUIET = 1_790_000_000 - 1_790_000_000 % 3600 + 15 * 60          # (a quarter past an hour)
WHO = {"identity": "IDENT-7Q@example.com", "password": "PASSW-9Z"}


def _three(name, n, tag=""):
    return f"0 {name}\n{L1.format(n=n)}{tag}\n{L2.format(n=n)}\n"


def _catalogue(extra=""):
    filler = "".join(_three(f"OBJECT {i}", 70000 + i) for i in range(spacetrack.MIN_OBJECTS))
    return (_three("STARLINK-1008", 44713) + _three("STARLINK-1008 DEB", 44999) + _three("FALCON 9 R/B", 45000)
            + _three("NAVSTAR 54 (USA 177)", 28190, tag="NEW") + _three("ONEWEB-0012", 44057)
            + _three("NAVSTAR 43 (USA 132)", 24876)            # (retired, still in its orbit under the same name)
            + _three("NAVSTAR 99 (USA 999)", 59001)            # (launched after the list was made)
            + _three("NAVSTAR 99 DEB", 59002)
            + _three("IRIDIUM 33", 24946) + _three("IRIDIUM 106", 41917) + _three("IRIDIUM 914", 24836)
            + _three("ISS (ZARYA)", 25544) + _three("ISS (NAUKA)", 49044) + _three("CSS (TIANHE-1)", 48274)
            + _three("TDRS 11", 39070) + _three("TDRS 3", 19548) + _three("LUCH 5V", 39727) + _three("LUCH (OLYMP) 2", 55841)
            + _three("TIANLIAN-2 03", 53100) + _three("TIANLIAN 1-04", 41869) + extra + filler)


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
    monkeypatch.setattr(gcat.requests, "get", lambda *a, **k: pytest.fail("GCAT asked"))
    gcat._parsed.clear()
    monkeypatch.setattr(iss, "cache_dir", lambda: tmp_path)
    spacetrack._parsed.clear()
    spacetrack._tried.clear()
    sats._index.clear()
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
    assert age == 0 and len(rows) > spacetrack.MIN_OBJECTS and rows[0][0] == "STARLINK-1008"
    assert [u.split("space-track.org")[1][:14] for u in _Session.calls] == [
        "/ajaxauth/logi", "/basicspacedat", "/basicspacedat", "/ajaxauth/logo"]     # (and who owns what, daily)
    assert "decay_date/null-val" in _Session.calls[1] and "format/3le" in _Session.calls[1]
    assert not spacetrack.down(QUIET)
    _next_run()
    spacetrack.catalog(time.time() + 600)                      # (ten minutes on: the saved one)
    assert len(_Session.calls) == 4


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


def test_a_network_is_the_satellites_named_for_it(st, monkeypatch):
    monkeypatch.setattr(spacetrack, "busy_minute", lambda now=None: False)
    got = sats.elements("starlink")
    assert [n for n, _a, _b in got] == ["STARLINK-1008"]       # (not its debris, not the rocket)
    assert [n for n, _a, _b in sats.elements("oneweb")] == ["ONEWEB-0012"]
    assert sats.elements("lightspeed") == []                   # (nothing of it in orbit yet: empty, not an error)
    assert [n for n, _a, _b in sats.elements("iridium")] == ["IRIDIUM 106"]   # (the current generation: 100-199)
    assert sats._tles((st / "starlink.tle").read_text()) == got
    assert _logins() == 1                                      # one catalogue for all of them


def test_a_navigation_fleet_is_its_listed_working_satellites_and_any_launched_since(st, monkeypatch):
    monkeypatch.setattr(spacetrack, "busy_minute", lambda now=None: False)
    got = sats.elements("gps")
    names = [n for n, _a, _b in got]
    assert names == ["GPS BIIR-11 (PRN 19)", "NAVSTAR 99 (USA 999)"]       # the list's name for the one it has (the
    assert got[0][1].endswith("NEW")                                       # rest aren't in this little catalogue);
    #                                             not the retired NAVSTAR 43; the new one, by its number; no debris
    from common import satlayers
    lists = satlayers.lists()
    retired = lists.pop("retired")
    assert set(lists) == {"gps", "galileo", "glonass", "beidou", "goes"} and set(retired) <= set(lists)
    assert all(isinstance(i, int) and isinstance(n, str) and n for rows in lists.values() for i, n in rows)
    assert all(len({i for i, _n in rows}) == len(rows) for rows in lists.values())
    assert all(sum((("names" in L), (k in lists), ("rest" in L))) == 1 for k, L in satlayers.LAYERS.items())

    # the newest one retires: off the list and onto ``retired``, and the rule for newer ones doesn't bring it back
    rows = spacetrack.saved() + [("NAVSTAR 98 (USA 998)", L1.format(n=58001), L2.format(n=58001))]
    gone = {**lists, "gps": [r for r in lists["gps"] if r[0] != 28190] + [[59001, "GPS NEWEST (PRN 33)"]],
            "retired": {"gps": [59001]}}
    gone["gps"] = [r for r in gone["gps"] if r[0] != 59001] + [[28190, "GPS BIIR-11 (PRN 19)"]]
    monkeypatch.setattr(sats, "satlists", lambda: gone)
    assert [n for n, _a, _b in sats.from_catalog("gps", rows)] == ["GPS BIIR-11 (PRN 19)"]   # (98 < 99: not newer)


def test_without_a_catalogue_a_layer_is_as_last_saved_or_says_why(st):
    (st / "secrets" / "spacetrack.json").unlink()
    with pytest.raises(RuntimeError, match="no Space-Track login"):
        sats.elements("gps")
    (st / "gps.tle").write_text(f"GPS BIIR-11 (PRN 19)\n{L1.format(n=28190)}\n{L2.format(n=28190)}\n")
    assert [n for n, _a, _b in sats.elements("gps")] == ["GPS BIIR-11 (PRN 19)"]
    (st / "secrets" / "spacetrack.json").write_text(json.dumps(WHO))
    _Session.pages["class/gp"] = (503, "")
    hour = int(time.time()) - int(time.time()) % 3600
    assert spacetrack.catalog(hour + 15 * 60) is None
    with pytest.raises(RuntimeError, match="no elements from Space-Track yet .*503"):
        sats.elements("starlink")


def test_the_iss_job_reads_the_station_tiangong_and_the_relays_from_the_same_catalogue(st, monkeypatch):
    with pytest.raises(RuntimeError, match="no elements from Space-Track yet"):
        iss.elements()                                         # (it never fetches: the satellites job does)
    assert _Session.calls == []
    spacetrack.catalog(QUIET)
    n = len(_Session.calls)
    l1, l2 = iss.elements()
    assert l1[2:7] == "25544" and l2[2:7] == "25544"           # (Zarya, not the other modules)
    assert iss.catalog_elements("css.tle", lambda nm, a: nm if iss._number(a, iss.CSS_ID) else None)[0][0] == "CSS (TIANHE-1)"
    found = iss.catalog_elements("relays.tle", lambda nm, a: iss.relay_name(nm)[1] if iss.relay_name(nm) else None)
    assert sorted(nm for nm, _a, _b in found) == ["LUCH-5V", "TDRS 11", "TDRS 3", "TIANLIAN 2-03"]
    assert [iss.relay_name(x) for x in ("TDRS 13", "LUCH 5A", "LUCH-5B", "TIANLIAN 2-01", "TIANLIAN-2 05", "LUCH (OLYMP) 2",
                                        "TIANLIAN 1-04", "TDRS 11 DEB")] == [
        ("tdrs", "TDRS 13"), ("luch", "LUCH-5A"), ("luch", "LUCH-5B"), ("tianlian", "TIANLIAN 2-01"),
        ("tianlian", "TIANLIAN 2-05"), None, None, None]
    assert len(_Session.calls) == n
    # a catalogue without the station (no elements for it in ten days): the copy it kept, which stays
    spacetrack.catalog_file().write_text(_three("OBJECT A", 70001))
    os.utime(spacetrack.catalog_file(), (time.time() + 5,) * 2)
    assert iss.elements() == (l1, l2) and "25544" in (st / "iss.tle").read_text()
    with pytest.raises(RuntimeError, match="nothing for nope.tle"):
        iss.catalog_elements("nope.tle", lambda nm, a: None)
    spacetrack.catalog_file().unlink()                         # (no catalogue at all: the same)
    spacetrack._parsed.clear()
    assert iss.elements() == (l1, l2)


def test_the_jobs_summary_says_where_the_elements_came_from(st, monkeypatch):
    monkeypatch.setattr(spacetrack, "busy_minute", lambda now=None: False)
    monkeypatch.setattr(sats, "write_home", lambda cfg: None)
    monkeypatch.setattr(sats, "write", lambda k, tles, now, extra=0, **kw: (len(tles), 0))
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
    (st / "secrets" / "spacetrack.json").unlink()              # (the login taken away: the saved layers, and it says)
    _next_run()
    got = sats.run(cfg)
    assert got["ok"] and "no Space-Track login" in got["degraded"]


def test_the_catalogue_is_fetched_even_with_no_layers_switched_on(st, monkeypatch):
    monkeypatch.setattr(spacetrack, "busy_minute", lambda now=None: False)
    monkeypatch.setattr(sats, "write_home", lambda cfg: None)
    monkeypatch.setattr(sats.paths, "DATA_DIR", st / "data")
    got = sats.run({"modules": {}})
    assert got.get("skipped") and spacetrack.saved() and "degraded" not in got   # (the ISS job needs it all the same)
    (st / "secrets" / "spacetrack.json").unlink()              # (and it still says when the catalogue's in trouble)
    assert "no Space-Track login" in sats.run({"modules": {}})["degraded"]


SATCAT = ("INTLDES,NORAD_CAT_ID,OBJECT_TYPE,SATNAME,COUNTRY\n"
          '"2019-074A","44713","PAYLOAD","STARLINK-1008","US"\n"1999-025ABC","44999","DEBRIS","STARLINK-1008 DEB","US"\n'
          '"2019-074C","45000","ROCKET BODY","FALCON 9 R/B","US"\n"1979-070A","58002","PAYLOAD","MOLNIYA 1-56","CIS"\n'
          '"2002-022A","58003","PAYLOAD","AQUA","US"\n"2026-001A","58004","PAYLOAD","OBJECT J","TBD"\n'
          '"1999-025XYZ","58005","DEBRIS","FENGYUN 1C DEB","PRC"\n"2026-001B","58006","UNKNOWN","OBJECT K","TBD"\n')


def _with_satcat():
    _Session.pages["class/gp"] = (200, _catalogue(
        _three("MOLNIYA 1-56", 58002) + _three("AQUA", 58003) + _three("OBJECT J", 58004)
        + _three("FENGYUN 1C DEB", 58005) + _three("OBJECT K", 58006)))
    _Session.pages["class/satcat"] = (200, SATCAT + "".join(f'"x","{70000 + i}","DEBRIS","OBJECT {i}","US"\n'
                                                           for i in range(spacetrack.MIN_OBJECTS)))


def test_who_owns_what_is_asked_for_in_the_same_visit_once_a_day(st, monkeypatch):
    monkeypatch.setattr(spacetrack, "busy_minute", lambda now=None: False)
    _with_satcat()
    spacetrack.catalog(QUIET)
    assert [("satcat" in u) for u in _Session.calls] == [False, False, True, False] and _logins() == 1
    own = spacetrack.owners()
    assert own[58002][:2] == ("CIS", "PAYLOAD") and own[45000][:2] == ("US", "ROCKET BODY") and own[58005][:2] == ("PRC", "DEBRIS")
    old = time.time() - spacetrack.TTL - 60                    # (six hours on: the catalogue again, not this)
    os.utime(spacetrack.catalog_file(), (old, old))
    _next_run()
    spacetrack.catalog()
    assert sum("satcat" in u for u in _Session.calls) == 1 and _logins() == 2
    # it not coming is no failure: the catalogue is kept, and it's asked for again with the next one
    os.utime(spacetrack.catalog_file(), (old, old))
    os.utime(spacetrack.satcat_file(), (time.time() - spacetrack.SATCAT_TTL - 60,) * 2)
    _Session.pages["class/satcat"] = (500, "oops")
    _next_run()
    assert spacetrack.catalog()[1] == 0 and not spacetrack.down() and sum("satcat" in u for u in _Session.calls) == 1
    os.utime(st / "cache" / "spacetrack" / "satcat.asked", (time.time() - spacetrack.SATCAT_TTL - 60,) * 2)
    os.utime(spacetrack.catalog_file(), (old, old))            # (a day since it was last asked for: once more)
    _next_run()
    assert spacetrack.catalog()[1] == 0 and not spacetrack.down() and sum("satcat" in u for u in _Session.calls) == 2
    os.utime(spacetrack.catalog_file(), (old, old))            # (it failed: not again with the next catalogue)
    _next_run()
    spacetrack.catalog()
    assert sum("satcat" in u for u in _Session.calls) == 2 and _logins() == 5
    assert spacetrack.owners()[58002][:2] == ("CIS", "PAYLOAD")    # (the one it had)


def test_everything_else_is_three_layers_by_kind_each_object_with_its_owners_flag(st, monkeypatch):
    monkeypatch.setattr(spacetrack, "busy_minute", lambda now=None: False)
    _with_satcat()
    others = [n for n, _a, _b in sats.elements("others")]
    assert "MOLNIYA 1-56" in others and "AQUA" in others and "OBJECT J" in others and "OBJECT K" in others
    assert not any(n.startswith(("STARLINK", "ONEWEB", "IRIDIUM 106")) or n.startswith("NAVSTAR 54") for n in others)
    assert "NAVSTAR 43 (USA 132)" in others                    # (retired: not in its fleet's layer, so it's here)
    assert [n for n, _a, _b in sats.elements("rockets")] == ["FALCON 9 R/B"]
    debris = [n for n, _a, _b in sats.elements("debris")]
    assert "FENGYUN 1C DEB" in debris and "STARLINK-1008 DEB" in debris and "NAVSTAR 99 DEB" in debris   # (by name
    #                                                                           where the catalogue doesn't say)
    tl = [r for r in sats.elements("others") if r[0] in ("MOLNIYA 1-56", "AQUA", "OBJECT J")]
    assert sats.owner_flags(tl) == ["ru", "us", ""]
    assert sats.wanted({"modules": {"iss_map": {"map": {"sats": {"debris": {"on": True}, "gps": {"on": True}}}},
                                    "sats_overhead": {"map": {"sats": {"others": {"on": True}}}}}}) == ["gps", "others"]


def test_only_the_objects_that_come_near_home_are_written_for_the_pi(st, monkeypatch):
    import numpy as np
    monkeypatch.setattr(sats.paths, "DATA_DIR", st / "data")
    tles = [("NEAR", "l1", "l2"), ("FAR", "l1", "l2"), ("PASSING", "l1", "l2"), ("LOST", "l1", "l2")]

    def propagate(t, t0, steps, step):
        lat = np.zeros((steps, len(t)))
        lon = np.zeros((steps, len(t)))
        for i, (n, _a, _b) in enumerate(t):
            lat[:, i], lon[:, i] = {"NEAR": (50.0, -120.0), "FAR": (-40.0, 60.0), "PASSING": (50.0, 120.0),
                                    "LOST": (np.nan, np.nan)}[n]
            if n == "PASSING":
                lon[steps // 2, i] = -125.0                    # (overhead for one step of them)
        return lat, lon, np.zeros((len(t), steps, 3))

    monkeypatch.setattr(sats, "propagate", propagate)
    n, _m = sats.write("others", tles, time.time(), near=(49.0, -123.0, sats.NEAR_KM), flags=["us", "ru", "cn", ""])
    meta = json.loads((st / "data" / "issmap" / "sats_others.json").read_text())
    assert n == 2 and meta["names"] == ["NEAR", "PASSING"] and meta["flags"] == ["us", "cn"] and meta["count"] == 2
    assert sats.overhead_home({"modules": {"sats_overhead": {"home": [10.5, 20.5]}}}) == (10.5, 20.5)
    zoom = lambda km: {"modules": {"sats_overhead": {"home": [45.0, -100.0], "map": {"overhead": {"radius_km": km}}}}}
    assert sats.near_km(zoom(200)) == sats.NEAR_KM             # zoomed in: the horizon and some
    assert sats.NEAR_KM < sats.near_km(zoom(1500)) < sats.near_km(zoom(0)) <= 20000    # further out: the map's corners
    monkeypatch.setattr(gcat, "refresh", lambda now=None: None)
    monkeypatch.setattr(sats, "write_tracks", lambda *a: pytest.fail("whole orbits for a layer cut to near home"))
    monkeypatch.setattr(sats, "write_home", lambda cfg: None)
    monkeypatch.setattr(sats, "elements", lambda k: tles)
    cfg = {"modules": {"sats_overhead": {"home": [49.0, -123.0], "map": {
        "overhead": {"paths": "none"}, "sats": {"others": {"on": True, "tracks": 50}}}}}}
    assert sats.run(cfg)["others"] == "2 near home of 4"


GCAT_HEAD = "#JCAT\tPiece\tName\tLaunchDate\tLState\tOwner\tOwnState\tUNState\tManu\tManuState\tLaunchMass\tDryMass\tClass\tCategory\tTF\tMVR\tPerigee\tApogee\tInc\tGeoLong\tOpOrbit\n# Updated 2026 Nov 28\n"


def _gcat_row(number, name, tf="-"):
    return f"S{number:05d}    \t2002-022A\t{name}\t2002 May  4\tUS\tNASA\tUS\tUS\tTRW\tUS\t1\t1\tC\tSCI\t{tf}\t-\t700\t710\t98.2\t-\tLEO/S\n"


def _gcat_text(*rows):
    return GCAT_HEAD + "".join(_gcat_row(*r) for r in rows) + "".join(_gcat_row(80000 + i, f"FILLER {i}")
                                                                      for i in range(gcat.MIN_ROWS))


def test_the_active_list_is_asked_for_once_a_week_whatever_comes_of_it(st, monkeypatch):
    asked = []

    class R:
        status_code, text = 200, _gcat_text((58003, "Aqua"), (24876, "Navstar 43", "Z"))

        def raise_for_status(self):
            pass

        def iter_content(self, n):
            raw = self.text.encode()
            return (raw[i:i + n] for i in range(0, len(raw), n))

    monkeypatch.setattr(gcat.requests, "get", lambda url, **k: asked.append(url) or R())
    assert gcat.active() is None
    gcat.refresh()
    gcat.refresh()
    got = gcat.active()
    assert len(asked) == 1 and 58003 in got and 24876 not in got            # (a zombie: transmitting, long dead)
    old = time.time() - gcat.TTL - 60
    os.utime(gcat.active_file(), (old, old))
    os.utime(st / "cache" / "gcat" / "asked", (old, old))

    def away(url, **k):
        asked.append(url)
        raise gcat.requests.ConnectTimeout("no answer")

    monkeypatch.setattr(gcat.requests, "get", away)            # (a week on, it's away: one try, the list kept)
    gcat.refresh()
    gcat.refresh()
    assert len(asked) == 2 and 58003 in gcat.active()
    R.text = "<html>moved</html>"                               # (not the list: the one it had stays)
    os.utime(st / "cache" / "gcat" / "asked", (old, old))
    monkeypatch.setattr(gcat.requests, "get", lambda url, **k: asked.append(url) or R())
    gcat.refresh()
    assert len(asked) == 3 and 58003 in gcat.active()
    R.text = _gcat_text((58003, "Aqua"), (58002, "Molniya 1-56"))   # (the list, but trickling in: given up on)
    os.utime(st / "cache" / "gcat" / "asked", (old, old))
    monkeypatch.setattr(gcat, "DEADLINE", -1)
    gcat.refresh()
    assert len(asked) == 4 and 58002 not in gcat.active()
    # a list that's got very old isn't used (it would hide everything launched since), and the job says so
    assert gcat.active(time.time() + gcat.MAX_AGE) is None and gcat.age() > gcat.TTL
    monkeypatch.setattr(spacetrack, "busy_minute", lambda now=None: False)
    monkeypatch.setattr(sats, "write_home", lambda cfg: None)
    monkeypatch.setattr(sats, "write", lambda k, tles, now, extra=0, **kw: (len(tles), 0))
    monkeypatch.setattr(sats.paths, "DATA_DIR", st / "data")
    monkeypatch.setattr(gcat, "refresh", lambda now=None: None)
    cfg = {"modules": {"sats_overhead": {"map": {"sats": {"others": {"on": True}}}}}}
    assert sats.run(cfg)["active"].startswith("GCAT's list, 7 d") and "degraded" not in sats.run(cfg)
    os.utime(gcat.active_file(), (time.time() - gcat.OLD - 86400,) * 2)
    assert "22 days old" in sats.run(cfg)["degraded"]
    gcat.active_file().unlink()
    assert "no list of the working satellites" in sats.run(cfg)["degraded"]


def test_other_satellites_are_only_the_ones_still_working_or_just_launched(st, monkeypatch):
    monkeypatch.setattr(spacetrack, "busy_minute", lambda now=None: False)
    _with_satcat()
    lately = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 20 * 86400))
    _Session.pages["class/satcat"] = (200, _Session.pages["class/satcat"][1].replace(
        '"2026-001A","58004","PAYLOAD","OBJECT J","TBD"', f'"2026-001A","58004","PAYLOAD","OBJECT J","TBD","{lately}"')
        .replace("INTLDES,NORAD_CAT_ID,OBJECT_TYPE,SATNAME,COUNTRY\n", "INTLDES,NORAD_CAT_ID,OBJECT_TYPE,SATNAME,COUNTRY,LAUNCH\n"))
    everything = [n for n, _a, _b in sats.elements("others")]                # (no list yet: nothing is cut)
    assert "MOLNIYA 1-56" in everything and "AQUA" in everything
    gcat.active_file().write_text(_gcat_text((58003, "Aqua")), encoding="utf-8")
    gcat._parsed.clear()
    sats._index.clear()
    working = [n for n, _a, _b in sats.elements("others")]
    assert "AQUA" in working and "MOLNIYA 1-56" not in working and "NAVSTAR 43 (USA 132)" not in working
    assert "OBJECT J" in working and "OBJECT K" not in working             # (launched three weeks ago: counts)
    assert [n for n, _a, _b in sats.elements("rockets")] == ["FALCON 9 R/B"]   # (the other layers as they were)
    assert sats.newly_launched(1, {1: ("US", "PAYLOAD", "2020-01-01")}) is False
    assert sats.newly_launched(1, {1: ("US", "PAYLOAD")}) is False and sats.newly_launched(2, {}) is False
