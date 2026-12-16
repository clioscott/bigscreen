"""The status bar's Rooms widget, shared by the hub and the display: its pixel icons, how a room gets a label and an
icon when none is set, and the check of its room list.

Icons are 1-px art, at most 7 rows and 9 columns, drawn in the bar's dim colour before a room's temperature; ``#`` is
lit. Colour icons (``COLOUR_ICONS``) are up to the bar's full height, in their own palette. The control panel's icon
picker draws both from these rows.

A widget's ``rooms``: ``[{"id": "climate.office_thermostat", "label": "OFFICE", "icon": "desk"}, ...]``, in the
order they show. ``outline``: "#rrggbb" draws a 1-px outline of that colour round the room's temperature. A missing label or icon is worked out from the room's name; an empty one means none. No list: every
room Home Assistant reports, labelled and given icons from their names; an empty list: no rooms."""

from __future__ import annotations

import re

ROOM_ICONS = {
    "bed": ("#........",
            "##.......",
            "#########",
            "#.......#",
            "#########",
            "#.......#"),
    "sofa": (".#######.",
             ".#.....#.",
             "##.....##",
             "#########",
             "#.......#"),
    "kitchen": ("...###...",
                ".#######.",
                "##.....##",
                ".#.....#.",
                ".#######."),
    "desk": ("#########",
             "#.......#",
             "#.......#",
             "#########",
             "....#....",
             "..#####.."),
    "tv": ("..#...#..",
           "...#.#...",
           "#########",
           "#.......#",
           "#.......#",
           "#########"),
    "bath": ("#........",
             "#........",
             "#########",
             "#.......#",
             ".#######.",
             ".#.....#."),
    "house": ("....#....",
              "...#.#...",
              "..#...#..",
              ".#######.",
              ".#.....#.",
              ".#..#..#.",
              ".#######."),
    "door": ("######",
             "#....#",
             "#....#",
             "#..#.#",
             "#....#",
             "#....#",
             "######"),
    "car": ("..#####..",
            ".#.....#.",
            "#########",
            "#########",
            ".#.....#."),
    "thermometer": ("..#..",
                    ".#.#.",
                    ".#.#.",
                    ".###.",
                    "#####",
                    "#####",
                    ".###."),
}

# Colour icons: rows of palette letters ("." clear), at most 14 rows (the bar's height) and 16 columns, drawn in
# their own colours rather than the widget's icon colour.
COLOUR_ICONS = {
    # the townhouse from photos of it: brown lap siding upstairs, the upper floor over a recessed porch with its
    # light and white door, the next unit stepped back with a lower roof, white-framed windows, stone below, hedges
    "townhouse": {
        "rows": ("RRRRRRRRRRR.....",
                 "BBBBBBBBBB......",
                 "bbWWWWWbbbRRRRRR",
                 "BBWGGGWBBBBBBBBB",
                 "bbWWWWWbbbbWWWWb",
                 "BBBBBBBBBBBWGGWB",
                 "bbbbbbbbbbbWWWWb",
                 "RRRRRRDDLDbbbbbb",
                 "SsSSsSDWWDSsSSsS",
                 "sSSsSSDWGDSWWWWS",
                 "SSsSsSDWWDsWGGWs",
                 "SsSSSsDWWDSWWWWS",
                 "HHHHSsDWWDSsHHHH",
                 "HHHHHHDDDDHHHHHH"),
        "palette": {"R": "#463e3a", "B": "#967350", "b": "#694e34", "S": "#afa08c", "s": "#736458",
                    "W": "#ebebeb", "G": "#465f78", "D": "#281e18", "L": "#ffd278", "H": "#3c7832"},
    },
}
ICON_NAMES = (*ROOM_ICONS, *COLOUR_ICONS)

# words in a room's name -> the icon it gets when none is picked
ICON_WORDS = (
    (("bed", "bedroom", "nursery", "guest"), "bed"),
    (("living", "lounge", "family", "den"), "sofa"),
    (("kitchen", "dining"), "kitchen"),
    (("office", "study", "desk"), "desk"),
    (("tv", "media", "theatre", "theater", "rec"), "tv"),
    (("bath", "bathroom", "ensuite", "washroom", "laundry"), "bath"),
    (("hall", "hallway", "entry", "foyer", "mudroom"), "door"),
    (("garage", "carport"), "car"),
    (("basement", "attic", "upstairs", "downstairs", "main", "house", "home"), "house"),
)

ENTITY = re.compile(r"(climate|sensor)\.[a-z0-9_]{1,80}")
LABEL_MAX = 8
MAX_ROOMS = 24
_SKIP = {"thermostat", "thermostats", "t/s", "ts", "climate", "temperature", "temp", "sensor", "room", "the",
         "neviweb130", "neviweb", "sinope"}


def _words(name):
    return [w for w in re.split(r"[\s_]+", (name or "").lower()) if w]


def auto_label(name, entity=""):
    """A short label from a room's name: its first real word (``Office thermostat`` -> OFFICE, ``Kid's bedroom`` ->
    KID), skipping floor codes like 2F and words like thermostat."""
    for src in (name, entity.split(".", 1)[-1]):
        for w in _words(src):
            w = re.sub(r"['’]s$", "", w).strip("'’.,-")
            if w and w not in _SKIP and not re.fullmatch(r"\d+f|\d+(st|nd|rd|th)?|floor", w):
                return w.upper()[:LABEL_MAX]
    return ""


def auto_icon(name, entity=""):
    """The icon a room's name suggests (``bed`` for a bedroom), or ""."""
    words = set(_words(name)) | set(_words(entity.split(".", 1)[-1]))
    for keys, icon in ICON_WORDS:
        if words & set(keys):
            return icon
    return ""


def problems(rooms) -> list[str]:
    """What's wrong with a Rooms widget's ``rooms`` list (empty when it's fine)."""
    if rooms is None:
        return []
    if not isinstance(rooms, list):
        return ["status bar Rooms: rooms must be a list"]
    out, seen = [], set()
    if len(rooms) > MAX_ROOMS:
        out.append(f"status bar Rooms: {MAX_ROOMS} rooms at most")
    for i, r in enumerate(rooms):
        if not isinstance(r, dict) or not isinstance(r.get("id"), str) or not ENTITY.fullmatch(r["id"]):
            out.append(f"status bar Rooms: room {i + 1} needs a Home Assistant climate or sensor entity id")
            continue
        if r["id"] in seen:
            out.append(f"status bar Rooms: {r['id']} is listed twice")
        seen.add(r["id"])
        if not isinstance(r.get("label", ""), str) or len(r.get("label", "")) > LABEL_MAX:
            out.append(f"status bar Rooms: {r['id']} label must be text, {LABEL_MAX} characters at most")
        if r.get("icon", "") not in ("", *ICON_NAMES):
            out.append(f"status bar Rooms: {r['id']} has an unknown icon {r.get('icon')!r}")
        o = r.get("outline", "")
        if not (o == "" or (isinstance(o, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", o))):
            out.append(f"status bar Rooms: {r['id']} outline must be a colour like #ff8800, or empty")
    return out
