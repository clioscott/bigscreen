"""The satellite layers the Space Map can show (hub/jobs/sats.py picks them out of Space-Track's catalogue,
display/modules/mapsats.py draws them).

Each: which country runs it (its flag), how high it flies (alt_km: the Satellites Overhead screen's horizon; orbit sets
how often positions are worked out: low orbits move a pixel every few seconds), whether its satellites talk to each
other by laser (the trellis of links it can draw) and its look on the map.

Which satellites are a layer's. ``names``: the ones whose names in the catalogue start with this (and, with
``match``, fit it: Iridium's current generation is numbered 100-199). The navigation fleets and GOES have retired
satellites still up there under the same names, and the catalogue doesn't say which work, so those layers are the
working ones listed in satlists.json ([catalogue number, name to show], as CelesTrak listed and named them in
November 2026), plus, with ``more``, any launched since: named like this with a higher number than the listed
ones. When one retires, move its number from its layer's list to ``retired`` there ({layer: [numbers]}): off the
map, and the rule for newer ones still knows it's been seen.

``rest``: everything else in the catalogue of that kind (Space-Track's satellite catalogue says which: a satellite,
a rocket body, debris), whoever owns it: each object with its owner's flag. Satellites Overhead only (``overhead``),
and only the ones that come near home: there are some 19,000 of them. ``active``: only the satellites still
in use (GCAT's active list, hub/gcat.py, and anything launched in the last few months, which it may not have yet)."""

import json
import os


def lists() -> dict:
    """satlists.json: {layer: [[catalogue number, name], ...], "retired": {layer: [catalogue number, ...]}}."""
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "satlists.json"), encoding="utf-8") as f:
        return json.load(f)


LAYERS = {
    "starlink": {"names": "STARLINK", "label": "Starlink", "flag": "us", "orbit": "leo", "alt_km": 550, "mesh": True,
                 "colour": "#9fb7ff", "note": "SpaceX, ~10,000 satellites with laser links between them"},
    "kuiper": {"names": "KUIPER", "label": "Amazon Leo", "flag": "us", "orbit": "leo", "alt_km": 630, "mesh": True,
               "colour": "#ffb347", "note": "Amazon's network (was Project Kuiper)"},
    "lightspeed": {"names": "LIGHTSPEED", "label": "Telesat Lightspeed", "flag": "ca", "orbit": "leo", "alt_km": 1015,
                   "mesh": True, "colour": "#ff5d73", "note": "Canada's network: shows up as the first ones launch"},
    "qianfan": {"names": "QIANFAN", "label": "Qianfan", "flag": "cn", "orbit": "leo", "alt_km": 1060, "mesh": False,
                "colour": "#ff6a4d", "note": "China's Spacesail (Thousand Sails) network"},
    "oneweb": {"names": "ONEWEB", "label": "OneWeb", "flag": "gb", "orbit": "leo", "alt_km": 1200, "mesh": False,
               "colour": "#7fe0d0", "note": "Eutelsat OneWeb, 1,200 km up"},
    "iridium": {"names": "IRIDIUM", "match": r"IRIDIUM 1\d\d$", "label": "Iridium", "flag": "us", "orbit": "leo", "alt_km": 780, "mesh": True,
                "colour": "#d9a6ff", "note": "66 satellites in six polar planes, linked by radio cross-links"},
    "gps": {"more": r"NAVSTAR (\d+) ", "label": "GPS", "flag": "us", "orbit": "meo", "alt_km": 20200, "mesh": False,
            "colour": "#7dff8a", "note": "the US navigation satellites, 20,200 km up"},
    "galileo": {"more": r"GALILEO (\d+) ", "label": "Galileo", "flag": "eu", "orbit": "meo", "alt_km": 23222, "mesh": False,
                "colour": "#5fa8ff", "note": "Europe's navigation satellites"},
    "glonass": {"more": r"COSMOS (\d+) ?\(GLONASS\)", "label": "GLONASS", "flag": "ru", "orbit": "meo", "alt_km": 19130, "mesh": False,
                "colour": "#ff8c8c", "note": "Russia's navigation satellites"},
    "beidou": {"label": "BeiDou", "flag": "cn", "orbit": "meo", "alt_km": 21528, "mesh": False,
               "colour": "#ffd75a", "note": "China's navigation satellites"},
    "goes": {"more": r"GOES (\d+)$", "label": "GOES", "flag": "us", "orbit": "geo", "alt_km": 35786, "mesh": False,
             "colour": "#ffe680", "note": "NOAA's weather satellites, parked over the Americas"},
    "others": {"rest": "PAYLOAD", "active": True, "overhead": True, "label": "Other satellites", "flag": "",
               "orbit": "leo", "alt_km": 800, "mesh": False, "colour": "#e8e8f0",
               "note": "every other working satellite, each with its owner's flag (the dead ones left out)"},
    "rockets": {"rest": "ROCKET BODY", "overhead": True, "label": "Rocket bodies", "flag": "", "orbit": "leo",
                "alt_km": 800, "mesh": False, "colour": "#ffa040", "note": "spent upper stages still in orbit"},
    "debris": {"rest": "DEBRIS", "overhead": True, "label": "Debris", "flag": "", "orbit": "leo", "alt_km": 800,
               "mesh": False, "colour": "#ff5a5a", "note": "tracked fragments of break-ups and collisions"},
}
REST = [k for k, L in LAYERS.items() if L.get("rest")]
STEP = {"leo": 30, "meo": 120, "geo": 600}          # s between worked-out positions (the display interpolates)
