"""The status bar's widgets (display/modules/status.py lays them out).

A widget has ``forms(ctx)``: the widths it can be drawn at, widest first (an empty list: nothing to show now), and
``draw(canvas, x, y, w, h, ctx, form)``, which draws form ``form`` into the box (x, y, w, h); anything outside the
box is cut off. ``fill(ctx)`` True: the widget takes the room the others leave (``w`` is then wider than its form).
``ctx`` carries this frame's time. Data is read through ``bar.feed`` (calendar) and ``bar.loader``; nothing is
re-parsed per frame.
"""

import datetime
import time

from common import status_bar as sb
from display.gfx import graphics

WHITE = (235, 235, 235)
GREY = (120, 120, 120)
RED = (220, 30, 30)
ALERT_RED = (230, 40, 40)
DARK_RED = (90, 0, 0)

# client call types: chip colour (the client calls panel's, lit up), full and compact label
KINDS = {
    "Export": ((24, 62, 109), "EXPORT", "EXP"),
    "Consult": ((147, 42, 42), "CONSULT", "CON"),
    "Review": ((22, 82, 51), "REVIEW", "REV"),
    None: ((70, 70, 70), "MEETING", "MTG"),
}
DAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
LOOKAHEAD_SEC = 7 * 86400
ALERT_BEFORE, ALERT_AFTER, BURST = 10, 120, 30     # the calendar's start alert: 10 s before to 2 min after,
                                                   # fast flashing (20 Hz) for the first 30 s after the start

PICKUP_COLORS = {"GARBAGE": (70, 45, 25), "RECYCLE": (0, 40, 80), "GREEN": (0, 70, 35)}
# a call marked like this (the client calls panel's status markers) isn't happening as booked: not shown, no alert
CALL_OFF = {"done", "postponed", "on hold", "rescheduled", "no show", "pushed"}


def style(kind):
    """(chip colour, full label, compact label) for a call type (None: a meeting). A call type the table doesn't
    know (a new title suffix) still shows as a call, in slate."""
    if kind in KINDS:
        return KINDS[kind]
    word = str(kind).upper()
    return (60, 66, 100), word[:8], word[:3]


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


def _plain(s):
    return (s or "").replace("️", "").lstrip()


def mmss(sec):
    sec = int(sec)
    return f"{sec // 60}:{sec % 60:02d}"


class CalendarFeed:
    """Timed events from calendar.json, parsed once per new file (and the clock checked every frame against them).

    ``meetings``: (start, end, kind) for the Next meeting widget, process blocks and the like left out.
    ``now_on``: what's on now for the In progress widget: [text or {"text", "type": "focus"}]."""

    def __init__(self, config, loader):
        self.loader = loader
        cal = config.modules.get("calendar", {})
        ep = cal.get("event_processing", {})
        self.suffixes = ep.get("client_call_title_suffixes", [" - Consult", " - Export", " - Review"])
        self.background = [k.lower() for k in ep.get("background_events_containing", [])]
        self.suppress = [k.lower() for k in ep.get("suppress_alerts_containing", [])]
        self._raw = None
        self._parsed_at = 0.0
        self.meetings = []          # sorted by start
        self._timed = []            # (start, end, item) of every timed event, for now_on
        self.now_on = []
        self._now_on_at = 0.0

    def _kind(self, title):
        for s in self.suffixes:
            if isinstance(s, str) and s and title.endswith(s):
                return s.replace(" - ", "").strip() or None
        return None

    def refresh(self, now):
        raw = self.loader.get_data("calendar") if self.loader else None
        if raw is not self._raw:
            self._raw = raw
            events = raw if isinstance(raw, list) else (raw.get("events") if isinstance(raw, dict) else None)
            self._parse(events if isinstance(events, list) else [])
            self._now_on_at = 0.0
        if now - self._now_on_at >= 5.0:
            self._now_on_at = now
            self._update_now_on(now)

    def _parse(self, events):
        meetings, timed = [], []
        for e in events:
            try:
                self._one(e, meetings, timed)
            except Exception:                              # one odd event never takes the bar down
                continue
        meetings.sort(key=lambda m: m[0])
        self.meetings = meetings
        self._timed = sorted(timed, key=lambda t: t[0])

    def _one(self, e, meetings, timed):
        if not isinstance(e, dict):
            return
        s, en = e.get("start"), e.get("end")
        if not isinstance(s, dict) or not isinstance(en, dict):
            return
        if not isinstance(s.get("dateTime"), str) or not isinstance(en.get("dateTime"), str):
            return                                         # all-day or malformed
        st = datetime.datetime.fromisoformat(s["dateTime"].replace("Z", "+00:00")).timestamp()
        et = datetime.datetime.fromisoformat(en["dateTime"].replace("Z", "+00:00")).timestamp()
        summary = e.get("summary") if isinstance(e.get("summary"), str) else ""
        title = e.get("summary_clean") if isinstance(e.get("summary_clean"), str) and e["summary_clean"] else summary
        low = summary.lower()
        etype = e.get("eventType", "default")
        background = etype in ("focusTime", "outOfOffice") or any(k in low for k in self.background)
        timed.append((st, et, {"title": title, "focus": background, "suppress": any(k in low for k in self.suppress)}))
        if background or etype not in ("default", None):
            return
        if e.get("transparency") == "transparent" or _plain(summary).startswith(sb.PROCESS_PREFIXES):
            return
        attendees = e.get("attendees") if isinstance(e.get("attendees"), list) else []
        if any(isinstance(a, dict) and a.get("self") and a.get("responseStatus") == "declined" for a in attendees):
            return
        ov = e.get("_status_overlay")
        if isinstance(ov, dict) and str(ov.get("name", "")).strip().lower() in CALL_OFF:
            return
        meetings.append((st, et, self._kind(title), any(k in low for k in self.suppress)))

    def _update_now_on(self, now):
        out = []
        for st, et, it in self._timed:
            if st <= now < et and not (it["suppress"] and not it["focus"]):
                text = f"{datetime.datetime.fromtimestamp(st).strftime('%H:%M')} {it['title']}"
                out.append({"text": text, "type": "focus"} if it["focus"] else text)
        self.now_on = out


