"""Satellite layers on the Space Map (common/satlayers.py; positions from hub/jobs/sats.py in
data/issmap/sats_<layer>.bin): each satellite where it is at the moment the map shows, interpolated between the
hub's positions (30 s apart for low orbits), as an icon or a single pixel; their orbit tracks (each one's ground
track for a whole orbit round where it is, faint and still: the satellites ride along them); for networks linked
by laser, the links between neighbours (a trellis), with data moving along some of them.

Settings (``map.sats.<layer>``, SAT_DEFAULTS): on, mark ("auto": icons when there are few enough, else pixels;
"icon"; "dot"), colour, label (names beside them, while at most map.labels.sats.max of the layer are on the map:
zoomed in far enough, Starlink's too), links (the trellis, or
for GPS the ISS's own receivers' view of them, for GOES the downlink to Wallops), tracks (how many satellites' orbit
tracks to draw: 0 none; spread evenly through the layer, or the nearest when near_km is set), trail (minutes: each
satellite that's been on the map in that time trails where it went, bright, then fading out towards the trail's
end; 0 none), near_km (the
trellis and tracks only within this of the ISS; 0: everywhere), brightness (0.1-1: thousands of pixels can drown the map), speed (the data along
the links).

Satellites Overhead shows the satellites' ways its own way instead of tracks and trails (``map.overhead.paths``;
nothing else to set). "trails": a tail behind every satellite on the map, the way it came over the last TAIL_S,
brightest at the satellite and fading to nothing at its end; one that has just left has what's left of its tail,
already faint, for the few seconds until that's gone too; nothing ahead of anything. "lines": the whole way across
the map of every satellite that's on it (solid), about to come onto it (fading in over LINE_IN) or just gone off it
(fading out over LINE_OUT). "none". From the hub's positions either side of now.

Layers of mixed ownership (``rest`` in common/satlayers.py: every other satellite, rocket bodies, debris) carry a
flag code for each object in their .json ("flags"), shown in place of the layer's."""

from __future__ import annotations

import json
import os
import struct
import time

import numpy as np

from common.satlayers import LAYERS

SAT_DEFAULTS = {"on": False, "mark": "auto", "colour": None, "label": False, "links": False, "tracks": 0,
                "near_km": 3000, "brightness": 0.7, "speed": "normal", "trail": 0}
TRAIL_MAX = 30                # min (hub/jobs/sats.py TRAIL_MAX: how far back its positions go for them)
TRAIL_DIM = 0.5               # a trail's brightness against the layer's colour, while it's fresh
TRAIL_HOLD = 0.6              # ... for this part of its length, then fading to nothing at its end
TRAIL_EVERY = 5.0             # s: the trails are drawn again this often (the newest stretch every frame)
TRAILS_MAX = 300              # satellites with a trail per layer at most
TRACKS_MAX = 500              # orbit tracks per layer at most
TRACK_DIM = 0.3               # how bright the tracks are against the layer's colour
LINE_IN = 30.0                # s: an orbit line fades in over this long before its satellite comes onto the map
LINE_OUT = 45.0               # ... and out over this long after it has left
LINE_SPAN = {"leo": 300.0, "meo": 1800.0}   # s either side of now a line is drawn from (hub/jobs/sats.py keeps them)
LINE_DIM = 0.55               # an orbit line's brightness against the layer's colour (under its satellite)
LINES_MAX = 200               # orbit lines per layer at most (zoomed out to the whole sky there'd be thousands)
TAIL_S = 60.0                 # s: how far back a tail goes (about 400 km for a low orbit)
TAIL_DIM = 0.8                # a tail's brightness against the layer's colour, at the satellite
TAILS_MAX = 600               # satellites with a tail per layer at most
LINE_KM_S = 8.0               # (no satellite's ground track is faster: how far off the map one can be a step away)
TRK = struct.Struct("<4sIHddf")
MARKS = ("auto", "icon", "dot")
ICON_MAX = 80                 # auto: icons up to this many satellites on the map, pixels past it
LABEL_MAX = 40                # names for a layer only while at most this many of it are on the map (map.labels.sats.max)
NAMES_MAX = 200               # satellite names at most, all layers together (placing them costs the Pi every second)
LABEL_RANGE = (5, 150)        # (what that can be set to: past it they can't find room, and placing them costs the Pi)
HEAD = struct.Struct("<4sIHIdf")
WALLOPS = (37.94, -75.46)     # NOAA's command and data station for GOES (Wallops, Virginia)
GPS_MASK_KM = 6378.0 + 420.0  # (the ISS sees a GPS satellite when Earth isn't in between)

SAT_ART = {"leo": ["S.S", ".S.", "S.S"], "meo": [".S.", "SSS", ".S."], "geo": ["SS.SS", ".SSS.", "SS.SS"]}
_files: dict = {}


def settings(mapset, key) -> dict:
    got = ((mapset or {}).get("sats") or {}).get(key) if isinstance((mapset or {}).get("sats"), dict) else None
    return {**SAT_DEFAULTS, "colour": LAYERS[key]["colour"], **(got if isinstance(got, dict) else {})}


def hex_rgb(s, default=(200, 200, 200)):
    try:
        s = str(s).lstrip("#")
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except (ValueError, TypeError, IndexError):
        return default


