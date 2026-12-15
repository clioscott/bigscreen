"""How the status bar's Next meeting widget labels each kind of event: text, short text, icon and colours.

The widget's ``kinds`` setting is a list, checked top to bottom. The built-in kinds are the call types (Export,
Consult, Review), ``other`` (a call type the calendar settings add) and ``meeting`` (everything else). Your own kinds
(``id`` ``k1``, ``k2``…) match by words anywhere in the title (no words: it matches nothing yet) and win over the built-in ones, so "1:1" or "standup" can get an
icon and colour of their own. Matching only changes the label: whether an event counts is still the rules'
business (common/meetings.py).

A kind::

    {"id": "Export", "label": "EXPORT", "short": "EXP", "icon": "", "look": "chip",
     "color": "#183e6d", "text": ""}
    {"id": "k1", "name": "Standup", "words": ["standup", "scrum"], "label": "STAND", "short": "", "icon": "people", ...}

``look``: ``chip`` (text and icon on a filled box of ``color``) or ``plain`` (no box: text in ``text``, icon in
``color``). ``text`` "" is the bar's text colour. When the bar is short of room the label drops to the icon and the short text, then the icon alone (or
the short text alone). The ``other`` kind's empty label means the call type's own name.
"""

from __future__ import annotations

import copy
import re

from common.meeting_icons import ICONS

BUILT_IN = ("Export", "Consult", "Review", "other", "meeting")
LOOKS = ("chip", "plain")
DEFAULT_KINDS = [
    {"id": "Export", "label": "EXPORT", "short": "EXP", "icon": "", "look": "chip", "color": "#183e6d", "text": ""},
    {"id": "Consult", "label": "CONSULT", "short": "CON", "icon": "", "look": "chip", "color": "#932a2a", "text": ""},
    {"id": "Review", "label": "REVIEW", "short": "REV", "icon": "", "look": "chip", "color": "#165233", "text": ""},
    {"id": "other", "label": "", "short": "", "icon": "", "look": "chip", "color": "#3c4264", "text": ""},
    {"id": "meeting", "label": "MEETING", "short": "MTG", "icon": "", "look": "chip", "color": "#464646", "text": ""},
]
NAMES = {"Export": "Export calls", "Consult": "Consult calls", "Review": "Review calls",
         "other": "Other call types", "meeting": "Meetings"}
# the widget's colour settings these replace (kept working for configs saved before kinds)
OLD_COLOUR_KEYS = {"Export": "export", "Consult": "consult", "Review": "review", "other": "other", "meeting": "meeting"}
MAX_TEXT = 12
_HEX = re.compile(r"#[0-9a-fA-F]{6}")
_ID = re.compile(r"k\d{1,4}")
FIELDS = {"id", "name", "words", "label", "short", "icon", "look", "color", "text"}


def kinds(spec: dict | None) -> list[dict]:
    """The widget's kinds in order, every field filled: the saved list (bad entries dropped), any built-in kind it
    leaves out added at the end, and the old per-widget chip colours applied when no kinds are saved."""
    spec = spec if isinstance(spec, dict) else {}
    defaults = {k["id"]: k for k in DEFAULT_KINDS}
    raw = spec.get("kinds")
    out, seen = [], set()
    if isinstance(raw, list):
        for k in raw:
            kid = k.get("id") if isinstance(k, dict) else None
            if not isinstance(kid, str) or kid in seen:
                continue
            if kid in defaults:
                base = dict(defaults[kid])
            elif isinstance(kid, str) and _ID.fullmatch(kid):
                base = {"id": kid, "name": "", "words": [], "label": "", "short": "", "icon": "", "look": "chip",
                        "color": "#5a5a5a", "text": ""}
            else:
                continue
            for f in ("label", "short", "name"):
                if isinstance(k.get(f), str):
                    base[f] = k[f].strip().upper()[:MAX_TEXT] if f != "name" else k[f].strip()[:40]
            if isinstance(k.get("icon"), str) and (k["icon"] in ICONS or k["icon"] == ""):
                base["icon"] = k["icon"]
            if k.get("look") in LOOKS:
                base["look"] = k["look"]
            if isinstance(k.get("color"), str) and _HEX.fullmatch(k["color"]):
                base["color"] = k["color"]
            if isinstance(k.get("text"), str) and (k["text"] == "" or _HEX.fullmatch(k["text"])):
                base["text"] = k["text"]
            if "words" in base:
                ws = k.get("words") if isinstance(k.get("words"), list) else []
                base["words"] = [w.strip() for w in ws if isinstance(w, str) and w.strip()]
            seen.add(kid)
            out.append(base)
    old = spec.get("colors") if isinstance(spec.get("colors"), dict) and not isinstance(raw, list) else {}
    for k in DEFAULT_KINDS:
        if k["id"] not in seen:
            d = dict(k)
            c = old.get(OLD_COLOUR_KEYS[k["id"]])
            if isinstance(c, str) and _HEX.fullmatch(c):
                d["color"] = c
            out.append(d)
    return out


