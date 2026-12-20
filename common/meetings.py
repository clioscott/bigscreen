"""How the status bar's Next meeting widget decides which calendar events count: shared by the display (which picks
the next one) and the hub (the control panel's list of upcoming events with the reason each one counts or doesn't).

The rules are the widget's ``rules`` (``modules.status_bar.widgets[type=next_meeting].rules``); every key is
optional and takes the default below::

    {"include": ["Export", "Consult", "Review", "other_calls", "meetings"],   # what counts
     "skip_calendars": [],                    # calendar ids whose events never count
     "skip_prefixes": ["⚙", "→☎", "☎→", "📅☎"],   # titles starting with these (process, prep, follow-up, booking)
     "skip_words": [], "only_words": [],      # title contains (any) / must contain one of (case ignored)
     "free": "skip", "tentative": "count",    # events marked free; ones not yet answered or answered maybe
     "video_only": false,                     # only events with a video link
     "min_minutes": 0, "max_minutes": 0,      # 0: no limit
     "from": "", "to": "",                    # only events starting in this time of day ("08:00" … "18:00")
     "markers": ["Done", "Postponed", ...],   # client-call status markers that take a call off
     "lookahead_days": 7,
     "switch_after_min": 0,                   # 0: NOW until it ends; N: the next one once N minutes in
     "weekday": "always",                     # always | not_today (just the time today) | relative (TODAY, TMRW)
     "day_place": "stacked",                  # stacked (the weekday over the time) | beside (TUE 14:00)
     "label": "auto",                         # auto (widest that fits) | full (EXPORT) | short (EXP) | icon | icon_full (icon + EXPORT)
     "countdown": "off",                      # off | beside (TUE 14:00 T-2:15) | instead (T-2:15 in place of the weekday and time)
     "countdown_hours": 24,                   # only within this many hours of the start (0: always)
     "title": "off",                          # off | under (the event's name under the countdown, in the room the bar
                                              #   has spare; with none, it takes turns with the weekday and time)
     "alert": {"on": true, "before_s": 10, "after_s": 120, "burst_s": 30}}
"""

from __future__ import annotations

import copy
import datetime
import re

PROCESS_PREFIXES = ("⚙", "→☎", "☎→", "\U0001f4c5☎")
MARKERS = ["Done", "Postponed", "On Hold", "Rescheduled", "No Show", "Pushed"]     # (Delayed, Not Ready: still on)
INCLUDE_EXTRA = ["other_calls", "meetings"]
DEFAULT_TYPES = ["Export", "Consult", "Review"]

DEFAULT_RULES = {
    "include": DEFAULT_TYPES + INCLUDE_EXTRA,
    "skip_calendars": [],
    "skip_prefixes": list(PROCESS_PREFIXES),
    "skip_words": [],
    "only_words": [],
    "free": "skip",
    "tentative": "count",
    "video_only": False,
    "min_minutes": 0,
    "max_minutes": 0,
    "from": "",
    "to": "",
    "markers": list(MARKERS),
    "lookahead_days": 7,
    "switch_after_min": 0,
    "weekday": "always",
    "day_place": "stacked",
    "label": "auto",
    "countdown": "off",
    "countdown_hours": 24,
    "title": "off",
    "alert": {"on": True, "before_s": 10, "after_s": 120, "burst_s": 30},
}
CHOICES = {"free": ("skip", "count"), "tentative": ("count", "skip"), "weekday": ("always", "not_today", "relative"),
           "day_place": ("stacked", "beside"),
           "label": ("auto", "full", "short", "icon", "icon_full"), "countdown": ("off", "beside", "instead"),
           "title": ("off", "under")}
NUMBERS = {"min_minutes": (0, 600), "max_minutes": (0, 1440), "lookahead_days": (1, 31), "switch_after_min": (0, 240),
           "countdown_hours": (0, 168)}
ALERT_NUMBERS = {"before_s": (0, 600), "after_s": (0, 1800), "burst_s": (0, 600)}
LISTS = ("include", "skip_calendars", "skip_prefixes", "skip_words", "only_words", "markers")
_HM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def rules(spec: dict | None) -> dict:
    """The widget's rules with the defaults filled in (the old ``show: calls`` leaves meetings out)."""
    spec = spec if isinstance(spec, dict) else {}
    out = copy.deepcopy(DEFAULT_RULES)
    raw = spec.get("rules") if isinstance(spec.get("rules"), dict) else {}
    if "rules" not in spec and spec.get("show") == "calls":
        out["include"] = [i for i in out["include"] if i != "meetings"]
    for k, v in raw.items():
        if k == "alert" and isinstance(v, dict):
            out["alert"].update({a: b for a, b in v.items() if a in out["alert"]})
        elif k in LISTS and isinstance(v, list):
            out[k] = [str(x).strip() for x in v if isinstance(x, (str, int, float)) and _plain(str(x)).strip()]
        elif k in CHOICES and v in CHOICES[k]:
            out[k] = v
        elif k in NUMBERS and isinstance(v, (int, float)) and not isinstance(v, bool):
            lo, hi = NUMBERS[k]
            out[k] = max(lo, min(hi, int(round(v))))
        elif k in ("from", "to") and isinstance(v, str) and (v == "" or _HM.match(v)):
            out[k] = v
        elif k == "video_only" and isinstance(v, bool):
            out[k] = v
    return out


