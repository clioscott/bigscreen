"""The status bar's widgets (display/modules/status.py lays them out).

A widget has ``forms(ctx)``: the widths it can be drawn at, widest first (an empty list: nothing to show now), and
``draw(canvas, x, y, w, h, ctx, form)``, which draws form ``form`` into the box (x, y, w, h); anything outside the
box is cut off. ``fill(ctx)`` True: the widget takes the room the others leave (``w`` is then wider than its form).
``optional_w(ctx)``: px of an optional part the bar adds to the full form only when nothing else wants the room
(``want(ctx)``: the room a filling widget would like).
``ctx`` carries this frame's time. Data is read through ``bar.feed`` (calendar) and ``bar.loader``; nothing is
re-parsed per frame.
"""

import datetime
import time
from zoneinfo import ZoneInfo

import numpy as np

from common import meeting_kinds, meetings
from common import rooms as rooms_mod
from common.meeting_icons import ICONS
from common import status_bar as sb
from display.gfx import Canvas, graphics
from display.modules import wx_icons
from display.modules.date_display import _WEEKDAY_COLORS

WHITE = (235, 235, 235)
GREY = (120, 120, 120)
RED = (220, 30, 30)
ALERT_RED = (230, 40, 40)
DARK_RED = (90, 0, 0)

BAR_H = 14
ICON_MASKS = {n: np.array([[ch == "#" for ch in r] for r in rows], bool) for n, rows in ICONS.items()}
DAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")

PICKUP_COLORS = {"GARBAGE": (70, 45, 25), "RECYCLE": (0, 40, 80), "GREEN": (0, 70, 35)}


def text_w(font, text):
    """Width of ``text`` in ``font``, remembered on the font (the bar asks for the same few strings every frame)."""
    cache = getattr(font, "_sb_widths", None)
    if cache is None:
        cache = font._sb_widths = {}
    w = cache.get(text)
    if w is None:
        if len(cache) > 500:
            cache.clear()
        w = cache[text] = sum(font.CharacterWidth(ord(c)) for c in text)
    return w


def mmss(sec):
    sec = int(sec)
    return f"{sec // 60}:{sec % 60:02d}"


class CalendarFeed:
    """Timed events from calendar.json, parsed once per new file (and the clock checked every frame against them).

    ``events``: the file's events (a new list object whenever the file changes; Next meeting applies its rules to
    it once per change). ``now_on``: what's on now for the In progress widget: [text or {"text", "type": "focus"}]."""

    def __init__(self, config, loader):
        self.loader = loader
        cal = config.modules.get("calendar", {})
        self.ctx = meetings.Context(cal)
        self._raw = None
        self.events = []
        self._timed = []            # (start, end, item) of every timed event, for now_on
        self.now_on = []
        self._now_on_at = 0.0

    def refresh(self, now):
        raw = self.loader.get_data("calendar") if self.loader else None
        if raw is not self._raw:
            self._raw = raw
            events = raw if isinstance(raw, list) else (raw.get("events") if isinstance(raw, dict) else None)
            self.events = list(events) if isinstance(events, list) else []
            self._parse(self.events)
            self._now_on_at = 0.0
        if now - self._now_on_at >= 5.0:
            self._now_on_at = now
            self._update_now_on(now)

    def _parse(self, events):
        timed = []
        bg, sup = self.ctx.background, self.ctx.suppress
        for e in events:
            try:
                times = meetings.parse(e)
                if times is None:
                    continue
                summary = e.get("summary") if isinstance(e.get("summary"), str) else ""
                title = e.get("summary_clean") if isinstance(e.get("summary_clean"), str) and e["summary_clean"] \
                    else summary
                low = summary.lower()
                focus = e.get("eventType") in ("focusTime", "outOfOffice") or any(k in low for k in bg)
                timed.append((times[0], times[1], {"title": title, "focus": focus,
                                                   "suppress": any(k in low for k in sup)}))
            except Exception:                              # one odd event never takes the bar down
                continue
        self._timed = sorted(timed, key=lambda t: t[0])

    def _update_now_on(self, now):
        out = []
        for st, et, it in self._timed:
            if st <= now < et and not (it["suppress"] and not it["focus"]):
                text = f"{datetime.datetime.fromtimestamp(st).strftime('%H:%M')} {it['title']}"
                out.append({"text": text, "type": "focus"} if it["focus"] else text)
        self.now_on = out


