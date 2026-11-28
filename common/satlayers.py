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
map, and the rule for newer ones still knows it's been seen."""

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
}
STEP = {"leo": 30, "meo": 120, "geo": 600}          # s between worked-out positions (the display interpolates)
