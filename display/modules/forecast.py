"""Forecast: current conditions, the hours ahead and the week on one page, drawn for the LED wall.

Panels: ``forecast`` (one side, 224 x 134: now, 8 hours, 7 days in three bands), ``forecast_full`` (448 x 134: now down
the left, 12 hour columns over 7 day cards) and ``forecast_tall`` (above the clock, 448 x 175: 24 hours and more current
conditions). Data: weather.json (hub/jobs/weather.py): "current" for now, "px" (hub/jobs/ec_forecast.py) for the hours,
days and sun times. Icons: wx_icons.py. The page is drawn once a minute (or when the data changes) and blitted.
"""

from __future__ import annotations

import json
import os
import time

from display.gfx import Canvas, Color, DrawText, Font
from display.modules import wx_icons

WHITE = (255, 255, 255)
SOFT = (200, 206, 218)
LABEL = (128, 136, 152)
DIM = (84, 90, 104)
RULE = (38, 44, 58)
POP = (84, 172, 255)
ACCENT = (120, 200, 255)
STALE = (255, 170, 60)
STALE_SEC = 3 * 3600                 # the forecast is refetched every 15 min; past this the page says it's old

FILES = {"big": "fonts/candidates/u8-win-crox4hb.bdf", "h": "fonts/candidates/x11-helvB14.bdf",
         "b": "fonts/candidates/x11-helvB10.bdf", "r": "fonts/candidates/x11-helvR10.bdf", "s": "fonts/5x7.bdf"}
_FONTS: dict = {}
_CAPS: dict = {}

WORDS = {"clear": "SUNNY", "pcloudy": "SOME SUN", "mcloudy": "CLOUDY", "cloudy": "CLOUDY", "showers": "SHOWERS",
         "rain": "RAIN", "heavy": "RAIN", "snow": "SNOW", "flurries": "FLURRIES", "mix": "WET SNOW", "thunder": "STORMS",
         "fog": "FOG"}
NIGHT_WORDS = {"clear": "CLEAR", "pcloudy": "CLOUDS", "showers": "SHOWERS", "flurries": "FLURRIES"}   # no sun at night
TEXT_WORDS = (("drizzle", "DRIZZLE"), ("shower", "SHOWERS"), ("flurries", "FLURRIES"))   # said in the forecast's own words
CODE_WORDS = {14: "ICY RAIN", 23: "HAZE", 27: "ICE", 43: "WINDY", 44: "SMOKE"}


# ---------------------------------------------------------------------------------------------------------------------
# text
# ---------------------------------------------------------------------------------------------------------------------
def font(name):
    if name not in _FONTS:
        f = Font()
        f.LoadFont(FILES[name])
        _FONTS[name] = f
        _CAPS[name] = -f.text_mask("0")[1]
    return _FONTS[name]


def width(name, s):
    return font(name).text_mask(s)[2] if s else 0


def T(c, name, x, top, colour, s, align="l"):
    """Text placed by the top of its capitals. align l | r | c (x is then the right edge / the centre)."""
    if not s:
        return 0
    f = font(name)
    w = width(name, s)
    if align == "r":
        x -= w - 1
    elif align == "c":
        x -= w // 2
    DrawText(c, f, x, top + _CAPS[name], Color(*colour), s)
    return w


def wrap(name, s, max_w):
    lines, cur = [], ""
    for word in s.split():
        trial = f"{cur} {word}".strip()
        if cur and width(name, trial) > max_w:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    return lines + ([cur] if cur else [])


def temp_colour(t):
    stops = ((-10, (90, 160, 255)), (0, (150, 205, 255)), (8, (240, 246, 255)), (14, (255, 240, 200)), (22, (255, 200, 90)),
             (32, (255, 110, 60)))
    if t <= stops[0][0]:
        return stops[0][1]
    for (a, ca), (b, cb) in zip(stops, stops[1:]):
        if t <= b:
            k = (t - a) / float(b - a)
            return tuple(int(round(ca[i] + (cb[i] - ca[i]) * k)) for i in range(3))
    return stops[-1][1]


def deg(t):
    return f"{int(round(t))}°"


def clock12(minutes):
    h, m = divmod(int(minutes), 60)
    return f"{h % 12 or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


