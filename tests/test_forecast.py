"""Forecast screen: the citypage parser (real lows, sun times, any zone name), the page's data and its drawing."""

from datetime import datetime, timezone

import numpy as np

from display.gfx import Canvas
from display.modules import forecast as mod
from display.modules import wx_icons
from hub.jobs import ec_forecast


def _dt(name, zone, off, stamp):
    return (f'<dateTime name="{name}" zone="{zone}" UTCOffset="{off}"><hour>{stamp[8:10]}</hour>'
            f'<minute>{stamp[10:12]}</minute><timeStamp>{stamp}</timeStamp></dateTime>')


def _period(name, cls, temp, code, pop="", text="Cloudy"):
    return (f'<forecast><period textForecastName="x">{name}</period><abbreviatedForecast><iconCode format="gif">{code:02d}'
            f'</iconCode><pop units="%">{pop}</pop><textSummary>{text}</textSummary></abbreviatedForecast><temperatures>'
            f'<temperature class="{cls}">{temp}</temperature></temperatures></forecast>')


def _hour(utc, temp, code, pop, direction="NW", text="Cloudy"):
    return (f'<hourlyForecast dateTimeUTC="{utc}"><condition>{text}</condition><iconCode format="png">{code:02d}</iconCode>'
            f'<temperature>{temp}</temperature><lop category="Low" units="%">{pop}</lop><wind><speed>12</speed>'
            f'<direction>{direction}</direction></wind></hourlyForecast>')


def _xml(periods, hours):
    return ("<siteData><currentConditions>" + _dt("observation", "UTC", "0", "20261128200000")
            + _dt("observation", "PCT", "-7", "20261128130000") + "</currentConditions><forecastGroup>" + "".join(periods)
            + "</forecastGroup><hourlyForecastGroup>" + "".join(hours) + "</hourlyForecastGroup><riseSet>"
            + _dt("sunrise", "UTC", "0", "20261128154200") + _dt("sunrise", "PCT", "-7", "20261128084200")
            + _dt("sunset", "UTC", "0", "20261129001800") + _dt("sunset", "PCT", "-7", "20261128171800")
            + "</riseSet></siteData>").encode()


T0 = int(datetime(2026, 11, 28, 21, tzinfo=timezone.utc).timestamp())          # 2 PM local
HOURS = [_hour(f"202611{28 + (21 + i) // 24:02d}{(21 + i) % 24:02d}00", 9 - i // 4, 2 if i < 3 else (32 if i < 6 else 12),
               i * 4, "VR" if i == 0 else "NW", "Rain at times heavy" if i == 7 else "Cloudy") for i in range(24)]
PERIODS = [_period("Saturday", "high", 9, 2, text="A mix of sun and cloud"), _period("Saturday night", "low", 5, 33),
           _period("Sunday", "high", 8, 10), _period("Sunday night", "low", 7, 12, text="Showers"),
           _period("Monday", "high", 10, 12, 60, "Chance of showers"), _period("Monday night", "low", -2, 16),
           _period("Tuesday", "high", 3, 17)]


def _wx(px, **current):
    cur = {"location": "Vancouver", "icon_code": 3, "weather_text": "Mostly Cloudy", "temp_c": 10.4, "feels_c": 8.2,
           "rh_pct": 88, "dew_point_c": 8.6, "wind_kmh": 7, "wind_gust_kmh": 0, "wind_dir_text": "NE", "pressure_kpa": 102.31}
    cur.update(current)
    return {"current": cur, "px": px, "_fetched_utc": T0}


def test_parse_reads_lows_sun_times_and_hours_in_any_zone():
    px = ec_forecast.parse(_xml(PERIODS, HOURS))
    assert px["utc_offset_h"] == -7 and px["sunrise_min"] == 8 * 60 + 42 and px["sunset_min"] == 17 * 60 + 18
    assert [(d["short"], d["hi"], d["lo"]) for d in px["days"]] == [("Sat", 9, 5), ("Sun", 8, 7), ("Mon", 10, -2), ("Tue", 3, None)]
    assert px["days"][2]["pop"] == 60 and px["days"][1]["night_text"] == "Showers"
    assert len(px["hours"]) == 24 and px["hours"][0] == {"t": T0, "hour": 14, "temp": 9, "code": 2, "pop": 0, "text": "Cloudy",
                                                        "wind": 12, "wind_dir": ""}          # "VR" (variable) isn't a direction
    assert px["hours"][1]["wind_dir"] == "NW"