class NextMeetingWidget:
    """``EXPORT TUE 14:00``: the next call or meeting, NOW while it's on, and the start alert: a red box flashing at
    the calendar's cadence with ``STARTS IN 0:08`` / ``STARTED 0:42`` that takes over the whole bar. The widget keeps
    its ordinary place in the layout; the bar draws the alert over everything (``takeover``), growing out of the
    widget's box at the start of the alert window and shrinking back into it at the end.

    ``title: under``: the event's name under the countdown (or on its own line without one), in whatever room the bar
    has spare, cut with ``..`` when it's longer. With no room for it, the name takes turns with the weekday and time
    in the widget's own box (rolling up, the bar's dwell each), scrolling through when it's wider than the box."""

    GROW_S = 0.7                            # how long the alert takes to grow across the bar, and to shrink back
    TITLE_MIN = 24                          # px of the name worth giving it a column of its own (6 small letters)
    SCROLL_PX_S = 16                        # how fast a name wider than its box scrolls through on its turn
    SCROLL_HOLD_S = 1.0                     # still at its start, and at its end, before and after scrolling

    def __init__(self, bar, spec):
        self.bar = bar
        self.fs = bar.fontset(spec)
        self.col = bar.colours(spec)
        self.rules = meetings.rules(spec)
        self.sp = sb.spacing({**spec, "type": "next_meeting"})
        self.weekday = self.rules["weekday"]
        self.kinds = meeting_kinds.kinds(spec)
        self._labels = {}                   # (kind id, call type) -> its label variants, worked out once
        self._events = None
        self.meetings = []                  # [(start, end, kind, suppressed)] that count, by start
        self._state_at = -1.0
        self._state = None
        self._base = None                   # what the widget shows under the alert (next / now)
        self._window = None                 # (from, to) of the alert windows running now, overlapping ones merged
        self._edge = float("inf")           # when an alert window next opens or closes (the cache ends there)
        self.burst = False
        self._no_alert = {**self.rules, "alert": {**self.rules["alert"], "on": False}}
        self.titles = self.rules["title"] != "off"
        self._clean = {}                    # raw title -> the title in the fonts' characters
        self._turn_anim = False             # the name's turn is sliding or scrolling (or about to)
        self._cycle = None                  # (px the name is wider than its box, slot turn) while taking turns
        self.slot_turn = None

    def _counted(self):
        ev = self.bar.feed.events
        if ev is not self._events:          # the rules run once per new calendar file
            self._events = ev
            ks = self.kinds
            self.meetings = meetings.counted(ev, self.rules, self.bar.feed.ctx,
                                             lambda title, kind: (meeting_kinds.classify(title, kind, ks)["id"], kind),
                                             titles=self.titles)
        return self.meetings

    def _pick(self, now):
        """(mode, start, end, kind, title): "alert" | "now" | "next", or None. Worked out at most every 0.25 s, and again
        as soon as an alert window opens or closes (so the takeover starts and ends on the frame)."""
        if 0 <= now - self._state_at < 0.25 and now < self._edge:
            return self._state
        self._state_at = now
        ms = self._counted()
        p = meetings.pick(ms, self.rules, now)
        self.burst = bool(p and p[4])
        self._state = p[:4] + p[5:6] if p else None
        self._base = self._state
        self._window, self._edge = self._alert_window(ms, now)
        if p and p[0] == "alert":
            b = meetings.pick(ms, self._no_alert, now)
            self._base = b[:4] + b[5:6] if b else None
        return self._state

    def _alert_window(self, ms, now):
        """((from, to) of the alert window running at ``now`` or None, when the next window opens or this one
        closes). Overlapping windows are merged: back-to-back starts keep the bar taken over rather than shrinking
        and growing again in between."""
        al = self.rules["alert"]
        if not al["on"]:
            return None, float("inf")
        spans = sorted((st - al["before_s"], st + al["after_s"]) for st, _et, _k, sup, *_ in ms if not sup)
        win = None
        for a, b in spans:
            if win and a <= win[1]:
                win = (win[0], max(win[1], b))
            elif a <= now:
                win = (a, b)
            else:
                if win and win[1] >= now:
                    break
                return None, a                      # the next window opens at a
        if win and win[0] <= now <= win[1]:
            return win, win[1] + 1e-3               # re-check just after it closes
        return None, float("inf")

    def takeover(self, ctx):
        """How far the start alert covers the bar, 0 (the widget's own box) to 1 (all of it), eased; None when
        there's no alert."""
        st = self._pick(ctx.now)
        if st is None or st[0] != "alert":
            return None
        if not self._window:
            return 1.0
        a, b = self._window
        f = max(0.0, min(1.0, (ctx.now - a) / self.GROW_S, (b - ctx.now) / self.GROW_S))
        return f * f * (3 - 2 * f)

    @property
    def is_animating(self):
        return bool(self._state and self._state[0] == "alert") or self._turn_anim

    # -- the label: a kind's text and icon, as a chip or plain -----------------
    def _variants(self, kind):
        """The kind's label from widest to narrowest: [(k, icon name, text, width)]. ``kind``: (kind id, call
        type) from ``counted``. ``label: auto``: text and icon, then the icon and the short text, then the icon (or
        short text) alone. ``full`` / ``short`` / ``icon`` / ``icon_full`` (icon and label): just that (the
        text alone for a kind with no icon), then narrower forms only when there isn't room. With nothing at all, a small swatch of the kind's colour."""
        v = self._labels.get(kind)
        if v is None:
            kid, ctype = kind if isinstance(kind, tuple) else (None, kind)
            k = next((x for x in self.kinds if x["id"] == kid), None) or meeting_kinds.classify("", ctype, self.kinds)
            label, short = meeting_kinds.texts(k, ctype)
            icon = k["icon"]
            form = self.rules["label"]
            if form == "full":
                cands = [("", label or short), ("", short), (icon, "")]
            elif form == "short":
                cands = [("", short or label), (icon, "")]
            elif form == "icon_full":
                cands = [(icon, label or short), (icon, short), (icon, "")]
            elif form == "icon":
                cands = [(icon, "")] if icon else [("", short or label)]
            else:
                cands = [(icon, label), (icon, short), (icon, "")] if icon else [("", label), ("", short)]
            v, seen = [], set()
            for ic, tx in cands:
                if (ic or tx) and (ic, tx) not in seen:
                    seen.add((ic, tx))
                    v.append((k, ic, tx, self._label_w(k, ic, tx)))
            if not v:
                v = [(k, "", "", 6)]
            if form != "auto":              # the chosen form, and narrower ones only when the bar is short of room
                v = v[:1] + [x for x in v[1:] if x[3] < v[0][3]]
            v.sort(key=lambda x: -x[3])
            self._labels[kind] = v
        return v

    def _label_w(self, k, icon, text):
        sp = self.sp
        inner = ((ICON_MASKS[icon].shape[1] if icon else 0) + (sp["icon_text"] if icon and text else 0)
                 + (text_w(self.fs.main, text) if text else 0))
        return inner + 2 * sp["chip_pad"] if k["look"] == "chip" else inner

    def _draw_label(self, canvas, x, y, var, chip=None, dy=None):
        """Draw a label variant at x; ``chip``: (top, height) of its box (the bar's chip by default); ``dy``: how
        far to move it down (the chip nudge by default)."""
        k, icon, text, w = var
        fs = self.fs
        y += self.sp["chip_y"] if dy is None else dy
        colour, ink = sb.hex_rgb(k["color"]), sb.hex_rgb(k["text"], fs.ink)     # text "": the bar's text colour
        top, ch = chip or (fs.chip_top, fs.chip_h)
        cx = x
        if k["look"] == "chip" or not (icon or text):          # nothing to show: a swatch of the colour
            canvas.FillRect(x, y + top, w, ch, colour)
            cx += self.sp["chip_pad"]
            icol = ink
        else:
            icol, top, ch = colour, 0, BAR_H
        if icon:
            m = ICON_MASKS[icon]
            canvas.BlitMask(m, cx, y + top + (ch - m.shape[0]) // 2 + self.sp["icon_y"], icol)
            cx += m.shape[1] + (self.sp["icon_text"] if text else 0)
        if text:
            graphics.DrawText(canvas, fs.main, cx, y + fs.base + self.sp["label_y"], self.bar.c(ink), text)

    def forms(self, ctx):
        self._pick(ctx.now)
        self._turn_anim = self._cycle_anim(ctx.now)     # before the bar asks is_animating (draw comes after)
        st = self._base                     # during the alert: what it shows underneath, so nothing moves
        if st is None:
            return []
        mode, start, _end, kind = st[:4]
        f, tt = self.fs.main, self.fs.small
        vs = self._variants(kind)
        if mode == "now":
            return [v[3] + self.sp["label_gap"] + text_w(f, "NOW") for v in vs]
        cd = self._countdown(start, ctx.now)
        if cd and self.rules["countdown"] == "instead":
            return [v[3] + self.sp["label_gap"] + text_w(tt, cd) for v in vs]
        day, at = self._when(start, ctx.now)
        if self._stacked(day):
            tail = self.sp["label_gap"] + max(text_w(tt, day), text_w(tt, at))
        else:
            tail = self.sp["label_gap"] + (self._day_w(day) if day else 0) + text_w(tt, at)
        return [v[3] + tail for v in vs]

    def optional_w(self, ctx):
        """The room a ``beside`` countdown and the event's name would add after the time: px, or (least worth
        having, all of it) for the name, which takes what it can get (0: none now). Not one of the forms: the bar
        gives it only room nothing else wants, so it's the first thing to go (and draw shows it only when the box has
        it)."""
        st = self._base
        if st is None or st[0] != "next":
            return 0
        tt, gap = self.fs.small, self.sp["time_countdown"]
        cd = self._countdown(st[1], ctx.now) if self.rules["countdown"] == "beside" else ""
        cdw = text_w(tt, cd) if cd else 0
        title = self._title(st)
        if not title:
            return gap + cdw if cd else 0
        tw = text_w(tt, title)
        return gap + max(cdw, min(tw, self.TITLE_MIN)), gap + max(cdw, tw)

    def _title(self, st):
        """The event's name as the fonts can draw it ("" with the name off): characters neither font has (emoji)
        dropped, spaces squeezed."""
        raw = st[4] if self.titles and len(st) > 4 else ""
        t = self._clean.get(raw)
        if t is None:
            fonts = (self.fs.small, self.fs.main)
            t = " ".join("".join(ch for ch in raw if all(f.CharacterWidth(ord(ch)) > 0 for f in fonts)).split())
            if len(self._clean) > 200:
                self._clean.clear()
            self._clean[raw] = t
        return t

    @staticmethod
    def _fit(font, text, room):
        """``text`` cut to ``room`` px, ending in ``..`` when it had to be cut ("" when not even that fits)."""
        if text_w(font, text) <= room:
            return text
        dots = text_w(font, "..")
        while text and text_w(font, text) + dots > room:
            text = text[:-1]
        text = text.rstrip()
        return text + ".." if text else ""

    def _countdown(self, start, now):
        """``T-2:15`` (hours:minutes to the start, rounded up) when the countdown is on and the start is within
        ``countdown_hours`` (0: any time); "" otherwise."""
        r = self.rules
        left = start - now
        if r["countdown"] == "off" or left <= 0 or (r["countdown_hours"] and left > r["countdown_hours"] * 3600):
            return ""
        m = int(-(-left // 60))
        return f"T-{m // 60}:{m % 60:02d}"

    def _stacked(self, day):
        """Weekday over the time (``day_place: stacked``), when there is a weekday and two lines fit in the bar."""
        return bool(day) and self.rules["day_place"] == "stacked" and self.fs.two_lines

    DAY_TIME_GAP = 2                        # px between the weekday and the time (both in the small font)

    def _day_w(self, day):
        """Width of the weekday and the gap after it."""
        return max(0, text_w(self.fs.small, day) + self.DAY_TIME_GAP + self.sp["day_time_extra"])

    def _when(self, start, now=None):
        """(day label, HH:MM): the weekday, nothing today (``not_today``), or TODAY / TMRW (``relative``)."""
        d = datetime.datetime.fromtimestamp(start)
        day = DAYS[d.weekday()]
        if self.weekday != "always" and now is not None:
            ahead = (d.date() - datetime.datetime.fromtimestamp(now).date()).days
            if ahead == 0:
                day = "" if self.weekday == "not_today" else "TODAY"
            elif ahead == 1 and self.weekday == "relative":
                day = "TMRW"
        return day, d.strftime("%H:%M")

    def _alert_text(self, ctx, start):
        u = start - ctx.now
        return ("STARTS IN", mmss(u + 0.999)) if u > 0 else ("STARTED", mmss(-u))

    def _alert_need(self, ctx, start, var):
        main, val = self._alert_text(ctx, start)
        sp = self.sp
        return (sp["alert_pad"] + var[3] + sp["alert_label"] + text_w(self.fs.small, main) + sp["alert_value"]
                + text_w(self.fs.main, val) + sp["alert_pad"] + 4)

    def draw_takeover(self, canvas, x, y, w, h, ctx):
        """The start alert in the box (x, w) the bar gives it."""
        st = self._pick(ctx.now)
        if st and st[0] == "alert":
            self._draw_alert(canvas, x, y, w, h, ctx, st[1], self._variants(st[3])[0])

    def draw(self, canvas, x, y, w, h, ctx, form):
        self._pick(ctx.now)
        st = self._base
        if st is None:
            return
        mode, start, _end, kind = st[:4]
        bar, f = self.bar, self.fs.main
        vs = self._variants(kind)
        var = vs[min(form, len(vs) - 1)]
        self._draw_label(canvas, x, y, var)
        cx = x + var[3] + self.sp["label_gap"]
        self._turn_anim = False
        self._cycle = None
        if mode == "now":
            graphics.DrawText(canvas, f, cx, y + self.fs.base + self.sp["time_y"], bar.c(self.col["now"]), "NOW")
            return
        title = self._title(st)
        if title and self._title_fits(cx, x + w, start, ctx, title):
            self._draw_when(canvas, cx, y, x + w, start, ctx, title)
            return
        if not title:
            self._draw_when(canvas, cx, y, x + w, start, ctx)
            return
        # no room for the name beside: it takes turns with the weekday and time, rolling up, in the widget's own box
        room = x + w - cx
        tw = text_w(f, title)
        self._cycle = (tw - room, self.slot_turn)
        on_title, t_in, turn, scroll, speed = self._cycle_at(ctx.now)
        self._turn_anim = self._cycle_anim(ctx.now)
        slide = bar.slide if self.slot_turn is None else 0      # in the shared slot, the slot's own slide moves it
        off = round(BAR_H * (t_in - (turn - slide)) / slide) if slide > 0 and t_in > turn - slide else 0
        name_dx = 0
        if scroll:                          # hold, scroll through to its end, hold
            name_dx = -min(tw - room, max(0.0, (t_in - self.SCROLL_HOLD_S) * speed))
        parts = (("name", 0), ("when", BAR_H)) if on_title else (("when", 0), ("name", BAR_H))
        for part, dy in parts:
            if dy - off >= BAR_H:
                continue
            strip = Canvas(w, BAR_H)        # each part on a strip the tail's size, so the roll is cut at its edges
            if part == "when":
                self._draw_when(strip, cx - x, 0, w, start, ctx)
            else:
                graphics.DrawText(strip, f, cx - x + round(name_dx), self.fs.base + self.sp["title_y"],
                                  bar.c(self.col["title"]), title if scroll else self._fit(f, title, room))
            top = dy - off
            a, b = max(0, top), min(BAR_H, top + BAR_H)
            c0, c1 = max(0, cx), min(canvas.width, x + w)        # the tail, inside the canvas (a slot slides past 0)
            if b > a and c1 > c0:
                src = strip.buf[a - top:b - top, c0 - x:c1 - x]
                lit = src.any(axis=2)
                canvas.buf[y + a:y + b, c0:c1][lit] = src[lit]

    def _cycle_at(self, now):
        """Where the name's turns are at ``now``: (on the name's turn, seconds into the turn, turn length, scrolling,
        scroll px/s). On its own: the weekday and time for the bar's dwell, then the name (longer when it scrolls).
        In the bar's shared slot: the name on every other turn of the slot, each the slot's dwell."""
        over, slot_turn = self._cycle
        dwell, slide = self.bar.dwell, self.bar.slide
        hold = 2 * self.SCROLL_HOLD_S
        if slot_turn is not None:
            on_title = slot_turn % 2 == 1
            t_in, turn = now % dwell, dwell
            speed = max(self.SCROLL_PX_S, over / max(0.5, dwell - slide - hold))   # through it in one turn
        else:
            title_turn = dwell if over <= 0 else max(dwell, hold + over / self.SCROLL_PX_S + slide)
            ph = now % (dwell + title_turn)
            on_title = ph >= dwell
            t_in = ph - dwell if on_title else ph
            turn = title_turn if on_title else dwell
            speed = self.SCROLL_PX_S
        scroll = on_title and over > 0
        return on_title, t_in, turn, scroll, speed

    def _cycle_anim(self, now):
        """Whether the bar should draw at full rate now: the roll is coming up, or the name is scrolling."""
        if self._cycle is None:
            return False
        on_title, t_in, turn, scroll, speed = self._cycle_at(now)
        if scroll and self.SCROLL_HOLD_S - 0.6 < t_in < self.SCROLL_HOLD_S + self._cycle[0] / speed:
            return True
        return self._cycle[1] is None and t_in > turn - self.bar.slide - 0.6

    def _title_fits(self, cx, right, start, ctx, title):
        """Whether the box has room after the weekday and time for the name's column (the bar gave it the spare)."""
        tt = self.fs.small
        room = right - (cx + self._when_w(start, ctx) + self.sp["time_countdown"])
        cd = self._countdown(start, ctx.now) if self.rules["countdown"] == "beside" else ""
        return room >= max(text_w(tt, cd) if cd else 0, min(text_w(tt, title), self.TITLE_MIN))

    def _when_w(self, start, ctx):
        """Width of what goes after the label: the weekday and time, or the countdown in their place."""
        tt = self.fs.small
        cd = self._countdown(start, ctx.now)
        if cd and self.rules["countdown"] == "instead":
            return text_w(tt, cd)
        day, at = self._when(start, ctx.now)
        if self._stacked(day):
            return max(text_w(tt, day), text_w(tt, at))
        return (self._day_w(day) if day else 0) + text_w(tt, at)

    def _draw_when(self, canvas, cx, y, right, start, ctx, title=""):
        """The weekday and time (or the countdown in their place) from cx, then the countdown beside them and the
        name, as far as ``right`` has room."""
        bar, tt = self.bar, self.fs.small
        cd = self._countdown(start, ctx.now)
        cd_col, cd_y = bar.c(self.col["countdown"]), y + self.fs.base + self.sp["countdown_y"]
        if cd and self.rules["countdown"] == "instead":
            graphics.DrawText(canvas, tt, cx, cd_y, cd_col, cd)
            cx += text_w(tt, cd)
            cd = ""
        else:
            cx = self._draw_day_time(canvas, cx, y, start, ctx)
        cx += self.sp["time_countdown"]     # the countdown after the time, when the bar gave the box room for it
        room = right - cx
        if title:                           # the name under the countdown, or on its own on the middle line
            t_col = bar.c(self.col["title"])
            name = self._fit(tt, title, room)
            if cd:
                graphics.DrawText(canvas, tt, cx, y + self.fs.l1 + self.sp["countdown_y"], cd_col, cd)
                graphics.DrawText(canvas, tt, cx, y + self.fs.l2 + self.sp["title_y"], t_col, name)
            else:
                graphics.DrawText(canvas, tt, cx, y + self.fs.base + self.sp["title_y"], t_col, name)
            return
        if cd and text_w(tt, cd) <= room:
            graphics.DrawText(canvas, tt, cx, cd_y, cd_col, cd)

    def _draw_day_time(self, canvas, cx, y, start, ctx):
        """The weekday and the time from cx; returns where they end."""
        bar, tt = self.bar, self.fs.small
        day, at = self._when(start, ctx.now)
        day_col = bar.c(_WEEKDAY_COLORS[datetime.datetime.fromtimestamp(start).weekday()])   # the clock kanji's colour
        if self._stacked(day):              # the weekday over the time, the narrower one centred on the wider
            dw, tw = text_w(tt, day), text_w(tt, at)
            wide = max(dw, tw)
            graphics.DrawText(canvas, tt, cx + (wide - dw) // 2, y + self.fs.l1 + self.sp["day_y"], day_col, day)
            graphics.DrawText(canvas, tt, cx + (wide - tw) // 2, y + self.fs.l2 + self.sp["time_y"], bar.c(self.fs.ink), at)
            cx += wide
        else:
            if day:                         # weekday and time in the same font, on one baseline
                graphics.DrawText(canvas, tt, cx, y + self.fs.base + self.sp["day_y"], day_col, day)
                cx += self._day_w(day)
            graphics.DrawText(canvas, tt, cx, y + self.fs.base + self.sp["time_y"], bar.c(self.fs.ink), at)
            cx += text_w(tt, at)
        return cx

    def _draw_alert(self, canvas, x, y, w, h, ctx, start, var):
        bar, f, tt = self.bar, self.fs.main, self.fs.small
        on = int(ctx.now * 20) % 2 == 0 if self.burst else int(ctx.now * 2) % 2 == 0
        border = self.col["alert_border"]
        canvas.FillRect(x, y, w, h, self.col["alert_fill"] if on else bar.bg)
        for rx, ry, rw, rh in ((x, y, w, 1), (x, y + h - 1, w, 1), (x, y, 1, h), (x + w - 1, y, 1, h)):
            canvas.FillRect(rx, ry, rw, rh, border)
        top = max(2, self.fs.chip_top + 1)
        sp = self.sp
        self._draw_label(canvas, x + sp["alert_pad"], y, var, (top, min(10, self.fs.chip_h - 2)), sp["alert_label_y"])
        ty = y + sp["alert_text_y"]
        main, val = self._alert_text(ctx, start)
        ink = bar.c(self.fs.ink if on else border)
        cx = x + sp["alert_pad"] + var[3] + sp["alert_label"]
        cx += graphics.DrawText(canvas, tt, cx, ty + self.fs.tbase, ink, main) + sp["alert_value"]
        graphics.DrawText(canvas, f, cx, ty + self.fs.base, ink, val)
        need = self._alert_need(ctx, start, var)
        _day, at = self._when(start)
        tl = text_w(f, at)
        if w - need > tl + 8:
            graphics.DrawText(canvas, f, x + w - tl - 4, ty + self.fs.base, bar.c(self.col["alert_time"] if on else tuple(int(v * 0.8) for v in border)), at)


# Richmond's bins, 11 px tall, drawn in the icon colour (B) with its shades: L lid, H highlight, D shadow. Fixed
# colours: W wheels, w the Blue Box's white recycling sign.
BIN_ART = {
    # 240 L garbage cart: lid with its lip, ribbed front, wheels at the foot
    "GARBAGE": (".HHHHHHH.",
                "LLLLLLLLL",
                ".BBBBBBB.",
                ".BDBDBDB.",
                ".BDBDBDB.",
                ".BDBDBDB.",
                ".BDBDBDB.",
                ".BBBBBBB.",
                ".BBBBBBB.",
                "WWDDDDDWW",
                "WW.....WW"),
    # Blue Box: the box seen straight on, its rim on top and a white recycling triangle on the front
    "RECYCLE": ("HHHHHHHHHHH",
                "LLLLLLLLLLL",
                "BBBBBBBBBBB",
                "BBBBBwBBBBB",
                "BBBBwBwBBBB",
                "BBBwBBBwBBB",
                "BBwwwwwwwBB",
                "BBBBBBBBBBB",
                ".BBBBBBBBB.",
                ".BBBBBBBBB.",
                ".BBBBBBBBB."),
    # Green Cart: a cart with a plain panel on its front, narrowing to the wheels
    "GREEN": (".HHHHHHH.",
              "LLLLLLLLL",
              ".BBBBBBB.",
              ".BDDDDDB.",
              ".BDBBBDB.",
              ".BDBBBDB.",
              ".BDDDDDB.",
              ".BBBBBBB.",
              "..BBBBB..",
              ".WBBBBBW.",
              ".W.....W."),
}
BIN_FIXED = {"W": (70, 70, 70), "w": (235, 235, 235)}


def bin_icon(name, rgb):
    """(rgb array, mask) for a bin drawn in ``rgb``."""
    art = BIN_ART[name]
    r, g, b = rgb
    pal = dict(BIN_FIXED, B=(r, g, b), L=tuple(int(v * 0.72) for v in rgb), D=tuple(int(v * 0.42) for v in rgb),
               H=tuple(min(255, int(v + (255 - v) * 0.35)) for v in rgb))
    arr = np.zeros((len(art), len(art[0]), 3), np.uint8)
    mask = np.zeros(arr.shape[:2], bool)
    for y, row in enumerate(art):
        for x, ch in enumerate(row):
            if ch in pal:
                arr[y, x], mask[y, x] = pal[ch], True
    return arr, mask


class PickupWidget:
    """GARBAGE / RECYCLE / GREEN labels on pickup days, and from 17:00 the evening before with TMRW in front.
    Compact: the same labels in the tiny font. ``style: icons``: Richmond's bins instead of labels (garbage cart,
    Blue Box, Green Cart)."""

    EVE_HOUR = 17

    def __init__(self, bar, spec, schedule):
        self.bar = bar
        self.fs = bar.fontset(spec)
        self.col = bar.colours(spec)
        self.schedule = schedule
        self.sp = sb.spacing({**spec, "type": "pickup"})
        self.icons = spec.get("style") == "icons"
        self._art = {b: bin_icon(b, self.col.get(b.lower() + "_icon", (150, 150, 150))) for b in BIN_ART} \
            if self.icons else {}
        self.eve = spec.get("evening", "on") == "on"
        self._key = None
        self._bins, self._tmrw = (), False

    def _which(self, ctx):
        """(bins, tomorrow?) for now: today's pickup, else tomorrow's after 17:00 (worked out once a minute)."""
        key = (ctx.today, int(ctx.now // 60))
        if key != self._key:
            self._key = key
            bins, tmrw = tuple(self.schedule.get(ctx.today, ())), False
            if not bins and self.eve:
                t = datetime.datetime.fromtimestamp(ctx.now)
                if t.hour >= self.EVE_HOUR:
                    nxt = (datetime.date.fromisoformat(ctx.today) + datetime.timedelta(days=1)).isoformat()
                    bins, tmrw = tuple(self.schedule.get(nxt, ())), True
            if self.icons:
                bins = tuple(b for b in bins if b in self._art)      # a bin with no art takes no room
            self._bins, self._tmrw = bins, tmrw
        return self._bins, self._tmrw

    def _lead(self):
        return text_w(self.fs.small, "TMRW") + self.sp["lead"] if self._tmrw else 0

    def _labels_w(self, font):
        return sum(text_w(font, b) + 2 * self.sp["chip_pad"] for b in self._bins) + self.sp["chip_gap"] * (len(self._bins) - 1)

    def forms(self, ctx):
        bins, _ = self._which(ctx)
        if not bins:
            return []
        if self.icons:
            return [self._lead() + sum(self._art[b][1].shape[1] for b in bins) + self.sp["bin_gap"] * (len(bins) - 1)]
        return [self._lead() + self._labels_w(self.fs.main), self._lead() + self._labels_w(self.fs.small)]

    def draw(self, canvas, x, y, w, h, ctx, form):
        bins, tmrw = self._bins, self._tmrw
        cursor = x
        if tmrw:
            graphics.DrawText(canvas, self.fs.small, cursor, y + self.fs.tbase + self.sp["tmrw_y"], self.bar.c(self.fs.dim), "TMRW")
            cursor += self._lead()
        if self.icons:
            for b in bins:
                arr, mask = self._art[b]
                canvas.Blit(arr, cursor, y + 2 + self.sp["bins_y"], mask)
                cursor += arr.shape[1] + self.sp["bin_gap"]
            return
        big = form == 0
        font = self.fs.main if big else self.fs.small
        pad = self.sp["chip_pad"]
        y += self.sp["labels_y"]
        for b in bins:
            bw = text_w(font, b) + 2 * pad
            if big:
                canvas.FillRect(cursor, y + self.fs.chip_top, bw, self.fs.chip_h, self.col.get(b.lower(), (50, 50, 50)))
                graphics.DrawText(canvas, font, cursor + pad, y + self.fs.base, self.bar.c(self.fs.ink), b)
            else:
                canvas.FillRect(cursor, y + self.fs.schip_top, bw, self.fs.schip_h, self.col.get(b.lower(), (50, 50, 50)))
                graphics.DrawText(canvas, font, cursor + pad, y + self.fs.tbase, self.bar.c(self.fs.ink), b)
            cursor += bw + self.sp["chip_gap"]


class InProgressWidget:
    """What's on now with its title: events (blue) and Focus Time (grey), taking turns every 15 s with a 0.5 s slide.
    Fills the room the others leave."""

    PAGE_SEC, SLIDE_SEC = 15.0, 0.5

    def __init__(self, bar, spec):
        self.bar = bar
        self.fs = bar.fontset(spec)
        self.col = bar.colours(spec)
        sp = sb.spacing({**spec, "type": "calendar"})
        self.pad, self.chip_y, self.text_y = sp["chip_pad"], sp["chip_y"], sp["text_y"]
        self.page_index = 0
        self.page_start_time = time.time()
        self.anim_start_time = 0.0
        self.is_animating = False

    def forms(self, ctx):
        msgs = self.bar.feed.now_on
        return [min(60, text_w(self.fs.main, _msg(msgs[0])[0]) + self.pad + 1)] if msgs else []

    def fill(self, ctx):
        return bool(self.bar.feed.now_on)

    def want(self, ctx):
        """The room its longest title would like (the bar gives optional extras only what's left after this)."""
        return max((text_w(self.fs.main, _msg(m)[0]) + self.pad + 1 for m in self.bar.feed.now_on), default=0)

    def draw(self, canvas, x, y, w, h, ctx, form):
        msgs = self.bar.feed.now_on
        if not msgs:
            return
        bar, font, now = self.bar, self.fs.main, ctx.now
        if len(msgs) > 1 and now - self.page_start_time > self.PAGE_SEC and not self.is_animating:
            self.is_animating, self.anim_start_time = True, now
        if self.is_animating:
            progress = (now - self.anim_start_time) / self.SLIDE_SEC
            if progress >= 1.0:
                self.is_animating = False
                self.page_index = (self.page_index + 1) % len(msgs)
                self.page_start_time = now
            else:
                cur, _ = _msg(msgs[self.page_index % len(msgs)])
                nxt, kind = _msg(msgs[(self.page_index + 1) % len(msgs)])
                canvas.FillRect(x, y + self.fs.chip_top + self.chip_y, w, self.fs.chip_h, self.col["focus"] if kind == "focus" else self.col["event"])
                off = int(w * progress)
                ty = y + self.fs.base + self.text_y
                graphics.DrawText(canvas, font, x + self.pad - off, ty, bar.c(self.fs.ink), cur)
                graphics.DrawText(canvas, font, x + self.pad + w - off, ty, bar.c(self.fs.ink), nxt)
                return
        text, kind = _msg(msgs[self.page_index % len(msgs)])
        canvas.FillRect(x, y + self.fs.chip_top + self.chip_y, w, self.fs.chip_h, self.col["focus"] if kind == "focus" else self.col["event"])
        graphics.DrawText(canvas, font, x + self.pad, y + self.fs.base + self.text_y, bar.c(self.fs.ink), text)


def _msg(m):
    if isinstance(m, dict):
        return m.get("text", ""), m.get("type", "normal")
    return m, "normal"


# --- weather, sun, clocks -----------------------------------------------------------------------------------------
ICON = 13                                                             # the weather icon's size
SKY = (130, 190, 255)
_ANIM = {}
STALE_WEATHER_SEC = 3 * 3600


def _falling(px, m):
    """The rain and snow pixels (each kept in its own colour) and the rows they fall through: from just under the
    cloud to the icon's bottom. None for an icon with nothing falling."""
    sels = []
    for colour in (wx_icons.RAIN, wx_icons.SNOW):
        sel = m & (px == np.array(colour, np.uint8)).all(axis=2)
        if sel.any():
            sels.append((sel, colour))
    if not sels:
        return None
    every = np.logical_or.reduce([s for s, _ in sels])
    rows = np.flatnonzero(every.any(axis=1))
    rest = np.flatnonzero((m & ~every)[:rows[0]].any(axis=1))
    top = int(rest[-1]) + 1 if len(rest) else int(rows[0])
    return sels, every, min(top, int(rows[0])), px.shape[0] - 1


def _pad(p, k, w):
    """Widen a frame to ``w`` columns (room for the cloud to drift without losing an edge)."""
    pp = np.zeros((p.shape[0], w, 3), np.uint8)
    kk = np.zeros((k.shape[0], w), bool)
    pp[:, :p.shape[1]], kk[:, :k.shape[1]] = p, k
    return pp, kk


def anim_frames(kind, night):
    """Frames of the bar's weather icon (wx_icons' 13 px art, moving a little), played at 4 a second: rays pulse on
    the sun, rain and snow fall a row a frame (one frame per row of their fall, so the loop is seamless), clouds
    drift a pixel and back, a bolt flashes, stars twinkle by the moon. Built once per kind; each 14 px wide."""
    key = (kind, bool(night))
    if key in _ANIM:
        return _ANIM[key]
    px, m = wx_icons.icon(kind, ICON, night)
    W = ICON + 1
    frames = []
    falling = _falling(px, m)
    if falling is not None:
        sels, every, r0, r1 = falling
        span = r1 - r0 + 1
        for f in range(max(2, span)):
            p, k = px.copy(), m.copy()
            p[every], k[every] = 0, False
            for sel, colour in sels:
                shifted = np.zeros_like(sel)
                for y in range(r0, r1 + 1):
                    shifted[r0 + (y - r0 + f) % span] |= sel[y]
                p[shifted], k[shifted] = colour, True
            if kind == "thunder" and f % 2:
                bolt = (px == np.array(wx_icons.BOLT, np.uint8)).all(axis=2) & m
                p[bolt], k[bolt] = 0, False
            frames.append(_pad(p, k, W))
    elif kind == "clear" and not night:
        ray = (px == np.array(wx_icons.SUN_RAY, np.uint8)).all(axis=2) & m
        for f in range(2):
            p = px.copy()
            if f:
                p[ray] = (p[ray] * 0.45).astype(np.uint8)
            frames.append(_pad(p, m, W))
    elif kind == "clear" and night:
        for f in range(6):
            p, k = px.copy(), m.copy()
            for i, (sx, sy) in enumerate(((11, 2), (1, 9), (10, 10))):
                ph = (f + 2 * i) % 6
                if ph < 3:
                    p[sy, sx] = ((230, 230, 255), (140, 140, 170), (70, 70, 90))[ph]
                    k[sy, sx] = True
            frames.append(_pad(p, k, W))
    elif kind in ("pcloudy", "mcloudy", "cloudy", "fog"):
        for f in range(8):                               # a pixel to the right for a second, then back
            p, k = _pad(px, m, W)
            if f >= 4:
                p, k = np.roll(p, 1, axis=1), np.roll(k, 1, axis=1)
            frames.append((p, k))
    else:
        frames.append(_pad(px, m, W))
    _ANIM[key] = frames
    return frames


DEG_MASK = np.array([[0, 1, 0], [1, 0, 1], [0, 1, 0]], bool)     # the degree sign, the same in every font


class WeatherWidget:
    """An animated icon, the temperature, and (``detail``) two small lines: what's coming (``RAIN 2PM``) or the
    condition now, and today's high and low. Compact: the icon and the temperature."""

    def __init__(self, bar, spec):
        self.bar = bar
        self.fs = bar.fontset(spec)
        self.col = bar.colours(spec)
        self.detail = spec.get("text", "detail") == "detail"
        self.sp = sb.spacing({**spec, "type": "weather"})
        self._raw = None
        self._at = 0.0
        self.data = None                 # {"kind", "night", "temp", "l1", "l2"} or None

    def _refresh(self, now):
        raw = self.bar.loader.get_data("weather") if self.bar.loader else None
        if raw is self._raw and 0 <= now - self._at < 60:
            return self.data
        self._raw, self._at = raw, now
        self.data = None
        if not isinstance(raw, dict) or now - float(raw.get("_fetched_utc") or 0) > STALE_WEATHER_SEC:
            return None
        cur = raw.get("current") or {}
        if cur.get("temp_c") is None:
            return None
        if cur.get("icon_code") is None:                   # no icon code: a plain cloud, never a made-up sun
            kind, night = "cloudy", False
        else:
            kind, night = wx_icons.kind_of(cur.get("icon_code"), cur.get("is_night"))
        temp = int(round(float(cur["temp_c"])))
        l1 = (cur.get("weather_text") or "").upper()
        wet = kind in ("showers", "rain", "heavy", "snow", "flurries", "mix", "thunder")
        if not wet:
            for h in (raw.get("px") or {}).get("hours") or []:
                t = h.get("t") or 0
                if t + 3600 <= now or t > now + 12 * 3600:      # this hour counts too
                    continue
                hk, _ = wx_icons.kind_of(h.get("code"), False)
                if hk in ("showers", "rain", "heavy", "snow", "flurries", "mix", "thunder") and (h.get("pop") or 0) >= 40:
                    what = "SNOW" if hk in ("snow", "flurries") else "RAIN"
                    hh = datetime.datetime.fromtimestamp(t).hour
                    l1 = f"{what} {hh % 12 or 12}{'AM' if hh < 12 else 'PM'}"
                    break
        if len(l1) > 13:
            l1 = l1[:12].rstrip() + "."
        day = (raw.get("daily") or [{}])[0] or {}
        hi, lo = day.get("hi"), day.get("lo")
        l2 = " ".join(s for s in (f"H{hi}" if hi is not None else "", f"L{lo}" if lo is not None else "") if s)
        self.data = {"kind": kind, "night": night, "temp": f"{temp}", "l1": l1, "l2": l2}
        return self.data

    def _temp_w(self, d):
        return text_w(self.fs.main, d["temp"]) + self.sp["deg_gap"] + DEG_MASK.shape[1] + 1

    def forms(self, ctx):
        d = self._refresh(ctx.now)
        if not d:
            return []
        small = ICON + self.sp["icon_gap"] + self._temp_w(d)
        if not self.detail or not (d["l1"] or d["l2"]):
            return [small]
        tt = self.fs.small
        if not self.fs.two_lines:
            return [small + self.sp["detail_gap"] + text_w(tt, d["l1"] or d["l2"]), small]
        return [small + self.sp["detail_gap"] + max(text_w(tt, d["l1"]), text_w(tt, d["l2"])), small]

    def draw(self, canvas, x, y, w, h, ctx, form):
        d = self.data
        if not d:
            return
        frames = anim_frames(d["kind"], d["night"])
        px, m = frames[int(ctx.now * 4) % len(frames)]
        sp = self.sp
        canvas.Blit(px, x, y + sp["icon_y"], mask=m)
        bar, f, tt = self.bar, self.fs.main, self.fs.small
        cx = x + ICON + sp["icon_gap"]
        cx += graphics.DrawText(canvas, f, cx, y + self.fs.base + sp["temp_y"], bar.c(self.fs.ink), d["temp"])
        cx += sp["deg_gap"]                                # past the font's own advance
        canvas.BlitMask(DEG_MASK, cx, y + self.fs.deg_top + sp["temp_y"] + sp["deg_y"], self.fs.ink)
        cx += DEG_MASK.shape[1] + 1
        if form == 0 and self.detail:
            cx += sp["detail_gap"]
            dy = y + sp["detail_y"]
            if self.fs.two_lines:
                graphics.DrawText(canvas, tt, cx, dy + self.fs.l1, bar.c(self.col["detail"]), d["l1"])
                graphics.DrawText(canvas, tt, cx, dy + self.fs.l2, bar.c(self.fs.dim), d["l2"])
            else:                                       # a small font too tall for two lines: the first only
                graphics.DrawText(canvas, tt, cx, dy + self.fs.tbase, bar.c(self.col["detail"]), d["l1"] or d["l2"])


SUN_ART = ("...#...", ".#...#.", "..###..", "#######")


def _art_mask(rows):
    return np.array([[ch == "#" for ch in r] for r in rows], bool)


SUN_MASK = _art_mask(SUN_ART)


class SunWidget:
    """Whichever is next, sunrise or sunset, and its time (``SET 17:14``); compact: the icon and the time."""

    def __init__(self, bar, spec):
        self.bar = bar
        self.fs = bar.fontset(spec)
        self.col = bar.colours(spec)
        self.sp = sb.spacing({**spec, "type": "sun"})
        self._raw = None
        self._at = 0.0
        self.data = None                 # ("SET" | "RISE", "HH:MM")

    def _refresh(self, now):
        raw = self.bar.loader.get_data("weather") if self.bar.loader else None
        if raw is self._raw and 0 <= now - self._at < 30:
            return self.data
        self._raw, self._at, self.data = raw, now, None
        if not isinstance(raw, dict) or now - float(raw.get("_fetched_utc") or 0) > STALE_WEATHER_SEC:
            return None
        px = raw.get("px")
        if not isinstance(px, dict) or px.get("sunrise_min") is None or px.get("sunset_min") is None:
            return None
        off = float(px.get("utc_offset_h", -7))
        minute = int((now + off * 3600) % 86400 // 60)
        rise, sset = int(px["sunrise_min"]), int(px["sunset_min"])
        which, m = ("RISE", rise) if minute < rise or minute >= sset else ("SET", sset)
        self.data = (which, f"{m // 60:02d}:{m % 60:02d}")
        return self.data

    def forms(self, ctx):
        d = self._refresh(ctx.now)
        if not d:
            return []
        base = SUN_MASK.shape[1] + self.sp["icon_gap"] + text_w(self.fs.main, d[1])
        return [base + max(0, text_w(self.fs.small, d[0] + " ") + self.sp["label_time_extra"]), base]

    def draw(self, canvas, x, y, w, h, ctx, form):
        d = self.data
        if not d:
            return
        sp = self.sp
        canvas.BlitMask(SUN_MASK, x, y + self.fs.base - SUN_MASK.shape[0] + sp["icon_y"],      # on the baseline
                        self.col["sunset"] if d[0] == "SET" else self.col["sunrise"])
        cx = x + SUN_MASK.shape[1] + sp["icon_gap"]
        if form == 0:
            cx += max(0, graphics.DrawText(canvas, self.fs.small, cx, y + self.fs.base + sp["label_y"], self.bar.c(self.fs.dim), d[0] + " ")
                      + sp["label_time_extra"])
        graphics.DrawText(canvas, self.fs.main, cx, y + self.fs.base + sp["time_y"], self.bar.c(self.fs.ink), d[1])


class ClockWidget:
    """A second clock: ``TYO 06:22`` (Tokyo by default)."""

    ZONES = {"tokyo": ("Asia/Tokyo", "TYO"), "london": ("Europe/London", "LON"), "new_york": ("America/New_York", "NYC"),
             "toronto": ("America/Toronto", "TOR"), "sydney": ("Australia/Sydney", "SYD")}

    def __init__(self, bar, spec):
        self.bar = bar
        self.fs = bar.fontset(spec)
        self.col = bar.colours(spec)
        zone, self.label = self.ZONES.get(spec.get("zone", "tokyo"), self.ZONES["tokyo"])
        self.sp = sb.spacing({**spec, "type": "clock"})
        self.extra = self.sp["label_time_extra"]
        try:
            self.tz = ZoneInfo(zone)
        except Exception:
            self.tz = None
        self._minute = None
        self.text = ""

    def forms(self, ctx):
        if self.tz is None:
            return []
        minute = int(ctx.now // 60)
        if minute != self._minute:
            self._minute = minute
            self.text = datetime.datetime.fromtimestamp(ctx.now, self.tz).strftime("%H:%M")
        return [max(0, text_w(self.fs.small, self.label + " ") + self.extra) + text_w(self.fs.main, self.text)]   # no form without the city

    def draw(self, canvas, x, y, w, h, ctx, form):
        cx = x + max(0, graphics.DrawText(canvas, self.fs.small, x, y + self.fs.base + self.sp["label_y"],
                                          self.bar.c(self.fs.dim), self.label + " ") + self.extra)
        graphics.DrawText(canvas, self.fs.main, cx, y + self.fs.base + self.sp["time_y"], self.bar.c(self.fs.ink), self.text)


class MarketWidget:
    """Whether the stock market (NYSE/TSX hours, 9:30 to 16:00 New York time on weekdays; holidays not known) is open:
    ``OPEN BELL 2:12`` or ``CLOSED OPENS 0:30`` / ``OPENS MON``. Compact: the chip alone."""

    def __init__(self, bar, spec):
        self.bar = bar
        self.fs = bar.fontset(spec)
        self.col = bar.colours(spec)
        self.weekends = spec.get("weekends", "hide") == "show"
        self.sp = sb.spacing({**spec, "type": "market"})
        try:
            self.tz = ZoneInfo("America/New_York")
        except Exception:
            self.tz = None
        self._at = -1
        self.data = None                 # (open?, text) or None

    def _refresh(self, now):
        sec = int(now)
        if sec == self._at:
            return self.data
        self._at = sec
        self.data = None
        if self.tz is None:
            return None
        t = datetime.datetime.fromtimestamp(now, self.tz)
        wd = t.weekday()
        o, c = t.replace(hour=9, minute=30, second=0, microsecond=0), t.replace(hour=16, minute=0, second=0, microsecond=0)
        if wd < 5 and o <= t < c:
            self.data = (True, "BELL " + _hm(c - t))
            return self.data
        if wd >= 5 and not self.weekends:
            return None
        nxt = o if (wd < 5 and t < o) else None
        if nxt is None:
            d = t + datetime.timedelta(days=1)
            while d.weekday() >= 5:
                d += datetime.timedelta(days=1)
            nxt = d.replace(hour=9, minute=30, second=0, microsecond=0)
        left = nxt - t
        self.data = (False, "OPENS " + (_hm(left) if left < datetime.timedelta(hours=12)
                                         else DAYS[nxt.weekday()]))
        return self.data

    def _chip(self, d):
        return "OPEN" if d[0] else "CLOSED"

    def forms(self, ctx):
        d = self._refresh(ctx.now)
        if not d:
            return []
        chip = text_w(self.fs.small, self._chip(d)) + 2 * self.sp["chip_pad"]
        return [chip + self.sp["chip_gap"] + text_w(self.fs.small, d[1]), chip]

    def draw(self, canvas, x, y, w, h, ctx, form):
        d = self.data
        if not d:
            return
        tt = self.fs.small
        label = self._chip(d)
        cw = text_w(tt, label) + 2 * self.sp["chip_pad"]
        cy = y + self.sp["chip_y"]
        canvas.FillRect(x, cy + self.fs.schip_top, cw, self.fs.schip_h, self.col["open"] if d[0] else self.col["closed"])
        graphics.DrawText(canvas, tt, x + self.sp["chip_pad"], cy + self.fs.tbase, self.bar.c(self.fs.ink), label)
        if form == 0:
            graphics.DrawText(canvas, tt, x + cw + self.sp["chip_gap"], y + self.fs.tbase + self.sp["text_y"],
                              self.bar.c(self.fs.dim), d[1])


def _hm(delta):
    m = -int(-delta.total_seconds() // 60)               # rounded up: the last minute reads 0:01, not 0:00
    return f"{m // 60}:{m % 60:02d}"


# --- alert icons, system health -----------------------------------------------------------------------------------
def _art(*rows):
    return np.array([[ch == "#" for ch in r] for r in rows], bool)


# 9 x 9 icons for the alert screens, each with its own colour
ALERT_ICONS = (
    ("weather", (255, 190, 0), _art("....#....", "...###...", "...#.#...", "..##.##..", "..##.##..",
                                    ".###.###.", ".#######.", "####.####", "#########")),
    ("naad", (255, 60, 60), _art("#.......#", "#..###..#", "#.#...#.#", "#.#.#.#.#", "#.#.#.#.#",
                                 "#.#...#.#", "#..###..#", "#.......#", "....#....")),
    ("quakes", (255, 120, 40), _art(".........", "....#....", "...#.#...", "#..#.#..#", ".##...##.",
                                    ".....#...", ".........", "#########", ".........")),
    ("tsunami", (60, 160, 255), _art("..####...", ".#....#..", "#..##..#.", "#.#..#...", "....#....",
                                     ".........", "##.##.##.", ".##.##.##", ".........")),
    ("wildfire", (255, 100, 0), _art("....#....", "...##....", "...###...", "..####.#.", ".#####.#.",
                                     ".#######.", "####.####", "###...###", ".#######.")),
    ("roads", (255, 140, 0), _art("....#....", "....#....", "...###...", "...#.#...", "..#####..",
                                  "..#...#..", ".#######.", ".#.....#.", "#########")),
)
DIM = (45, 45, 45)


class AlertIconsWidget:
    """One small icon per alert screen with something live (weather alert, Alert Ready, earthquake, tsunami,
    wildfire, DriveBC), in its colour. ``show: always``: every icon, dim when there's nothing."""

    def __init__(self, bar, spec):
        self.bar = bar
        self.fs = bar.fontset(spec)
        self.col = bar.colours(spec)
        self.always = spec.get("show") == "always"
        sp = sb.spacing({**spec, "type": "alert_icons"})
        self.icon_gap, self.icons_y = sp["icon_gap"], sp["icons_y"]
        self._at = -10.0
        self.lit = ()

    def _active(self, key):
        scr = self.bar.screen
        if scr is None:
            return False
        if key == "weather":
            src = getattr(scr, "weather_alerts", None)
        else:
            src = (getattr(scr, "bc", None) or {}).get(key)
        return bool(src is not None and src.active())

    def _refresh(self, now):
        if now - self._at >= 2.0 or now < self._at:
            self._at = now
            lit = []
            for key, _c, _m in ALERT_ICONS:
                try:
                    if self._active(key):
                        lit.append(key)
                except Exception:
                    pass
            self.lit = tuple(lit)
        return self.lit

    def _shown(self):
        return [a for a in ALERT_ICONS if self.always or a[0] in self.lit]

    def forms(self, ctx):
        self._refresh(ctx.now)
        n = len(self._shown())
        return [n * 9 + self.icon_gap * (n - 1)] if n else []

    def draw(self, canvas, x, y, w, h, ctx, form):
        cx = x
        for key, colour, mask in self._shown():
            canvas.BlitMask(mask, cx, y + 3 + self.icons_y, colour if key in self.lit else self.col["off"])
            cx += 9 + self.icon_gap


class HealthWidget:
    """What's wrong, if anything: no data from the hub for 10 min (``SYNC 14M``), the weather over 2 h old
    (``WX 3H``), the Pi under-voltage (``PWR``) or hot (``HOT 78``). ``show: always`` adds a green OK when all's well."""

    SYNC_SEC, WEATHER_SEC, HOT_C, PWR_SEC, NO_DATA_SEC = 600, 7200, 75, 600, 180

    def __init__(self, bar, spec):
        self.bar = bar
        self.fs = bar.fontset(spec)
        self.col = bar.colours(spec)
        self.born = time.time()
        self.always = spec.get("show") == "always"
        self.sp = sb.spacing({**spec, "type": "health"})
        self._at = -100.0
        self.problems = []                     # [(text, colour)]

    @staticmethod
    def _age(sec):
        return f"{int(sec // 3600)}H" if sec >= 3600 else f"{int(sec // 60)}M"

    def _refresh(self, now):
        if 0 <= now - self._at < 5.0:
            return self.problems
        self._at = now
        out = []
        mtimes = getattr(self.bar.loader, "mtimes", None) or {}
        if not mtimes and self.bar.loader is not None and now - self.born > self.NO_DATA_SEC:
            out.append(("NO DATA", (230, 50, 50)))             # up for minutes and nothing from the hub at all
        if mtimes:
            newest = max(mtimes.values())
            if now - newest > self.SYNC_SEC:
                out.append(("SYNC " + self._age(now - newest), (230, 50, 50)))
            wx = mtimes.get("weather")
            if wx and now - wx > self.WEATHER_SEC and now - newest <= self.SYNC_SEC:
                out.append(("WX " + self._age(now - wx), (230, 160, 0)))
        try:
            from display import pihealth
            pi = {} if self.bar.preview else pihealth.snapshot()
        except Exception:
            pi = {}
        last = pi.get("undervoltage_last")
        if pi.get("undervoltage_now") or (last and 0 <= now - last < self.PWR_SEC):    # sags last seconds: keep 10 min
            out.append(("PWR", (230, 50, 50)))
        if (pi.get("temp_c") or 0) >= self.HOT_C:
            out.append((f"HOT {int(pi['temp_c'])}", (230, 160, 0)))
        self.problems = out
        return out

    def forms(self, ctx):
        probs = self._refresh(ctx.now)
        if not probs:
            return [self.sp["dot_gap"] + text_w(self.fs.small, "OK")] if self.always else []
        tt = self.fs.small
        return [self.sp["dot_gap"] + sum(text_w(tt, t) for t, _ in probs) + self.sp["item_gap"] * (len(probs) - 1)]     # a warning keeps its words

    def draw(self, canvas, x, y, w, h, ctx, form):
        probs = self.problems
        tt, sp = self.fs.small, self.sp
        dot = y + self.fs.tbase - 4 + sp["dot_y"]                # centred on the small text's digits
        ty = y + self.fs.tbase + sp["text_y"]
        if not probs:
            canvas.FillRect(x, dot, 2, 3, self.col["ok"])
            graphics.DrawText(canvas, tt, x + sp["dot_gap"], ty, self.bar.c(self.col["ok"]), "OK")
            return
        canvas.FillRect(x, dot, 2, 3, probs[0][1])
        cx = x + sp["dot_gap"]
        for text, colour in probs:
            cx += graphics.DrawText(canvas, tt, cx, ty, self.bar.c(colour), text) + sp["item_gap"]


# --- rooms: indoor temperatures from Home Assistant -----------------------------------------------------------------
def _room_layers(name):
    """A room icon as [(mask, colour)] drawn in turn; colour None: the widget's icon colour."""
    if name in rooms_mod.ROOM_ICONS:
        return [(_art(*rooms_mod.ROOM_ICONS[name]), None)]
    if name in rooms_mod.COLOUR_ICONS:
        ic = rooms_mod.COLOUR_ICONS[name]
        rows = ic["rows"]
        return [(np.array([[ch == key for ch in r] for r in rows], bool), sb.hex_rgb(hexc))
                for key, hexc in ic["palette"].items() if any(key in r for r in rows)]
    return None


ROOM_ICON_LAYERS = {n: _room_layers(n) for n in rooms_mod.ICON_NAMES}
FLAME_MASK = _art(".#.", ".##", "###", "###", ".#.")
STALE_INDOOR_SEC = 30 * 60
GAUGE_TRACK = (40, 40, 40)


def outlined_text(canvas, font, x, base, colour, text, outline=None):
    """Text with an optional 1-px outline (all eight neighbours) in ``outline``; returns the text's advance."""
    if outline:
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if dx or dy:
                    graphics.DrawText(canvas, font, x + dx, base + dy, outline, text)
    return graphics.DrawText(canvas, font, x, base, colour, text)


def heat_level(pct):
    """A heater's output (0-100 %) as a gauge of 1-5 while it's heating; no figure: full."""
    if not isinstance(pct, (int, float)) or isinstance(pct, bool):
        return 5
    return max(1, min(5, -(-int(round(pct)) // 20)))


class RoomsWidget:
    """Indoor temperatures (data/indoor.json, from Home Assistant): per room an icon, a label and the temperature
    (``21.5°``), and a flame while it's heating. ``show: cycle``: one room at a time, sliding to the next every
    ``dwell_s`` (the bar's shared-slot timing); ``all``: side by side. Compact: the icon (or the label when there's
    no icon) and a whole-degree temperature. Rooms Home Assistant doesn't report right now are left out."""

    def __init__(self, bar, spec):
        self.bar = bar
        self.fs = bar.fontset(spec)
        self.col = bar.colours(spec)
        self.grid = spec.get("show") == "grid"
        self.cycle = spec.get("show", "cycle") not in ("all", "grid")
        self.slot_turn = None              # in the bar's shared slot: which turn there (one room per turn)
        self.decimals = spec.get("decimals", "one") != "none"
        self.flame = spec.get("heating", "flame") != "off"
        self.sp = sb.spacing({**spec, "type": "rooms"})
        chosen = spec.get("rooms")
        # None: every room Home Assistant reports; a list (even an empty one): those rooms
        self.chosen = [r for r in chosen if isinstance(r, dict) and isinstance(r.get("id"), str)] \
            if isinstance(chosen, list) else None
        self._raw = None
        self._at = -100.0
        self.rooms = []                    # [{"icon": mask | None, "label", "full", "short", "heating", "w": [full, compact]}]
        self.cells = []                    # grid: the first four rooms in place (None: not reported now)
        self.is_animating = False

    def _room(self, data, spec):
        name, eid = data.get("name") or "", data["id"]
        label = spec.get("label") if isinstance(spec.get("label"), str) else rooms_mod.auto_label(name, eid)
        icon = spec.get("icon") if isinstance(spec.get("icon"), str) else rooms_mod.auto_icon(name, eid)
        t = float(data["temp"])
        heats = data.get("heating")
        r = {"icon": ROOM_ICON_LAYERS.get(icon), "label": label.upper()[:rooms_mod.LABEL_MAX],
             "full": f"{t:.1f}" if self.decimals else f"{round(t)}", "short": f"{round(t)}",
             "heating": bool(heats), "flame": self.flame and heats is not None,
             "level": heat_level(data.get("heat_pct")) if heats else 0,
             "outline": sb.hex_rgb(spec.get("outline")) if spec.get("outline") else None}
        main, small, sp = self.fs.main, self.fs.small, self.sp
        icon_w = r["icon"][0][0].shape[1] + sp["icon_gap"] if r["icon"] is not None else 0
        label_w = text_w(small, r["label"]) + sp["label_gap"] if r["label"] else 0
        tail = DEG_MASK.shape[1] + (sp["flame_gap"] + FLAME_MASK.shape[1] if r["flame"] else 0)
        full = icon_w + label_w + text_w(main, r["full"]) + sp["deg_gap"] + tail
        compact = (icon_w or label_w) + text_w(main, r["short"]) + sp["deg_gap"] + tail
        r["w"] = [full, compact]
        return r

    def _refresh(self, now):
        raw = self.bar.loader.get_data("indoor") if self.bar.loader else None
        if raw is self._raw and 0 <= now - self._at < 30:
            return self.rooms
        self._raw, self._at, self.rooms, self.cells = raw, now, [], []
        if not isinstance(raw, dict) or not 0 <= now - float(raw.get("_fetched_utc") or 0) <= STALE_INDOOR_SEC:
            return self.rooms
        have = {r["id"]: r for r in raw.get("rooms") or []
                if isinstance(r, dict) and isinstance(r.get("id"), str) and isinstance(r.get("temp"), (int, float))}
        picks = [(have[s["id"]], s) for s in self.chosen if s["id"] in have] if self.chosen is not None else \
            [(r, {}) for r in have.values()]
        self.rooms = [self._room(d, s) for d, s in picks]
        if self.grid:                       # the first four in the list keep their places, gaps for unreported ones
            order = self.chosen if self.chosen is not None else [{"id": r["id"]} for r in raw.get("rooms") or []
                                                                 if isinstance(r, dict) and r.get("id") in have]
            self.cells = [self._room(have[s["id"]], s) if s["id"] in have else None for s in order[:4]]
            if not any(self.cells):
                self.rooms = []
        return self.rooms

    # -- the grid: the townhouse, then four rooms two up and two down, a heat gauge before each heating one --------
    def _grid_cols(self, form):
        """[(column x after the icon, column width)] for the two columns, and the whole width."""
        small = self.fs.small
        sp = self.sp
        gauge = 1 + sp["grid_gauge_gap"] if self.flame else 0
        out, x = [], ROOM_ICON_LAYERS["townhouse"][0][0].shape[1] + sp["grid_icon_gap"]
        for col in (0, 1):
            texts = [c["full"] if form == 0 else c["short"] for c in self.cells[col::2] if c]
            w = gauge + max((text_w(small, t) for t in texts), default=0)
            out.append((x, w))
            x += w + sp["grid_col_gap"]
        return out, x - sp["grid_col_gap"]

    def _draw_grid(self, canvas, x, y, form):
        fs = self.fs
        for m, colour in ROOM_ICON_LAYERS["townhouse"]:
            canvas.BlitMask(m, x, y + (BAR_H - m.shape[0]) // 2 + self.sp["grid_icon_y"], colour or self.col["icon"])
        cols, _ = self._grid_cols(form)
        dh = min(5, fs.small.baseline)                         # the digits' height (tom-thumb: 5)
        for i, c in enumerate(self.cells):
            if c is None:
                continue
            cx, _w = cols[i % 2]
            base = y + (fs.l1 if i < 2 else fs.l2) + self.sp["grid_text_y"]
            if self.flame:
                if c["level"]:
                    canvas.FillRect(x + cx, base - dh, 1, dh, GAUGE_TRACK)
                    n = max(1, round(c["level"] * dh / 5))
                    canvas.FillRect(x + cx, base - n, 1, n, self.col["heating"])
                cx += 1 + self.sp["grid_gauge_gap"]
            outlined_text(canvas, fs.small, x + cx, base, self.bar.c(fs.ink), c["full"] if form == 0 else c["short"],
                          c["outline"] and self.bar.c(c["outline"]))

    def forms(self, ctx):
        rooms = self._refresh(ctx.now)
        self.is_animating = False
        if not rooms:
            return []
        if self.grid:
            return [self._grid_cols(0)[1], self._grid_cols(1)[1]]
        if self.cycle:
            if len(rooms) > 1:
                dwell, slide = self.bar.dwell, self.bar.slide
                self.is_animating = slide > 0 and (ctx.now % dwell) > dwell - slide - 0.6
            return [max(r["w"][0] for r in rooms), max(r["w"][1] for r in rooms)]
        gaps = self.sp["room_gap"] * (len(rooms) - 1)
        return [sum(r["w"][0] for r in rooms) + gaps, sum(r["w"][1] for r in rooms) + gaps]

    def _draw_room(self, canvas, x, y, r, form):
        bar, fs, sp = self.bar, self.fs, self.sp
        cx = x
        if r["icon"] is not None:
            for m, colour in r["icon"]:
                canvas.BlitMask(m, cx, y + (BAR_H - m.shape[0]) // 2 + sp["icon_y"], colour or self.col["icon"])
            cx += r["icon"][0][0].shape[1] + sp["icon_gap"]
        if r["label"] and (form == 0 or r["icon"] is None):
            cx += graphics.DrawText(canvas, fs.small, cx, y + fs.tbase + sp["label_y"], bar.c(self.col["label"]), r["label"]) + sp["label_gap"]
        ty = y + sp["temp_y"]
        cx += outlined_text(canvas, fs.main, cx, ty + fs.base, bar.c(fs.ink), r["full"] if form == 0 else r["short"],
                            r["outline"] and bar.c(r["outline"])) + sp["deg_gap"]
        canvas.BlitMask(DEG_MASK, cx, ty + fs.deg_top + sp["deg_y"], fs.ink)
        cx += DEG_MASK.shape[1] + sp["flame_gap"]
        if r["flame"] and r["heating"]:                     # on the baseline
            canvas.BlitMask(FLAME_MASK, cx, y + fs.base - FLAME_MASK.shape[0] + sp["flame_y"], self.col["heating"])

    def draw(self, canvas, x, y, w, h, ctx, form):
        rooms = self.rooms
        if not rooms:
            return
        if self.grid:
            self._draw_grid(canvas, x, y, form)
            return
        if not self.cycle:
            cx = x
            for r in rooms:
                self._draw_room(canvas, cx, y, r, form)
                cx += r["w"][form] + self.sp["room_gap"]
            return
        n = len(rooms)
        if self.slot_turn is not None:             # taking turns with other widgets: the slot slides, one room a turn
            self._draw_room(canvas, x, y, rooms[self.slot_turn % n], form)
            return
        dwell, slide = self.bar.dwell, self.bar.slide
        i = int(ctx.now // dwell) % n
        phase = ctx.now % dwell
        if n > 1 and slide > 0 and phase > dwell - slide:
            off = round(w * (phase - (dwell - slide)) / slide)
            self._draw_room(canvas, x - off, y, rooms[i], form)
            self._draw_room(canvas, x + w - off, y, rooms[(i + 1) % n], form)
        else:
            self._draw_room(canvas, x, y, rooms[i], form)


# --- idle: stars and a pixel cat ----------------------------------------------------------------------------------
CAT_WALK = (
    _art("........#.#.",
         "#.......###.",
         ".#......#.##",
         ".#########..",
         ".#.#...#.#..",
         ".#.#...#.#.."),
    _art("........#.#.",
         "#.......###.",
         ".#......#.##",
         ".#########..",
         "..#.#.#.#...",
         "..#.#.#.#..."),
)
CAT_SIT = _art("........#.#.",
               "........###.",
               "........#.##",
               "...######...",
               "#.#######...",
               ".#########..")
CAT_COLOUR = (210, 140, 70)
CAT_EYE = (120, 230, 120)


class IdleStars:
    """When nothing else shows: a field of twinkling stars and a small cat that walks along the bar, sits for a
    while, and walks back. Stars are placed once per width; each frame is a few dozen pixels."""

    WALK_PX_S, SIT_SEC = 6.0, 8.0

    def __init__(self):
        self._w = None
        self.stars = []                                    # (x, y, phase, period, colour)

    def _layout(self, width):
        if width == self._w:
            return
        self._w = width
        rng = np.random.default_rng(7)
        n = max(4, width // 9)
        xs = rng.choice(np.arange(1, max(2, width - 1)), size=min(n, max(1, width - 2)), replace=False)
        self.stars = [(int(x), int(rng.integers(1, 12)), float(rng.uniform(0, 6.3)), float(rng.uniform(2.5, 6.0)),
                       ((200, 200, 255), (255, 240, 200), (170, 200, 255))[int(rng.integers(0, 3))]) for x in xs]

    def cat_at(self, now, width):
        """(x, facing right?, sitting?, walk frame) for now: walk across, sit, walk back, sit."""
        cw = CAT_SIT.shape[1]
        run = max(1.0, (width - cw) / self.WALK_PX_S)
        cycle = 2 * (run + self.SIT_SEC)
        t = now % cycle
        if t < run:
            return int(t * self.WALK_PX_S), True, False, int(now * 4) % 2
        if t < run + self.SIT_SEC:
            return width - cw, True, True, 0
        t -= run + self.SIT_SEC
        if t < run:
            return width - cw - int(t * self.WALK_PX_S), False, False, int(now * 4) % 2
        return 0, False, True, 0

    def draw(self, canvas, x, y, width, h, now):
        import math
        self._layout(width)
        cat = width >= CAT_SIT.shape[1] + 2                # room for the cat
        cx, right, sitting, frame = self.cat_at(now, width) if cat else (-99, True, True, 0)
        for sx, sy, ph, per, colour in self.stars:
            if cx - 1 <= sx <= cx + 12 and sy >= 6:
                continue                                   # behind the cat
            b = round((0.5 + 0.5 * math.sin(now * 6.283 / per + ph)) * 4) / 4     # a few steps: most frames match
            if b < 0.25:
                continue
            canvas.FillRect(x + sx, y + sy, 1, 1, tuple(int(c * b) for c in colour))
        if not cat:
            return
        mask = CAT_SIT if sitting else CAT_WALK[frame]
        if not right:
            mask = mask[:, ::-1]
        canvas.BlitMask(mask, x + cx, y + h - 1 - mask.shape[0], CAT_COLOUR)
        eye = 9 if right else mask.shape[1] - 1 - 9
        if int(now / 4.0) % 9 != 0 or (now % 4.0) > 0.15:  # a blink now and then
            canvas.FillRect(x + cx + eye, y + h - 1 - mask.shape[0] + 2, 1, 1, CAT_EYE)