def problems(raw) -> list[str]:
    """What's wrong with a widget's ``rules`` (the hub refuses to save these)."""
    if raw is None:
        return []
    if not isinstance(raw, dict):
        return ["Next meeting rules must be an object"]
    out = []
    for k, v in raw.items():
        if k in LISTS:
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                out.append(f"Next meeting {k.replace('_', ' ')} must be a list of text")
            elif any(not _plain(x).strip() for x in v):
                out.append(f"Next meeting {k.replace('_', ' ')} can't have a blank entry (it would match every title)")
        elif k in CHOICES:
            if v not in CHOICES[k]:
                out.append(f"Next meeting {k.replace('_', ' ')} must be one of {', '.join(CHOICES[k])}")
        elif k in NUMBERS:
            lo, hi = NUMBERS[k]
            if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                out.append(f"Next meeting {k.replace('_', ' ')} must be a whole number from {lo} to {hi}")
        elif k in ("from", "to"):
            if not (isinstance(v, str) and (v == "" or _HM.match(v))):
                out.append(f"Next meeting '{k}' must be a time like 08:30, or empty")
        elif k == "video_only":
            if not isinstance(v, bool):
                out.append("Next meeting video only must be true or false")
        elif k == "alert":
            if not isinstance(v, dict):
                out.append("Next meeting alert must be an object")
                continue
            for a, b in v.items():
                if a == "on":
                    if not isinstance(b, bool):
                        out.append("Next meeting alert on must be true or false")
                elif a in ALERT_NUMBERS:
                    lo, hi = ALERT_NUMBERS[a]
                    if isinstance(b, bool) or not isinstance(b, int) or not lo <= b <= hi:
                        out.append(f"Next meeting alert {a} must be a whole number from {lo} to {hi}")
                else:
                    out.append(f"Next meeting alert has an unknown setting '{a}'")
        else:
            out.append(f"Next meeting rules have an unknown setting '{k}'")
    if raw.get("from") and raw.get("from") == raw.get("to"):
        out.append("Next meeting 'from' and 'to' are the same time, so nothing would count")
    mn, mx = raw.get("min_minutes"), raw.get("max_minutes")
    if isinstance(mn, int) and isinstance(mx, int) and mn and mx and mn > mx:
        out.append("Next meeting shortest is longer than longest, so nothing would count")
    return out


class Context:
    """What the rules need from the calendar's own settings (``modules.calendar.event_processing``)."""

    def __init__(self, calendar_cfg: dict | None):
        ep = (calendar_cfg or {}).get("event_processing") or {}
        sfx = ep.get("client_call_title_suffixes", [" - Consult", " - Export", " - Review"])
        self.suffixes = [s for s in sfx if isinstance(s, str) and s] if isinstance(sfx, list) else []
        self.background = [k.lower() for k in ep.get("background_events_containing", []) if isinstance(k, str)]
        self.suppress = [k.lower() for k in ep.get("suppress_alerts_containing", []) if isinstance(k, str)]

    def call_types(self) -> list[str]:
        return [s.replace(" - ", "").strip() for s in self.suffixes if s.replace(" - ", "").strip()]

    def kind(self, title: str):
        for s in self.suffixes:
            if title.endswith(s):
                return s.replace(" - ", "").strip() or None
        return None


def _plain(s):
    return (s or "").replace("️", "").lstrip()


def _hm(s):
    return int(s[:2]) * 60 + int(s[3:]) if s else None


def parse(e):
    """(start, end) timestamps of a timed event, or None (all-day or malformed)."""
    if not isinstance(e, dict):
        return None
    s, en = e.get("start"), e.get("end")
    if not isinstance(s, dict) or not isinstance(en, dict):
        return None
    if not isinstance(s.get("dateTime"), str) or not isinstance(en.get("dateTime"), str):
        return None
    st = datetime.datetime.fromisoformat(s["dateTime"].replace("Z", "+00:00")).timestamp()
    et = datetime.datetime.fromisoformat(en["dateTime"].replace("Z", "+00:00")).timestamp()
    return st, et


