"""Weather icons drawn for the LED wall: flat colours, one pixel per LED, built per size from simple shapes.

`icon(kind, size, night)` returns an (h, w, 3) picture and its (h, w) mask. Sizes: 13 (lists), 17 (cards), 32 (current
conditions). Kinds: clear, pcloudy, mcloudy, cloudy, showers, rain, heavy, snow, flurries, mix, thunder, fog.
"""

from __future__ import annotations

import numpy as np

SUN = (255, 196, 40)
SUN_RAY = (255, 150, 20)
MOON = (236, 226, 160)
CLOUD = (232, 238, 246)
CLOUD_SHADE = (150, 162, 182)
GREY = (150, 160, 176)
GREY_SHADE = (92, 102, 122)
RAIN = (64, 156, 255)
SNOW = (255, 255, 255)
BOLT = (255, 226, 60)
FOG = (176, 184, 196)

_CACHE: dict = {}


class _Art:
    def __init__(self, w, h):
        self.px = np.zeros((h, w, 3), np.uint8)
        self.m = np.zeros((h, w), bool)
        self.w, self.h = w, h

    def put(self, mask, colour, x=0, y=0):
        mh, mw = mask.shape
        x0, y0, x1, y1 = max(0, x), max(0, y), min(self.w, x + mw), min(self.h, y + mh)
        if x1 <= x0 or y1 <= y0:
            return
        sub = mask[y0 - y:y1 - y, x0 - x:x1 - x]
        self.px[y0:y1, x0:x1][sub] = colour
        self.m[y0:y1, x0:x1] |= sub

    def cut(self, mask, x, y):
        """Black out a mask (a gap between a cloud and what's behind it)."""
        mh, mw = mask.shape
        x0, y0, x1, y1 = max(0, x), max(0, y), min(self.w, x + mw), min(self.h, y + mh)
        if x1 > x0 and y1 > y0:
            sub = mask[y0 - y:y1 - y, x0 - x:x1 - x]
            self.px[y0:y1, x0:x1][sub] = 0
            self.m[y0:y1, x0:x1] &= ~sub


def _disc(d):
    """Filled circle d pixels across (even or odd), symmetric."""
    c = (d - 1) / 2.0
    yy, xx = np.mgrid[0:d, 0:d]
    return (xx - c) ** 2 + (yy - c) ** 2 <= (d / 2.0) ** 2 - (0.1 if d > 4 else -0.4)


def _grow(mask):
    p = np.pad(mask, 1)
    return p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:] | p[1:-1, 1:-1]


def _rows(*rows):
    return np.array([[ch == "#" for ch in r] for r in rows], dtype=bool)


# small clouds and the small moon are drawn by hand: circles don't survive at these sizes
HAND_CLOUDS = {
    9: _rows("....##...",
             ".##.###..",
             ".#######.",
             "#########",
             ".#######."),
    11: _rows(".....###...",
              ".##.#####..",
              ".#########.",
              "###########",
              "###########",
              ".#########."),
    13: _rows("......####...",
              ".....######..",
              "..##.######..",
              ".###########.",
              "#############",
              "#############",
              ".###########."),
    15: _rows(".......####....",
              "......######...",
              "..###.#######..",
              ".#############.",
              "###############",
              "###############",
              "###############",
              ".#############."),
    17: _rows("........#####....",
              ".......#######...",
              "...###.########..",
              "..####.########..",
              ".###############.",
              "#################",
              "#################",
              "#################",
              ".###############."),
}
HAND_MOON = _rows("..###..",
                  ".###...",
                  "###....",
                  "###....",
                  "###...#",
                  ".#####.",
                  "..###..")