def load(key, data_dir):
    """(header, lat [steps, n] float32, lon, pairs [m, 2], names) for a layer, re-read when its file changes
    (checked every 10 s); None when there isn't one."""
    hit = _files.get(key)
    now = time.time()
    if hit and now - hit[0] < 10:
        return hit[2]
    path = os.path.join(data_dir, "issmap", f"sats_{key}.bin")
    try:
        mt = os.stat(path).st_mtime
        if hit and hit[1] == mt:
            _files[key] = (now, mt, hit[2])
            return hit[2]
        raw = open(path, "rb").read()
        magic, n, steps, m, t0, step = HEAD.unpack_from(raw)
        if magic != b"SAT2":
            raise ValueError("not a sats file")
        o = HEAD.size
        la = np.frombuffer(raw, "<i2", steps * n, o).reshape(steps, n)
        lo = np.frombuffer(raw, "<i2", steps * n, o + 2 * steps * n).reshape(steps, n)
        pr = np.frombuffer(raw, "<u2", 2 * m, o + 4 * steps * n).reshape(m, 2).astype(np.int64)
        try:
            with open(os.path.join(data_dir, "issmap", f"sats_{key}.json"), encoding="utf-8") as f:
                meta = json.load(f)
            names = meta.get("names") or []
            flags = meta.get("flags") if isinstance(meta.get("flags"), list) else None
            if (meta.get("t0") is not None and float(meta["t0"]) != t0) or len(names) not in (0, n):
                names, flags, mt = [], None, None           # (the names of the positions before these: the two files
                #                                             land one after the other. No names until they match,
                #                                             looked at again at the next check)
        except (OSError, ValueError, AttributeError, TypeError):
            names, flags = [], None
        got = ({"n": n, "steps": steps, "t0": t0, "step": step, "flags": flags}, la, lo, pr, names)
    except (OSError, ValueError, struct.error):
        mt, got = None, None
    _files[key] = (now, mt, got)
    return got


def load_tracks(key, data_dir):
    """(header, lat [steps, n] int16 ×100, lon) of a layer's orbit tracks (hub/jobs/sats.py .trk), re-read when the
    file changes (checked every 10 s); None when there isn't one."""
    hit = _files.get(key + ".trk")
    now = time.time()
    if hit and now - hit[0] < 10:
        return hit[2]
    path = os.path.join(data_dir, "issmap", f"sats_{key}.trk")
    try:
        mt = os.stat(path).st_mtime
        if hit and hit[1] == mt:
            _files[key + ".trk"] = (now, mt, hit[2])
            return hit[2]
        raw = open(path, "rb").read()
        magic, n, steps, t0, step, period = TRK.unpack_from(raw)
        if magic != b"TRK1":
            raise ValueError("not a tracks file")
        o = TRK.size
        la = np.frombuffer(raw, "<i2", steps * n, o).reshape(steps, n)
        lo = np.frombuffer(raw, "<i2", steps * n, o + 2 * steps * n).reshape(steps, n)
        got = ({"n": n, "steps": steps, "t0": t0, "step": step, "period": period}, la, lo)
    except (OSError, ValueError, struct.error):
        mt, got = None, None
    _files[key + ".trk"] = (now, mt, got)
    return got


def track_pick(lat, lon, ok, count, centre=None, near_km=0.0):
    """Which satellites get an orbit track: the nearest ``count`` to centre (within near_km) when both are given,
    else ``count`` spread evenly through the layer (the same ones from one moment to the next)."""
    cand = np.flatnonzero(ok)
    if count <= 0 or cand.size == 0:
        return cand[:0]
    if centre is not None and near_km > 0:
        d = _gc_deg(centre[0], centre[1], lat[cand], lon[cand]) * 111.2
        cand = cand[d <= near_km]
        return cand[np.argsort(d[d <= near_km])[:count]]
    if cand.size <= count:
        return cand
    return cand[np.unique(np.linspace(0, cand.size - 1, count).round().astype(int))]


def _tracks_onto(img, v, left, key, tr, t, sel, rgb):
    """The orbit tracks of satellites ``sel``: each one's ground track from half an orbit before t to half an orbit
    after (through where it is now), drawn faint into a cached mask (redrawn when the track's window moves a step)."""
    from display.modules import issmap
    h, la, lo = tr
    hs = int(np.ceil(h["period"] / 2 / h["step"]))
    b = int(np.floor((t - h["t0"]) / h["step"]))           # (both ends move together, once a step)
    i0, i1 = max(0, b - hs), min(h["steps"] - 1, b + hs + 1)
    if i1 - i0 < 2 or sel.size == 0:
        return

    def segs():
        a, o = la[i0:i1 + 1][:, sel], lo[i0:i1 + 1][:, sel]
        good = (a != 32767) & (o != 32767)
        x = v.wx(o / 100.0)
        y = v.y(a / 100.0) - v.y0
        k = (good[:-1] & good[1:]).ravel()
        x0 = x[:-1].ravel()
        x1 = issmap._unwrap(x0, x[1:].ravel(), v.W)
        return x0[k], y[:-1].ravel()[k], x1[k], y[1:].ravel()[k]

    _mesh_onto(img, v, left, (key + "/tracks", v.key, h["t0"], i0, i1, hash(sel.tobytes())), segs,
               np.array([int(ch * TRACK_DIM) for ch in rgb], np.uint8))


_onmap: dict = {}
_trails: dict = {}


def _on_map_at(v, left, key, f, i):
    """Which of a layer's satellites were on the map (view v, from world x ``left``) at its position step i, cached
    per layer and view: each step is worked out once while it's in a trail's window."""
    h, la, lo = f[0], f[1], f[2]
    wide = v.W <= v.w                                        # (the whole world across: it doesn't matter where)
    ck = (h["t0"], h["step"], h["n"], None if wide else left)
    c = _onmap.get((key, v.key))
    if c is None or c[0] != ck:
        c = _onmap[(key, v.key)] = (ck, {})
    m = c[1].get(i)
    if m is None:
        a, o = la[i], lo[i]
        good = (a != 32767) & (o != 32767)
        y = v.y(a / 100.0)
        sx = (v.wx(o / 100.0) - left) % v.W
        m = c[1][i] = good & (y >= -1) & (y < v.h + 1) & ((sx < v.w + 1) | (sx > v.W - 2))
    return m