class NextMeetingWidget:
    """``EXPORT TUE 14:00``: the next call or meeting, NOW while it's on, and the start alert, which fills the room
    the other widgets leave: a red box flashing at the calendar's cadence with ``STARTS IN 0:08`` / ``STARTED 0:42``."""

    FILL_FIRST = True

    def __init__(self, bar, spec):
        self.bar = bar
        self.calls_only = spec.get("show") == "calls"
        self._state_at = -1.0
        self._state = None
        self.burst = False

    def _pick(self, now):
        """(mode, start, end, kind): "alert" | "now" | "next", or None. Worked out at most every 0.25 s."""
        if now - self._state_at < 0.25 and self._state_at <= now:
            return self._state
        self._state_at = now
        alert = cur = nxt = None
        self.burst = False
        for st, et, kind, suppressed in self.bar.feed.meetings:
            if st - now > LOOKAHEAD_SEC:
                break
            if self.calls_only and kind is None:
                continue
            if not suppressed and -ALERT_AFTER <= st - now <= ALERT_BEFORE:
                alert = (st, et, kind)                       # the latest start in the window wins
                self.burst = self.burst or -BURST < st - now <= 0     # any start in the last 30 s: fast flashing
            if st <= now < et and cur is None:
                cur = (st, et, kind)
            elif st > now and nxt is None:
                nxt = (st, et, kind)
        self._state = ("alert",) + alert if alert else ("now",) + cur if cur else ("next",) + nxt if nxt else None
        return self._state

    def _chip_w(self, label):
        return text_w(self.bar.font, label) + 6

    def forms(self, ctx):
        st = self._pick(ctx.now)
        if st is None:
            return []
        mode, start, _end, kind = st
        _col, full, short = style(kind)
        f, tt = self.bar.font, self.bar.tiny
        if mode == "alert":
            return [self._alert_need(ctx, start, full)]
        if mode == "now":
            return [self._chip_w(full) + 3 + text_w(f, "NOW"), self._chip_w(short) + 3 + text_w(f, "NOW")]
        day, at = self._when(start)
        tail = 3 + text_w(tt, day + " ") + text_w(f, at)
        return [self._chip_w(full) + tail, self._chip_w(short) + tail]

    def fill(self, ctx):
        st = self._pick(ctx.now)
        return bool(st and st[0] == "alert")

    @staticmethod
    def _when(start):
        d = datetime.datetime.fromtimestamp(start)
        return DAYS[d.weekday()], d.strftime("%H:%M")

    def _alert_text(self, ctx, start):
        u = start - ctx.now
        return ("STARTS IN", mmss(u + 0.999)) if u > 0 else ("STARTED", mmss(-u))

    def _alert_need(self, ctx, start, label):
        main, val = self._alert_text(ctx, start)
        return 2 + self._chip_w(label) + 4 + text_w(self.bar.tiny, main) + 3 + text_w(self.bar.font, val) + 6

    def draw(self, canvas, x, y, w, h, ctx, form):
        st = self._pick(ctx.now)
        if st is None:
            return
        mode, start, _end, kind = st
        col, full, short = style(kind)
        bar, f, tt = self.bar, self.bar.font, self.bar.tiny
        if mode == "alert":
            self._draw_alert(canvas, x, y, w, h, ctx, start, col, full)
            return
        label = full if form == 0 else short
        cw = self._chip_w(label)
        canvas.FillRect(x, y + 1, cw, 12, col)
        graphics.DrawText(canvas, f, x + 3, y + 10, bar.c(WHITE), label)
        cx = x + cw + 3
        if mode == "now":
            graphics.DrawText(canvas, f, cx, y + 10, bar.c(ALERT_RED), "NOW")
            return
        day, at = self._when(start)
        cx += graphics.DrawText(canvas, tt, cx, y + 10, bar.c(GREY), day + " ")
        graphics.DrawText(canvas, f, cx, y + 10, bar.c(WHITE), at)

    def _draw_alert(self, canvas, x, y, w, h, ctx, start, col, label):
        bar, f, tt = self.bar, self.bar.font, self.bar.tiny
        on = int(ctx.now * 20) % 2 == 0 if self.burst else int(ctx.now * 2) % 2 == 0
        canvas.FillRect(x, y, w, h, DARK_RED if on else (0, 0, 0))
        for rx, ry, rw, rh in ((x, y, w, 1), (x, y + h - 1, w, 1), (x, y, 1, h), (x + w - 1, y, 1, h)):
            canvas.FillRect(rx, ry, rw, rh, RED)
        cw = self._chip_w(label)
        canvas.FillRect(x + 2, y + 2, cw, 10, col)
        graphics.DrawText(canvas, f, x + 5, y + 10, bar.c(WHITE), label)
        main, val = self._alert_text(ctx, start)
        ink = bar.c(WHITE if on else RED)
        cx = x + 2 + cw + 4
        cx += graphics.DrawText(canvas, tt, cx, y + 9, ink, main) + 3
        graphics.DrawText(canvas, f, cx, y + 10, ink, val)
        need = self._alert_need(ctx, start, label)
        _day, at = self._when(start)
        tl = text_w(f, at)
        if w - need > tl + 8:
            graphics.DrawText(canvas, f, x + w - tl - 4, y + 10, bar.c((255, 190, 190) if on else (176, 24, 24)), at)


