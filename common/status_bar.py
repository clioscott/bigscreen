"""The status bar's settings, shared by the hub (validation, the control panel's defaults) and the display.

The bar is the strip between the clock and the date. It shows a row of widgets, like a PC taskbar: ``taskbar``
widgets line up from the left, ``tray`` widgets from the right, with a thin line between neighbours. List order is
priority: when the bar is full the widgets lower down switch to their compact form first, then take turns in one
shared slot, and any that still don't fit are left out. A widget with nothing to show takes no room. When nothing
at all shows, the ``idle`` look does: a message, stars and a pixel cat, or nothing.

``modules.status_bar``::

    {"widgets": [{"type": "next_meeting", "place": "taskbar", "on": true, "show": "all"},
                 {"type": "pickup", "place": "tray", "on": true}],
     "idle": {"look": "message", "text": "System Online"},       # look: message | stars | blank
     "pickup_schedule": {"2027-02-03": ["RECYCLE", "GREEN"], ...}}

Everything is optional: a missing key takes the default here (the old section, ``default_message`` only, keeps its
message as the idle text).
"""

from __future__ import annotations

import copy
import re
from datetime import date

PLACES = ("taskbar", "tray")
BINS = ("GARBAGE", "RECYCLE", "GREEN")

# Calendar entries the Next meeting widget passes over: title prefixes (compared without emoji variation selectors)
PROCESS_PREFIXES = ("\u2699", "\u2192\u260e", "\u260e\u2192", "\U0001f4c5\u260e")   # gear, →phone, phone→, calendar+phone

# type -> name, what it shows, and its options: {key: {"label", "default", "choices": [[value, label], ...]}}
WIDGET_TYPES = {
    "next_meeting": {"name": "Next meeting",
                     "about": "Call type (or Meeting), weekday and start time; NOW while it's on. When it starts "
                              "(10 s before to 2 min after) it flashes and grows into the free space. Skips process, "
                              "prep, follow-up and scheduling blocks, Focus Time, working location, free and "
                              "declined events.",
                     "options": {"show": {"label": "Show", "default": "all",
                                          "choices": [["all", "Calls and meetings"], ["calls", "Calls only"]]}}},
    "weather": {"name": "Weather",
                "about": "An animated icon (sun, cloud, rain, snow, moon), the temperature and two small lines: "
                         "rain or snow on the way (or the sky now) and today's high and low.",
                "options": {"text": {"label": "Text", "default": "detail",
                                     "choices": [["detail", "Icon, temperature and text"], ["temp", "Icon and temperature"]]}}},
    "sun": {"name": "Sunset / sunrise", "about": "Whichever comes next, with its time.", "options": {}},
    "clock": {"name": "Second clock", "about": "The time somewhere else (Tokyo unless you pick another city).",
              "options": {"zone": {"label": "City", "default": "tokyo",
                                   "choices": [["tokyo", "Tokyo"], ["london", "London"], ["new_york", "New York"],
                                               ["toronto", "Toronto"], ["sydney", "Sydney"]]}}},
    "market": {"name": "Market clock",
               "about": "Whether the stock market is open (9:30 to 16:00 New York time, weekdays; holidays not "
                        "known) and how long to the bell or the open.",
               "options": {"weekends": {"label": "Weekends", "default": "hide",
                                        "choices": [["hide", "Hidden at weekends"], ["show", "Shown at weekends"]]}}},
    "pickup": {"name": "Garbage day",
               "about": "Garbage, recycling and green bin labels on pickup day (and from 5 pm the evening before, "
                        "with TMRW), from the schedule below.",
               "options": {"style": {"label": "Look", "default": "labels",
                                     "choices": [["labels", "Labels"], ["icons", "Bin icons"]]},
                           "evening": {"label": "Evening before", "default": "on",
                                       "choices": [["on", "From 5 pm the evening before"], ["off", "Pickup day only"]]}}},
    "alert_icons": {"name": "Alert icons",
                    "about": "A small icon for each alert screen with something live: weather alert, Alert Ready, "
                             "earthquake, tsunami, wildfire, DriveBC.",
                    "options": {"show": {"label": "Show", "default": "active",
                                         "choices": [["active", "Only when active"], ["always", "Always (dim when quiet)"]]}}},
    "health": {"name": "System health",
               "about": "Only when something's wrong: no data from the hub for 10 minutes, the weather over 2 hours "
                        "old, the Pi short of power or running hot.",
               "options": {"show": {"label": "Show", "default": "problems",
                                    "choices": [["problems", "Only when something's wrong"], ["always", "Always (OK when fine)"]]}}},
    "calendar": {"name": "In progress", "fills": True,
                 "about": "What's on now, with its title: events (blue) and Focus Time (grey), taking turns every "
                          "15 s. Fills the room the other widgets leave.",
                 "options": {}},
}

