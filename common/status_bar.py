"""The status bar's settings, shared by the hub (validation, the control panel's defaults) and the display.

The bar is the strip between the clock and the date. It shows a row of widgets, like a PC taskbar: ``taskbar``
widgets line up from the left, ``tray`` widgets from the right, in list order. A widget with nothing to show (no event on, no pickup today) takes
no room. The calendar widget fills the room the others leave while an event is on; otherwise the ``idle`` message
shows there. A widget that doesn't fit is left out.

``modules.status_bar``::

    {"widgets": [{"type": "pickup", "place": "taskbar", "on": true},
                 {"type": "calendar", "place": "taskbar", "on": true}],
     "idle": {"text": "System Online"},
     "pickup_schedule": {"2027-02-03": ["RECYCLE", "GREEN"], ...}}

Everything is optional: a missing key takes the default here, so the old section (``default_message`` only) draws
the bar as it was. With no section at all the idle text is "System Online" (it was "Ready").
"""

from __future__ import annotations

import copy
import re
from datetime import date

PLACES = ("taskbar", "tray")
BINS = ("GARBAGE", "RECYCLE", "GREEN")

# type -> name, what it shows, its options and their defaults
WIDGET_TYPES = {
    "calendar": {"name": "Calendar now", "fills": True,
                 "about": "Flashes when an event starts (10 s before to 2 min after), then shows what's on now: "
                          "events and Focus Time, taking turns. Fills the room the other widgets leave.",
                 "options": {}},
    "pickup": {"name": "Garbage day",
               "about": "Garbage, recycling and green bin labels on pickup day, from the schedule below.",
               "options": {}},
}

DEFAULT_WIDGETS = [
    {"type": "pickup", "place": "taskbar", "on": True},
    {"type": "calendar", "place": "taskbar", "on": True},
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


def defaults() -> dict:
    """The whole section as the display draws it when the config has none (what the control panel starts from)."""
    return {"widgets": copy.deepcopy(DEFAULT_WIDGETS), "idle": {"text": DEFAULT_IDLE_TEXT},
            "pickup_schedule": copy.deepcopy(DEFAULT_PICKUP_SCHEDULE)}


def settings(section: dict | None) -> dict:
    """``modules.status_bar`` with the defaults filled in. The old ``default_message`` is the idle text."""
    sb = section if isinstance(section, dict) else {}
    out = defaults()
    if isinstance(sb.get("widgets"), list):
        out["widgets"] = []
        for w in sb["widgets"]:
            if isinstance(w, dict) and w.get("type") in WIDGET_TYPES:
                opts = WIDGET_TYPES[w["type"]]["options"]
                out["widgets"].append({"place": "taskbar", "on": True, **copy.deepcopy(opts), **w})
    idle = sb.get("idle")
    if isinstance(idle, dict) and isinstance(idle.get("text"), str):
        out["idle"] = {"text": idle["text"]}
    elif isinstance(sb.get("default_message"), str):
        out["idle"] = {"text": sb["default_message"]}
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
    idle = section.get("idle")
    if idle is not None and not (isinstance(idle, dict) and isinstance(idle.get("text", ""), str)
                                 and len(idle.get("text", "")) <= 80):
        out.append("status bar idle text must be text, 80 characters at most")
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
