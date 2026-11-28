"""Space-Track (space-track.org, the US Space Force's catalogue): the current orbital elements of everything it tracks
in orbit, in one request, for the satellite layers (hub/jobs/sats.py).

Needs a free account: ``~/bigscreen-state/secrets/spacetrack.json`` → {"identity": "<login e-mail>", "password": "…"}
(never in git, never printed). Without the file nothing here is used.

Their rules for scripts, which this keeps to (accounts that don't are suspended): the elements at most once an hour
(here every TTL), not at the top or bottom of the hour, one query for everything rather than one a satellite, under
30 requests a minute; and after anything but an answer, it's left alone for RETRY_AFTER.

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
UA = {"User-Agent": "BigScreen/2 (home LED wall; satellites overhead)"}
TTL = 6 * 3600                   # s between fetches (they allow one an hour; orbits barely change in six)
RETRY_AFTER = 2 * 3600           # after a fetch that failed, Space-Track is left alone this long
MIN_OBJECTS = 5000               # fewer than this isn't the catalogue (an error page, a cut-off answer)
TIMEOUT = (10, 90)               # s to connect, s for an answer

_parsed: dict = {}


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


def down() -> bool:
    """Whether a fetch failed within RETRY_AFTER (then nothing is asked of Space-Track)."""
    try:
        return time.time() - _down_mark().stat().st_mtime < RETRY_AFTER
    except OSError:
        return False


def why_down() -> str:
    try:
        return _down_mark().read_text(encoding="utf-8").strip()[:160]
    except OSError:
        return ""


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


def fetch() -> str:
    """The catalogue, now: log in, the one query, log out. Raises unless it's the catalogue that came back."""
    who = login()
    if not who:
        raise RuntimeError("no Space-Track login (secrets/spacetrack.json)")
    with requests.Session() as s:
        s.headers.update(UA)
        r = s.post(BASE + "/ajaxauth/login", data=who, timeout=TIMEOUT)
        if r.status_code != 200 or "Failed" in r.text[:200]:
            raise RuntimeError(f"Space-Track didn't accept the login ({r.status_code})")
        try:
            r = s.get(BASE + QUERY, timeout=TIMEOUT)
            if r.status_code != 200:
                raise RuntimeError(f"Space-Track answered {r.status_code}")
            text = r.text
        finally:
            try:
                s.get(BASE + "/ajaxauth/logout", timeout=TIMEOUT)
            except requests.RequestException:
                pass
    if len(parse(text)) < MIN_OBJECTS:
        raise RuntimeError("Space-Track's answer wasn't the catalogue")
    return text


def catalog(now=None):
    """(rows [(name, line 1, line 2)], how old in s) for the whole catalogue: fetched when the saved one is older
    than TTL (unless a fetch failed lately, or it's the top or bottom of the hour), else the saved one; None when
    there's none yet."""
    now = time.time() if now is None else now
    p = catalog_file()
    try:
        age = now - p.stat().st_mtime
    except OSError:
        age = None
    if (age is None or age >= TTL) and configured() and not down() and not busy_minute(now):
        try:
            text = fetch()
            tmp = p.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(p)
            _down_mark().unlink(missing_ok=True)
            age = 0.0
        except Exception as e:                              # (whatever it was: asking again soon risks the account)
            _down_mark().write_text(f"{type(e).__name__}: {e}"[:200], encoding="utf-8")
    if age is None:
        return None
    mt = p.stat().st_mtime
    hit = _parsed.get("rows")
    if hit is None or hit[0] != mt:
        hit = _parsed["rows"] = (mt, parse(p.read_text(encoding="utf-8")))
    return hit[1], max(0.0, age)
