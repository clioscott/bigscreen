"""Satellites for the Space Map and Satellites Overhead (Starlink, GPS, GOES…) → data/issmap/sats_<layer>.bin

The layers switched on in modules.iss_map.map.sats or modules.sats_overhead.map.sats → data/issmap/sats_<layer>.bin +
.json, the home Satellites Overhead is centred on → data/issmap/overhead.json ({"home": [lat, lon]}), and its basemaps
for the live zoom (hub/spacemap.py) → data/issmap/ov_*.bin + .json.

With a Space-Track login (hub/spacetrack.py) the elements come from its catalogue, one request for everything,
and CelesTrak isn't asked: a layer is the satellites whose names start with its ``names``, or (the navigation fleets,
Iridium, GOES: CelesTrak's lists of the working ones, names like "PRN 22") the ones last saved from CelesTrak, with
their elements brought up to date. Without a login:

Only the layers switched on are fetched. CelesTrak's current elements for each (common/satlayers.py: its group or
name search), at most every TLE_TTL (CelesTrak asks for no more than every couple of hours; when it doesn't answer
it's left alone for RETRY_AFTER and every layer carries on from its saved elements), are propagated here with
sgp4 for the next HORIZON every few seconds (common/satlayers.STEP: 30 s for low orbits); the display interpolates
between them, so the Pi never runs sgp4 for thousands of satellites.

For layers whose satellites talk to each other by laser (``mesh``), the likely links: each satellite to the ones just
ahead and behind in its own plane and to its nearest neighbours in the planes either side, within its own shell (the
real links aren't published; this is how these networks are built).

.bin: b"SAT2", n (u32), steps (u16), pairs (u32), t0 (f64), step (f32), then lat×100 and lon×100 as int16
[steps][n], then the pairs as uint16 [pairs][2]. .json: {"at", "names", "count"}. A layer with trails on
(``map.sats.<layer>.trail`` minutes, either map) starts that much (plus a minute) earlier, so the display can draw
where each satellite has been.

Orbit tracks (``map.sats.<layer>.tracks``, low and middle orbits): each satellite's ground track from half an orbit
before the positions start to half an orbit after they end, every TRACK_STEP, so the display can draw each one's
whole orbit round where it is → .trk: b"TRK1", n (u32), steps (u16), t0 (f64), step (f64), period (f32, the
layer's typical orbit, s), then lat×100 and lon×100 as int16 [steps][n].
"""

from __future__ import annotations

import json
import math
import struct
import time

import requests

from common.orbit import julian
from common.satlayers import LAYERS, STEP
from hub import paths, spacetrack
from hub.jobs import _harness

CELESTRAK = "https://celestrak.org/NORAD/elements/gp.php"
UA = {"User-Agent": "BigScreen/2 (home LED wall; space map)"}
TLE_TTL = 6 * 3600
FETCH_TIMEOUT = (5, 30)          # s to connect, s for an answer (the job has 180 s for every layer)
RETRY_AFTER = 30 * 60            # after a fetch that failed, CelesTrak is left alone this long
BACK = 120                       # from this long before now (the wall shows the map as filmed, 35 s ago)
HORIZON = 25 * 60                # … to this long after it (the job runs every 10 min)
TRAIL_MAX = 30                   # min: the longest trail (map.sats.<layer>.trail) the positions go back for
MAX_SATS = 65000                 # (pair indices are uint16)
TRACK_STEP = {"leo": 120, "meo": 600}   # s between the points of the orbit tracks (none for GEO: it stays put)
TRK = struct.Struct("<4sIHddf")
MESH_KM = 3500                   # no laser link longer than this
R_EARTH = 6378.137


def cache_dir():
    d = paths.CACHE_DIR / "sats"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _tles(text):
    ls = [x.rstrip() for x in text.splitlines() if x.strip()]
    out = []
    for i in range(len(ls) - 2):
        if ls[i + 1].startswith("1 ") and ls[i + 2].startswith("2 "):
            out.append((ls[i].strip(), ls[i + 1], ls[i + 2]))
    return out


def _down_mark():
    return cache_dir() / "celestrak_down"


