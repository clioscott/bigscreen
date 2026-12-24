"""Small maps for the "Here & nearby" alert screens (display/modules/alert_ribbon.py): the affected area and home,
framed together at the panel's own size.

Each map is two files in data/minimaps/, named after what they show (rendered once, reused until it changes):

    <prefix>_<key>.bin    the finished ground: grey land, dark water, roads, coastlines, (h, w, 3) uint8
    <prefix>_<key>.mask   the affected area, (h, w) uint8 (255 inside)

The display only tints the area, animates the weather inside it and, when home is in it, draws rings from there.
"""

from __future__ import annotations

import hashlib
import json
import math

import numpy as np
from PIL import Image, ImageDraw

from hub import paths

OUT = paths.DATA_DIR / "minimaps"
W, H = 162, 82
SMALL = (88, 60)                             # beside a long text
VERSION = 1                                  # bump when the look changes
PAD = 12                                     # room round the area and home (no icon there, just the rings)
MIN_KPP, MAX_KPP = 0.12, 1.1                 # km per pixel, closest and widest (the small map goes 1.4 times wider)
TOWNS = {"Vancouver": (-123.12, 49.262), "Surrey": (-122.849, 49.19), "N Van": (-123.07, 49.325), "Langley": (-122.66, 49.10),
         "Coquitlam": (-122.80, 49.285), "Delta": (-123.06, 49.085), "Abbotsford": (-122.30, 49.05), "Mission": (-122.31, 49.135),
         "Chilliwack": (-121.95, 49.158), "Hope": (-121.44, 49.38), "Squamish": (-123.155, 49.70), "Whistler": (-122.957, 50.116),
         "Pemberton": (-122.805, 50.32), "Sechelt": (-123.755, 49.474), "Gibsons": (-123.505, 49.40), "Nanaimo": (-123.94, 49.166),
         "Victoria": (-123.365, 48.43), "Kelowna": (-119.49, 49.888), "Kamloops": (-120.34, 50.675), "Penticton": (-119.59, 49.49),
         "Merritt": (-120.79, 50.112), "Lillooet": (-121.94, 50.686)}


def _signed(ring):
    """Twice a ring's area, its sign saying which way round it runs."""
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, list(ring[1:]) + [ring[0]]))


def geometry(geoms):
    """One shapely geometry from GeoJSON-style dicts, shapely shapes, or a polygon's ArcGIS rings [[lon, lat], …],
    whose holes run the other way round from the outline they're in."""
    from shapely.geometry import Polygon, shape
    from shapely.ops import unary_union
    out, holes = [], []
    rings = [g for g in geoms or [] if isinstance(g, (list, tuple))]
    outer = max(rings, key=lambda r: abs(_signed(r)), default=None)
    for g in geoms or []:
        try:
            p = shape(g) if isinstance(g, dict) else Polygon(g) if isinstance(g, (list, tuple)) else g
            p = p.buffer(0)
        except (ValueError, TypeError, AttributeError):
            continue
        if not p.is_empty:
            (holes if isinstance(g, (list, tuple)) and _signed(g) * _signed(outer) < 0 else out).append(p)
    if not out:
        return None
    area = unary_union(out)
    for h in holes:                                        # (one that is in no outline is an outline drawn backwards)
        area = area.difference(h) if area.covers(h.representative_point()) else area.union(h)
    return area


def disc(lon, lat, ha):
    """A circle of ``ha`` hectares: a fire with no mapped perimeter."""
    from shapely.geometry import Polygon
    r = max(0.05, math.sqrt(max(0.0, float(ha or 0)) * 0.01 / math.pi))
    return Polygon([(lon + r * math.cos(a) / (111.32 * math.cos(math.radians(lat))), lat + r * math.sin(a) / 110.57)
                    for a in np.linspace(0, 2 * math.pi, 24, endpoint=False)])


def covers(area, home):
    """Is home inside the area? None when either is unknown."""
    from shapely.geometry import Point
    if area is None or area.is_empty or not home:
        return None
    return bool(area.covers(Point(*home)))