class PickupWidget:
    """GARBAGE / RECYCLE / GREEN labels on pickup days."""

    def __init__(self, bar, spec, schedule):
        self.bar = bar
        self.schedule = schedule
        self._day = None
        self._boxes = []                       # (label, box width) for today

    def _today(self, today):
        if today != self._day:
            self._day = today
            f = self.bar.font
            self._boxes = [(lb, text_w(f, lb) + 4) for lb in self.schedule.get(today, ())]
        return self._boxes

    def forms(self, ctx):
        boxes = self._today(ctx.today)
        return [sum(w for _, w in boxes) + 2 * (len(boxes) - 1)] if boxes else []

    def draw(self, canvas, x, y, w, h, ctx, form):
        cursor = x
        for label, box_w in self._today(ctx.today):
            canvas.FillRect(cursor, y + 1, box_w, 12, PICKUP_COLORS.get(label, (50, 50, 50)))
            graphics.DrawText(canvas, self.bar.font, cursor + 2, y + 10, self.bar.c(WHITE), label)
            cursor += box_w + 2


class InProgressWidget:
    """What's on now with its title: events (blue) and Focus Time (grey), taking turns every 15 s with a 0.5 s slide.
    Fills the room the others leave."""

    PAGE_SEC, SLIDE_SEC = 15.0, 0.5

    def __init__(self, bar, spec):
        self.bar = bar
        self.page_index = 0
        self.page_start_time = time.time()
        self.anim_start_time = 0.0
        self.is_animating = False

    def forms(self, ctx):
        msgs = self.bar.feed.now_on
        return [min(60, text_w(self.bar.font, _msg(msgs[0])[0]) + 4)] if msgs else []

    def fill(self, ctx):
        return bool(self.bar.feed.now_on)

    def draw(self, canvas, x, y, w, h, ctx, form):
        msgs = self.bar.feed.now_on
        if not msgs:
            return
        bar, font, now = self.bar, self.bar.font, ctx.now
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
                canvas.FillRect(x, y + 1, w, 12, (50, 50, 50) if kind == "focus" else (0, 0, 100))
                off = int(w * progress)
                graphics.DrawText(canvas, font, x + 3 - off, y + 10, bar.c(WHITE), cur)
                graphics.DrawText(canvas, font, x + 3 + w - off, y + 10, bar.c(WHITE), nxt)
                return
        text, kind = _msg(msgs[self.page_index % len(msgs)])
        canvas.FillRect(x, y + 1, w, 12, (50, 50, 50) if kind == "focus" else (0, 0, 100))
        graphics.DrawText(canvas, font, x + 3, y + 10, bar.c(WHITE), text)


def _msg(m):
    if isinstance(m, dict):
        return m.get("text", ""), m.get("type", "normal")
    return m, "normal"