DEFAULT_WIDGETS = [                    # list order is priority: alerts and problems before the nice-to-haves
    {"type": "next_meeting", "place": "taskbar", "on": True, "show": "all"},
    {"type": "alert_icons", "place": "tray", "on": True, "show": "active"},
    {"type": "health", "place": "tray", "on": True, "show": "problems"},
    {"type": "weather", "place": "taskbar", "on": True, "text": "detail"},
    {"type": "pickup", "place": "tray", "on": True, "style": "labels", "evening": "on"},
    {"type": "sun", "place": "taskbar", "on": True},
    {"type": "clock", "place": "tray", "on": True, "zone": "tokyo"},
    {"type": "market", "place": "taskbar", "on": False, "weekends": "hide"},
    {"type": "calendar", "place": "taskbar", "on": False},
]
DEFAULT_IDLE_TEXT = "System Online"

# Pickup days (date -> bins, left to right): every Wednesday unless the week has a holiday, then Thursday; garbage
# every other week. Moved from display/modules/status.py; the control panel edits the copy in the config.
DEFAULT_PICKUP_SCHEDULE = {
    "2026-01-01": ["GARBAGE", "RECYCLE", "GREEN"], "2026-01-07": ["RECYCLE", "GREEN"],
    "2026-01-14": ["GARBAGE", "RECYCLE", "GREEN"], "2026-01-21": ["RECYCLE", "GREEN"],
    "2026-01-28": ["GARBAGE", "RECYCLE", "GREEN"], "2026-02-04": ["RECYCLE", "GREEN"],
    "2026-02-11": ["GARBAGE", "RECYCLE", "GREEN"], "2026-02-19": ["RECYCLE", "GREEN"],
    "2026-02-25": ["GARBAGE", "RECYCLE", "GREEN"], "2026-03-04": ["RECYCLE", "GREEN"],
    "2026-03-11": ["GARBAGE", "RECYCLE", "GREEN"], "2026-03-18": ["RECYCLE", "GREEN"],
    "2026-03-25": ["GARBAGE", "RECYCLE", "GREEN"], "2026-04-01": ["RECYCLE", "GREEN"],
    "2026-04-09": ["GARBAGE", "RECYCLE", "GREEN"], "2026-04-15": ["RECYCLE", "GREEN"],
    "2026-04-22": ["GARBAGE", "RECYCLE", "GREEN"], "2026-04-29": ["RECYCLE", "GREEN"],
    "2026-05-06": ["GARBAGE", "RECYCLE", "GREEN"], "2026-05-13": ["RECYCLE", "GREEN"],
    "2026-05-21": ["GARBAGE", "RECYCLE", "GREEN"], "2026-05-27": ["RECYCLE", "GREEN"],
    "2026-06-03": ["GARBAGE", "RECYCLE", "GREEN"], "2026-06-10": ["RECYCLE", "GREEN"],
    "2026-06-17": ["GARBAGE", "RECYCLE", "GREEN"], "2026-06-24": ["RECYCLE", "GREEN"],
    "2026-07-02": ["GARBAGE", "RECYCLE", "GREEN"], "2026-07-08": ["RECYCLE", "GREEN"],
    "2026-07-15": ["GARBAGE", "RECYCLE", "GREEN"], "2026-07-22": ["RECYCLE", "GREEN"],
    "2026-07-29": ["GARBAGE", "RECYCLE", "GREEN"], "2026-08-06": ["RECYCLE", "GREEN"],
    "2026-08-12": ["GARBAGE", "RECYCLE", "GREEN"], "2026-08-19": ["RECYCLE", "GREEN"],
    "2026-08-26": ["GARBAGE", "RECYCLE", "GREEN"], "2026-09-02": ["RECYCLE", "GREEN"],
    "2026-09-10": ["GARBAGE", "RECYCLE", "GREEN"], "2026-09-16": ["RECYCLE", "GREEN"],
    "2026-09-23": ["GARBAGE", "RECYCLE", "GREEN"], "2026-10-01": ["RECYCLE", "GREEN"],
    "2026-10-07": ["GARBAGE", "RECYCLE", "GREEN"], "2026-10-15": ["RECYCLE", "GREEN"],
    "2026-10-21": ["GARBAGE", "RECYCLE", "GREEN"], "2026-10-28": ["RECYCLE", "GREEN"],
    "2026-11-04": ["GARBAGE", "RECYCLE", "GREEN"], "2026-11-12": ["RECYCLE", "GREEN"],
    "2026-11-18": ["GARBAGE", "RECYCLE", "GREEN"], "2026-11-25": ["RECYCLE", "GREEN"],
    "2026-12-02": ["GARBAGE", "RECYCLE", "GREEN"], "2026-12-09": ["RECYCLE", "GREEN"],
    "2026-12-16": ["GARBAGE", "RECYCLE", "GREEN"], "2026-12-23": ["RECYCLE", "GREEN"],
    "2026-12-30": ["GARBAGE", "RECYCLE", "GREEN"], "2027-01-06": ["RECYCLE", "GREEN"],
    "2027-01-13": ["GARBAGE", "RECYCLE", "GREEN"], "2027-01-20": ["RECYCLE", "GREEN"],
    "2027-01-27": ["GARBAGE", "RECYCLE", "GREEN"],
}