def _cloud(w):
    """Flat-bottomed cloud w wide: a pill base, a big bump right of centre, a small one on the left."""
    if w in HAND_CLOUDS:
        return HAND_CLOUDS[w]
    base = max(3, round(w * 0.30))
    big = max(5, round(w * 0.56)) | 1
    small = max(3, round(w * 0.36))
    h = max(big, base + big // 2 + (1 if w >= 20 else 0))
    m = np.zeros((h, w), bool)
    m[h - base:h, base // 2:w - base // 2] = True                 # pill body
    cap = _disc(base)
    m[h - base:h, 0:base] |= cap
    m[h - base:h, w - base:w] |= cap
    bx = round(w * 0.36)
    m[0:big, bx:bx + big] |= _disc(big)[:, :min(big, w - bx)]
    sy = h - base - small // 2
    sx = max(1, round(w * 0.12))
    m[sy:sy + small, sx:sx + small] |= _disc(small)
    m[h - 1, :] = False if base > 3 else m[h - 1, :]
    if base > 3:
        m = m[:h - 1]
    return m


def _shade(art, mask, x, y, light, dark):
    art.put(mask, light, x, y)
    rows = max(1, mask.shape[0] // 4)
    low = np.zeros_like(mask)
    low[-rows:] = mask[-rows:]
    art.put(low, dark, x, y)


def _sun(d, ray):
    """Disc d across with 8 rays `ray` long; returns the mask pair (disc, rays) on one square."""
    gap = 1 if d < 9 else 2
    size = d + 2 * (gap + ray)
    disc = np.zeros((size, size), bool)
    o = gap + ray
    disc[o:o + d, o:o + d] = _disc(d)
    rays = np.zeros_like(disc)
    c0, c1 = (size - 1) // 2, size // 2            # centre column(s): two when the size is even
    wid = 1 if d < 12 else 2
    lo, hi = c0 - (wid - 1) // 2, c1 + (wid - 1) // 2 + 1
    rays[0:ray, lo:hi] = rays[size - ray:, lo:hi] = True
    rays[lo:hi, 0:ray] = rays[lo:hi, size - ray:] = True
    k = max(1, round(ray * 0.75))
    inset = round((size - (d + 2 * gap) * 0.7071) / 2) - k
    for i in range(k):
        for t in range(wid):
            a = inset + i
            for (yy, xx) in ((a + t, a), (a + t, size - 1 - a), (size - 1 - a - t, a), (size - 1 - a - t, size - 1 - a)):
                if 0 <= yy < size and 0 <= xx < size:
                    rays[yy, xx] = True
    return disc, rays & ~_grow(disc)


def _moon(d):
    if d <= 7:
        return HAND_MOON
    full = _disc(d)
    bite = np.zeros_like(full)
    s = max(2, round(d * 0.34))
    bite[:d - s // 2, s:] = _disc(d)[s // 2:, :d - s]
    return full & ~bite


def _drops(art, x, y, w, n, length, colour, slant=True, rows=1, gap=None):
    step = w / n
    for r in range(rows):
        for i in range(n):
            px = x + round(step * (i + 0.5)) + (r * round(step / 2) if rows > 1 else 0) - (rows - 1)
            py = y + r * (length + 1)
            for k in range(length):
                xx, yy = px - (k if slant else 0), py + k
                if 0 <= xx < art.w and 0 <= yy < art.h:
                    art.px[yy, xx] = colour
                    art.m[yy, xx] = True


def _flakes(art, x, y, w, n, colour, big=False, rows=1):
    step = w / n
    for r in range(rows):
        for i in range(n):
            px = x + round(step * (i + 0.5)) + (round(step / 2) if r % 2 else 0) - (1 if rows > 1 else 0)
            py = y + r * (4 if big else 2) + (1 if big else 0)
            pts = [(0, 0)] + ([(-1, 0), (1, 0), (0, -1), (0, 1)] if big else [])
            for dx, dy in pts:
                xx, yy = px + dx, py + dy
                if 0 <= xx < art.w and 0 <= yy < art.h:
                    art.px[yy, xx] = colour
                    art.m[yy, xx] = True


def _bolt(art, x, y, s, colour):
    """Zigzag s tall."""
    half = s // 2
    for k in range(half + 1):
        for t in range(2 if s >= 8 else 1):
            art.px[y + k, x - k + t] = colour
            art.m[y + k, x - k + t] = True
    for k in range(s - half):
        for t in range(2 if s >= 8 else 1):
            xx = x - half + (2 if s >= 8 else 1) + 1 - k + t
            art.px[y + half + k, xx] = colour
            art.m[y + half + k, xx] = True
    art.px[y + half, x - half:x - half + (4 if s >= 8 else 3)] = colour
    art.m[y + half, x - half:x - half + (4 if s >= 8 else 3)] = True


# geometry per size: (sun disc, ray, big cloud width, small-sun disc, small-sun ray, drop length)
_G = {13: (5, 2, 13, 5, 1, 2), 17: (7, 2, 17, 5, 2, 3), 32: (14, 4, 30, 10, 3, 5)}


def _build(kind, size, night):
    sd, ray, cw, psd, pray, dl = _G[size]
    art = _Art(size, size)
    sky = MOON if night else SUN

    def body(d, r):
        if night:
            m = _moon(max(7, d + r))
            return m, np.zeros_like(m)
        return _sun(d, r)

    def lights(x, y, d, r):
        disc, rays = body(d, r)
        art.put(rays, SUN_RAY, x, y)
        art.put(disc, sky, x, y)

    def cloud(w, x, y, dark=False, outline=True):
        m = _cloud(w)
        if outline:
            art.cut(_grow(np.pad(m, 1)), x - 1, y - 1)
        _shade(art, m, x, y, GREY if dark else CLOUD, GREY_SHADE if dark else CLOUD_SHADE)
        return m.shape[0]

    wet = kind in ("showers", "rain", "heavy", "snow", "flurries", "mix", "thunder")
    if kind == "clear":
        d = sd + (0 if not night else 0)
        disc, _ = body(sd, ray)
        s = disc.shape[0]
        lights((size - s) // 2, (size - s) // 2, sd, ray)
    elif kind == "fog":
        ch = _cloud(cw).shape[0]
        cloud(cw, (size - cw) // 2, 0, dark=True, outline=False)
        y = ch + 1
        i = 0
        while y < size:
            off = (i % 2) * max(2, size // 8)
            art.px[y:y + (2 if size >= 32 else 1), off:size - max(2, size // 8) + off] = FOG
            art.m[y:y + (2 if size >= 32 else 1), off:size - max(2, size // 8) + off] = True
            y += 3 if size < 32 else 5
            i += 1
    else:
        ch = _cloud(cw).shape[0]
        fall = (dl + 1) * (2 if kind in ("heavy",) else 1) + (1 if size >= 17 else 0) if wet else 0
        if kind in ("snow", "flurries", "mix"):
            fall = (7 if size >= 32 else 3 if size >= 17 else 3)
        if kind == "thunder":
            fall = max(fall, size // 3)
        peek = kind in ("pcloudy", "mcloudy", "showers", "flurries")
        cy = size - fall - ch if (wet or not peek) else size - ch - (1 if size < 32 else 3)
        if not wet and not peek:
            cy = (size - ch) // 2 + (1 if kind == "cloudy" else 0)
        if peek:
            if kind == "pcloudy":
                disc, _ = body(sd, ray)
                lights(0 if size < 32 else 1, max(0, cy - disc.shape[0] // 2 - (1 if size < 32 else 2)), sd, ray)
            else:
                disc, _ = body(psd, pray)
                lights(0, max(0, cy - disc.shape[0] // 2), psd, pray)
        cx = size - cw if peek else (size - cw) // 2
        if kind == "cloudy":
            bw = round(cw * 0.66)
            cloud(bw, size - bw, cy - max(3, size // 6), dark=True, outline=False)
            cw -= max(2, size // 8)
            cx = 0
            cy += max(1, size // 10) + (ch - _cloud(cw).shape[0])
            ch = _cloud(cw).shape[0]
        dark = kind in ("rain", "heavy", "thunder", "mix", "snow") or (kind == "mcloudy")
        cloud(cw, cx, cy, dark=dark and kind != "snow" and kind != "mcloudy" or kind in ("rain", "heavy", "thunder", "mix"))
        y = cy + ch + 1
        n = 3 if size < 17 else 4 if size < 32 else 5
        if kind in ("showers", "rain"):
            _drops(art, cx + 2, y, cw - 3, n if kind == "rain" else n - 1, dl, RAIN)
        elif kind == "heavy":
            _drops(art, cx + 2, y, cw - 3, n, dl, RAIN, rows=2)
        elif kind in ("snow", "flurries"):
            _flakes(art, cx + 1, y, cw - 2, n if size < 32 else 4, SNOW, big=size >= 32, rows=2 if size >= 17 or kind == "snow" else 1)
        elif kind == "mix":
            _drops(art, cx + 2, y, (cw - 3) // 2, max(1, n // 2), dl, RAIN)
            _flakes(art, cx + cw // 2, y, cw // 2, max(1, n // 2), SNOW, big=size >= 32, rows=2 if size >= 17 else 1)
        elif kind == "thunder":
            _bolt(art, cx + cw // 2 + 1, y - 1, fall, BOLT)
            _drops(art, cx + 2, y, cw // 3, 1 if size < 32 else 2, dl, RAIN)
            _drops(art, cx + cw - cw // 3, y, cw // 3 - 1, 1 if size < 32 else 2, dl, RAIN)
    return art.px, art.m


def icon(kind, size=13, night=False):
    key = (kind, size, bool(night))
    if key not in _CACHE:
        _CACHE[key] = _build(kind if kind in KINDS else "cloudy", size, night)
    return _CACHE[key]


KINDS = ("clear", "pcloudy", "mcloudy", "cloudy", "showers", "rain", "heavy", "snow", "flurries", "mix", "thunder", "fog")

# ECCC citypage icon codes (the current-conditions and forecast lists share them). 30-39 are the night versions of 0-9.
EC_CODES = {0: "clear", 1: "clear", 2: "pcloudy", 3: "mcloudy", 4: "mcloudy", 5: "pcloudy", 6: "showers", 7: "mix",
            8: "flurries", 9: "thunder", 10: "cloudy", 11: "rain", 12: "rain", 13: "rain", 14: "mix", 15: "mix",
            16: "snow", 17: "snow", 18: "snow", 19: "thunder", 20: "fog", 21: "fog", 22: "pcloudy", 23: "fog", 24: "fog",
            25: "snow", 26: "snow", 27: "mix", 28: "rain", 40: "snow", 44: "fog", 45: "fog", 46: "thunder", 47: "thunder"}


def kind_of(code, night=False):
    code = int(code or 0)
    if 30 <= code <= 39:
        return EC_CODES.get(code - 30, "cloudy"), True
    return EC_CODES.get(code, "cloudy"), bool(night) and code < 10


def draw(c, kind, x, y, size=13, night=False):
    px, m = icon(kind, size, night)
    c.Blit(px, x, y, mask=m)
    return size
