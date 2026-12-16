"""Indoor temperatures from Home Assistant → data/indoor.json, for the status bar's Rooms widget.

Home Assistant runs on the server beside the hub; its thermostats (Sinopé through the neviweb130 integration) and any
temperature sensors come from its REST API, ``GET /api/states``. Neviweb itself refreshes every few minutes, so
polling HA every 2 minutes adds nothing to Sinopé's cloud.

Needs a long-lived access token (HA: your profile → Security → Long-lived access tokens) in
``~/bigscreen-state/secrets/homeassistant.token``. ``modules.indoor.ha_url`` (default http://127.0.0.1:8123) says where
HA is. Without a token the job does nothing while the Rooms widget is off, and fails, saying so, while it's on.

indoor.json::

    {"_fetched_utc": 1765900000.0, "unit": "C",
     "rooms": [{"id": "climate.office_thermostat", "name": "Office thermostat", "temp": 21.5, "setpoint": 21.0,
                "heating": true, "heat_pct": 60, "humidity": 41}, ...]}

``heat_pct``: the heater's output, 0-100 % (neviweb130's ``heat_level`` / ``pi_heating_demand``), or None when the
thermostat doesn't say.

Temperatures are always °C (a Fahrenheit HA is converted). Climate entities come first, then temperature sensors,
each group in name order.
"""

from __future__ import annotations

import time

import requests

from hub import paths
from hub.jobs import _harness

DEFAULT_URL = "http://127.0.0.1:8123"
TOKEN_FILE = "homeassistant.token"
OUT = paths.DATA_DIR / "indoor.json"


def token():
    try:
        t = (paths.SECRETS_DIR / TOKEN_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return t


def ha_url(cfg) -> str:
    url = ((cfg.get("modules") or {}).get("indoor") or {}).get("ha_url")
    return (url if isinstance(url, str) and url.startswith(("http://", "https://")) else DEFAULT_URL).rstrip("/")


def widget_on(cfg) -> bool:
    ws = (((cfg.get("modules") or {}).get("status_bar") or {}).get("widgets")) or []
    return any(isinstance(w, dict) and w.get("type") == "rooms" and w.get("on", True) is not False for w in ws)


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) < 1000 else None            # not NaN, not nonsense


def _c(v, fahrenheit):
    v = _num(v)
    if v is None:
        return None
    return round((v - 32) * 5 / 9, 1) if fahrenheit else round(v, 1)


def rooms_of(states, fahrenheit=False) -> list:
    """The rooms in ``/api/states``: thermostats (climate.*) with a current temperature, then temperature sensors."""
    climates, sensors = [], []
    for s in states if isinstance(states, list) else []:
        if not isinstance(s, dict) or not isinstance(s.get("entity_id"), str):
            continue
        eid, a = s["entity_id"], s.get("attributes") or {}
        name = a.get("friendly_name") if isinstance(a.get("friendly_name"), str) else eid
        if eid.startswith("climate."):
            temp = _c(a.get("current_temperature"), fahrenheit)
            if temp is None:
                continue
            # neviweb130's heater output (0-100 %) is the truth: its hvac_action stays "idle" while a baseboard runs at
            # part output (heat_level 60, neviweb's own icon heat-3, hvac_action idle)
            pct = next((_num(a.get(k)) for k in ("heat_level", "pi_heating_demand") if _num(a.get(k)) is not None), None)
            action = a.get("hvac_action")
            if pct is not None:
                heating = pct > 0
            elif isinstance(action, str):
                heating = action == "heating"
            else:
                heating = None
            hum = _num(a.get("current_humidity"))
            climates.append({"id": eid, "name": name, "temp": temp, "setpoint": _c(a.get("temperature"), fahrenheit),
                             "heating": heating, "heat_pct": None if pct is None else max(0, min(100, round(pct))),
                             "humidity": None if hum is None else round(hum)})
        elif eid.startswith("sensor.") and a.get("device_class") == "temperature":
            unit = str(a.get("unit_of_measurement") or "")
            temp = _c(s.get("state"), unit.endswith("F"))
            if temp is not None:
                sensors.append({"id": eid, "name": name, "temp": temp, "setpoint": None, "heating": None,
                                "heat_pct": None, "humidity": None})
    key = lambda r: r["name"].lower()
    return sorted(climates, key=key) + sorted(sensors, key=key)


def run(cfg):
    from hub.util import atomic_write_json
    tok = token()
    if not tok:
        if widget_on(cfg):
            raise RuntimeError(f"no Home Assistant token: put a long-lived access token in "
                               f"~/bigscreen-state/secrets/{TOKEN_FILE}")
        return {"message": "skipped: no Home Assistant token (the Rooms widget is off)"}
    url = ha_url(cfg)
    s = requests.Session()
    s.headers.update({"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    r = s.get(f"{url}/api/config", timeout=15)
    if r.status_code == 401:
        raise RuntimeError(f"Home Assistant refused the token (401): make a new one and save it in secrets/{TOKEN_FILE}")
    r.raise_for_status()
    fahrenheit = str(((r.json() or {}).get("unit_system") or {}).get("temperature", "°C")).endswith("F")
    r = s.get(f"{url}/api/states", timeout=20)
    r.raise_for_status()
    rooms = rooms_of(r.json(), fahrenheit)
    atomic_write_json(OUT, {"_fetched_utc": time.time(), "unit": "C", "rooms": rooms})
    heating = sum(1 for x in rooms if x["heating"])
    return {"message": f"{len(rooms)} rooms, {heating} heating", "rooms": len(rooms)}


if __name__ == "__main__":
    _harness.main(run)
