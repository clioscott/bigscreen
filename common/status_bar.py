"""The status bar's settings, shared by the hub (validation, the control panel's defaults) and the display.

The bar is the strip between the clock and the date. It shows a row of widgets, like a PC taskbar: ``taskbar``
widgets line up from the left, ``tray`` widgets from the right, with a thin line between neighbours. List order is
priority: when the bar is full the widgets lower down switch to their compact form first, then take turns in one
shared slot, and any that still don't fit are left out. A widget with nothing to show takes no room. When nothing
at all shows, the ``idle`` look does: a message, stars and a pixel cat, or nothing.

``modules.status_bar``::

    {"widgets": [{"type": "next_meeting", "place": "taskbar", "on": true, "rules": {...}},
                 {"type": "pickup", "place": "tray", "on": true}],
     "idle": {"look": "message", "text": "System Online"},       # look: message | stars | blank
     "style": {"font": "", "small_font": "tom-thumb.bdf", "text": "#ebebeb", ...},   # STYLE_DEFAULTS
     "pickup_schedule": {"2027-02-03": ["RECYCLE", "GREEN"], ...}}

A widget can also have ``font`` / ``small_font`` (instead of the bar's) and ``colors`` ({key: "#rrggbb"}, the keys
in its type's ``colors``). Fonts are paths under assets/fonts; the control panel offers approved Latin fonts that
fit the 14-px strip. ``gap_after`` (0-8 px each side) and ``line_after`` (true/false) set the space and the line
between a widget and its right-hand neighbour; unset, the bar's ``gap`` and ``separators`` apply. ``pad_left`` /
``pad_right`` / ``nudge_x`` / ``nudge_y`` (BOX) pad and move a widget, and ``spacing`` ({key: px}, SPACING) sets
the gaps inside it and (keys ending ``_y``, NUDGES) moves each of its parts up or down. The bar's ``style`` has
``edge_left`` / ``edge_right`` (margins), ``line_inset``, and nudges for the clock, kanji and date beside the bar
and the idle message (``clock_x``, ``clock_y``, ... ``idle_y``). Rooms has its room list in ``rooms`` (common/rooms.py has the shape).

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
from common import meeting_kinds, meetings, rooms

PROCESS_PREFIXES = meetings.PROCESS_PREFIXES      # gear, →phone, phone→, calendar+phone

# type -> name, what it shows, and its options: {key: {"label", "default", "choices": [[value, label], ...]}}
WIDGET_TYPES = {
    "next_meeting": {"name": "Next meeting",
                     "about": "What kind of event (text, icon or both), weekday and start time (and a T-2:15 countdown and the event's name if you like); NOW while it's on. "
                              "When it starts it grows across the whole bar and flashes, then shrinks back. Its rules say which events "
                              "count; its labels say how each kind looks.",
                     "rules": True, "kinds": True, "options": {}},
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
    "rooms": {"name": "Rooms",
              "about": "Indoor temperatures from Home Assistant's thermostats, each with a label and an icon, and a "
                       "flame while a room is heating. One room at a time in turn, all of them side by side, or "
                       "the first four in a grid by the townhouse (upstairs on top), each with a gauge of its "
                       "heater's output while it's heating.",
              "rooms": True,
              "options": {"show": {"label": "Show", "default": "cycle",
                                   "choices": [["cycle", "One room at a time"], ["all", "All side by side"],
                                               ["grid", "Four in a grid"]]},
                          "decimals": {"label": "Temperature", "default": "one",
                                       "choices": [["one", "21.5°"], ["none", "22°"]]},
                          "heating": {"label": "Heating", "default": "flame",
                                      "choices": [["flame", "A flame while heating (a gauge in the grid)"], ["off", "Not shown"]]}}},
    "calendar": {"name": "In progress", "fills": True,
                 "about": "What's on now, with its title: events (blue) and Focus Time (grey), taking turns every "
                          "15 s. Fills the room the other widgets leave.",
                 "options": {}},
}

# Colours each widget type lets you change: key -> [label, default]
for _t, _c in {
    "next_meeting": {"now": ["NOW", "#e62828"],
                     "alert_border": ["Start alert outline and flash", "#dc1e1e"],
                     "alert_fill": ["Start alert background", "#5a0000"], "alert_time": ["Start alert time", "#ffbebe"],
                     "countdown": ["Countdown (T-2:15)", "#b4b4b4"], "title": ["Event name", "#c8c8c8"]},
    "weather": {"detail": ["Rain / sky line", "#82beff"]},
    "sun": {"sunset": ["Sunset icon", "#ff9600"], "sunrise": ["Sunrise icon", "#ffc428"]},
    "clock": {},
    "market": {"open": ["Open", "#005a28"], "closed": ["Closed", "#461414"]},
    "pickup": {"garbage": ["Garbage label", "#462d19"], "recycle": ["Recycle label", "#002850"],
               "green": ["Green bin label", "#004623"], "garbage_icon": ["Garbage icon", "#9a9ea3"],
               "recycle_icon": ["Blue Box icon", "#2878f0"], "green_icon": ["Green Cart icon", "#28b450"]},
    "alert_icons": {"off": ["Quiet icons (Always)", "#2d2d2d"]},
    "health": {"ok": ["OK", "#00aa3c"]},
    "rooms": {"heating": ["Heating flame", "#ff7a1a"], "label": ["Room label", "#787878"],
              "icon": ["Room icon", "#9a9ea3"]},
    "calendar": {"event": ["Event", "#000064"], "focus": ["Focus Time", "#323232"]},
}.items():
    WIDGET_TYPES[_t]["colors"] = _c

# The bar's look. font "": the wall's bottom-bar font (config fonts.bottom_bar, 5x7)
STYLE_DEFAULTS = {"font": "", "small_font": "tom-thumb.bdf", "text": "#ebebeb", "dim": "#787878",
                  "separator": "#2d2d2d", "background": "#000000", "separators": True, "gap": 3,
                  "dwell_s": 6.0, "slide_s": 0.5, "edge_left": 0, "edge_right": 0, "line_inset": 2,
                  "clock_x": 0, "clock_y": 0, "kanji_x": 0, "kanji_y": 0, "date_x": 0, "date_y": 0, "idle_y": 0}
STYLE_COLOURS = ("text", "dim", "separator", "background")
STYLE_NUMBERS = {"gap": (0, 8), "dwell_s": (2.0, 60.0), "slide_s": (0.0, 2.0),
                 "edge_left": (0, 40), "edge_right": (0, 40), "line_inset": (0, 6),
                 # nudges (px; x: right, y: down) for the clock, the weekday kanji and the date either side of the
                 # bar, and the idle message
                 # (y: ±3 keeps the digits inside the strip; anything pushed past its edges is cut off)
                 "clock_x": (-8, 8), "clock_y": (-3, 3), "kanji_x": (-8, 8), "kanji_y": (-3, 3),
                 "date_x": (-8, 8), "date_y": (-3, 3), "idle_y": (-4, 4)}

# A widget's box: ``pad_left`` / ``pad_right`` (extra room either side, inside its neighbours' gaps) and ``nudge_x``
# / ``nudge_y`` (moves what it draws, clipped to its box). All 0 when unset.
BOX = {"pad_left": (0, 20, "Padding left"), "pad_right": (0, 20, "Padding right"),
       "nudge_x": (-8, 8, "Nudge right"), "nudge_y": (-4, 4, "Nudge down")}

# The gaps inside each widget, in ``spacing``: {key: (default, min, max, label)}. The defaults are how the bar has
# always been drawn. Keys ending in "_extra" add to a gap that is a space in the font (negative: tighter).
SPACING = {
    "next_meeting": {"icon_text": (2, 0, 12, "Icon → label"), "chip_pad": (3, 0, 8, "Chip padding"),
                     "label_gap": (3, 0, 12, "Label → time"), "day_time_extra": (0, -4, 8, "Weekday → time (extra)"),
                     "time_countdown": (3, 0, 12, "Time → countdown"),
                     "alert_pad": (2, 0, 12, "Start alert: edge → label"),
                     "alert_label": (4, 0, 12, "Start alert: label → STARTS IN"),
                     "alert_value": (3, 0, 12, "Start alert: STARTS IN → countdown")},
    "pickup": {"lead": (3, 0, 12, "TMRW → bins"), "bin_gap": (2, 0, 12, "Bin → bin"),
               "chip_pad": (2, 0, 8, "Label padding"), "chip_gap": (2, 0, 12, "Label → label")},
    "calendar": {"chip_pad": (3, 0, 12, "Text padding")},
    "weather": {"icon_gap": (3, 0, 12, "Icon → temperature"), "deg_gap": (0, 0, 8, "Digits → °"),
                "detail_gap": (4, 0, 12, "Temperature → details")},
    "sun": {"icon_gap": (3, 0, 12, "Icon → RISE/SET"), "label_time_extra": (0, -4, 8, "RISE/SET → time (extra)")},
    "clock": {"label_time_extra": (0, -4, 8, "City → time (extra)")},
    "market": {"chip_pad": (2, 0, 8, "Chip padding"), "chip_gap": (3, 0, 12, "Chip → text")},
    "alert_icons": {"icon_gap": (3, 0, 12, "Icon → icon")},
    "health": {"dot_gap": (4, 0, 12, "Dot → text"), "item_gap": (4, 0, 12, "Problem → problem")},
    "rooms": {"icon_gap": (2, 0, 12, "Icon → label/temperature"), "label_gap": (2, 0, 12, "Label → temperature"),
              "deg_gap": (1, 0, 8, "Digits → °"), "flame_gap": (2, 0, 12, "° → flame"),
              "room_gap": (4, 0, 16, "Room → room"), "grid_icon_gap": (2, 0, 12, "Grid: townhouse → rooms"),
              "grid_gauge_gap": (2, 0, 8, "Grid: gauge → digits"), "grid_col_gap": (3, 0, 16, "Grid: column → column")},
}

# Moving each part of a widget up or down (px, down positive; keys end in "_y"), in ``spacing`` beside the gaps.
# Parts stay inside the widget's box. 0: where the bar centres it on the clock's digits.
NUDGE = (-4, 4)
NUDGES = {
    "next_meeting": {"chip_y": "Label (chip, icon and text)", "icon_y": "Label icon", "label_y": "Label text",
                     "day_y": "Weekday", "time_y": "Time / NOW", "countdown_y": "Countdown", "title_y": "Event name", "alert_label_y": "Start alert: label",
                     "alert_text_y": "Start alert: STARTS IN and times"},
    "pickup": {"bins_y": "Bin icons", "labels_y": "Labels", "tmrw_y": "TMRW"},
    "calendar": {"chip_y": "Box", "text_y": "Text"},
    "weather": {"icon_y": "Icon", "temp_y": "Temperature", "deg_y": "°", "detail_y": "Detail lines"},
    "sun": {"icon_y": "Icon", "label_y": "RISE/SET", "time_y": "Time"},
    "clock": {"label_y": "City", "time_y": "Time"},
    "market": {"chip_y": "OPEN/CLOSED chip", "text_y": "Text"},
    "alert_icons": {"icons_y": "Icons"},
    "health": {"dot_y": "Dot", "text_y": "Text"},
    "rooms": {"icon_y": "Room icon", "label_y": "Label", "temp_y": "Temperature", "deg_y": "°", "flame_y": "Flame",
              "grid_icon_y": "Grid: townhouse", "grid_text_y": "Grid: temperatures"},
}
for _t, _parts in NUDGES.items():
    for _k, _label in _parts.items():
        SPACING[_t][_k] = (0, NUDGE[0], NUDGE[1], _label)


def _int(v, lo, hi):
    return v if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi else None


def box(spec) -> dict:
    """A widget's padding and nudges (0 when unset or bad)."""
    spec = spec if isinstance(spec, dict) else {}
    return {k: _int(spec.get(k), lo, hi) or 0 for k, (lo, hi, _l) in BOX.items()}