def celestrak_down() -> bool:
    """Whether a fetch failed within RETRY_AFTER: then nothing is asked of CelesTrak (one layer waiting for an answer
    that doesn't come is enough: eleven of them took the job past its time limit, every run)."""
    try:
        return time.time() - _down_mark().stat().st_mtime < RETRY_AFTER
    except OSError:
        return False


_by_number: dict = {}
LIST_TTL = 7 * 86400             # s: with Space-Track for the elements, CelesTrak's lists are asked for this often


def from_catalog(key, rows, saved):
    """A layer from Space-Track's catalogue ``rows``: (its [(name, l1, l2)], the list to save). The satellites named
    for it (not their debris or rockets); or the ``saved`` ones (CelesTrak's list and names) with the catalogue's
    elements for each: the ones it no longer has (come down, or lost) stay on the saved list but aren't shown.
    None when there's neither to go by."""
    pre = LAYERS[key].get("names")
    if pre:
        got = [r for r in rows if r[0].startswith(pre) and " DEB" not in r[0] and "R/B" not in r[0]]
        return got, got
    if not saved:
        return None
    hit = _by_number.get("rows")
    if hit is None or hit[0] is not rows:
        hit = _by_number["rows"] = (rows, {a[2:7]: (a, b) for _n, a, b in rows})
    return ([(n, *hit[1][a[2:7]]) for n, a, _b in saved if a[2:7] in hit[1]],
            [(n, *hit[1].get(a[2:7], (a, b))) for n, a, b in saved])


def _save(p, text):
    tmp = p.with_suffix(".tmp")                             # (whole or not at all: a list cut short would stay)
    tmp.write_text(text)
    tmp.replace(p)


def _celestrak(key) -> str:
    """CelesTrak's current list for a layer ("" for one with nothing in orbit yet). Raises when it can't be had; no
    answer at all also leaves CelesTrak alone for RETRY_AFTER."""
    try:
        r = requests.get(f"{CELESTRAK}?{LAYERS[key]['query']}&FORMAT=tle", headers=UA, timeout=FETCH_TIMEOUT)
        if "No GP data found" in r.text:                    # (CelesTrak says 404)
            return ""
        r.raise_for_status()
        return r.text
    except (requests.ConnectionError, requests.Timeout):   # (an error for this one layer isn't the others' problem)
        _down_mark().touch()
        raise


def relist(key, p):
    """A layer that is CelesTrak's list of satellites, while the elements come from Space-Track: the list is asked
    for again every LIST_TTL (new satellites, retired ones). One try each time, whatever comes of it."""
    stamp = cache_dir() / f"{key}.listed"
    try:
        if time.time() - stamp.stat().st_mtime < LIST_TTL:
            return
    except OSError:                                         # (the first time: the list there is will do for now)
        stamp.touch()
        return
    if celestrak_down():
        return
    stamp.touch()
    try:
        text = _celestrak(key)
        if _tles(text):
            _save(p, text)
    except Exception:
        pass


def elements(key):
    """[(name, l1, l2)] for a layer: from Space-Track's catalogue with a login for it, else CelesTrak's list for
    the layer; from the cache when that's fresh enough (an old copy when the fetch fails, or while the source is
    being left alone after a failed one)."""
    p = cache_dir() / f"{key}.tle"
    if spacetrack.configured():
        got = spacetrack.catalog()
        named = bool(LAYERS[key].get("names"))
        if got and p.exists() and not named:
            relist(key, p)
        saved = _tles(p.read_text()) if p.exists() else []
        rows = from_catalog(key, got[0], saved) if got else None
        if rows is not None:
            if not p.exists() or p.stat().st_mtime < spacetrack.catalog_file().stat().st_mtime:
                _save(p, "".join(f"{n}\n{a}\n{b}\n" for n, a, b in rows[1]))   # (once a catalogue)
            return rows[0]
        if saved or named:                                  # (no catalogue yet: what's saved, if anything)
            if not p.exists():
                raise RuntimeError("no elements from Space-Track yet" + (f" ({spacetrack.why_down()})"
                                                                         if spacetrack.down() else ""))
            return saved
    if not (p.exists() and time.time() - p.stat().st_mtime < TLE_TTL):
        if celestrak_down():
            if not p.exists():
                raise RuntimeError("CelesTrak isn't answering and there are no saved elements yet")
        else:
            try:
                _save(p, _celestrak(key))
                _down_mark().unlink(missing_ok=True)
            except Exception:
                if not p.exists():
                    raise
    return _tles(p.read_text())


