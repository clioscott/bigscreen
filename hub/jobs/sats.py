"""Satellites for the Space Map and Satellites Overhead (Starlink, GPS, GOES…) → data/issmap/sats_<layer>.bin

The layers switched on in modules.iss_map.map.sats or modules.sats_overhead.map.sats → data/issmap/sats_<layer>.bin +
.json, the home Satellites Overhead is centred on → data/issmap/overhead.json ({"home": [lat, lon]}), and its basemaps
for the live zoom (hub/spacemap.py) → data/issmap/ov_*.bin + .json.

The elements come from Space-Track's catalogue (hub/spacetrack.py: one request for everything, with the login in
secrets/spacetrack.json), and each layer is picked out of it (common/satlayers.py says how: by name, or the listed
working satellites). They are propagated here with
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

import calendar
import math
import re
import struct
import time


from common.orbit import julian
from common.satlayers import LAYERS, REST, STEP, lists as satlists
from hub import gcat, paths, spacetrack
from hub.jobs import _harness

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


_index: dict = {}


def _by_number(rows):
    """{catalogue number: (name, l1, l2)} for the catalogue, worked out once."""
    hit = _index.get("rows")
    if hit is None or hit[0] is not rows:
        hit = _index["rows"] = (rows, {int(a[2:7]): (n, a, b) for n, a, b in rows if a[2:7].strip().isdigit()})
    return hit[1]


# Space-Track's owner codes -> the flag the wall has for them (the rest: no flag)
OWNER_FLAG = {"US": "us", "PRC": "cn", "CIS": "ru", "UK": "gb", "JPN": "jp", "IND": "in", "FR": "fr", "ESA": "eu",
              "EU": "eu", "EUME": "eu", "EUTE": "eu", "ESRO": "eu", "CA": "ca", "GER": "de", "IT": "it", "SPN": "es",
              "SKOR": "kr", "ISRA": "il", "AUS": "au", "BRAZ": "br", "ARGN": "ar", "NETH": "nl", "TURK": "tr",
              "UAE": "ae", "LUXE": "lu", "SES": "lu", "O3B": "lu", "NOR": "no", "SWED": "se", "FIN": "fi", "TWN": "tw",
              "INDO": "id", "MEX": "mx", "SAUD": "sa", "AB": "sa", "IRAN": "ir", "NKOR": "kp", "SWTZ": "ch",
              "DEN": "dk", "BEL": "be", "POL": "pl", "UKR": "ua", "SING": "sg", "THAI": "th", "MALA": "my", "NZ": "nz",
              "EGYP": "eg", "SAFR": "za", "CHLE": "cl", "KAZ": "kz", "PAKI": "pk", "VTNM": "vn", "RP": "ph",
              "GREC": "gr", "POR": "pt", "CZCH": "cz", "HUN": "hu", "ASRA": "at", "LTU": "lt", "BGR": "bg",
              "ROM": "ro", "GLOB": "us", "ORB": "us", "IM": "gb", "AC": "cn"}
NEAR_KM = 2500                   # the ``rest`` layers: only objects that come this near home in the positions' span
#                                  (the horizon for a low orbit, and some), or as far as the map reaches if that's more


NEW_DAYS = 120                   # launched this lately counts as working (GCAT's list may not have it yet)


def newly_launched(number, owners, now=None) -> bool:
    try:
        y, m, d = (int(x) for x in (owners.get(number) or ("", "", ""))[2].split("-"))
        return (time.time() if now is None else now) - calendar.timegm((y, m, d, 0, 0, 0)) < NEW_DAYS * 86400
    except (ValueError, IndexError, TypeError):
        return False


def kind_of(number, name, owners):
    """"PAYLOAD" | "ROCKET BODY" | "DEBRIS" for an object: what Space-Track's satellite catalogue says, else by its
    name (their own naming: debris has DEB in it, rocket bodies R/B)."""
    kind = (owners.get(number) or ("", ""))[1]
    if kind in ("PAYLOAD", "ROCKET BODY", "DEBRIS"):
        return kind
    return "DEBRIS" if " DEB" in name else "ROCKET BODY" if "R/B" in name else "PAYLOAD"


def owner_flags(tles):
    """The flag code of each object's owner ("" when the wall has no flag for them, or nothing says who)."""
    owners = spacetrack.owners()
    out = []
    for _n, a, _b in tles:
        num = a[2:7].strip()
        out.append(OWNER_FLAG.get((owners.get(int(num)) or ("", ""))[0], "") if num.isdigit() else "")
    return out


def _junk(name):
    return " DEB" in name or "R/B" in name                 # (a satellite's debris and rockets carry its name)


