"""The "Here & nearby" alert screen, shared by the ECCC weather alerts (theme t14) and the wildfire screen.

The wall's colour says whether an alert matters before a word is read:

  here     solid colour (the weather's, or the evacuation's), black lettering, moving header stripes, rings spreading
           from home on the map, the text on a dark panel; the headline is what's coming
  nearby   the same layout dark and muted, an outlined level label, no rings; the headline is where, with how far
           and which way

Layout: header (24 px) · day ribbon (when it applies, day and night shaded, NOW marked) · map of the affected area
with home, the weather moving inside the area · three icons that show their own level · the whole warning text.

A page is described by a plain dict (see ``Page``) and drawn from three cached layers: everything that stands still
once, and the header, ribbon and map as a 4-second loop whose frames are built as they are first needed.
"""

from __future__ import annotations

import math
import os
import re
import time

import numpy as np
from PIL import Image, ImageDraw

from display.gfx import ASSETS_DIR, Color, DrawText, Font
from display.modules import pixel_icons as px

W, H = 448, 192
BLACK, WHITE = (0, 0, 0), (255, 255, 255)
YELLOW, ORANGE, RED = (255, 205, 0), (255, 120, 0), (235, 30, 30)
LEVEL_COLOUR = {"yellow": YELLOW, "orange": ORANGE, "red": RED}
IMPACT = {"low": 0, "moderate": 1, "high": 2, "extreme": 3}
CONFIDENCE = {"low": 1, "moderate": 2, "high": 3, "very high": 4}
FPS, LOOP = 12, 48                                       # the animation: 12 frames a second, a 4-second loop
HEAD, RIB, RIB_H, BODY = 25, 26, 21, 58                  # rows: header, ribbon top and height, map and text top
MW, MH = 162, 82                                         # the map panel (hub/weather/minimap.py)
DW, DH = 88, 60                                          # the same for a long text: smaller, the icons stacked below it
TEXT_SEC = 14.0                                          # a text too long for one screen: how long each part holds

FONTS = {   # approved fonts at native size
    "t24": "candidates/x11-helvB18.bdf", "t20": "candidates/u8-win-crox3hb.bdf", "b": "candidates/u8-win-crox2h.bdf",
    "bb": "candidates/u8-win-crox2hb.bdf", "s": "candidates/u8-win-crox1h.bdf", "sb": "candidates/u8-win-crox1hb.bdf",
    "x": "alert/nokia-small.bdf", "xb": "alert/nokia-small-bold.bdf", "q": "alert/u8g2_squeezed_regular_7.bdf",
    "qb": "alert/u8g2_squeezed_bold_7.bdf"}
# body sizes, largest first: (regular, bold, line height, gap between paragraphs)
LADDER = [("b", "bb", 17, 6), ("s", "sb", 13, 5), ("x", "xb", 10, 5), ("x", "xb", 9, 3), ("q", "qb", 9, 2), ("q", "qb", 9, 1)]
TEXT_H = 132
# (long-text layout?, ladder size) in order of preference: the wide map while the text stays readable beside it
FITS = [(False, 0), (False, 1), (False, 2), (False, 3), (True, 3), (False, 4), (True, 4), (True, 5)]
_F = {}


def font(role):
    f = _F.get(role)
    if f is None:
        f = Font()
        f.LoadFont(os.path.join(ASSETS_DIR, "fonts", FONTS[role]))
        m, top, _ = f.text_mask("H")
        f.cap = -(top + int(np.nonzero(m.any(1))[0][0]))         # height of a capital
        _F[role] = f
    return f


def tw(role, s):
    return font(role).text_mask(s)[2]


def dim(c, k):
    return tuple(max(0, min(255, int(v * k))) for v in c)


def mix(a, b, k):
    return tuple(int(x * (1 - k) + y * k) for x, y in zip(a, b))


def text(c, role, x, y, col, s, align="l"):
    """``s`` with its capitals' top at ``y``; returns its width."""
    f = font(role)
    w = tw(role, s)
    x = x - w if align == "r" else x - w // 2 if align == "c" else x
    DrawText(c, f, int(x), int(y) + f.cap, Color(*col), s)
    return w


def rect(c, x, y, w, h, col):
    c.FillRect(int(x), int(y), int(w), int(h), Color(*col))


def outline(c, x, y, w, h, col):
    rect(c, x, y, w, 1, col), rect(c, x, y + h - 1, w, 1, col), rect(c, x, y, 1, h, col), rect(c, x + w - 1, y, 1, h, col)