def test_parse_evening_issue_starts_with_tonight():
    px = ec_forecast.parse(_xml(PERIODS[1:], HOURS))
    assert (px["days"][0]["short"], px["days"][0]["hi"], px["days"][0]["lo"], px["days"][0]["code"]) == ("Sat", None, 5, None)
    d = mod.build(_wx(px), T0)
    assert d["days"][0]["night"] and d["now"]["hi"] is None and ("LOW TONIGHT", "5°") in d["rows"]
    mod.render(_wx(px), 448, 134, T0)                           # a day with no high still draws
    mod.render(_wx(px), 224, 134, T0)


def test_build_drops_past_hours_and_marks_night():
    px = ec_forecast.parse(_xml(PERIODS, HOURS))
    d = mod.build({**_wx(px), "_fetched_utc": T0 + 7000}, T0 + 2 * 3600 + 60)
    assert d["hours"][0]["label"] == "4PM" and len(d["hours"]) == 22
    assert [h["night"] for h in d["hours"][:3]] == [False, True, True]          # sunset 5:18 PM; codes 30-39 are night
    assert d["hours"][5]["kind"] == "heavy"                                     # "Rain at times heavy"
    assert d["place"] == "VANCOUVER" and not d["stale"]
    assert d["rows"][:5] == [("FEELS", "8°"), ("WIND", "NE 7 km/h"), ("HUMIDITY", "88%"), ("HIGH / LOW", "9° / 5°"),
                             ("SUNSET", "5:18 PM")]
    assert d["rows"][5:] == [("DEW POINT", "9°"), ("PRESSURE", "102.3 kPa"), ("SUNRISE", "8:42 AM")]
    assert [x["word"] for x in d["days"]] == ["SOME SUN", "CLOUDY", "SHOWERS", "SNOW"]


def test_build_after_dark_gusts_and_calm():
    px = ec_forecast.parse(_xml(PERIODS, HOURS))
    d = mod.build(_wx(px, wind_kmh=1, wind_gust_kmh=30, wind_dir_text="Calm"), T0 + 6 * 3600)
    assert d["now"]["wind"] == "Calm" and d["now"]["night"]
    assert d["rows"][4] == ("SUNRISE", "8:42 AM") and ("GUSTS", "30 km/h") in d["rows"] and d["rows"][-1] == ("SUNSET", "5:18 PM")
    assert mod.build(_wx(px), T0 + mod.STALE_SEC + 1)["stale"]
    # the job stamps _fetched_utc on every run: an old forecast it couldn't refresh is still old
    assert mod.build({**_wx(px), "_citypage_fetched": T0, "_fetched_utc": T0 + 9 * 3600}, T0 + 9 * 3600)["stale"]


def test_night_words_and_a_missing_observation():
    px = ec_forecast.parse(_xml([_period("Saturday night", "low", 5, 32)] + PERIODS[2:], HOURS))
    d = mod.build({**_wx(px, weather_text="N/A", icon_code=0), "_fetched_utc": T0 + 7 * 3600}, T0 + 7 * 3600 + 60)
    assert (d["days"][0]["kind"], d["days"][0]["night"], d["days"][0]["word"]) == ("pcloudy", True, "CLOUDS")
    assert d["now"]["text"] == "Rain at times heavy" and d["now"]["kind"] == "heavy"     # the first hour still ahead, not a sun
    assert mod.build(_wx({}, weather_text="N/A", icon_code=0), T0)["now"]["kind"] == "cloudy"


def test_long_conditions_are_never_cut():
    for text in ("Light Freezing Drizzle and Snow Grains", "Periods of rain or snow mixed with ice pellets",
                 "Thunderstorm with light rainshowers and blowing dust"):
        assert len(mod.wrap("s", text, 108)) <= 3 and " ".join(mod.wrap("s", text, 108)) == text      # full: 108 px
        assert len(mod.wrap("s", text, 135)) <= 3 and " ".join(mod.wrap("s", text, 135)) == text      # one side