IDLE_LOOKS = ("message", "stars", "blank")


def defaults() -> dict:
    """The whole section as the display draws it when the config has none (what the control panel starts from)."""
    return {"widgets": copy.deepcopy(DEFAULT_WIDGETS), "idle": {"look": "message", "text": DEFAULT_IDLE_TEXT},
            "pickup_schedule": copy.deepcopy(DEFAULT_PICKUP_SCHEDULE)}


def settings(section: dict | None) -> dict:
    """``modules.status_bar`` with the defaults filled in. The old ``default_message`` is the idle text."""
    sb = section if isinstance(section, dict) else {}
    out = defaults()
    if isinstance(sb.get("widgets"), list):
        out["widgets"] = []
        for w in sb["widgets"]:
            if isinstance(w, dict) and w.get("type") in WIDGET_TYPES:
                opts = {k: o["default"] for k, o in WIDGET_TYPES[w["type"]]["options"].items()}
                out["widgets"].append({"place": "taskbar", "on": True, **opts, **w})
    idle = sb.get("idle")
    if isinstance(idle, dict):
        if isinstance(idle.get("text"), str):
            out["idle"]["text"] = idle["text"]
        if idle.get("look") in IDLE_LOOKS:
            out["idle"]["look"] = idle["look"]
    elif isinstance(sb.get("default_message"), str):
        out["idle"]["text"] = sb["default_message"]
    if isinstance(sb.get("pickup_schedule"), dict):
        out["pickup_schedule"] = {k: list(v) for k, v in sb["pickup_schedule"].items() if isinstance(v, list)}
    return out


_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def problems(section) -> list[str]:
    """What's wrong with a ``modules.status_bar`` section (empty when it's fine). Used by the hub's config check."""
    if section is None:
        return []
    if not isinstance(section, dict):
        return ["status bar settings must be an object"]
    out = []
    ws = section.get("widgets")
    if ws is not None:
        if not isinstance(ws, list):
            out.append("status bar widgets must be a list")
        else:
            seen = set()
            for i, w in enumerate(ws):
                if not isinstance(w, dict) or w.get("type") not in WIDGET_TYPES:
                    out.append(f"status bar widget {i + 1}: unknown type {w.get('type') if isinstance(w, dict) else w!r}")
                    continue
                if w["type"] in seen:
                    out.append(f"status bar: {WIDGET_TYPES[w['type']]['name']} is listed twice")
                seen.add(w["type"])
                if not isinstance(w.get("on", True), bool):
                    out.append(f"status bar {WIDGET_TYPES[w['type']]['name']}: on must be true or false")
                if w.get("place", "taskbar") not in PLACES:
                    out.append(f"status bar {WIDGET_TYPES[w['type']]['name']}: place must be taskbar or tray")
                for key, opt in WIDGET_TYPES[w["type"]]["options"].items():
                    if key in w and w[key] not in [c[0] for c in opt["choices"]]:
                        out.append(f"status bar {WIDGET_TYPES[w['type']]['name']}: {opt['label'].lower()} "
                                   f"must be one of {', '.join(str(c[0]) for c in opt['choices'])}")
    idle = section.get("idle")
    if idle is not None and not (isinstance(idle, dict) and isinstance(idle.get("text", ""), str)
                                 and len(idle.get("text", "")) <= 80):
        out.append("status bar idle text must be text, 80 characters at most")
    if isinstance(idle, dict) and idle.get("look", "message") not in IDLE_LOOKS:
        out.append(f"status bar idle look must be one of {', '.join(IDLE_LOOKS)}")
    sched = section.get("pickup_schedule")
    if sched is not None:
        if not isinstance(sched, dict):
            out.append("pickup schedule must be an object of date: bins")
        else:
            for d, bins in sched.items():
                try:
                    ok = bool(_DATE.fullmatch(d)) and date.fromisoformat(d) is not None
                except ValueError:
                    ok = False
                if not ok:
                    out.append(f"pickup schedule: {d!r} is not a YYYY-MM-DD date")
                elif not isinstance(bins, list) or not bins or any(b not in BINS for b in bins) \
                        or len(set(bins)) != len(bins):
                    out.append(f"pickup schedule {d}: bins must be some of {', '.join(BINS)}, each once")
    return out