# ------------------------------------------------------------------------------------------------ icons
def _shape(draw, w=25, h=24):
    im = Image.new("L", (w, h), 0)
    draw(ImageDraw.Draw(im))
    return np.array(im) > 127


def _mask(c, m, x, y, col):
    c.BlitMask(m, int(x), int(y), Color(*col))


def icon_impact(c, x, y, level, col, ink):
    """A hazard triangle with one, two or three marks: moderate, high, extreme."""
    _mask(c, _shape(lambda q: (q.polygon([(12, 1), (23, 22), (1, 22)], fill=255),
                               q.line([(12, 0), (24, 22), (23, 23), (1, 23), (0, 22), (12, 0)], fill=255))), x, y, col)
    n = max(1, level)
    x0, top = x + 12 - (n * 4 - 2) // 2, 9 if n == 1 else 12
    for i in range(n):
        rect(c, x0 + i * 4, y + top, 2, 17 - top, ink)
        rect(c, x0 + i * 4, y + 19, 2, 2, ink)


def icon_target(c, x, y, level, col, off):
    """A target lit from the outside in: the surer the forecast, the closer to the bullseye."""
    for i, r in enumerate((11, 8, 5, 2)):
        m = _shape(lambda q, r=r: q.ellipse((12 - r, 12 - r, 12 + r, 12 + r), outline=255, width=2) if r > 2
                   else q.ellipse((10, 10, 14, 14), fill=255))
        _mask(c, m, x, y, col if i < level else off)


def icon_clock(c, x, y, ts, col, face):
    """A clock set to the time it stands for."""
    lt = time.localtime(ts)
    _mask(c, _shape(lambda q: q.ellipse((1, 1, 23, 23), fill=255)), x, y, col)
    _mask(c, _shape(lambda q: q.ellipse((3, 3, 21, 21), fill=255)), x, y, face)

    def tip(turn, r):
        return 12 + r * math.sin(2 * math.pi * turn), 12 - r * math.cos(2 * math.pi * turn)

    _mask(c, _shape(lambda q: (q.line([(12, 12), tip((lt.tm_hour % 12 + lt.tm_min / 60) / 12, 5)], fill=255, width=2),
                               q.line([(12, 12), tip(lt.tm_min / 60, 8)], fill=255, width=1))), x, y, col)


def icon_leave(c, x, y, col, ink):
    """A house with an arrow leaving it: an evacuation."""
    _mask(c, _shape(lambda q: (q.polygon([(8, 2), (17, 11), (0, 11)], fill=255), q.rectangle((2, 11, 14, 22), fill=255))), x, y, col)
    rect(c, x + 6, y + 15, 13, 3, ink)
    rect(c, x + 8, y + 16, 12, 1, col)
    _mask(c, _shape(lambda q: q.polygon([(0, 0), (5, 5), (0, 10)], fill=255), 6, 11), x + 19, y + 11, col)


FLAME = [   # the 24-px flame (the 16-px one is bc_kit.ART["flame"])
    "............#...........",
    "............##..........",
    "...........###..........",
    "...........####.........",
    "..........######........",
    "..........######........",
    ".........########.......",
    "........#########.......",
    "........#########..#....",
    "....#..#############....",
    "....##.##############...",
    "...##################...",
    "...#########.########...",
    "..#########...########..",
    "..########....########..",
    "..#######......#######..",
    "..######........######..",
    "...#####........#####...",
    "...######.......#####...",
    "...######.......#####...",
    "....#####.......####....",
    "......#####...####......",
    ".......#####.####.......",
    "........................",
]
_FLAME = np.array([[ch == "#" for ch in r] for r in FLAME])


def draw_head_icon(c, name, x, y, col):
    """A 24-px icon by name: the shared set, or the flame."""
    if name == "flame":
        _mask(c, _FLAME, x, y, col)
    else:
        px.draw(c, name, x, y, col, size=24)


def draw_icon(c, it, x, y, col, ink, off):
    k = it["icon"]
    if k == "impact":
        icon_impact(c, x, y, it["level"], col, ink)
    elif k == "target":
        icon_target(c, x, y, it["level"], col, off)
    elif k == "clock":
        icon_clock(c, x, y, it["ts"], col, ink)
    elif k == "leave":
        icon_leave(c, x, y, col, ink)
    else:
        draw_head_icon(c, k, x, y, col)