def spacing(spec) -> dict:
    """A widget's inner gaps: its type's defaults with its own ``spacing`` over them."""
    spec = spec if isinstance(spec, dict) else {}
    own = spec.get("spacing") if isinstance(spec.get("spacing"), dict) else {}
    out = {}
    for k, (d, lo, hi, _l) in SPACING.get(spec.get("type"), {}).items():
        v = _int(own.get(k), lo, hi)
        out[k] = d if v is None else v
    return out
_HEX = re.compile(r"#[0-9a-fA-F]{6}")
_FONT = re.compile(r"[\w.+-]+(/[\w.+-]+)*\.bdf")


def hex_rgb(v, default=None):
    """'#rrggbb' -> (r, g, b); anything else: ``default``."""
    if isinstance(v, str) and _HEX.fullmatch(v):
        return tuple(int(v[i:i + 2], 16) for i in (1, 3, 5))
    return default


def font_ok(v) -> bool:
    return v == "" or (isinstance(v, str) and ".." not in v and bool(_FONT.fullmatch(v)))


def style(section) -> dict:
    """The bar's look with the defaults filled in (bad values take the default)."""
    raw = (section or {}).get("style") if isinstance(section, dict) else None
    raw = raw if isinstance(raw, dict) else {}
    out = dict(STYLE_DEFAULTS)
    for k in ("font", "small_font"):
        if font_ok(raw.get(k)):
            out[k] = raw[k]
    for k in STYLE_COLOURS:
        if hex_rgb(raw.get(k)):
            out[k] = raw[k]
    if isinstance(raw.get("separators"), bool):
        out["separators"] = raw["separators"]
    for k, (lo, hi) in STYLE_NUMBERS.items():
        v = raw.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out[k] = type(STYLE_DEFAULTS[k])(min(hi, max(lo, v)))
    return out


