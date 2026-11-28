"""Space-Track (space-track.org, the US Space Force's catalogue): the current orbital elements of everything it tracks
in orbit, in one request, for the satellite layers (hub/jobs/sats.py).

Needs a free account: ``~/bigscreen-state/secrets/spacetrack.json`` → {"identity": "<login e-mail>", "password": "…"}
(never in git, never printed). Without the file nothing here is used.

Their rules for scripts, which this keeps to (accounts that don't are suspended): the elements at most once an hour
(here every TTL), not at the top or bottom of the hour, one query for everything rather than one a satellite, under
30 requests a minute. So that no failure can turn into asking again and again: an attempt is written down *before*
it's made (cache/spacetrack/down: why, and until when Space-Track is left alone) and only an answer that is the
catalogue clears it; a job killed halfway, a full disk or a slow download all leave it in place for RETRY_AFTER, a
refused login for LOGIN_RETRY_AFTER (the same wrong password again and again could lock the account); and a process
tries once at most, whatever happens to the note.

Who owns each object and what it is (a satellite, a rocket body, debris) is their other list, the satellite
catalogue: asked for in the same visit when the copy here is a day old and there's time left (once a day at most, whatever
comes of it: they allow it daily) → cache/spacetrack/
satcat.csv. Without it everything still works; objects just have no owner's flag and are told apart by name.

cache/spacetrack/catalog.3le: what came back (name, line 1, line 2 for each object: about 31,000 of them, 5 MB),
kept until the next one. Objects numbered past 99999 don't fit this format and are left out (none of the layers'
satellites yet)."""

from __future__ import annotations

import json
import time

import requests

from hub import paths

BASE = "https://www.space-track.org"
# the newest elements of everything still in orbit that has had any in the last ten days (their own recipe)
QUERY = ("/basicspacedata/query/class/gp/NORAD_CAT_ID/%3C100000/decay_date/null-val/epoch/%3Enow-10"
         "/orderby/norad_cat_id/format/3le")
SATCAT = "/basicspacedata/query/class/satcat/CURRENT/Y/DECAY/null-val/orderby/NORAD_CAT_ID/format/csv"
SATCAT_NEEDS = 45                # s there must be left of the deadline to ask for it (the elements come first)
SATCAT_TTL = 24 * 3600           # s between fetches of the satellite catalogue (owners and kinds change rarely)
UA = {"User-Agent": "BigScreen/2 (home LED wall; satellites overhead)"}
TTL = 6 * 3600                   # s between fetches (they allow one an hour; orbits barely change in six)
RETRY_AFTER = 2 * 3600           # after a fetch that failed, Space-Track is left alone this long
LOGIN_RETRY_AFTER = 24 * 3600    # ... and this long after it refused the login
MIN_OBJECTS = 5000               # fewer than this isn't the catalogue (an error page, a cut-off answer)
TIMEOUT = (10, 30)               # s to connect, s between pieces of an answer
DEADLINE = 90                    # s for the whole exchange (the job is stopped at 180)

_parsed: dict = {}
_tried: list = []                # (this process has asked: it doesn't again)


class LoginRefused(RuntimeError):
    pass


def login_file():
    return paths.SECRETS_DIR / "spacetrack.json"