# ------------------------------------------------------------------------------------------------ the weather moving
_SEED = np.random.RandomState(4).rand(400, 4)
STREAKS = {"wind": "wind", "tornado": "wind", "cold": "wind", "flood": "wind", "rain": "rain", "thunder": "rain",
           "freezing": "rain", "snow": "snow", "frost": "snow"}
TOPS = {"wind": (225, 255, 250), "rain": (190, 220, 255), "snow": (255, 255, 255), "fire": (255, 225, 90)}


def weather(rgb, m, hazard, t, density=1.0):
    """The weather over ``rgb`` (float, h×w×3) inside ``m``, ``t`` 0…1 through the loop: wind streaks, rain, snow or
    a fire's flicker; nothing for kinds that don't move (heat, fog, smoke)."""
    kind = "fire" if hazard == "fire" else STREAKS.get(hazard)
    if not kind:
        return
    h, w = m.shape
    lay = np.zeros((h, w), np.float32)
    if kind == "fire":
        yy, xx = np.mgrid[0:h, 0:w]
        turn = 2 * math.pi * t                                  # flames licking upward in soft patches
        v = (np.sin(xx * .45 + 1.3 * np.sin(yy * .3 + 2 * turn)) + np.sin(yy * .55 + 4 * turn + 1.5 * np.sin(xx * .21))
             + np.sin((xx + yy) * .17 - 2 * turn))
        lay = (np.clip(v - .9, 0, 2) * .33).astype(np.float32)
    else:
        a, b, s, q = _SEED[: int(min(380, w * h / 330 * density))].T
        if kind == "wind":
            j = np.arange(24)[:, None]
            ln = 10 + (14 * q).astype(int)
            turns = (1 if w > 300 else 2) + (s > .5)
            x = ((a * (w + 30) + turns * (w + 30) * t) % (w + 30) - 30) + j
            y = b * h + 1.6 * np.sin(x / 11 + s * 6)
            val = np.where(j < ln, (j / ln) ** 1.3, 0)
        elif kind == "rain":
            j = np.arange(5)[:, None]
            y = ((b * (h + 8) + (5 if h > 150 else 7) * (h + 8) * t) % (h + 8) - 8) + j
            x = (a * (w + 20) - y * .3) % w
            val = np.broadcast_to(.35 + .13 * j, y.shape)
        else:
            j = np.arange(2)[:, None]
            y = ((b * (h + 4) + (1 + (s > .5)) * (h + 4) * t) % (h + 4) - 2) + j
            x = (a * w + 3 * np.sin(2 * math.pi * (t + s))) % w
            val = np.broadcast_to(np.where(j == 0, .95, .5), y.shape)
        x, y = np.broadcast_arrays(x, y)
        xi, yi = np.floor(x).astype(int), np.floor(y).astype(int)
        ok = (xi >= 0) & (xi < w) & (yi >= 0) & (yi < h)
        np.maximum.at(lay, (yi[ok], xi[ok]), np.broadcast_to(val, xi.shape)[ok].astype(np.float32))
    lay = np.where(m, lay, 0)[..., None] * .85
    rgb[:] = rgb * (1 - lay) + np.array(TOPS[kind], np.float32) * lay


# ------------------------------------------------------------------------------------------------ the text
_AMOUNT = re.compile(r"(?:minus )?\d[\d,.]*(?: to (?:minus )?\d[\d,.]*)? ?(?:km/h|mm|cm|hectares|ha|metres|degrees|°C|%)(?![A-Za-z])")
_LABEL = re.compile(r"^[A-Z][A-Za-z ]{2,22}:")
_CLOSING = ("please continue to monitor", "for more information", "to report severe weather")


def body(raw):
    """The warning's own paragraphs, word for word, without the standing lines at its end."""
    paras = [p.strip() for p in re.split(r"\n\s*\n", (raw or "").replace("\r", "")) if p.strip()]
    keep = [p for p in paras if not p.lower().startswith(_CLOSING) and p.strip("# ")]
    return keep or paras


def text_w(dense):
    return W - (DW if dense else MW) - 9


def _pieces(f, word, w):
    """The word, in pieces that fit the column when it's wider than that (a web address)."""
    out = []
    while tw(f, word) > w:
        n = next(n for n in range(len(word) - 1, 0, -1) if n == 1 or tw(f, word[:n]) <= w)
        out.append(word[:n])
        word = word[n:]
    return out + [word]