def colours(spec) -> dict:
    """A widget's colours as (r, g, b): its type's defaults with the widget's own ``colors`` over them."""
    t = WIDGET_TYPES.get((spec or {}).get("type"), {})
    own = (spec or {}).get("colors") if isinstance((spec or {}).get("colors"), dict) else {}
    return {k: hex_rgb(own.get(k), hex_rgb(d)) for k, (_label, d) in t.get("colors", {}).items()}


DEFAULT_WIDGETS = [                    # list order is priority: alerts and problems before the nice-to-haves
    {"type": "next_meeting", "place": "taskbar", "on": True},
    {"type": "alert_icons", "place": "tray", "on": True, "show": "active"},
    {"type": "health", "place": "tray", "on": True, "show": "problems"},
    {"type": "weather", "place": "taskbar", "on": True, "text": "detail"},
    {"type": "pickup", "place": "tray", "on": True, "style": "labels", "evening": "on"},
    {"type": "sun", "place": "taskbar", "on": True},
    {"type": "clock", "place": "tray", "on": True, "zone": "tokyo"},
    {"type": "market", "place": "taskbar", "on": False, "weekends": "hide"},
    {"type": "rooms", "place": "tray", "on": False, "show": "cycle", "decimals": "one", "heating": "flame"},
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
            "pickup_schedule": copy.deepcopy(DEFAULT_PICKUP_SCHEDULE), "style": dict(STYLE_DEFAULTS)}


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
    out["style"] = style(sb)
    return out