def from_catalog(key, rows):
    """A layer's [(name, l1, l2)] out of Space-Track's catalogue ``rows`` (common/satlayers.py: by name, or the
    listed working satellites with the name the list gives them, and any launched since)."""
    L = LAYERS[key]
    if L.get("rest"):                                       # (everything of this kind no other layer has)
        hit = _index.get("taken")
        if hit is None or hit[0] is not rows:
            taken = {a[2:7] for k in LAYERS if not LAYERS[k].get("rest") for _n, a, _b in from_catalog(k, rows)}
            hit = _index["taken"] = (rows, taken)
        owners = spacetrack.owners()
        got = [r for r in rows if r[1][2:7] not in hit[1] and r[1][2:7].strip().isdigit()
               and kind_of(int(r[1][2:7]), r[0], owners) == L["rest"]]
        working = gcat.active() if L.get("active") else None
        if working is not None:                             # (only the ones still in use, and the newly launched)
            got = [r for r in got if int(r[1][2:7]) in working or newly_launched(int(r[1][2:7]), owners)]
        return got
    if L.get("names"):
        fits = re.compile(L["match"]).match if L.get("match") else (lambda n: True)
        return [r for r in rows if r[0].startswith(L["names"]) and not _junk(r[0]) and fits(r[0])]
    by = _by_number(rows)
    every = satlists()
    listed = [(int(i), name) for i, name in every.get(key) or []]
    out = [(name, by[i][1], by[i][2]) for i, name in listed if i in by]     # (one that's come down: not shown)
    if L.get("more"):
        newer = re.compile(L["more"]).match
        known = {i for i, _n in listed} | {int(i) for i in (every.get("retired") or {}).get(key) or []}
        top = max((int(m.group(1)) for m in (newer(by[i][0]) for i in known if i in by) if m), default=None)
        if top is not None:
            out += [(n, a, b) for i, (n, a, b) in sorted(by.items())
                    if i not in known and not _junk(n) and (m := newer(n)) and int(m.group(1)) > top]
    return out


def elements(key):
    """[(name, l1, l2)] for a layer, out of Space-Track's catalogue; saved as the layer's own file once a catalogue,
    which is what's used when there's no catalogue to be had."""
    p = cache_dir() / f"{key}.tle"
    got = spacetrack.catalog()
    if got:
        rows = from_catalog(key, got[0])
        if not p.exists() or p.stat().st_mtime < spacetrack.catalog_file().stat().st_mtime:
            tmp = p.with_suffix(".tmp")                     # (whole or not at all)
            tmp.write_text("".join(f"{n}\n{a}\n{b}\n" for n, a, b in rows))
            tmp.replace(p)
        return rows
    if p.exists():
        return _tles(p.read_text())
    raise RuntimeError(no_catalog())


def no_catalog() -> str:
    """Why there's no catalogue."""
    if not spacetrack.configured():
        return "no Space-Track login (secrets/spacetrack.json: see hub/spacetrack.py)"
    return "no elements from Space-Track yet" + (f" ({spacetrack.why_down()})" if spacetrack.down() else "")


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


def overhead_paths(cfg) -> str:
    """How Satellites Overhead shows where its satellites go (map.overhead.paths, display/modules/issmap.py):
    "trails" | "lines" | "none"; "" when there's no Satellites Overhead."""
    from display.modules import issmap
    so = ((cfg or {}).get("modules") or {}).get("sats_overhead")
    if not isinstance(so, dict):
        return ""
    return issmap.overhead_paths(so.get("map") if isinstance(so.get("map"), dict) else {})


def overhead_lines(cfg) -> bool:
    """Whether Satellites Overhead draws its own trails or orbit lines: then it draws no tracks or trails of the
    Space Map's kind, whatever its layers say."""
    return overhead_paths(cfg) in ("trails", "lines")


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
    if not (isinstance(st, dict) and st.get("on")) or overhead_paths(cfg) != "lines":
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