def lay_text(paras, w, size):
    """[(y, [(font, x, role, word)])] at one ladder size; amounts stay in one piece. Roles: "", lead, label, amount."""
    reg, bold, lh, gap = LADDER[size]
    sp = tw(reg, " ")
    out, y = [], 0
    for i, p in enumerate(paras):
        for raw in p.split("\n"):
            raw = " ".join(raw.split())
            if not raw:
                continue
            label = _LABEL.match(raw)
            end = label.end() if label else 0
            hot = [m.span() for m in _AMOUNT.finditer(raw)]
            line, x = [], 0
            for m in re.finditer(_AMOUNT.pattern + r"[.,;)]*|\S+", raw):
                a = m.start()
                role = "label" if a < end else "amount" if any(q <= a < r for q, r in hot) else "lead" if i == 0 else ""
                f = bold if role else reg
                for word in _pieces(f, m.group(), w):
                    ww = tw(f, word)
                    if line and x + ww > w:
                        out.append((y, line))
                        line, x, y = [], 0, y + lh
                    line.append((f, x, role, word))
                    x += ww + sp
            out.append((y, line))
            y += lh
        follows = i + 1 < len(paras) and _LABEL.match(p) and _LABEL.match(paras[i + 1]) and len(p) < 130
        y += 1 if follows else gap
    return out


def fit_text(paras, h=TEXT_H):
    """(long-text layout?, [lines]): the first of FITS the whole text goes into; when none does, the text in parts
    (each a full panel, broken between lines) so nothing is ever cut."""
    for dense, size in FITS:
        lines = lay_text(paras, text_w(dense), size)
        if not lines or lines[-1][0] + font(LADDER[size][0]).cap + 2 <= h:
            return dense, [lines]
    size, w = 3, text_w(True)
    cap = font(LADDER[size][0]).cap + 2
    parts, top = [[]], 0
    for y, line in lay_text(paras, w, size):
        if y - top + cap > h - 8:                                  # (8 px for the dots)
            parts.append([])
            top = y
        parts[-1].append((y - top, line))
    return True, parts


# ------------------------------------------------------------------------------------------------ time
def sun(day_ts, lon, lat):
    """(sunrise, sunset) of the local day holding ``day_ts``, to a few minutes; None where the sun doesn't set."""
    lt = time.localtime(day_ts)
    g = 2 * math.pi / 365 * (lt.tm_yday - 1)
    eq = 229.18 * (.000075 + .001868 * math.cos(g) - .032077 * math.sin(g) - .014615 * math.cos(2 * g) - .040849 * math.sin(2 * g))
    dec = (.006918 - .399912 * math.cos(g) + .070257 * math.sin(g) - .006758 * math.cos(2 * g) + .000907 * math.sin(2 * g)
           - .002697 * math.cos(3 * g) + .00148 * math.sin(3 * g))
    la = math.radians(lat)
    k = math.cos(math.radians(90.833)) / (math.cos(la) * math.cos(dec)) - math.tan(la) * math.tan(dec)
    if abs(k) > 1:
        return None
    ha = math.degrees(math.acos(k))
    noon_utc = 720 - 4 * lon - eq                                  # minutes after 0h UTC of the local date
    mid = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 12, 0, 0, 0, 0, -1))
    utc0 = mid - (mid % 86400)                                     # 0h UTC of the date local noon falls on
    return utc0 + (noon_utc - 4 * ha) * 60, utc0 + (noon_utc + 4 * ha) * 60


def midnights(a, b):
    lt = time.localtime(a)
    out, d = [], 0
    while d < 400:
        t = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + d, 0, 0, 0, 0, 0, -1))
        if t > b:
            return out
        if t >= a:
            out.append(t)
        d += 1
    return out


def clock(ts, now, day=None):
    """"17:15" today, "Thu 05:15" within a week, else "Aug 1". ``day`` True always names the day."""
    lt, ln = time.localtime(ts), time.localtime(now)
    if abs(ts - now) > 6.5 * 86400:
        return f"{time.strftime('%b', lt)} {lt.tm_mday}"
    if not day and lt[:3] == ln[:3]:
        return time.strftime("%H:%M", lt)
    return time.strftime("%a %H:%M", lt)