def elements_age(keys) -> float:
    """How old (s) the oldest saved elements of these layers are; 0 with none saved."""
    now, ages = time.time(), []
    for k in keys:
        try:
            ages.append(now - (cache_dir() / f"{k}.tle").stat().st_mtime)
        except OSError:
            pass
    return max(ages, default=0.0)


def propagate(tles, t0, steps, step):
    """(lat, lon) in degrees, arrays [steps, n]; NaN where sgp4 fails."""
    import numpy as np
    from sgp4.api import Satrec, SatrecArray
    from common.orbit import gmst
    arr = SatrecArray([Satrec.twoline2rv(l1, l2) for _n, l1, l2 in tles])
    ts = t0 + np.arange(steps) * step
    jd = np.array([julian(t) for t in ts])
    jd_i = np.floor(jd)
    e, r, _v = arr.sgp4(jd_i, jd - jd_i)                    # r: [n, steps, 3] km, TEME
    r = np.where(e[..., None] == 0, r, np.nan)
    g = np.array([gmst(j) for j in jd])                     # Earth's turn at each step
    lon = np.degrees(np.arctan2(r[..., 1], r[..., 0]) - g[None, :])
    lon = (lon + 540.0) % 360.0 - 180.0
    lat_gc = np.arctan2(r[..., 2], np.hypot(r[..., 0], r[..., 1]))
    lat = np.degrees(np.arctan(np.tan(lat_gc) / (1 - 0.00669438)))
    return lat.T, lon.T, r


def mesh(tles, r):
    """Likely laser links: [(i, j)] — per satellite, the nearest ahead and behind in its own plane and the nearest in
    the next plane either side, among satellites of its shell (inclination and height alike)."""
    import numpy as np
    from scipy.spatial import cKDTree
    n = len(tles)
    if n < 8:
        return []
    inc = np.array([float(l2[8:16]) for _n, _l1, l2 in tles])
    pos = r[:, 0, :]
    vel = r[:, 1, :] - r[:, 0, :]
    ok = np.isfinite(pos).all(axis=1) & np.isfinite(vel).all(axis=1)
    alt = np.linalg.norm(np.nan_to_num(pos), axis=1) - R_EARTH
    shell = np.round(inc).astype(int) * 1000 + np.round(alt / 25).astype(int)
    pairs = set()
    for s in np.unique(shell[ok]):
        idx = np.flatnonzero((shell == s) & ok & (alt > 300))
        if idx.size < 8:
            continue
        p, v = pos[idx], vel[idx]
        v = v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)
        tree = cKDTree(p)
        d, nb = tree.query(p, k=min(9, idx.size))
        for a in range(idx.size):
            fore = aft = left = right = None
            h = np.cross(p[a], v[a])                         # the orbit's normal: which side a neighbour is on
            h /= max(np.linalg.norm(h), 1e-9)
            for dist, b in zip(d[a][1:], nb[a][1:]):
                if dist > MESH_KM:
                    break
                rel = (p[b] - p[a]) / dist
                along, across = float(rel @ v[a]), float(rel @ h)
                if abs(along) > 0.85 and abs(float(v[b] @ v[a])) > 0.95:   # same plane: ahead / behind
                    if along > 0 and fore is None:
                        fore = b
                    elif along < 0 and aft is None:
                        aft = b
                elif abs(across) > 0.5:                      # the planes either side
                    if across > 0 and right is None:
                        right = b
                    elif across < 0 and left is None:
                        left = b
            for b in (fore, aft, left, right):
                if b is not None:
                    i, j = int(idx[a]), int(idx[b])
                    pairs.add((min(i, j), max(i, j)))
    return sorted(pairs)


def period(tles):
    """The layer's typical orbit (s): the median of its satellites' periods from their mean motion (rev/day)."""
    import numpy as np
    mm = []
    for _n, _l1, l2 in tles:
        try:
            mm.append(float(l2[52:63]))
        except ValueError:
            pass
    mm = [m for m in mm if m > 0]
    return 86400.0 / float(np.median(mm)) if mm else 0.0