def _trail_alpha(age, T):
    """How bright (0-1) a trail is this many seconds back along it, for a trail T s long: full for TRAIL_HOLD of it,
    then fading to nothing at its end."""
    hold = TRAIL_HOLD * T
    return np.clip(1.0 - (np.asarray(age, float) - hold) / max(1.0, T - hold), 0.0, 1.0)


def _trails_onto(img, v, left, key, f, t, minutes, rgb, now, wx, wy, dim, looks=None):
    """Trails: every satellite that's been on the map in the last ``minutes``, the way it went in that time (from the
    hub's positions, a step apart), bright and then fading towards the trail's end, so one that has crossed the map
    leaves its trail there a good while after it's gone. ``dim``: each satellite's own brightness (the layer's, and
    Satellites Overhead's ``outside`` past the horizon; ``looks``: the settings it comes from, so a change to them
    draws the trails again, while satellites crossing the horizon wait for the next redraw). Drawn into a cache once a step and every TRAIL_EVERY (per
    layer and view); the stretch from the last step to where each one is now every frame."""
    from display.modules import issmap
    h, la, lo = f[0], f[1], f[2]
    T = minutes * 60.0
    b = int(np.floor((t - h["t0"]) / h["step"]))            # (the last step before now)
    a0 = max(0, int(np.ceil((t - T - h["t0"]) / h["step"])))
    if b < 0 or b >= h["steps"] or a0 > b:
        return
    lat, lon, ok = now
    c = _onmap.get((key, v.key))
    if c is not None:                                         # (steps that have left the window)
        for i in [i for i in c[1] if i < a0 or i > b]:
            del c[1][i]
    seen = np.zeros(h["n"], bool)
    for i in range(a0, b + 1):
        seen |= _on_map_at(v, left, key, f, i)
    sel = np.flatnonzero(seen)                                # (on the map at a step: changes once a step)
    if sel.size > TRAILS_MAX:                                 # (the ones on it at the last step first)
        last = _on_map_at(v, left, key, f, b)
        sel = np.concatenate([sel[last[sel]], sel[~last[sel]]])[:TRAILS_MAX]
    ck = (left, h["t0"], b, int(t // TRAIL_EVERY), minutes, hash(sel.tobytes()), looks)
    hit = _trails.get((key, v.key))
    if hit is None or hit[0] != ck:
        A = np.zeros((v.h, v.w), np.float32)
        if b > a0 and sel.size:
            a, o = la[a0:b + 1][:, sel], lo[a0:b + 1][:, sel]
            good = (a != 32767) & (o != 32767)
            x, y = v.wx(o / 100.0), v.y(a / 100.0)
            ages = t - (h["t0"] + np.arange(a0, b + 1) * h["step"])
            al = (_trail_alpha((ages[:-1] + ages[1:]) / 2, T)[:, None] * dim[sel][None, :]).ravel()
            k = (good[:-1] & good[1:]).ravel() & (al > 0)
            x0 = x[:-1].ravel()[k]
            x1 = issmap._unwrap(x0, x[1:].ravel()[k], v.W)
            X0, Y0, X1, Y1, _t0, _t1, keep, steps = issmap.in_zone(v, left, x0, y[:-1].ravel()[k], x1, y[1:].ravel()[k])
            xs, ys, idx = issmap._samples(X0, Y0, X1, Y1, steps)
            xi, yi = (np.rint(xs).astype(np.int64) - left) % v.W, np.rint(ys).astype(np.int64)
            inside = (xi < v.w) & (yi >= 0) & (yi < v.h)
            np.maximum.at(A, (yi[inside], xi[inside]), al[k][keep][idx][inside].astype(np.float32))
        hit = _trails[(key, v.key)] = (ck, A)
    A = hit[1]
    m = A > 0
    if m.any():
        px = img[m].astype(np.float32)
        img[m] = (px + (np.asarray(rgb, np.float32) - px) * (A[m] * TRAIL_DIM)[:, None] + 0.5).astype(img.dtype)
    sx = (wx - left) % v.W                                    # (the newest stretch, up to where each one is now:
    here = ok & (wy >= -1) & (wy < v.h + 1) & ((sx < v.w + 1) | (sx > v.W - 2))   # those on the map at the last
    s = np.flatnonzero((seen | here) & ok & (la[b] != 32767) & (lo[b] != 32767) & (dim > 0))  # step or now)
    if s.size > TRAILS_MAX:
        s = s[:TRAILS_MAX]
    if s.size:
        issmap._seg_line(img, v, left, v.wx(lo[b][s] / 100.0), v.y(la[b][s] / 100.0), wx[s], wy[s], rgb,
                         (TRAIL_DIM * dim[s]).astype(np.float32))


_near: dict = {}
_lines: dict = {}
VIEWS_KEPT = 6                # a layer's lines are kept for this many views (the wall's zones; a zoom slider in the
#                               control panel tries hundreds, each a few hundred kB)


def _forget(cache, key, vkey):
    """Drop a layer's entries for all but the last VIEWS_KEPT views (this one among them)."""
    old = [k for k in cache if k[0] == key and k[1] != vkey]
    for k in old[:max(0, len(old) - (VIEWS_KEPT - 1))]:
        del cache[k]


def _near_map_at(v, left, key, f, i, pad):
    """Which of a layer's satellites were on the map or within pad px of it at position step i: the only ones whose
    way to the next step (or from the last) can cross it. Cached per layer and view, a step at a time."""
    h, la, lo = f[0], f[1], f[2]
    ck = (h["t0"], h["step"], h["n"], left, pad)
    c = _near.get((key, v.key))
    if c is None or c[0] != ck:
        c = _near[(key, v.key)] = (ck, {})
    m = c[1].get(i)
    if m is None:
        a, o = la[i], lo[i]
        y = v.y(a / 100.0)
        sx = (v.wx(o / 100.0) - left + pad) % v.W          # (from pad px left of the map)
        m = c[1][i] = (a != 32767) & (o != 32767) & (y >= -pad) & (y < v.h + pad) & (sx < v.w + 2 * pad)
    return m


def line_times(v, left, f, sel, a0, b1, open_ends=True):
    """The ways of satellites ``sel`` across the map between position steps a0 and b1: (x0, y0, x1, y1, which of sel)
    for every stretch on the map, in map px (cut at its edges), and when each stretch starts and ends (-inf / inf:
    already on the map at a0 / still on it at b1, unless ``open_ends`` is off: then the times they really are). One
    that never crosses has no stretch; one that crosses twice has stretches a while apart, and is off the map in
    between."""
    h, la, lo = f[0], f[1], f[2]
    a, o = la[a0:b1 + 1][:, sel], lo[a0:b1 + 1][:, sel]
    good = (a != 32767) & (o != 32767)
    y = v.y(a / 100.0)
    x = (v.wx(o / 100.0) - left - v.w / 2 + v.W / 2) % v.W - v.W / 2 + v.w / 2     # (map px, the short way to it)
    xa, ya = x[:-1], y[:-1]
    dx = (x[1:] - xa + v.W / 2) % v.W - v.W / 2
    dy = y[1:] - ya
    t0, t1 = np.zeros(xa.shape), np.ones(xa.shape)
    ok = good[:-1] & good[1:] & ((dx != 0) | (dy != 0))     # (one that isn't moving has no way across)
    with np.errstate(divide="ignore", invalid="ignore"):   # (Liang-Barsky against the map, all at once)
        for p_, q in ((-dx, xa + 0.5), (dx, v.w - 0.5 - xa), (-dy, ya + 0.5), (dy, v.h - 0.5 - ya)):
            r = q / p_
            ok &= ~((p_ == 0) & (q < 0))
            t0 = np.where(p_ < 0, np.maximum(t0, r), t0)
            t1 = np.where(p_ > 0, np.minimum(t1, r), t1)
    ok &= t0 < t1
    T = (h["t0"] + (a0 + np.arange(xa.shape[0])) * h["step"])[:, None]
    tin, tout = T + t0 * h["step"], T + t1 * h["step"]
    if open_ends:
        tin[0] = np.where(t0[0] <= 0, -np.inf, tin[0])      # (on the map at either end of what there is: for all
        tout[-1] = np.where(t1[-1] >= 1, np.inf, tout[-1])  # we know, it has been or stays)
    j, s = np.nonzero(ok)
    return (xa[j, s] + dx[j, s] * t0[j, s], ya[j, s] + dy[j, s] * t0[j, s],
            xa[j, s] + dx[j, s] * t1[j, s], ya[j, s] + dy[j, s] * t1[j, s], s), tin[j, s], tout[j, s]


def line_alpha(t, te, tx):
    """How solid (0-1) an orbit line is at t for a satellite that comes onto the map at te and leaves it at tx:
    fading in over the LINE_IN before, solid while it's on, fading out over the LINE_OUT after. In sixteenths, so a
    line is only drawn again when it shows."""
    q = np.where(t < te, 1.0 - (te - t) / LINE_IN, np.where(t > tx, 1.0 - (t - tx) / LINE_OUT, 1.0))
    return np.round(np.clip(np.nan_to_num(q, nan=0.0, posinf=1.0, neginf=0.0), 0.0, 1.0) * 16.0) / 16.0


def _lines_onto(img, v, left, key, f, t, span, rgb, dim):  # dim(sel): how bright each of those satellites is
    """Satellites Overhead's orbit lines (see the top): for every satellite of the layer whose way takes it across
    the map within ``span`` s of now, that way from edge to edge. Which satellites: from masks kept a step at a time;
    their ways: worked out when the steps or the satellites change; the lines: drawn again only when one's
    brightness changes a sixteenth (while fading), else laid over the map from the last drawing."""
    from display.modules import issmap
    h = f[0]
    step = float(h["step"])
    a0 = max(0, int(np.floor((t - span - h["t0"]) / step)))
    b1 = min(h["steps"] - 1, int(np.ceil((t + span - h["t0"]) / step)))
    if b1 - a0 < 1 or not h["n"]:
        return
    pad = float(np.ceil(LINE_KM_S * step / max(1e-6, float(getattr(v, "km_per_px", 1.0)))) + 2)
    gk = (left, h["t0"], h["n"], a0, b1, pad)
    hit = _lines.get((key, v.key))
    if hit is None or hit[0] != gk:                           # (once a step: who, and their ways across)
        near = np.zeros(h["n"], bool)
        for i in range(a0, b1 + 1):
            near |= _near_map_at(v, left, key, f, i, pad)
        c = _near.get((key, v.key))
        if c is not None:                                     # (steps that have left the window)
            for i in [i for i in c[1] if i < a0 or i > b1]:
                del c[1][i]
        sel = np.flatnonzero(near)
        segs, tin, tout = line_times(v, left, f, sel, a0, b1)
        hit = _lines[(key, v.key)] = [gk, segs, tin, tout, None, None, sel]
        _forget(_lines, key, v.key)
        _forget(_near, key, v.key)
    _gk, segs, tin, tout, ak, lit, sel = hit
    if not segs[0].size:                                      # (none of them crosses it)
        return
    al = np.zeros(sel.size)                                  # (each satellite's line: as solid as its stretch
    np.maximum.at(al, segs[4], line_alpha(t, tin, tout))      # nearest in time, so one that comes back later
    al *= dim(sel)                                            # isn't lit all the while it's away)
    if np.count_nonzero(al) > LINES_MAX:                      # (the solid ones first)
        al[np.argsort(-al, kind="stable")[LINES_MAX:]] = 0.0
    k = al.astype(np.float32).tobytes()
    if ak != k:
        A = np.zeros((v.h, v.w), np.float32)
        x0, y0, x1, y1, s = segs
        m = al[s] > 0
        if m.any():
            xs, ys, idx = issmap._samples(x0[m], y0[m], x1[m], y1[m])
            xi, yi = np.rint(xs).astype(np.int64), np.rint(ys).astype(np.int64)
            inside = (xi >= 0) & (xi < v.w) & (yi >= 0) & (yi < v.h)
            np.maximum.at(A, (yi[inside], xi[inside]), al[s][m][idx][inside].astype(np.float32))
        yy, xx = np.nonzero(A)                                # (the pixels lit and how much: all a frame needs)
        lit = hit[5] = (yy, xx, (A[yy, xx] * LINE_DIM)[:, None])
        hit[4] = k
    yy, xx, a = lit
    if yy.size:
        px = img[yy, xx].astype(np.float32)
        img[yy, xx] = (px + (np.asarray(rgb, np.float32) - px) * a + 0.5).astype(img.dtype)


_tails: dict = {}


def tail_alpha(t, ts):
    """How bright (0-1) a tail is at t where its satellite was at time(s) ts: 1 where it is now, fading evenly to
    nothing TAIL_S back; nothing ahead of it."""
    ts = np.asarray(ts, float)
    return np.where(ts > t, 0.0, np.clip(1.0 - (t - ts) / TAIL_S, 0.0, 1.0))


def _tails_onto(img, v, left, key, f, t, rgb, dim):  # dim(sel): how bright each of those satellites is
    """Satellites Overhead's trails (see the top): behind every satellite that is on the map or was within TAIL_S,
    the way it came, fading out along it. Which satellites and the pixels of their ways (each with the time its
    satellite was there): worked out once a position step; a frame only works out how bright each pixel is now."""
    from display.modules import issmap
    h = f[0]
    step = float(h["step"])
    b = int(np.floor((t - h["t0"]) / step))                 # (the last step before now)
    a0 = max(0, int(np.floor((t - TAIL_S - h["t0"]) / step)))
    b1 = min(h["steps"] - 1, b + 1)
    if b < 0 or b1 - a0 < 1 or not h["n"]:
        return
    pad = float(np.ceil(LINE_KM_S * step / max(1e-6, float(getattr(v, "km_per_px", 1.0)))) + 2)
    gk = (left, h["t0"], h["n"], a0, b1, pad)
    hit = _tails.get((key, v.key))
    if hit is None or hit[0] != gk:
        near = np.zeros(h["n"], bool)
        for i in range(a0, b1 + 1):
            near |= _near_map_at(v, left, key, f, i, pad)
        c = _near.get((key, v.key))
        if c is not None:                                     # (steps that have left the window)
            for i in [i for i in c[1] if i < a0 or i > b1]:
                del c[1][i]
        sel = np.flatnonzero(near)
        (x0, y0, x1, y1, s), ta, tb = line_times(v, left, f, sel, a0, b1, open_ends=False)
        if np.unique(s).size > TAILS_MAX:                     # (too many: the ones last on the map)
            last = np.full(sel.size, -np.inf)
            np.maximum.at(last, s, tb)
            keep = np.zeros(sel.size, bool)
            keep[np.argsort(-last, kind="stable")[:TAILS_MAX]] = True
            k = keep[s]
            x0, y0, x1, y1, s, ta, tb = x0[k], y0[k], x1[k], y1[k], s[k], ta[k], tb[k]
        xs, ys, idx = issmap._samples(x0, y0, x1, y1)
        if idx.size:
            first = np.flatnonzero(np.r_[True, idx[1:] != idx[:-1]])        # (each stretch's first sample)
            count = np.diff(np.r_[first, idx.size])
            along = (np.arange(idx.size) - np.repeat(first, count)) / np.repeat(np.maximum(count - 1, 1), count)
            ts = ta[idx] + (tb - ta)[idx] * along                             # (when the satellite was at each)
            xi, yi = np.rint(xs).astype(np.int64), np.rint(ys).astype(np.int64)
            ok = (xi >= 0) & (xi < v.w) & (yi >= 0) & (yi < v.h)
            flat, ts, who = (yi * v.w + xi)[ok], ts[ok], s[idx][ok]
            order = np.argsort(flat, kind="stable")                           # (pixels more than one tail crosses:
            flat = flat[order]                                                #  the brightest of them)
            starts = np.flatnonzero(np.r_[True, flat[1:] != flat[:-1]]) if flat.size else np.zeros(0, np.int64)
            px = flat[starts] if flat.size else flat
            geo = (ts[order], who[order], starts, px // v.w, px % v.w)
        else:
            geo = None
        hit = _tails[(key, v.key)] = (gk, sel, geo)
        _forget(_tails, key, v.key)
        _forget(_near, key, v.key)
    _gk, sel, geo = hit
    if geo is None or not geo[0].size:
        return
    ts, who, starts, yy, xx = geo
    a = tail_alpha(t, ts) * dim(sel)[who]
    if not a.any():
        return
    a = np.maximum.reduceat(a, starts)
    lit = a > 0
    yy, xx = yy[lit], xx[lit]
    px = img[yy, xx].astype(np.float32)
    img[yy, xx] = (px + (np.asarray(rgb, np.float32) - px) * (a[lit] * TAIL_DIM)[:, None] + 0.5).astype(img.dtype)


_picks: dict = {}


def steady_pick(key, tr, t, lat, lon, ok, count, centre=None, near_km=0.0, extra=None):
    """track_pick, worked out again only when the tracks' window moves a step (or the settings change), so the same
    satellites keep their tracks between steps: no tracks coming and going, no redrawing every frame."""
    h = tr[0]
    ck = (h["t0"], int(np.floor((t - h["t0"]) / h["step"])), count, near_km, extra)
    hit = _picks.get(key)
    if hit is None or hit[0] != ck:
        hit = _picks[key] = (ck, track_pick(lat, lon, ok, count, centre, near_km))
    return hit[1]


def positions(f, t):
    """(lat, lon, ok) arrays at time t, or None when the file doesn't cover t."""
    if f is None:
        return None
    h, la, lo, _pr, _names = f
    x = (t - h["t0"]) / h["step"]
    i = int(np.floor(x))
    if i < 0 or i + 1 >= h["steps"] or h["n"] == 0:
        return None
    fr = x - i
    a0, a1 = la[i].astype(np.float32), la[i + 1].astype(np.float32)
    o0, o1 = lo[i].astype(np.float32), lo[i + 1].astype(np.float32)
    ok = (a0 != 32767) & (a1 != 32767)
    d = o1 - o0
    d = np.where(d > 18000, d - 36000, np.where(d < -18000, d + 36000, d))   # across the date line
    lat = (a0 + (a1 - a0) * fr) / 100.0
    lon = ((o0 + d * fr) / 100.0 + 540.0) % 360.0 - 180.0
    return lat, lon, ok


def count(key, data_dir):
    f = load(key, data_dir)
    return f[0]["n"] if f else None


def _xyz(lat, lon, r):
    la, lo = np.radians(lat), np.radians(lon)
    return np.stack([r * np.cos(la) * np.cos(lo), r * np.cos(la) * np.sin(lo), r * np.sin(la)], axis=-1)


MESH_EVERY = 5.0              # s: the trellis is drawn again this often (its satellites move under a pixel)
_meshes: dict = {}


def _mesh_onto(img, v, left, key, segs, rgb):
    """A trellis (its lines worked out by segs(): world x, raster y), drawn into a mask of the world every MESH_EVERY
    and laid over the map from it: thousands of links cost one copy a second."""
    from display.modules import issmap
    hit = _meshes.get(key[0])
    if hit is None or hit[0] != key:
        x0, y0, x1, y1 = segs()
        m = np.zeros((v.mh, v.RW), bool)
        x0, y0, x1, y1, _t0, _t1, _k, steps = issmap.in_zone(v, v.cx0, x0, y0, x1, y1)
        xs, ys, _ = issmap._samples(x0, y0, x1, y1, steps)
        xi, yi = (np.rint(xs).astype(np.int64) - v.cx0) % v.W, np.rint(ys).astype(np.int64)
        ok = (yi >= 0) & (yi < v.mh) & (xi < v.RW)
        m[yi[ok], xi[ok]] = True
        hit = _meshes[key[0]] = (key, m)
    sr, rr = v.rows()
    band = img[sr]
    win = np.empty(band.shape[:2], bool)
    v.window(win, hit[1][rr], left)
    band[win] = rgb


MESH_ANIM = 300               # at most this many trellis links carry a moving dot at once


def _gc_deg(lat1, lon1, lat2, lon2):
    la1, la2 = np.radians(lat1), np.radians(lat2)
    c = np.sin(la1) * np.sin(la2) + np.cos(la1) * np.cos(la2) * np.cos(np.radians(lon2 - lon1))
    return np.degrees(np.arccos(np.clip(c, -1, 1)))


def draw(img, v, left, t, mapset, data_dir, iss_pos, iss_xy, paths, label_items, lab, lab_rgb, icons, observer=None,
         up=None):
    """Every layer switched on, onto the map (and its moving data into ``paths``, its names into ``label_items``).
    Returns {layer: how many satellites it has}.

    observer (Satellites Overhead): (lat, lon, min_el, outside) of the wall's home. Then near_km is measured from it,
    the satellites it can't see (less than min_el above its horizon) are drawn ``outside`` as bright (0: not at all),
    GPS's lines go from it to the ones it sees, and ``up`` gets {layer: how many it sees}."""
    from display.modules import issmap
    from display.modules.flags import flag_char, logo_char
    from display.modules.maplabels import name_for
    counts = {}
    ways = issmap.overhead_paths(mapset) if observer else ""    # (Satellites Overhead's own trails or lines)
    lines = ways in ("trails", "lines")
    budget = NAMES_MAX                                       # (satellite names across every layer, for the Pi)
    for key, L in LAYERS.items():
        st = settings(mapset, key)
        if not st.get("on"):
            continue
        f = load(key, data_dir)
        if f is None:
            continue
        counts[key] = f[0]["n"]
        got = positions(f, t)
        if got is None:
            continue
        lat, lon, ok = got
        rgb = hex_rgb(st.get("colour"), hex_rgb(L["colour"]))
        try:
            bright = max(0.1, min(1.0, float(st.get("brightness", 0.7))))
        except (TypeError, ValueError):
            bright = 0.7
        wx, wy = v.wx(lon), v.y(lat)
        seen = None
        if observer:
            rho = issmap.footprint_deg(float(L.get("alt_km", 550)), observer[2])
            seen = ok & (_gc_deg(observer[0], observer[1], lat, lon) <= rho)
            if up is not None:
                up[key] = int(seen.sum())
        outside = max(0.0, min(1.0, float(observer[3]))) if observer else 1.0
        sx = (wx - left) % v.W                               # (on the zone across too: zoomed in, most of a
        on_map = ok & (wy >= 0) & (wy < v.h) & ((sx < v.w + 3) | (sx > v.W - 3))   # layer is off to the sides)
        if observer and outside <= 0:
            on_map &= seen
        n_map = int(on_map.sum())
        mark = st.get("mark") if st.get("mark") in MARKS else "auto"
        icon = mark == "icon" or (mark == "auto" and n_map <= ICON_MAX)
        # orbit tracks and links first (under the satellites)
        try:
            n_tracks = max(0, min(TRACKS_MAX, int(st.get("tracks") or 0)))
        except (TypeError, ValueError):
            n_tracks = 0
        tsel = np.zeros(0, np.int64)
        if lines:                                              # (Satellites Overhead: its own, not these)
            n_tracks = 0
            if L["orbit"] in LINE_SPAN:
                as_bright = lambda s: np.where(seen[s], bright, bright * outside)   # (as its satellite: past the
                if ways == "trails":                                               #  horizon, dimmer)
                    _tails_onto(img, v, left, key, f, t, rgb, as_bright)
                else:
                    _lines_onto(img, v, left, key, f, t, LINE_SPAN[L["orbit"]], rgb, as_bright)
        if n_tracks and L["orbit"] != "geo":
            tr = load_tracks(key, data_dir)
            if tr and tr[0]["n"] == f[0]["n"]:
                pick_ok = ok if seen is None else ok & seen
                centre = observer[:2] if observer else iss_pos
                tsel = steady_pick(key, tr, t, lat, lon, pick_ok, n_tracks, centre, float(st.get("near_km") or 0),
                                   tuple(observer) if observer else None)
                _tracks_onto(img, v, left, key, tr, t, tsel, rgb)
        try:
            trail = max(0.0, min(TRAIL_MAX, float(st.get("trail") or 0)))
        except (TypeError, ValueError):
            trail = 0.0
        if trail and L["orbit"] != "geo" and not lines:
            dim = np.full(f[0]["n"], bright, np.float32)        # (as bright as the layer; past home's horizon, as
            if seen is not None:                               # its satellites are)
                dim[~seen] *= outside
            _trails_onto(img, v, left, key, f, t, trail, rgb, (lat, lon, ok), wx, wy, dim, (bright, outside))
        if st.get("links"):
            near = float(st.get("near_km") or 0)
            if L["mesh"] and f[3].size:
                a, b = f[3][:, 0], f[3][:, 1]
                k = ok[a] & ok[b]
                if seen is not None:                           # (overhead: the links home could see, both ends up)
                    k &= seen[a] & seen[b]
                centre = observer[:2] if observer else iss_pos
                if near > 0 and centre:
                    mid_la, mid_lo = (lat[a] + lat[b]) / 2, lon[a]
                    k &= _gc_deg(centre[0], centre[1], mid_la, mid_lo) * 111.2 <= near
                a, b = a[k], b[k]
                x0 = wx[a]
                x1 = issmap._unwrap(x0, wx[b], v.W)
                dim = np.array([int(c * 0.3) for c in rgb], np.uint8)   # (solid and dim)
                _mesh_onto(img, v, left, (key, v.key, int(t // MESH_EVERY), near, st.get("colour")),
                           lambda: (x0, wy[a] - v.y0, x1, wy[b] - v.y0), dim)
                if a.size:
                    pick = np.arange(a.size)
                    if a.size > MESH_ANIM:                     # (a different few every 20 s)
                        rng = np.random.default_rng(int(t // 20))
                        pick = rng.choice(a.size, MESH_ANIM, replace=False)
                    paths.append({"kind": "segs", "x0": x0[pick], "y0": wy[a][pick], "x1": x1[pick], "y1": wy[b][pick],
                                  "phase": (pick * 0.6180339) % 1.0, "rgb": rgb, "left": left, "W": v.W,
                                  "speed": st.get("speed", "normal"), "direction": "down"})
            elif key == "gps" and observer and seen.any():      # Satellites Overhead: the ones home can see
                hx, hy = float(v.wx(observer[1])), float(v.y(observer[0]))
                x1 = wx[seen]
                x0 = issmap._unwrap(x1, np.full(x1.size, hx), v.W)
                issmap._seg_line(img, v, left, x0, np.full(x1.size, hy), x1, wy[seen], tuple(int(c * 0.5) for c in rgb),
                                 np.full(x1.size, 0.5, np.float32))
                paths.append({"kind": "segs", "x0": x1, "y0": wy[seen], "x1": x0, "y1": np.full(x1.size, hy),
                              "phase": np.arange(x1.size) * 0.37 % 1.0, "rgb": rgb, "left": left, "W": v.W,
                              "speed": "normal", "direction": "down"})
            elif key == "gps" and iss_pos and not observer:    # the ISS's GPS receivers: the satellites it can see
                iss = _xyz(np.array([iss_pos[0]]), np.array([iss_pos[1]]), issmap.R_KM + issmap.ALT_KM)[0]
                sats = _xyz(lat, lon, issmap.R_KM + 20200.0)
                d = sats - iss
                f_ = np.clip(-(d @ iss) / np.maximum((d * d).sum(axis=1), 1e-9), 0, 1)
                closest = iss[None, :] + f_[:, None] * d
                seen = ok & (np.linalg.norm(closest, axis=1) > issmap.R_KM + 80)
                if seen.any():
                    x0 = np.full(int(seen.sum()), iss_xy[0])
                    x1 = issmap._unwrap(x0, wx[seen], v.W)
                    y0 = np.full(x0.size, iss_xy[1])
                    issmap._seg_line(img, v, left, x0, y0, x1, wy[seen], tuple(int(c * 0.5) for c in rgb),
                                     np.full(x0.size, 0.5, np.float32))
                    paths.append({"kind": "segs", "x0": x1, "y0": wy[seen], "x1": x0, "y1": y0,
                                  "phase": np.arange(x0.size) * 0.37 % 1.0, "rgb": rgb, "left": left, "W": v.W,
                                  "speed": "normal", "direction": "down"})
            elif key == "goes":                                # down to NOAA's station at Wallops
                gx, gy = float(v.wx(WALLOPS[1])), float(v.y(WALLOPS[0]))
                x0 = wx[ok]
                x1 = issmap._unwrap(x0, np.full(x0.size, gx), v.W)
                y1 = np.full(x0.size, gy)
                issmap._seg_line(img, v, left, x0, wy[ok], x1, y1, tuple(int(c * 0.6) for c in rgb),
                                 np.full(x0.size, 0.6, np.float32))
                paths.append({"kind": "segs", "x0": x0, "y0": wy[ok], "x1": x1, "y1": y1,
                              "phase": np.arange(x0.size) * 0.29 % 1.0, "rgb": rgb, "left": left, "W": v.W,
                              "speed": "slow", "direction": "down"})
        # the satellites (past home's horizon dimmer)
        sel = np.flatnonzero(on_map)
        alpha = np.full(sel.size, bright, np.float32)
        if seen is not None:
            alpha[~seen[sel]] *= outside
        if icon:
            art = SAT_ART[L["orbit"]]
            for j, row in enumerate(art):
                for i, ch in enumerate(row):
                    if ch != ".":
                        dx, dy = i - len(row) // 2, j - len(art) // 2
                        issmap._plot(img, wx[sel] + dx, wy[sel] + dy, rgb, alpha, left, v.W)
            hw_, hh_ = len(art[0]) // 2 + 1, len(art) // 2 + 1
            X = np.rint((wx[sel] - left) % v.W).astype(int)
            Y = np.rint(wy[sel]).astype(int)
            icons.extend((int(x) - hw_, int(y) - hh_, int(x) + hw_, int(y) + hh_) for x, y in zip(X, Y))
        else:
            issmap._plot(img, wx[sel], wy[sel], rgb, alpha, left, v.W)
            ts = tsel[on_map[tsel]]                            # the ones with a track: their icon, riding along it
            if ts.size:
                art = SAT_ART[L["orbit"]]
                for j, row in enumerate(art):
                    for i, ch in enumerate(row):
                        if ch != ".":
                            dx, dy = i - len(row) // 2, j - len(art) // 2
                            issmap._plot(img, wx[ts] + dx, wy[ts] + dy, rgb, np.ones(ts.size, np.float32), left, v.W)
        # names (and the flag of who runs them): any layer, once few enough of it are on the map (zoomed in far
        # enough); Satellites Overhead names the ones above the horizon first
        if (st.get("label") or lab.get("name")) and 0 < sel.size:
            named = sel if seen is None else np.concatenate([sel[seen[sel]], sel[~seen[sel]]])
            if named.size <= label_max(lab) and budget > 0:
                named = named[:budget]
                budget -= named.size
                art = SAT_ART[L["orbit"]]
                hw_, hh_ = (len(art[0]) // 2 + 1, len(art) // 2 + 1) if icon else (1, 1)
                names, fl = f[4], flag_char(L["flag"]) if lab.get("flag") else ""
                own = f[0].get("flags") if lab.get("flag") else None       # (each object's own owner's flag)
                mark = logo_char(key) if lab.get("logo", True) else ""
                for i in named:
                    x, y = int(np.rint((wx[i] - left) % v.W)) % v.W, int(np.rint(wy[i]))
                    if x >= v.w:                                 # (just past the zone's edge: no name there)
                        continue
                    nm = names[i] if i < len(names) else ""
                    text = name_for(mapset, nm, None)                # (a name of your own stays as you wrote it)
                    text = (text or (_with_logo(_short_name(nm), mark) if mark else _short_name(nm))).upper()
                    label_items.append({"text": (flag_char(own[i]) if own and i < len(own) else fl) + text,
                                        "anchor": (x, y),
                                        "half": (hw_, hh_), "pos": lab.get("pos", "auto"), "prio": 6,
                                        "fixed": lab.get("pos", "auto") != "auto",   # (a place of its own: kept)
                                        "rgb": rgb if st.get("label") else lab_rgb, "edge": lab.get("edge", "outline"),
                                        "optional": True})
    return counts


def label_max(lab) -> int:
    """How many of a layer's satellites can be on the map with their names shown (``map.labels.sats.max``)."""
    try:
        return max(LABEL_RANGE[0], min(LABEL_RANGE[1], int(lab.get("max", LABEL_MAX))))
    except (TypeError, ValueError):
        return LABEL_MAX


def _with_logo(name, mark):
    """'STARLINK-31234' -> the Starlink mark + '31234' (the operator's name at the start swapped for its mark)."""
    import re
    m = re.match(r"(STARLINK)[-\s]*(.*)$", name.strip(), re.I)
    return mark + m.group(2) if m and m.group(2) else name


def _short_name(n):
    """'GPS BIIR-5  (PRN 22)' -> 'PRN 22'; 'GOES 18' stays; 'STARLINK-1008' stays."""
    import re
    m = re.search(r"\(PRN (\d+)\)", n)
    if m:
        return "PRN " + m.group(1)
    m = re.search(r"\((GOES \d+)\)", n)
    return m.group(1) if m else n.strip()