def window(start, end, now, past=False):
    """The ribbon's (from, to): now near the left with at least a day ahead, or for ``past`` spans (a fire) from before
    the start, six hours ago at the latest, up to now."""
    if past:
        ago = max(6 * 3600, now - start)
        return now - 1.12 * ago, now + .01 * ago
    a = now - 1.5 * 3600
    b = max(now + 23 * 3600, (end or 0) + 2 * 3600)
    return a, min(b, now + 8 * 86400)


def ticks(a, b):
    """[(time, label)]: every 3, 6 or 12 hours, days named at midnight; then days, then dates."""
    span = (b - a) / 3600
    step = 1 if span <= 9 else 3 if span <= 30 else 6 if span <= 54 else 12 if span <= 80 else 0
    mids = midnights(a - 86400, b)
    if step:
        out = []
        for m in mids:
            for h in range(0, 24, step):
                lt = time.localtime(m)
                t = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, h, 0, 0, 0, 0, -1))
                if a <= t <= b:
                    out.append((t, time.strftime("%a", time.localtime(t)) if h == 0 else f"{h:02d}"))
        return out
    mids = [m for m in mids if m >= a]
    if len(mids) <= 9:
        return [(m, time.strftime("%a", time.localtime(m))) for m in mids]
    every = max(1, math.ceil(len(mids) / 9))
    return [(m, f"{time.strftime('%b', time.localtime(m))} {time.localtime(m).tm_mday}") for m in mids[::every]]


# ------------------------------------------------------------------------------------------------ the page
def load_map(data_dir, meta):
    """The hub's small map as {"img", "mask", "home", "towns"} (and "small", its long-text size), or None."""
    if not data_dir or not meta:
        return None
    small = load_map(data_dir, meta.get("small"))
    try:
        h, w = meta["h"], meta["w"]
        img = np.fromfile(os.path.join(data_dir, meta["file"]), np.uint8).reshape(h, w, 3)
        mask = np.fromfile(os.path.join(data_dir, meta["mask"]), np.uint8).reshape(h, w) > 127
    except (OSError, ValueError, KeyError):
        return None
    return {"img": img, "mask": mask, "home": meta.get("home"), "towns": meta.get("towns") or [], "small": small}