def write(key, tles, now, extra=0, near=None, flags=None):
    """A layer's positions → data/issmap/sats_<key>.bin + .json. near (lat, lon, km): only the objects that come
    within km of there in the positions' span (the ``rest`` layers: thousands that never come near home would cost
    the Pi every frame). flags: each object's flag code, for layers whose objects have different owners."""
    import numpy as np
    step = STEP[LAYERS[key]["orbit"]]
    t0 = math.floor((now - BACK - extra) / step) * step
    steps = int((BACK + extra + HORIZON) // step) + 2
    if near and tles:
        chunks = []                                         # (a few thousand at a time: all of them at once is a
        for i in range(0, len(tles), 4000):                 #  lot of memory for nothing)
            la_, lo_, _r = propagate(tles[i:i + 4000], t0, steps, step)
            with np.errstate(invalid="ignore"):
                a1, a2 = np.radians(near[0]), np.radians(la_)
                d = np.arccos(np.clip(np.sin(a1) * np.sin(a2) + np.cos(a1) * np.cos(a2)
                                      * np.cos(np.radians(lo_ - near[1])), -1.0, 1.0)) * R_EARTH
                chunks.append(np.nanmin(np.where(np.isfinite(d), d, np.inf), axis=0) <= near[2])
        keep = np.flatnonzero(np.concatenate(chunks))
        tles = [tles[i] for i in keep]
        flags = [flags[i] for i in keep] if flags else flags
    tles = tles[:MAX_SATS]
    flags = flags[:MAX_SATS] if flags else None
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
    atomic_write_json(d / f"sats_{key}.json", {"at": now, "t0": float(t0), "count": len(tles),
                                               "names": [n for n, _a, _b in tles],
                                               **({"flags": flags} if flags else {})})
    return len(tles), len(pr)


def wanted(cfg):
    """The layers switched on for the Space Map or Satellites Overhead (until it's saved, it shows the Space Map's)."""
    mods = (cfg or {}).get("modules") or {}
    on = set()
    for key in ("iss_map", "sats_overhead") if mods.get("sats_overhead") else ("iss_map",):
        sats = (((mods.get(key) or {}).get("map") or {}).get("sats") or {})
        on |= {k for k in LAYERS if isinstance(sats.get(k), dict) and sats[k].get("on")
               and (key == "sats_overhead" or not LAYERS[k].get("overhead"))}
    return [k for k in LAYERS if k in on]


def near_km(cfg) -> float:
    """How near home an object must come to be in a ``rest`` layer: NEAR_KM, or to the corners of Satellites
    Overhead's map at its zoom (with a tenth more) when that's further; never more than half the world."""
    from display.modules import issmap
    from hub import spacemap
    so = ((cfg or {}).get("modules") or {}).get("sats_overhead")
    mp = so.get("map") if isinstance(so, dict) and isinstance(so.get("map"), dict) else {}
    lat = overhead_home(cfg)[0]
    far = 0.0
    for w, h in spacemap.zones(cfg).values():
        far = max(far, issmap.overhead_km_per_px(lat, w, h, issmap.overhead_of(mp)) * math.hypot(w, h) / 2 * 1.1)
    return min(20000.0, max(float(NEAR_KM), far))


def overhead_home(cfg):
    """(lat, lon) Satellites Overhead is centred on: its own ``home``, else the weather alerts'."""
    from hub.bc import common
    h = (((cfg or {}).get("modules") or {}).get("sats_overhead") or {}).get("home")
    if isinstance(h, list) and len(h) == 2:
        try:
            return float(h[0]), float(h[1])
        except (TypeError, ValueError):
            pass
    lon, lat = common.home(cfg)
    return float(lat), float(lon)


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
    got = spacetrack.catalog()                              # (fetched when it's due, whatever's switched on: the
    #                                                         ISS job reads the same one)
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
            rest = k in REST
            n, m = write(k, tles, now, max(trail_back(cfg, k), line_back(cfg, k)),
                         near=(*overhead_home(cfg), near_km(cfg)) if rest else None,
                         flags=owner_flags(tles) if rest else None)
            out[k] = (f"{n} near home of {len(tles)}" if rest else f"{n} sats") + (f", {m} links" if m else "")
            if tracks_wanted(cfg, k) and not rest:         # (a ``rest`` layer is cut to the ones near home: its
                write_tracks(k, tles[:MAX_SATS], now)       #  whole orbits wouldn't match, and aren't offered)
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
    cut = any(LAYERS[k].get("active") for k in keys)
    if cut:                                                 # (which satellites still work: weekly, once the layers
        gcat.refresh()                                      #  are written, for the next run's)
    got = spacetrack.catalog()                              # (as it is now: a layer may have been the one to fetch)
    late = {"elements": f"Space-Track's, {got[1] / 3600:.0f} h old" if got else "none"}
    if not got or spacetrack.down() or not spacetrack.configured():     # (the Overview's "degraded": hub/scheduler.py)
        late["degraded"] = (no_catalog() if not got or not spacetrack.configured() else
                            f"Space-Track isn't answering ({spacetrack.why_down()}): elements {got[1] / 3600:.0f} h old")
    if cut:
        a = gcat.age()
        late["active"] = "no list of the working satellites yet" if a is None else f"GCAT's list, {a / 86400:.0f} d old"
        if a is None or a > gcat.OLD:                       # (an old list hides the satellites launched since)
            late["degraded"] = "; ".join(x for x in (late.get("degraded"), (
                "no list of the working satellites (GCAT): every satellite is shown" if a is None else
                f"the list of working satellites (GCAT) is {a / 86400:.0f} days old"
                + (": not used, every satellite is shown" if a > gcat.MAX_AGE else ""))) if x)
    if not keys:                                            # (the catalogue's state all the same: the ISS job's too)
        return {"ok": True, "skipped": "no satellite layers switched on", **late, "basemaps": maps}
    return {"ok": not errs or bool(out), **out, **late, **({"failed": errs} if errs else {}), "basemaps": maps,
            "took": round(time.time() - now, 1)}


if __name__ == "__main__":
    _harness.main(run)