def write_tracks(key, tles, now):
    """data/issmap/sats_<key>.trk (see the top): every satellite's ground track round the positions' span."""
    import numpy as np
    step = TRACK_STEP.get(LAYERS[key]["orbit"])
    p = period(tles) if step and tles else 0.0
    d = paths.DATA_DIR / "issmap"
    if not p:
        (d / f"sats_{key}.trk").unlink(missing_ok=True)
        return 0
    t0 = math.floor((now - BACK - p / 2) / step) * step
    steps = int((BACK + HORIZON + p) // step) + 2
    lat, lon, _r = propagate(tles, t0, steps, step)
    la = np.where(np.isfinite(lat), np.round(lat * 100), 32767).astype("<i2")
    lo = np.where(np.isfinite(lon), np.round(lon * 100), 32767).astype("<i2")
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f"sats_{key}.trk.tmp"
    tmp.write_bytes(TRK.pack(b"TRK1", len(tles), steps, float(t0), float(step), float(p)) + la.tobytes() + lo.tobytes())
    tmp.replace(d / f"sats_{key}.trk")
    return steps


def overhead_lines(cfg) -> bool:
    """Whether Satellites Overhead draws orbit lines (map.overhead.lines, on unless switched off): then it draws no
    tracks or trails, whatever its layers say."""
    so = ((cfg or {}).get("modules") or {}).get("sats_overhead")
    mp = so.get("map") if isinstance(so, dict) and isinstance(so.get("map"), dict) else {}
    ov = mp.get("overhead") if isinstance(mp.get("overhead"), dict) else {}
    return isinstance(so, dict) and ov.get("lines", True) is not False


def tracks_wanted(cfg, key):
    """Whether either map draws this layer's orbit tracks."""
    mods = (cfg or {}).get("modules") or {}
    for m in ("iss_map",) if overhead_lines(cfg) else ("iss_map", "sats_overhead"):
        st = ((((mods.get(m) or {}).get("map") or {}).get("sats") or {}).get(key))
        if isinstance(st, dict) and st.get("on") and st.get("tracks"):
            return True
    return False


LINE_BACK = {"leo": 300 + 60, "meo": 1800 + 120}   # s (display/modules/mapsats.py LINE_SPAN, plus a step or two)


def line_back(cfg, key) -> int:
    """How much further back (s) this layer's positions go for Satellites Overhead's orbit lines (map.overhead.lines,
    on unless switched off: each satellite's way across the map from before it came onto it); 0 without."""
    so = ((cfg or {}).get("modules") or {}).get("sats_overhead")
    if not isinstance(so, dict):
        return 0
    st = ((so.get("map") if isinstance(so.get("map"), dict) else {}).get("sats") or {}).get(key)
    if not (isinstance(st, dict) and st.get("on")) or not overhead_lines(cfg):
        return 0
    return LINE_BACK.get(LAYERS[key]["orbit"], 0)


def trail_back(cfg, key) -> int:
    """How much further back (s) this layer's positions go for its trails: the longest trail either map draws for
    it, plus a minute; 0 without."""
    if LAYERS[key]["orbit"] == "geo":                       # (GEO satellites stay put: never trailed)
        return 0
    mods = (cfg or {}).get("modules") or {}
    m = 0
    for name in ("iss_map",) if overhead_lines(cfg) else ("iss_map", "sats_overhead"):
        st = ((((mods.get(name) or {}).get("map") or {}).get("sats") or {}).get(key))
        if isinstance(st, dict) and st.get("on"):
            try:
                m = max(m, min(TRAIL_MAX, float(st.get("trail") or 0)))
            except (TypeError, ValueError):
                pass
    return int(m * 60 + 60) if m > 0 else 0


def write(key, tles, now, extra=0):
    import numpy as np
    step = STEP[LAYERS[key]["orbit"]]
    t0 = math.floor((now - BACK - extra) / step) * step
    steps = int((BACK + extra + HORIZON) // step) + 2
    tles = tles[:MAX_SATS]
    if tles:
        lat, lon, r = propagate(tles, t0, steps, step)
    else:
        lat = lon = np.zeros((steps, 0))
        r = None
    j = int(extra // step)                                  # (the links as they are now, not a trail ago)
    pairs = mesh(tles, r[:, j:]) if LAYERS[key]["mesh"] and r is not None else []
    la = np.where(np.isfinite(lat), np.round(lat * 100), 32767).astype("<i2")
    lo = np.where(np.isfinite(lon), np.round(lon * 100), 32767).astype("<i2")
    pr = np.asarray(pairs, "<u2").reshape(-1, 2)
    head = struct.pack("<4sIHIdf", b"SAT2", len(tles), steps, len(pr), float(t0), float(step))
    d = paths.DATA_DIR / "issmap"
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f"sats_{key}.tmp"
    tmp.write_bytes(head + la.tobytes() + lo.tobytes() + pr.tobytes())
    tmp.replace(d / f"sats_{key}.bin")
    from hub.util import atomic_write_json
    atomic_write_json(d / f"sats_{key}.json", {"at": now, "count": len(tles), "names": [n for n, _a, _b in tles]})
    return len(tles), len(pr)


def wanted(cfg):
    """The layers switched on for the Space Map or Satellites Overhead (until it's saved, it shows the Space Map's)."""
    mods = (cfg or {}).get("modules") or {}
    on = set()
    for key in ("iss_map", "sats_overhead") if mods.get("sats_overhead") else ("iss_map",):
        sats = (((mods.get(key) or {}).get("map") or {}).get("sats") or {})
        on |= {k for k in LAYERS if isinstance(sats.get(k), dict) and sats[k].get("on")}
    return [k for k in LAYERS if k in on]


def write_home(cfg):
    """data/issmap/overhead.json: the weather alerts' home, which Satellites Overhead is centred on unless its own
    settings give one."""
    from hub.bc import common
    from hub.util import atomic_write_json
    lon, lat = common.home(cfg)
    d = paths.DATA_DIR / "issmap"
    d.mkdir(parents=True, exist_ok=True)
    atomic_write_json(d / "overhead.json", {"home": [round(float(lat), 3), round(float(lon), 3)]})


def run(cfg):
    write_home(cfg)
    keys = wanted(cfg)
    d = paths.DATA_DIR / "issmap"
    for k in LAYERS:                                        # layers switched off: their files go (and stop syncing)
        if k not in keys:
            for ext in ("bin", "json", "trk"):
                try:
                    (d / f"sats_{k}.{ext}").unlink()
                except OSError:
                    pass
    now = time.time()
    out, errs = {}, {}
    for k in keys:
        try:
            tles = elements(k)
            n, m = write(k, tles, now, max(trail_back(cfg, k), line_back(cfg, k)))
            out[k] = f"{n} sats" + (f", {m} links" if m else "")
            if tracks_wanted(cfg, k):
                write_tracks(k, tles[:MAX_SATS], now)
                out[k] += ", orbit tracks"
            else:
                (d / f"sats_{k}.trk").unlink(missing_ok=True)
        except Exception as e:
            errs[k] = str(e)[:160]
    try:                                                    # Satellites Overhead's basemaps (hub/spacemap.py)
        from hub import spacemap
        maps = spacemap.run(cfg)
    except Exception as e:
        maps = f"failed: {str(e)[:160]}"
    if not keys:
        return {"ok": True, "skipped": "no satellite layers switched on", "basemaps": maps}
    if spacetrack.configured():                             # (the Overview's "degraded": hub/scheduler.py)
        got = spacetrack.catalog()
        old = f"{got[1] / 3600:.0f} h old" if got else "none yet"
        late = {"elements": f"Space-Track's, {old}"}
        if spacetrack.down():
            late["degraded"] = f"Space-Track isn't answering ({spacetrack.why_down()}): elements {old}"
    else:
        late = ({"degraded": f"CelesTrak isn't answering: elements up to {elements_age(keys) / 3600:.0f} h old"}
                if celestrak_down() else {})
    return {"ok": not errs or bool(out), **out, **late, **({"failed": errs} if errs else {}), "basemaps": maps,
            "took": round(time.time() - now, 1)}


if __name__ == "__main__":
    _harness.main(run)