GAP_AFTER = (0, 8)


def after(spec: dict, look: dict) -> tuple[int, bool]:
    """(space each side, line?) between a widget and its right-hand neighbour: the widget's ``gap_after`` /
    ``line_after``, or the bar's ``gap`` / ``separators`` when they're unset (None or missing)."""
    g = spec.get("gap_after") if isinstance(spec, dict) else None
    line = spec.get("line_after") if isinstance(spec, dict) else None
    gap = g if isinstance(g, int) and not isinstance(g, bool) and GAP_AFTER[0] <= g <= GAP_AFTER[1] else look["gap"]
    return gap, (line if isinstance(line, bool) else bool(look["separators"]))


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
                if w["type"] == "next_meeting":
                    out += meetings.problems(w.get("rules"))
                    out += meeting_kinds.problems(w.get("kinds"))
                if w["type"] == "rooms":
                    out += rooms.problems(w.get("rooms"))
                name = WIDGET_TYPES[w["type"]]["name"]
                for k in ("font", "small_font"):
                    if k in w and not font_ok(w[k]):
                        out.append(f"status bar {name}: {k.replace('_', ' ')} must be a .bdf path under assets/fonts")
                g = w.get("gap_after")
                if g is not None and (isinstance(g, bool) or not isinstance(g, int) or not GAP_AFTER[0] <= g <= GAP_AFTER[1]):
                    out.append(f"status bar {name}: space after must be a whole number from {GAP_AFTER[0]} to {GAP_AFTER[1]}, or empty")
                if w.get("line_after") is not None and not isinstance(w["line_after"], bool):
                    out.append(f"status bar {name}: line after must be true, false or empty")
                for k, (lo, hi, label) in BOX.items():
                    if w.get(k) is not None and _int(w[k], lo, hi) is None:
                        out.append(f"status bar {name}: {label.lower()} must be a whole number from {lo} to {hi}")
                sp = w.get("spacing")
                if sp is not None:
                    if not isinstance(sp, dict):
                        out.append(f"status bar {name}: spacing must be an object")
                    else:
                        for k, v in sp.items():
                            s = SPACING.get(w["type"], {}).get(k)
                            if s is None:
                                out.append(f"status bar {name}: unknown spacing {k!r}")
                            elif _int(v, s[1], s[2]) is None:
                                out.append(f"status bar {name}: {s[3]} must be a whole number from {s[1]} to {s[2]}")
                cols = w.get("colors")
                if cols is not None:
                    if not isinstance(cols, dict):
                        out.append(f"status bar {name}: colors must be an object")
                    else:
                        for k, v in cols.items():
                            if w["type"] == "next_meeting" and k in meeting_kinds.OLD_COLOUR_KEYS.values():
                                if not hex_rgb(v):          # chip colours from before kinds (kinds() reads them)
                                    out.append(f"status bar {name}: colour {k} must be like #ff8800")
                            elif k not in WIDGET_TYPES[w["type"]]["colors"]:
                                out.append(f"status bar {name}: unknown colour {k!r}")
                            elif not hex_rgb(v):
                                out.append(f"status bar {name}: colour {k} must be like #ff8800")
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
    st = section.get("style")
    if st is not None:
        if not isinstance(st, dict):
            out.append("status bar style must be an object")
        else:
            for k, v in st.items():
                if k not in STYLE_DEFAULTS:
                    out.append(f"status bar style: unknown setting {k!r}")
                elif k in ("font", "small_font") and not font_ok(v):
                    out.append(f"status bar style: {k.replace('_', ' ')} must be a .bdf path under assets/fonts")
                elif k in STYLE_COLOURS and not hex_rgb(v):
                    out.append(f"status bar style: {k} must be a colour like #ff8800")
                elif k == "separators" and not isinstance(v, bool):
                    out.append("status bar style: separators must be true or false")
                elif k in STYLE_NUMBERS and not (isinstance(v, (int, float)) and not isinstance(v, bool)
                                                 and STYLE_NUMBERS[k][0] <= v <= STYLE_NUMBERS[k][1]):
                    out.append(f"status bar style: {k} must be from {STYLE_NUMBERS[k][0]:g} to {STYLE_NUMBERS[k][1]:g}")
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