def login():
    """{"identity", "password"} from the secrets file, or None without a usable one."""
    try:
        d = json.loads(login_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    ok = isinstance(d, dict) and all(isinstance(d.get(k), str) and d[k].strip() for k in ("identity", "password"))
    return {"identity": d["identity"].strip(), "password": d["password"]} if ok else None


def configured() -> bool:
    return login() is not None


def cache_dir():
    d = paths.CACHE_DIR / "spacetrack"
    d.mkdir(parents=True, exist_ok=True)
    return d


def catalog_file():
    return cache_dir() / "catalog.3le"


def _down_mark():
    return cache_dir() / "down"


def _note():
    try:
        d = json.loads(_down_mark().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except OSError:
        return {}
    except ValueError:                                      # (cut off while being written: left alone as if new)
        try:
            return {"why": "an attempt that didn't finish", "until": _down_mark().stat().st_mtime + RETRY_AFTER}
        except OSError:
            return {}


def _leave_alone(why, seconds, now=None):
    try:
        _down_mark().write_text(json.dumps({"why": str(why)[:200], "until": (now or time.time()) + seconds}),
                                encoding="utf-8")
    except OSError:                                         # (a full disk: this process still won't ask again)
        pass


def down(now=None) -> bool:
    """Whether Space-Track is being left alone after an attempt that didn't bring the catalogue back."""
    try:
        return (time.time() if now is None else now) < float(_note().get("until") or 0)
    except (TypeError, ValueError):
        return False


def why_down() -> str:
    return str(_note().get("why") or "")[:160]


def busy_minute(now=None) -> bool:
    """The top and bottom of the hour, when everyone's scripts run: Space-Track asks for any other minute."""
    m = time.gmtime(time.time() if now is None else now).tm_min % 30
    return m < 3 or m >= 27


def parse(text):
    """[(name, line 1, line 2)] from 3le text ("0 NAME" then the two lines)."""
    ls = [x.rstrip() for x in text.splitlines() if x.strip()]
    out = []
    for i in range(len(ls) - 2):
        if ls[i].startswith("0 ") and ls[i + 1].startswith("1 ") and ls[i + 2].startswith("2 "):
            out.append((ls[i][2:].strip(), ls[i + 1], ls[i + 2]))
    return out


def _body(r, until):
    """An answer's text, read a piece at a time so one that trickles in is given up on at the deadline."""
    parts = []
    for piece in r.iter_content(1 << 16):
        if time.monotonic() > until:
            raise RuntimeError("Space-Track's answer took too long")
        parts.append(piece)
    return b"".join(parts).decode("utf-8", "replace")


def satcat_file():
    return cache_dir() / "satcat.csv"


def _satcat_due(now=None) -> bool:
    """Whether to ask for the satellite catalogue: the copy here a day old (or none), and not asked for within a day
    either, whatever came of it (asking notes it first)."""
    now = time.time() if now is None else now
    for p in (satcat_file(), cache_dir() / "satcat.asked"):
        try:
            if now - p.stat().st_mtime < SATCAT_TTL:
                return False
        except OSError:
            pass
    return True


def owners() -> dict:
    """{catalogue number: (owner's code, kind, launch date)} from the satellite catalogue as last fetched ("US",
    "PRC", "CIS"…; "PAYLOAD", "ROCKET BODY", "DEBRIS", "UNKNOWN"; "2026-11-02"); {} without one."""
    import csv
    p = satcat_file()
    try:
        mt = p.stat().st_mtime
    except OSError:
        return {}
    hit = _parsed.get("owners")
    if hit is None or hit[0] != mt:
        got = {}
        try:
            with open(p, encoding="utf-8", newline="") as f:
                for r in csv.DictReader(f):
                    try:
                        got[int(r["NORAD_CAT_ID"])] = ((r.get("COUNTRY") or "").strip().upper(),
                                                       (r.get("OBJECT_TYPE") or "").strip().upper(),
                                                       (r.get("LAUNCH") or "").strip())
                    except (KeyError, ValueError, TypeError):
                        continue
        except OSError:
            got = {}
        hit = _parsed["owners"] = (mt, got)
    return hit[1]


def fetch(satcat=False):
    """The catalogue, now: log in, the one query (and, with ``satcat``, the satellite catalogue too), log out.
    (text, the satellite catalogue's text or None). Raises unless it's the catalogue that came back; the satellite
    catalogue not coming is no failure."""
    who = login()
    if not who:
        raise RuntimeError("no Space-Track login (secrets/spacetrack.json)")
    until = time.monotonic() + DEADLINE
    with requests.Session() as s:
        s.headers.update(UA)
        r = s.post(BASE + "/ajaxauth/login", data=who, timeout=TIMEOUT)
        if r.status_code in (401, 403) or "Failed" in r.text[:200]:
            raise LoginRefused(f"Space-Track didn't accept the login ({r.status_code})")
        if r.status_code != 200:
            raise RuntimeError(f"Space-Track answered {r.status_code} to the login")
        try:
            r = s.get(BASE + QUERY, timeout=TIMEOUT, stream=True)
            if r.status_code != 200:
                raise RuntimeError(f"Space-Track answered {r.status_code}")
            text = _body(r, until)
            also = None
            if satcat and len(parse(text)) >= MIN_OBJECTS and until - time.monotonic() >= SATCAT_NEEDS:
                try:
                    (cache_dir() / "satcat.asked").touch()
                    r = s.get(BASE + SATCAT, timeout=(10, 15), stream=True)
                    got = _body(r, until) if r.status_code == 200 else ""
                    if "NORAD_CAT_ID" in got[:400] and got.count(chr(10)) >= MIN_OBJECTS:
                        also = got
                except Exception:
                    pass
        finally:
            try:
                s.get(BASE + "/ajaxauth/logout", timeout=(5, 5))
            except requests.RequestException:
                pass
    if len(parse(text)) < MIN_OBJECTS:
        raise RuntimeError("Space-Track's answer wasn't the catalogue")
    return text, also


def saved():
    """The catalogue as last fetched ([(name, line 1, line 2)]), or None: for the jobs that only read it (the
    satellites job is the one that fetches)."""
    p = catalog_file()
    try:
        mt = p.stat().st_mtime
    except OSError:
        return None
    hit = _parsed.get("rows")
    if hit is None or hit[0] != mt:
        hit = _parsed["rows"] = (mt, parse(p.read_text(encoding="utf-8")))
    return hit[1]


def catalog(now=None):
    """(rows [(name, line 1, line 2)], how old in s) for the whole catalogue: fetched when the saved one is older
    than TTL (unless Space-Track is being left alone, this process has tried already, or it's the top or bottom of
    the hour), else the saved one; None when there's none yet."""
    now = time.time() if now is None else now
    p = catalog_file()
    try:
        age = now - p.stat().st_mtime
    except OSError:
        age = None
    if (age is None or age >= TTL) and not _tried and configured() and not down(now) and not busy_minute(now):
        _tried.append(now)
        _leave_alone("an attempt that didn't finish", RETRY_AFTER, now)    # (first: whatever happens next)
        try:
            text, also = fetch(_satcat_due(now))
            tmp = p.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(p)
            if also:
                tmp = satcat_file().with_suffix(".tmp")
                tmp.write_text(also, encoding="utf-8")
                tmp.replace(satcat_file())
            _down_mark().unlink(missing_ok=True)
            age = 0.0
        except LoginRefused as e:
            _leave_alone(e, LOGIN_RETRY_AFTER, now)
        except Exception as e:
            _leave_alone(f"{type(e).__name__}: {e}", RETRY_AFTER, now)
    rows = saved()
    return None if rows is None or age is None else (rows, max(0.0, age))