def test_renders_every_size_and_long_conditions():
    px = ec_forecast.parse(_xml(PERIODS, HOURS))
    for w, h in ((448, 134), (448, 175), (224, 134), (223, 134)):
        for text in ("Mostly Cloudy", "Thunderstorm with light rainshowers and blowing dust"):
            img = mod.render(_wx(px, weather_text=text), w, h, T0)
            assert img.shape == (h, w, 3) and img.any()
    tall, full = mod.render(_wx(px), 448, 175, T0), mod.render(_wx(px), 448, 134, T0)
    assert tall[60:105, 125:].any() and not np.array_equal(tall[:134], full)     # the second row of hours
    assert mod.render({"current": {}}, 448, 134, T0).shape == (134, 448, 3)      # no forecast yet: still a page


def test_panel_draws_once_a_minute_and_at_its_zone(monkeypatch):
    px = ec_forecast.parse(_xml(PERIODS, HOURS))
    wx = _wx(px)

    class Loader:
        def get_data(self, name):
            return wx

    calls = []
    real = mod.render
    monkeypatch.setattr(mod, "render", lambda *a: calls.append(a) or real(*a))
    monkeypatch.setattr(mod.time, "time", lambda: T0 + 30)
    p = mod.ForecastPanel(None, Loader())
    c = Canvas(448, 192)
    p.draw(c, (225, 41, 223, 134), {"panel": "forecast"}, None)
    p.draw(c, (225, 41, 223, 134), {"panel": "forecast"}, None)
    assert len(calls) == 1 and c.buf[41:175, 225:].any() and not c.buf[:41].any() and not c.buf[:, :225].any()
    p.draw(c, (0, 0, 448, 175), {"panel": "forecast_tall"}, None)
    assert len(calls) == 2 and c.buf[:41].any()
    for _ in range(3):                                          # both sides at once: one picture each, not one per frame
        p.draw(c, (0, 41, 224, 134), {"panel": "forecast"}, None)
        p.draw(c, (225, 41, 223, 134), {"panel": "forecast"}, None)
    assert len(calls) == 3


def test_icons_build_at_every_size():
    for size in (13, 17, 32):
        for kind in wx_icons.KINDS:
            for night in (False, True):
                px, m = wx_icons.icon(kind, size, night)
                assert px.shape == (size, size, 3) and m.shape == (size, size) and m.any(), (kind, size, night)
    assert wx_icons.kind_of(33) == ("mcloudy", True) and wx_icons.kind_of(2, night=True) == ("pcloudy", True)
    assert wx_icons.kind_of(12, night=True) == ("rain", False) and wx_icons.kind_of(None) == ("clear", False)
    assert wx_icons.kind_of(99)[0] == "cloudy"


def test_preview_route_and_job_keep_the_forecast(monkeypatch, tmp_path):
    import json

    from fastapi import HTTPException

    from hub import app, paths
    from hub.jobs import weather as job

    px = ec_forecast.parse(_xml(PERIODS, HOURS))
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    monkeypatch.setattr(app.config, "load", lambda: {"layout": {"top_bar_height": 40, "calendar_split_ratio": 0.5}})
    (tmp_path / "weather.json").write_text(json.dumps(_wx(px)), encoding="utf-8")
    for shape, size in (("tall", (448 * 2, 175 * 2)), ("full", (448 * 2, 134 * 2)), ("right", (223 * 2, 134 * 2))):
        r = app.forecast_preview(shape, scale=2)
        assert r.media_type == "image/png" and r.body[16:24] == size[0].to_bytes(4, "big") + size[1].to_bytes(4, "big")
    try:
        app.forecast_preview("wall")
        assert False
    except HTTPException as e:
        assert e.status_code == 400

    # the job: a cache from before this screen (no "px") is refetched at once, and the parse rides along
    class Reply:
        status_code, content = 200, _xml(PERIODS, HOURS)

    class Session:
        headers = {}

        def get(self, url, timeout=0):
            return Reply()

    monkeypatch.setattr(job, "CACHE", tmp_path / "cache.json")
    (tmp_path / "cache.json").write_text(json.dumps({"current": {}, "_citypage_fetched": 9e12}), encoding="utf-8")
    monkeypatch.setattr(job.requests, "Session", Session)
    monkeypatch.setattr(job.ec, "_resolve_citypage_url", lambda *a, **k: "http://x/citypage.xml")
    monkeypatch.setattr(job.ec, "_fetch_swob", lambda *a, **k: None)
    out = job.run({"modules": {"weather": {}}})
    saved = json.loads((tmp_path / "weather.json").read_text(encoding="utf-8"))
    assert out["ok"] and saved["px"]["days"][0]["lo"] == 5 and saved["px"]["sunset_min"] == 17 * 60 + 18