# ---------------------------------------------------------------------------------------------------------------------
# data: weather.json → what the page draws
# ---------------------------------------------------------------------------------------------------------------------
def _kind(code, text, night):
    kind, night = wx_icons.kind_of(code, night)
    if kind == "rain" and "heavy" in (text or "").lower():
        kind = "heavy"
    return kind, night


def build(wx, now):
    """{"place", "stale", "now": {...}, "rows": [(label, value)…], "hours": […], "days": […]} from weather.json."""
    cur = wx.get("current") or {}
    px = wx.get("px") or {}
    off = float(px.get("utc_offset_h", -7))
    rise, sset = px.get("sunrise_min"), px.get("sunset_min")

    def dark(minute):
        if rise is None or sset is None:
            return minute < 7 * 60 or minute >= 19 * 60
        return not (rise <= minute < sset)

    now_min = int((now + off * 3600) % 86400 // 60)
    hours, ahead = [], None
    for h in px.get("hours") or []:
        if h["t"] < now - 1800:
            continue
        ahead = ahead or h
        kind, night = _kind(h.get("code"), h.get("text"), dark(h["hour"] * 60))
        hh = h["hour"]
        hours.append({"label": f"{hh % 12 or 12}{'AM' if hh < 12 else 'PM'}", "temp": h["temp"], "pop": h.get("pop") or 0,
                      "kind": kind, "night": night})
    days = []
    for d in px.get("days") or []:
        by_day = d.get("code") is not None
        code = d["code"] if by_day else d.get("night_code")
        kind, night = _kind(code, d.get("text") if by_day else d.get("night_text"), not by_day)
        said = ((d.get("text") if by_day else d.get("night_text")) or "").lower()
        word = CODE_WORDS.get(code) or next((w for k, w in TEXT_WORDS if k in said and kind in ("rain", "heavy", "snow")), "")             or (night and NIGHT_WORDS.get(kind)) or WORDS.get(kind, "")
        days.append({"short": (d.get("short") or "").upper(), "hi": d.get("hi"), "lo": d.get("lo"), "kind": kind,
                     "night": night, "pop": (d.get("pop") if by_day else d.get("night_pop")) or 0, "word": word})

    temp = cur.get("temp_c")
    feels = cur.get("feels_c", temp)
    text, code = cur.get("weather_text") or "", cur.get("icon_code")
    if text in ("", "N/A"):
        text, code = ((ahead.get("text") or ""), ahead.get("code")) if ahead else ("", 29)
    kind, night = _kind(code, text, dark(now_min))
    wind = int(cur.get("wind_kmh") or 0)
    wdir = cur.get("wind_dir_text") or ""
    wdir = "" if wdir.lower() == "calm" else wdir
    gust = int(cur.get("wind_gust_kmh") or 0)
    hi = days[0]["hi"] if days else None
    lo = days[0]["lo"] if days else None
    n = {"temp": temp, "feels": feels, "text": text, "kind": kind, "night": night, "hi": hi, "lo": lo,
         "wind": "Calm" if wind < 2 else f"{wdir} {wind} km/h".strip()}

    rows = []
    if feels is not None:
        rows.append(("FEELS", deg(feels)))
    rows.append(("WIND", n["wind"]))
    if cur.get("rh_pct") is not None:
        rows.append(("HUMIDITY", f"{int(cur['rh_pct'])}%"))
    if hi is not None and lo is not None:
        rows.append(("HIGH / LOW", f"{deg(hi)} / {deg(lo)}"))
    elif hi is not None:
        rows.append(("HIGH", deg(hi)))
    elif lo is not None:
        rows.append(("LOW TONIGHT", deg(lo)))
    sun = []
    if rise is not None and sset is not None:
        sun = [("SUNSET", clock12(sset)), ("SUNRISE", clock12(rise))]
        if dark(now_min):
            sun.reverse()                                    # the next one first
        rows.append(sun[0])
    if gust > wind:
        rows.append(("GUSTS", f"{gust} km/h"))
    elif cur.get("dew_point_c") is not None:
        rows.append(("DEW POINT", deg(cur["dew_point_c"])))
    if cur.get("pressure_kpa"):
        rows.append(("PRESSURE", f"{float(cur['pressure_kpa']):.1f} kPa"))
    if sun:
        rows.append(sun[1])
    fetched = wx.get("_citypage_fetched") or wx.get("_fetched_utc") or 0     # the forecast's age, not the last job run
    return {"place": (cur.get("location") or "").upper(), "stale": bool(fetched) and now - fetched > STALE_SEC, "now": n,
            "rows": rows, "hours": hours, "days": days}


# ---------------------------------------------------------------------------------------------------------------------
# drawing
# ---------------------------------------------------------------------------------------------------------------------
def hline(c, x, y, w, colour=RULE):
    c.FillRect(x, y, w, 1, Color(*colour))


def vline(c, x, y, h, colour=RULE):
    c.FillRect(x, y, 1, h, Color(*colour))


def icon(c, item, x, y, size=13):
    wx_icons.draw(c, item["kind"], x, y, size, item.get("night", False))


def hilo(c, cx, top, hi, lo):
    """'9° 4°' centred on cx: the high in its temperature colour, the low grey. Either may be missing."""
    a = deg(hi) if hi is not None else ""
    b = deg(lo) if lo is not None else ""
    wa, wb = width("b", a), width("r", b)
    gap = 3 if a and b else 0
    x = cx - (wa + gap + wb) // 2
    if a:
        T(c, "b", x, top, temp_colour(hi), a)
    T(c, "r", x + wa + gap, top, LABEL, b)


def _big_temp(c, x, top, n):
    if n["temp"] is None:
        return T(c, "big", x, top, DIM, "--")
    return T(c, "big", x, top, temp_colour(n["temp"]), deg(n["temp"]))


def _hour_column(c, cx, top, hr):
    """Hour, icon, temperature, chance of rain: 44 px high."""
    T(c, "s", cx, top, LABEL, hr["label"], "c")
    icon(c, hr, cx - 6, top + 10)
    T(c, "b", cx + 1, top + 26, temp_colour(hr["temp"]), deg(hr["temp"]), "c")
    if hr["pop"] >= 10:
        T(c, "s", cx + 1, top + 37, POP, f"{hr['pop']}%", "c")


def draw_full(c, x, y, w, h, d):
    """448 wide: now down the left, hour columns over day cards. 24 hours and more rows when there's the height."""
    tall = h >= 170
    n = d["now"]
    pw = 116
    T(c, "s", x + 4, y + 2, ACCENT, "NOW")
    T(c, "s", x + pw - 5, y + 2, STALE if d["stale"] else DIM, "OLD DATA" if d["stale"] else d["place"], "r")
    icon(c, n, x + 4, y + 13, 32)
    _big_temp(c, x + 44, y + 19, n)
    room = pw - 8
    ry = y + 68
    if width("h", n["text"]) <= room:
        T(c, "h", x + 4, y + 50, WHITE, n["text"])
    elif width("b", n["text"]) <= room:
        T(c, "b", x + 4, y + 52, WHITE, n["text"])
    elif len(wrap("b", n["text"], room)) <= 2:
        for i, line in enumerate(wrap("b", n["text"], room)):
            T(c, "b", x + 4, y + 47 + i * 10, WHITE, line)
    else:                                                    # the longest ECCC conditions: three small lines
        for i, line in enumerate(wrap("s", n["text"], room)):
            T(c, "s", x + 4, y + 45 + i * 8, WHITE, line)
        ry += 2                                              # clear of the third line
    for i, (label, value) in enumerate(d["rows"][:8 if tall else 5]):
        T(c, "s", x + 4, ry + 1 + i * 13, LABEL, label)
        T(c, "b", x + pw - 6, ry + i * 13, WHITE, value, "r")
    vline(c, x + pw + 1, y + 2, h - 4)

    ax, cw = x + pw + 5, 27
    rows = 2 if tall else 1
    shown = min(len(d["hours"]), rows * 12)
    T(c, "s", ax, y + 2, ACCENT, f"NEXT {shown} HOURS" if shown else "HOURLY FORECAST NOT IN YET")
    for i, hr in enumerate(d["hours"][:shown]):
        _hour_column(c, ax + (i % 12) * cw + cw // 2, y + 13 + (i // 12) * 47, hr)
    dy = y + (107 if tall else 62)
    hline(c, ax - 1, dy, w - pw - 7)
    dw = 46
    for i, day in enumerate(d["days"][:7]):
        cx = ax + i * dw + dw // 2 + 1
        T(c, "b", cx, dy + 5, ACCENT if i == 0 else WHITE, day["short"], "c")
        icon(c, day, cx - 8, dy + 17, 17)
        hilo(c, cx, dy + 38, day["hi"], day["lo"])
        T(c, "s", cx, dy + 51, SOFT, day["word"], "c")
        if day["pop"] >= 10:
            T(c, "s", cx, dy + 61, POP, f"{day['pop']}%", "c")
        if i:
            vline(c, ax + i * dw, dy + 5, 62)


def draw_half(c, x, y, w, h, d):
    """One side: three bands: now, 8 hours, 7 days."""
    n = d["now"]
    icon(c, n, x + 2, y + 3, 32)
    tw = _big_temp(c, x + 39, y + 9, n)
    tx = x + 39 + max(tw, 40) + 5
    room = x + w - 2 - tx
    face = next((f for f in ("b", "r", "s") if width(f, n["text"]) <= room), None)
    if face:
        T(c, face, tx, y + 3, WHITE, n["text"])
        y2 = y + 15
    else:                                                    # a long condition: small lines, nothing cut
        lines = wrap("s", n["text"], room)
        for i, line in enumerate(lines):
            T(c, "s", tx, y + (1 if len(lines) < 3 else 0) + i * 8, WHITE, line)
        y2 = y + (17 if len(lines) < 3 else 27)
    a = 0
    if n["feels"] is not None:
        a = T(c, "r", tx, y2, LABEL, "Feels ")
        a += T(c, "b", tx + a, y2, WHITE, deg(n["feels"])) + 7
    T(c, "r", tx + a, y2, SOFT, n["wind"])
    a = 0
    third = y2 < y + 27                                      # three lines of condition leave no third line
    if third and d["stale"]:
        T(c, "b", tx, y + 27, STALE, "Old forecast")
        third = False
    if third and n["hi"] is not None:
        a = T(c, "r", tx, y + 27, LABEL, "High ")
        a += T(c, "b", tx + a, y + 27, temp_colour(n["hi"]), deg(n["hi"])) + 6
    if third and n["lo"] is not None:
        a += T(c, "r", tx + a, y + 27, LABEL, "Low ")
        T(c, "b", tx + a, y + 27, SOFT, deg(n["lo"]))
    hline(c, x + 2, y + 40, w - 4)
    for i, hr in enumerate(d["hours"][:8]):
        _hour_column(c, x + int((i + 0.5) * w / 8), y + 43, hr)
    hline(c, x + 2, y + 87, w - 4)
    for i, day in enumerate(d["days"][:7]):
        cx = x + int((i + 0.5) * w / 7)
        T(c, "s", cx, y + 90, ACCENT if i == 0 else WHITE, day["short"], "c")
        icon(c, day, cx - 6, y + 99)
        if day["hi"] is not None:
            T(c, "b", cx + 1, y + 114, temp_colour(day["hi"]), deg(day["hi"]), "c")
        if day["lo"] is not None:
            T(c, "r", cx + 1, y + 125, LABEL, deg(day["lo"]), "c")


def render(wx, w, h, now=None):
    """The page as an (h, w, 3) picture for a zone of that size."""
    c = Canvas(w, h)
    d = build(wx, time.time() if now is None else now)
    (draw_full if w >= 400 else draw_half)(c, 0, 0, w, h, d)
    return c.buf


def render_preview(data_dir, size, now=None):
    """What the wall shows at a size, from the hub's last weather job (control panel, README, tests)."""
    try:
        with open(os.path.join(str(data_dir), "weather.json"), encoding="utf-8") as f:
            wx = json.load(f)
    except (OSError, ValueError):
        wx = {}
    return render(wx, size[0], size[1], now)


class ForecastPanel:
    def __init__(self, cfg, loader):
        self.loader = loader
        self._pages = {}                 # (w, h) -> (key, picture): both sides can show it at once

    def draw(self, c, zone, entry, transition):
        x, y, w, h = zone
        wx = self.loader.get_data("weather")
        if not wx or "current" not in wx:
            T(c, "b", x + 4, y + 6, LABEL, "Waiting for the weather…")
            return None
        now = time.time()
        key = (wx.get("_fetched_utc"), int(now // 60))
        page = self._pages.get((w, h))
        if page is None or page[0] != key:
            page = self._pages[(w, h)] = (key, render(wx, w, h, now))
        c.Blit(page[1], x, y)
        return None
