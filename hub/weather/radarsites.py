"""Where the radars are and what they can see, for the precipitation maps.

A track with ``radar_sites: {"enabled": true}`` gets two things baked into its frames:

* everything outside the radar composite's coverage is darkened, with a thin line along the edge, so an empty
  stretch of map reads as "no radar there" and not as "no rain there". The coverage is ECCC's own layer
  (GeoMet ``RADAR_COVERAGE_RRAI``), so a radar that is down shows as a hole. If GeoMet can't serve it, the
  coverage is the union of each site's nominal range instead;
* a small marker at every radar site in view (blue: ECCC, amber: US NEXRAD), drawn on top of the rain.

Sites: ``radar_sites.json`` — ECCC's S-band network (coordinates from the "Canadian weather radar network"
article on English Wikipedia) and NOAA's NEXRAD list (NCEI HOMR ``nexrad-stations.txt``, public domain).
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

import numpy as np

COVERAGE = ("RADAR_COVERAGE_RRAI", "Radar-Coverage_BlueFill")
# Nominal range per network, km: what fits ECCC's coverage layer best (measured on the Southern BC map,
# IoU 0.975). Only used when the layer itself can't be fetched.
RANGE_KM = {"ca": 240.0, "us": 330.0}
MARK = {"ca": (90, 220, 255), "us": (255, 200, 90)}
EDGE = (150, 160, 190)
DIM = 0.4                       # basemap brightness outside the coverage


@lru_cache(maxsize=1)
def load_sites():
    return json.loads((Path(__file__).parent / "radar_sites.json").read_text(encoding="utf-8"))


def dist_km(lon, lat, lon0, lat0):
    """Great-circle distance from (lon0, lat0) to arrays of lon/lat."""
    p1, p2 = np.radians(lat), math.radians(lat0)
    a = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * math.cos(p2) * np.sin(np.radians(lon0 - lon) / 2) ** 2
    return 6371.0 * 2 * np.arcsin(np.sqrt(a))


def edge(mask):
    """The 1-px inside boundary of a mask. The view's own border doesn't count as a boundary."""
    p = np.pad(mask, 1, mode="edge")
    return mask & ~(p[:-2, 1:-1] & p[2:, 1:-1] & p[1:-1, :-2] & p[1:-1, 2:])


def sites_in_view(view, sites=None):
    """[(site, x, y)] for the sites whose pixel lies inside the view."""
    out = []
    for s in load_sites() if sites is None else sites:
        x, y = view.project(s["lon"], s["lat"])
        x, y = int(math.floor(x)), int(math.floor(y))
        if 0 <= x < view.w and 0 <= y < view.h:
            out.append((s, x, y))
    return out


def nominal_coverage(view, sites=None):
    """(h, w) bool: within any site's nominal range."""
    lon, lat = view.lonlat_grid()
    lo0, la0, lo1, la1 = view.lonlat
    cov = np.zeros((view.h, view.w), dtype=bool)
    for s in load_sites() if sites is None else sites:
        r = RANGE_KM[s["net"]]
        pad = r / 111.0 + 0.5                                  # degrees of latitude; longitude needs more
        if not (la0 - pad <= s["lat"] <= la1 + pad):
            continue
        if not (lo0 - 3 * pad <= s["lon"] <= lo1 + 3 * pad):
            continue
        cov |= dist_km(lon, lat, s["lon"], s["lat"]) <= r
    return cov


def coverage_from_wms(rgba):
    """GeoMet's coverage image (filled where a radar sees) → (h, w) bool."""
    return rgba[..., 3] > 60


def shade(img, cov, dim=DIM):
    """Darken an RGB frame outside the coverage and draw the coverage's edge."""
    out = np.where(cov[..., None], img, (img.astype(np.float32) * dim + 0.5).astype(np.uint8))
    out[edge(cov)] = EDGE
    return out


def markers(view, sites=None):
    """RGBA layer: a 5-px diamond per site in view — white centre, network colour, black rim."""
    out = np.zeros((view.h, view.w, 4), dtype=np.uint8)
    for s, x, y in sites_in_view(view, sites):
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                k = abs(dx) + abs(dy)
                if k <= 2 and 0 <= x + dx < view.w and 0 <= y + dy < view.h:
                    out[y + dy, x + dx] = ((255, 255, 255, 255) if k == 0 else
                                           (*MARK[s["net"]], 255) if k == 1 else (0, 0, 0, 255))
    return out