class Page:
    """One alert's screen. ``d``:

    here            True: home is in it
    hazard          a pixel_icons hazard, or "fire" (what moves inside the area)
    icon, colour    the 24-px header icon; the solid colour
    title           the headline when here ("WIND WARNING")
    place, kind     the headline when nearby ("North Shore", "Rainfall")
    level           (text, colour) of the level label
    km, dir         how far and which way home is from it
    start, end      epoch seconds or None; past: the ribbon runs up to now instead of ahead
    amount          "50 to 70 mm" ("" = none)
    icons           three {"icon", "value", "label", "col"?, "level"? , "ts"?}
    text            paragraphs, word for word
    map             load_map() (None: "No map")
    home_ll         [lon, lat] for day and night
    """

    def __init__(self, d, now):
        self.d, self.now = d, now
        self.here, self.c0 = bool(d.get("here")), tuple(d["colour"])
        if self.here:
            self.c, self.bg = self.c0, self.c0
        else:
            self.c, self.bg = dim(mix(self.c0, (130, 135, 145), .30), .72), dim(self.c0, .10)
        self.loop, self.stills = {}, {}
        self.dense, self.parts = fit_text(d.get("text") or [""])
        self.mw, self.mh = (DW, DH) if self.dense else (MW, MH)

    # -- still ------------------------------------------------------------------------------------
    def _still(self, c, part):
        d, bg, here, mw, mh = self.d, self.bg, self.here, self.mw, self.mh
        rect(c, 0, 0, W, H, bg)
        self._head(c)
        line = BLACK if here else dim(self.c, .55)
        for y in (BODY, BODY + mh + 1):
            rect(c, 0, y, mw, 1, line)
        rect(c, mw, BODY, 1, mh + 2, line)
        a, b = self.span = window(d.get("start") or self.now, d.get("end"), self.now, d.get("past"))
        tc = BLACK if here else (105, 110, 120)
        last = -99
        for t, lab in ticks(a, b):
            x = self._x(t)
            rect(c, x, RIB + RIB_H, 1, 3, tc)
            w = tw("x", lab)
            if x > last + 4 and x + 3 + w < W:
                last = x + 3 + text(c, "x", x + 3, RIB + RIB_H + 2, tc, lab)
        self._icons(c)
        if here:
            rect(c, mw + 1, BODY, W - mw - 1, H - BODY, dim(bg, .10))
            roles = {"": (222, 228, 232), "lead": WHITE, "label": mix(bg, WHITE, .12), "amount": (255, 225, 90)}
        else:
            roles = {"": (150, 156, 166), "lead": (190, 195, 204), "label": self.c, "amount": (196, 178, 110)}
        for y, words in self.parts[part]:
            for f, x, role, word in words:
                text(c, f, mw + 7 + x, BODY + 2 + y, roles[role], word)
        if len(self.parts) > 1:
            for i in range(len(self.parts)):
                rect(c, W - 6 - 6 * (len(self.parts) - i), H - 6, 4, 3, roles["lead"] if i == part else dim(roles[""], .4))

    def _icons(self, c):
        bg, here = self.bg, self.here
        for i, it in enumerate(self.d.get("icons") or []):
            x = i * 54
            col = BLACK if here else dim(it["col"], .62) if it.get("col") else self.c
            val = BLACK if here else dim(it["col"], .72) if it.get("col") else (176, 181, 190)
            off, lab = (dim(bg, .62), dim(bg, .30)) if here else (dim(self.c, .35), (120, 126, 136))
            if self.dense:                                         # stacked under the smaller map
                y = BODY + DH + 2 + i * 24
                draw_icon(c, it, 3, y, col, bg, off)
                text(c, "xb" if tw("xb", it["value"]) <= DW - 32 else "qb", 31, y + 4, val, it["value"])
                text(c, "x", 31, y + 14, lab, it["label"])
                continue
            draw_icon(c, it, x + 15, 145, col, bg, off)
            text(c, "xb" if tw("xb", it["value"]) <= 53 else "qb", x + 28, 172, val, it["value"], "c")
            text(c, "x" if tw("x", it["label"]) <= 53 else "q", x + 28, 182, lab, it["label"], "c")
            if i:
                rect(c, x, 147, 1, 41, dim(bg, .55) if here else dim(self.c, .35))

    def _head(self, c):
        """The header's lettering; when here the stripes behind it are the loop's (see _stripes)."""
        d = self.d
        if self.here:
            draw_head_icon(c, d["icon"], 4, 1, BLACK)
            w = tw("sb", "HERE") + 30
            x1 = W - 3 - w
            rect(c, x1, 3, w, 19, WHITE)
            outline(c, x1 - 1, 2, w + 2, 21, BLACK)
            px.draw_home(c, x1 + 4, 6, outline=None)
            text(c, "sb", x1 + 25, 8, BLACK, "HERE")
            lev, lc = d["level"]
            lw = tw("sb", lev) + 7
            f = next((f for f in ("t24", "t20", "bb", "sb") if 34 + tw(f, d["title"]) + 8 + lw + 6 <= x1), None)
            if f is None:                                          # a long title says its own level
                f = next((f for f in ("t24", "t20", "bb", "sb", "xb") if 34 + tw(f, d["title"]) + 6 <= x1), "qb")
            else:
                self._chip(c, x1 - 6 - lw, lev, BLACK, lc)
            text(c, f, 34, 13 - font(f).cap // 2, BLACK, d["title"])
            return
        draw_head_icon(c, d["icon"], 3, 1, self.c)
        s = "NEARBY" + (f"  {d['km']} km {d.get('dir') or ''}".rstrip() if d.get("km") else "")
        w = tw("sb", s) + 10
        x1 = W - 1 - w
        rect(c, x1, 3, w, 19, BLACK)
        outline(c, x1, 3, w, 19, (150, 150, 160))
        text(c, "sb", x1 + 6, 8, (215, 215, 222), s)
        lev, lc = d["level"]
        lw = tw("sb", lev) + 7
        place, kind = d.get("place") or d["title"].title(), d.get("kind") or ""
        # the largest that fits, giving up in turn: size, the kind's first words ("Severe thunderstorm"), then the
        # end of a very long place name; what kind of alert it is always stays
        room = x1 - 32 - lw - 5
        kinds = [kind] + ([kind.split()[-1].capitalize()] if " " in kind else [])
        sizes = [(pf, kf) for kf in ("bb", "sb", "xb") for pf in ("t24", "t20", "bb")] + [("sb", "xb"), ("xb", "xb")]

        def fits(p, kd, pf, kf):
            return tw(pf, p) + 6 + (tw(kf, kd) + 6 if kd else 0) <= room

        hit = next(((kd, *s) for kd in kinds for s in sizes if fits(place, kd, *s)), None)
        while hit is None and " " in place:
            place = place.rsplit(" ", 1)[0].rstrip(" ,&+-")
            hit = next(((kinds[-1], *s) for s in sizes[-2:] if fits(place, kinds[-1], *s)), None)
        kind, f, kf = hit or ("", "xb", "xb")
        x = 32 + text(c, f, 32, 13 - font(f).cap // 2, (176, 181, 190), place) + 6
        if kind:
            x += text(c, kf, x, 13 - font(kf).cap // 2, self.c, kind) + 5
        outline(c, x, 4, lw, 17, dim(lc, .47))
        text(c, "sb", x + 4, 8, dim(lc, .62), lev)

    @staticmethod
    def _chip(c, x, s, bg, fg):
        rect(c, x, 5, tw("sb", s) + 7, font("sb").cap + 6, bg)
        text(c, "sb", x + 4, 8, fg, s)

    # -- moving -----------------------------------------------------------------------------------
    def _x(self, t):
        a, b = self.span
        return int((t - a) / (b - a) * W)

    def _ribbon(self, c, t):
        d, here, now = self.d, self.here, self.now
        a, b = self.span
        day, night = ((46, 58, 86), (14, 18, 34)) if here else ((26, 32, 46), (9, 11, 20))
        rect(c, 0, RIB, W, RIB_H, night)
        if (b - a) < 21 * 86400:
            for m in midnights(a - 86400, b):
                s = sun(m + 43200, *(d.get("home_ll") or (-123.1, 49.2)))
                if s and s[1] > a and s[0] < b:
                    x0, x1 = max(0, self._x(s[0])), min(W, self._x(s[1]))
                    rect(c, x0, RIB, x1 - x0, RIB_H, day)
        start, end = d.get("start"), d.get("end")
        light = WHITE if here else (165, 170, 180)
        x0 = x1 = None
        if start or end:
            x0 = max(0, min(W - 8, self._x(start))) if start else 0
            x1 = self._x(now) if d.get("past") else max(x0 + 6, min(W, self._x(end))) if end else W
            m = np.zeros((RIB_H, W), bool)
            m[:, x0:x1] = True
            g = c.buf[RIB:RIB + RIB_H].astype(np.float32)
            g[m] = np.array(self.c) * (.85 if here else .22)
            weather(g, m, d["hazard"], t, 3)
            if not here:
                g[m] *= .55
            c.buf[RIB:RIB + RIB_H] = g.clip(0, 255).astype(np.uint8)
            if not here:
                outline(c, x0, RIB, x1 - x0, RIB_H, dim(self.c, .7))
        when = self._when()
        amount = d.get("amount") or ""
        lw = (tw("bb", amount) + 10 if amount else 0) + tw("sb", when) + 6
        xn = self._x(now)
        if lw > 6:
            mid = (x0 + x1) // 2 if x0 is not None else W // 2
            lx = max(4, min(W - lw - 4, mid - lw // 2))
            if lx - 4 < xn + 3 < lx + lw and not d.get("past") and xn + 6 + lw < W:
                lx = xn + 8                                        # never over the NOW mark
            if d.get("past"):
                lx = min(lx, xn - lw - 4)
            rect(c, lx - 4, RIB + 2, lw + 2, RIB_H - 4, BLACK)
            x = lx
            if amount:
                x += text(c, "bb", x, RIB + 5, self.c, amount) + 10
            text(c, "sb", x, RIB + 6, light, when)
            if not d.get("past") and lx - 6 > xn + 5 + tw("xb", "NOW") and (x0 is None or x0 > xn + 7 + tw("xb", "NOW")):
                text(c, "xb", xn + 5, RIB + 6, light, "NOW")
        rect(c, min(W - 3, xn - 1), RIB - 2, 3, RIB_H + 4, light)

    def _when(self):
        d, now = self.d, self.now
        s, e = d.get("start"), d.get("end")
        if d.get("past"):
            return f"since {clock(s, now, True)}" if s else ""
        if s and s > now:
            if not e:
                return f"from {clock(s, now)}"
            same = time.localtime(s)[:3] == time.localtime(e)[:3]
            return f"{clock(s, now)} to {time.strftime('%H:%M', time.localtime(e)) if same else clock(e, now, True)}"
        return f"until {clock(e, now)}" if e else "in effect now" if s else ""

    def _map(self, c, t):
        mp, y0, mw, mh = self.d.get("map"), BODY + 1, self.mw, self.mh
        mp = mp and (mp.get("small") if self.dense else mp)
        if not mp:
            rect(c, 0, y0, mw, mh, (8, 9, 12))
            text(c, "x", mw // 2, y0 + mh // 2 - 4, (120, 124, 132), "No map", "c")
            return
        img, m, col = mp["img"], mp["mask"], np.array(self.c, np.float32)
        glow = .5 + .5 * math.cos(4 * math.pi * t)
        rgb = img.astype(np.float32)
        rgb[m] = rgb[m] * .45 + col * (.30 + .10 * glow)
        weather(rgb, m, self.d["hazard"], t)
        p = np.pad(m, 1, mode="edge")
        edge = m & ~(p[:-2, 1:-1] & p[2:, 1:-1] & p[1:-1, :-2] & p[1:-1, 2:])
        rgb[edge] = (col * (.75 + .25 * glow) * .9 + 25)
        c.Blit(rgb.clip(0, 255).astype(np.uint8), 0, y0)
        home = mp.get("home")
        taken = []
        if home:
            hx, hy = home[0], home[1] + y0
            if self.here:                                          # rings spreading from home
                yy, xx = np.mgrid[0:mh, 0:mw]
                r = np.hypot(xx - home[0], yy - home[1])
                for k in (0, .5):
                    f = (t * 2 + k) % 1
                    c.BlitMask(np.abs(r - (10 + f * 26)) < .6, 0, y0, Color(*dim(WHITE, 1 - f * .75)))
            hx = max(9, min(mw - 9, hx))
            hy = max(y0 + 8, min(y0 + mh - 8, hy))
            px.draw_home(c, hx - 8, hy - 7, outline=WHITE if self.here else BLACK)
            taken.append((hx - 10, hy - 9, hx + 10, hy + 9))
        for name, tx, ty in mp["towns"]:
            ty += y0
            w = tw("x", name)
            box = (tx - 3, ty - 6, tx + w + 7, ty + 7)
            if box[2] > mw - 1 or box[0] < 1 or box[1] < y0 + 1 or box[3] > y0 + mh:
                continue
            if any(box[0] < q[2] and box[2] > q[0] and box[1] < q[3] and box[3] > q[1] for q in taken):
                continue
            taken.append(box)
            rect(c, tx - 1, ty - 1, 3, 3, WHITE)
            for ox, oy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                text(c, "x", tx + 5 + ox, ty - 3 + oy, BLACK, name)
            text(c, "x", tx + 5, ty - 3, WHITE, name)
        if not self.here:
            c.buf[y0:y0 + mh, :mw] = (c.buf[y0:y0 + mh, :mw] * .8).astype(np.uint8)

    def old(self, now):
        """Time to build it again: each minute (NOW moves on), sooner while its map's files are still on their way."""
        return abs(now - self.now) > (10 if self.d.get("has_map") and not self.d.get("map") else 60)

    def draw(self, c, el):
        """The screen ``el`` seconds in."""
        part = int(el / TEXT_SEC) % len(self.parts)
        if part not in self.stills:
            self._still(c, part)
            self.stills[part] = c.buf.copy()
        else:
            c.buf[:] = self.stills[part]
        k = int(el * FPS) % LOOP
        if k not in self.loop:
            t = k / LOOP
            if self.here:                                          # slow diagonal stripes, then the lettering again
                xs, ys = np.arange(W), np.arange(HEAD)[:, None]
                rect(c, 0, 0, W, HEAD, self.bg)
                c.BlitMask((xs + ys - int(t * 64)) % 32 < 16, 0, 0, Color(*dim(self.bg, .78)))
                self._head(c)
            self._ribbon(c, t)
            self._map(c, t)
            self.loop[k] = (c.buf[:RIB + RIB_H + 2].copy(), c.buf[BODY + 1:BODY + 1 + self.mh, :self.mw].copy())
        top, mp = self.loop[k]
        c.buf[:RIB + RIB_H + 2] = top                              # (the NOW mark reaches two rows below)
        c.buf[BODY + 1:BODY + 1 + self.mh, :self.mw] = mp

    @property
    def seconds(self):
        """How long the whole text needs when it comes in parts (0: one screen)."""
        return TEXT_SEC * len(self.parts) if len(self.parts) > 1 else 0.0