def classify(title: str, kind, ks: list[dict]) -> dict:
    """The kind an event shows as: the first of your own kinds with a word in its title, else its built-in kind
    (``kind`` from the rules: a call type or None)."""
    tl = (title or "").lower()
    for k in ks:
        if k["id"].startswith("k") and k["words"] and any(w.lower() in tl for w in k["words"]):
            return k
    want = kind if kind in ("Export", "Consult", "Review") else ("meeting" if kind is None else "other")
    return next(k for k in ks if k["id"] == want)


def texts(k: dict, kind) -> tuple[str, str]:
    """(label, short) with the ``other`` kind's empty ones standing for the call type's own name."""
    label, short = k["label"], k["short"]
    if k["id"] == "other" and kind and not (label or short):
        word = str(kind).upper()
        return word[:8], word[:3]
    return label, short


def problems(raw) -> list[str]:
    """What's wrong with a widget's ``kinds`` (the hub refuses to save these)."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        return ["Next meeting kinds must be a list"]
    out, seen = [], set()
    for i, k in enumerate(raw):
        where = f"Next meeting kind {i + 1}"
        if not isinstance(k, dict):
            out.append(f"{where} must be an object")
            continue
        kid = k.get("id")
        if not isinstance(kid, str) or not (kid in BUILT_IN or _ID.fullmatch(kid)):
            out.append(f"{where}: id must be one of {', '.join(BUILT_IN)} or k1, k2, …")
        elif kid in seen:
            out.append(f"{where}: {kid} is listed twice")
        if isinstance(kid, str):
            seen.add(kid)
        for f in k:
            if f not in FIELDS:
                out.append(f"{where}: unknown setting {f!r}")
        for f in ("label", "short"):
            if f in k and not (isinstance(k[f], str) and len(k[f].strip()) <= MAX_TEXT):
                out.append(f"{where}: {f} must be text, {MAX_TEXT} characters at most")
        if "name" in k and not isinstance(k["name"], str):
            out.append(f"{where}: name must be text")
        if "icon" in k and not (isinstance(k["icon"], str) and (k["icon"] == "" or k["icon"] in ICONS)):
            out.append(f"{where}: unknown icon {k['icon']!r}")
        if "look" in k and k["look"] not in LOOKS:
            out.append(f"{where}: look must be chip or plain")
        if "color" in k and not (isinstance(k["color"], str) and _HEX.fullmatch(k["color"])):
            out.append(f"{where}: color must be a colour like #ff8800")
        if "text" in k and not (isinstance(k["text"], str) and (k["text"] == "" or _HEX.fullmatch(k["text"]))):
            out.append(f"{where}: text must be a colour like #ff8800, or empty for the bar's text colour")
        if "words" in k:
            ws = k["words"]
            if not isinstance(ws, list) or not all(isinstance(w, str) and w.strip() for w in ws):
                out.append(f"{where}: words must be a list of words (no blanks)")
    return out


def copy_defaults() -> list[dict]:
    return copy.deepcopy(DEFAULT_KINDS)