def direction(area, home):
    """Which way the area's middle lies from home, as one of eight compass points."""
    if area is None or area.is_empty or not home:
        return ""
    p = area.representative_point() if area.geom_type == "Polygon" else area.centroid
    dx, dy = (p.x - home[0]) * math.cos(math.radians(home[1])), p.y - home[1]
    return ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][int(((math.degrees(math.atan2(dx, dy)) + 360) % 360 + 22.5) // 45) % 8]


def frame(area, home, w=W, h=H, pad=PAD):
    """{"center", "km_per_px"} showing the area with home. An area too big for that (a zone running far up the coast)
    is shown from home, or from its nearest edge, out as far as the widest scale allows."""
    from shapely.geometry import Point, box
    from shapely.ops import nearest_points
    from hub.weather.geo import from_merc, to_merc
    iw, ih = w - 2 * pad, h - 2 * pad

    widest = MAX_KPP * (1 if w >= W else 1.4)

    def fit(b):
        lo0, la0, lo1, la1 = min(b[0], home[0]), min(b[1], home[1]), max(b[2], home[0]), max(b[3], home[1])
        x0, y0 = to_merc(lo0, la0)
        x1, y1 = to_merc(lo1, la1)
        lon, lat = from_merc((x0 + x1) / 2, (y0 + y1) / 2)
        return lat, lon, max((x1 - x0) / iw, (y1 - y0) / ih) * math.cos(math.radians(lat)) / 1000

    lat, lon, kpp = fit(area.bounds)
    if kpp > widest:
        near = nearest_points(area, Point(*home))[0]                # home itself when it's inside
        for k in (0.5, 0.4, 0.3, 0.2, 0.1):
            dy = widest * ih * k / 110.57
            dx = widest * iw * k / (111.32 * math.cos(math.radians(near.y)))
            part = area.intersection(box(near.x - dx, near.y - dy, near.x + dx, near.y + dy))
            if part.is_empty:
                continue
            lat, lon, kpp = fit(part.bounds)
            if kpp <= widest:
                break
        else:                                                       # home is too far to show: the area alone
            c = area.centroid
            lat, lon, kpp = c.y, c.x, max((area.bounds[2] - area.bounds[0]) * 72 / iw, (area.bounds[3] - area.bounds[1]) * 111 / ih)
    return {"center": [round(lat, 5), round(lon, 5)], "km_per_px": round(min(widest, max(MIN_KPP, kpp)), 4)}


def style(img, land):
    """The ground in greys that keep out of the weather colour's way: dark water, dim roads."""
    img = np.asarray(img, np.float32)[..., :3]
    lum = img.mean(2, keepdims=True)
    out = np.where(land[..., None], lum * np.array((.62, .64, .70)), np.array((6, 10, 24.)))
    road = img[..., 0] > img[..., 2] + 45
    out[road] = out[road] * .9 + np.array((25, 14, 0))
    return out.clip(0, 255).astype(np.uint8)


def _polygons(g):
    return [g] if g.geom_type == "Polygon" else [p for q in getattr(g, "geoms", []) for p in _polygons(q)]


def render(prefix, area, home, carto_cfg=None, clip_to_land=True):
    """Write the map at both sizes unless they're there already; returns its meta (for the alert's JSON) or None:
    {"file", "mask", "w", "h", "towns", "home"?, "dir", "small": the same for the small size}."""
    if area is None or area.is_empty or not home:
        return None
    meta = _render(prefix, area, home, carto_cfg, clip_to_land, W, H, PAD)
    meta["dir"] = "" if covers(area, home) else direction(area, home)
    meta["small"] = _render(prefix, area, home, carto_cfg, clip_to_land, *SMALL, 10)
    return meta


def _render(prefix, area, home, carto_cfg, clip_to_land, W, H, pad):
    from hub.weather import carto
    from hub.weather.geo import View, alpha_over, render_basemap
    spec = frame(area, home, W, H, pad)
    key = hashlib.sha1(json.dumps([VERSION, spec, W, H, list(home), clip_to_land, carto_cfg, area.wkt], default=str)
                       .encode()).hexdigest()[:12]
    v = View(dict(spec, id="mini"), W, H)
    name = f"{prefix}_{key}"

    def at(lonlat):
        x, y = v.project(*lonlat)
        return [int(round(x)), int(round(y))]

    def inside(p, m=0):
        return m <= p[0] < W - m and m <= p[1] < H - m

    meta = {"file": f"minimaps/{name}.bin", "mask": f"minimaps/{name}.mask", "w": W, "h": H,
            "towns": [[n, *at(ll)] for n, ll in TOWNS.items() if inside(at(ll), 3)]}
    if inside(at(home)):
        meta["home"] = at(home)
    OUT.mkdir(parents=True, exist_ok=True)
    if (OUT / f"{name}.bin").exists() and (OUT / f"{name}.mask").exists():
        return meta
    img = render_basemap(v, {"source": "esri_dark", "brightness": 1.0, "contrast": 1.15})
    for group in ("under", "over"):
        img = alpha_over(img, carto.render_overlay(v, carto_cfg or {}, 3.0, group=group))
    land = np.asarray(carto.land_mask(v, 3.0)).astype(bool)
    mi = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(mi)
    for p in _polygons(area):
        for ring, fill in [(p.exterior, 255)] + [(r, 0) for r in p.interiors]:
            q = np.array(ring.coords)
            px, py = v.project_many(q[:, 0], q[:, 1])
            d.polygon(list(zip(px.tolist(), py.tolist())), fill=fill)
    mask = np.array(mi) > 127
    if clip_to_land and (mask & land).sum() > 0.25 * max(1, mask.sum()):
        mask &= land                                               # zones run out over the water; shoreline zones stay
    if mask.sum() < 40:                                            # a small fire still has to be seen
        x, y = at((area.centroid.x, area.centroid.y))
        yy, xx = np.mgrid[0:H, 0:W]
        mask |= (xx - x) ** 2 + (yy - y) ** 2 <= 12
    np.ascontiguousarray(style(img, land)).tofile(OUT / f"{name}.bin")
    np.ascontiguousarray(mask.astype(np.uint8) * 255).tofile(OUT / f"{name}.mask")
    return meta


def prune(prefix, metas):
    """Remove this prefix's maps that nothing uses any more."""
    keep = {q[k].split("/")[-1] for m in metas if m for q in (m, m.get("small")) if q for k in ("file", "mask")}
    for p in OUT.glob(f"{prefix}_*") if OUT.exists() else []:
        if p.name not in keep:
            p.unlink(missing_ok=True)
