"""ECCC citypage XML → the compact forecast the pixel weather screen draws (weather.json's "px").

ec_weather.py (v1's parser) keeps feeding the older weather screens. This one reads what that parser misses: the
local zone whatever ECCC calls it (BC's became "PCT"), sunrise and sunset, each day's real overnight low (the night
periods) and the hours as timestamps.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone


def _text(el, default=""):
    return (el.text or "").strip() if el is not None and el.text else default


def _num(el):
    try:
        return float(_text(el))
    except ValueError:
        return None


def _int(el):
    v = _num(el)
    return None if v is None else int(round(v))


def _direction(el):
    d = _text(el).upper()
    return d if d and d.isalpha() and len(d) <= 3 and d != "VR" else ""


def _local_stamp(parent, name):
    """(epoch seconds, minutes after local midnight) of a named <dateTime> in the local zone, or None."""
    if parent is None:
        return None
    for el in parent.findall("dateTime"):
        if el.get("name") != name or el.get("zone") == "UTC":
            continue
        stamp = _text(el.find("timeStamp"))
        try:
            local = datetime.strptime(stamp, "%Y%m%d%H%M%S")
            off = float(el.get("UTCOffset") or 0)
        except ValueError:
            continue
        utc = local.replace(tzinfo=timezone(timedelta(hours=off)))
        return utc.timestamp(), local.hour * 60 + local.minute
    return None


def utc_offset_hours(root):
    for el in root.iter("dateTime"):
        if el.get("zone") != "UTC" and el.get("UTCOffset"):
            try:
                return float(el.get("UTCOffset"))
            except ValueError:
                pass
    return -7.0


def parse(xml_bytes):
    root = ET.fromstring(xml_bytes)
    off = utc_offset_hours(root)
    tz = timezone(timedelta(hours=off))
    out = {"utc_offset_h": off, "hours": [], "days": []}

    rise = _local_stamp(root.find(".//riseSet"), "sunrise")
    sset = _local_stamp(root.find(".//riseSet"), "sunset")
    if rise:
        out["sunrise_min"] = rise[1]
    if sset:
        out["sunset_min"] = sset[1]

    for hf in root.findall(".//hourlyForecastGroup/hourlyForecast"):
        try:
            t = datetime.strptime(hf.get("dateTimeUTC", ""), "%Y%m%d%H%M").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        temp = _int(hf.find("temperature"))
        if temp is None:
            continue
        out["hours"].append({"t": int(t.timestamp()), "hour": t.astimezone(tz).hour, "temp": temp,
                             "code": _int(hf.find("iconCode")), "pop": _int(hf.find("lop")) or 0,
                             "text": _text(hf.find("condition")), "wind": _int(hf.find("wind/speed")) or 0,
                             "wind_dir": _direction(hf.find("wind/direction"))})

    days = []
    for fc in root.findall(".//forecastGroup/forecast"):
        name = _text(fc.find("period"))
        if not name:
            continue
        night = name.lower().endswith(" night")
        day_name = name[:-6] if night else name
        ab = fc.find("abbreviatedForecast")
        part = {"code": _int(ab.find("iconCode")) if ab is not None else None,
                "pop": (_int(ab.find("pop")) or 0) if ab is not None else 0,
                "text": _text(ab.find("textSummary")) if ab is not None else ""}
        temps = {t.get("class"): _int(t) for t in fc.findall("temperatures/temperature")}
        if not days or days[-1]["name"] != day_name:
            days.append({"name": day_name, "short": day_name[:3], "hi": None, "lo": None, "code": None, "pop": 0,
                         "text": "", "night_code": None, "night_pop": 0, "night_text": ""})
        d = days[-1]
        if night:
            d.update(lo=temps.get("low", temps.get("high")), night_code=part["code"], night_pop=part["pop"],
                     night_text=part["text"])
        else:
            d.update(hi=temps.get("high", temps.get("low")), code=part["code"], pop=part["pop"], text=part["text"])
    out["days"] = days[:7]
    return out