def judge(e: dict, r: dict, ctx: Context):
    """(start, end, kind, title, counts, reason, suppressed) for one event under rules ``r``; None for an event with
    no time (all-day or malformed). ``reason`` says why it doesn't count ("" when it does)."""
    times = parse(e)
    if times is None:
        return None
    st, et = times
    summary = e.get("summary") if isinstance(e.get("summary"), str) else ""
    title = e.get("summary_clean") if isinstance(e.get("summary_clean"), str) and e["summary_clean"] else summary
    low = summary.lower()
    kind = ctx.kind(title)
    suppressed = any(k in low for k in ctx.suppress)

    def out(reason):
        return st, et, kind, title, not reason, reason, suppressed

    etype = e.get("eventType", "default")
    if etype == "focusTime":
        return out("Focus Time")
    if etype == "outOfOffice":
        return out("out of office")
    if etype not in ("default", None):
        return out("working location" if etype == "workingLocation" else etype)
    if any(k in low for k in ctx.background):
        return out("background event")
    if e.get("_source_calendar") in r["skip_calendars"]:
        return out("calendar skipped")
    plain = _plain(summary)
    for p in r["skip_prefixes"]:
        if _plain(p).strip() and plain.startswith(_plain(p).strip()):
            return out(f"starts with {p}")
    tl = title.lower()
    for w in r["skip_words"]:
        if w.strip() and w.strip().lower() in tl:
            return out(f"title has '{w}'")
    only = [w.strip().lower() for w in r["only_words"] if w.strip()]
    if only and not any(w in tl for w in only):
        return out("title has none of the words it must")
    attendees = e.get("attendees") if isinstance(e.get("attendees"), list) else []
    me = next((a for a in attendees if isinstance(a, dict) and a.get("self")), None)
    answer = (me or {}).get("responseStatus")
    if answer == "declined":
        return out("declined")
    if answer in ("tentative", "needsAction") and r["tentative"] == "skip":
        return out("not accepted")
    if e.get("transparency") == "transparent" and r["free"] == "skip":
        return out("marked free")
    ov = e.get("_status_overlay")
    if isinstance(ov, dict):
        name = str(ov.get("name", "")).strip().lower()
        if name in {m.lower() for m in r["markers"]}:
            return out(f"marked {ov.get('name')}")
    if kind is None:
        if "meetings" not in r["include"]:
            return out("meetings not counted")
    elif kind in DEFAULT_TYPES:
        if kind not in r["include"]:
            return out(f"{kind} calls not counted")
    elif "other_calls" not in r["include"]:                 # a call type of the calendar's beyond the three
        return out(f"{kind} calls not counted")
    if r["video_only"] and not (e.get("conferenceData") or e.get("hangoutLink")):
        return out("no video link")
    mins = (et - st) / 60
    if r["min_minutes"] and mins < r["min_minutes"]:
        return out(f"shorter than {r['min_minutes']} min")
    if r["max_minutes"] and mins > r["max_minutes"]:
        return out(f"longer than {r['max_minutes']} min")
    lo, hi = _hm(r["from"]), _hm(r["to"])
    if lo is not None or hi is not None:
        d = datetime.datetime.fromtimestamp(st)
        m = d.hour * 60 + d.minute
        if lo is not None and hi is not None and lo > hi:          # overnight, e.g. 18:00 to 08:00
            inside = m >= lo or m < hi
        else:
            inside = (lo is None or m >= lo) and (hi is None or m < hi)
        if not inside:
            return out("outside the hours")
    return out("")


def short_title(title: str, ctx: Context) -> str:
    """The event's name without the calendar's call-type suffix (``Acme Law - Export`` -> ``Acme Law``: the label
    already says Export)."""
    title = (title or "").strip()
    for s in ctx.suffixes:
        if title.endswith(s) and len(title) > len(s):
            return title[:-len(s)].strip()
    return title


def counted(events, r: dict, ctx: Context, label=None, titles=False):
    """[(start, end, kind, suppressed)] of the events that count, by start. ``label(title, kind)``, if given,
    replaces the kind with what the widget shows (common/meeting_kinds.classify). ``titles``: each also carries the
    event's name (``short_title``) as a fifth item."""
    out = []
    for e in events if isinstance(events, list) else []:
        try:
            j = judge(e, r, ctx)
            if j and j[4]:
                m = (j[0], j[1], label(j[3], j[2]) if label else j[2], j[6])
                out.append(m + (short_title(j[3], ctx),) if titles else m)
        except Exception:                                  # one odd event never takes the bar down
            continue
    out.sort(key=lambda m: m[0])
    return out


def pick(meetings, r: dict, now: float):
    """(mode, start, end, kind, burst, title) for now from ``counted``'s list: "alert" | "now" | "next", or None.
    ``burst``: some alerting start is under ``burst_s`` old (fast flashing); ``title``: the event's name ("" unless
    ``counted`` was asked for titles)."""
    al = r["alert"]
    alert = cur = nxt = None
    burst = False
    horizon = now + r["lookahead_days"] * 86400
    switch = r["switch_after_min"] * 60
    for m in meetings:
        st, et, kind, suppressed = m[:4]
        title = m[4] if len(m) > 4 else ""
        if st > horizon:
            break
        if al["on"] and not suppressed and -al["after_s"] <= st - now <= al["before_s"]:
            alert = (st, et, kind, title)                  # the latest start in the window wins
            burst = burst or -al["burst_s"] < st - now <= 0
        if st <= now < et and cur is None and not (switch and now - st >= switch):
            cur = (st, et, kind, title)
        elif st > now and nxt is None:
            nxt = (st, et, kind, title)
    for mode, got, b in (("alert", alert, burst), ("now", cur, False), ("next", nxt, False)):
        if got:
            return (mode,) + got[:3] + (b, got[3])
    return None
