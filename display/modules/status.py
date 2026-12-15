"""The status bar: the strip between the clock and the date, a row of widgets like a PC taskbar.

Settings: ``modules.status_bar`` (common/status_bar.py has the shape and the defaults). Taskbar widgets line up
from the left and tray widgets from the right, in list order; one with nothing to show takes no room, and one that
doesn't fit is left out. The calendar widget fills the room between them while an event is on, otherwise the idle
message shows there.

A widget is a small object with ``width(ctx)`` (0: nothing to show) and ``draw(canvas, x, y, w, h, ctx)``; the
``fills`` ones are given the room left over instead of asking for a width. ``ctx`` carries what this frame knows
(the calendar renderer's alert and in-progress state, the time).
"""

import os
import time
from datetime import date

from common import status_bar as sb
from display.gfx import graphics
from display.renderer import ModuleRenderer

# Pickup label colors: (R, G, B) for background; text is white
PICKUP_COLORS = {
    "GARBAGE": (70, 45, 25),   # dark brown
    "RECYCLE": (0, 40, 80),    # dark blue
    "GREEN": (0, 70, 35),      # dark green
}
PICKUP_LABEL_PADDING = 2
WIDGET_GAP = 2                 # between two widgets side by side
BLACK = (0, 0, 0)
PAGE_SEC = 15.0                # calendar: each in-progress event this long, then a 0.5 s slide to the next
SLIDE_SEC = 0.5


def _text_w(font, text):
    return sum(font.CharacterWidth(ord(c)) for c in text)


def _fill(canvas, x0, x1, y, h, color):
    """The bar's background fills, as the old renderer drew them: a DrawLine per row, x1 included."""
    for i in range(h):
        graphics.DrawLine(canvas, x0, y + i, x1, y + i, color)


class _Ctx:
    __slots__ = ("now", "today", "alert_active", "alert_toggle", "alert_message", "overrides")


class PickupWidget:
    """GARBAGE / RECYCLE / GREEN labels on pickup days."""

    fills = False

    def __init__(self, bar, spec, schedule):
        self.bar = bar
        self.schedule = schedule
        self._day = None
        self._boxes = []                       # (label, box width) for today

    def _today(self, today):
        if today != self._day:
            self._day = today
            font = self.bar.font_alert
            self._boxes = [(lb, PICKUP_LABEL_PADDING + _text_w(font, lb) + PICKUP_LABEL_PADDING)
                           for lb in self.schedule.get(today, ())]
        return self._boxes

    def width(self, ctx):
        boxes = self._today(ctx.today)
        return sum(w for _, w in boxes) + WIDGET_GAP * (len(boxes) - 1) if boxes else 0

    def draw(self, canvas, x, y, w, h, ctx):
        font = self.bar.font_alert
        baseline = y + (h // 2) + (font.height // 2) - 1
        cursor = x
        for label, box_w in self._today(ctx.today):
            _fill(canvas, cursor, cursor + box_w, y, h, self.bar.pickup_colors.get(label, self.bar.bg_grey))
            graphics.DrawText(canvas, font, cursor + PICKUP_LABEL_PADDING, baseline, self.bar.white, label)
            cursor += box_w + WIDGET_GAP


class CalendarWidget:
    """The calendar's start alert (10 s before an event to 2 min after, flashing at the calendar's cadence), then
    what's on now: in-progress events (blue) and Focus Time (grey), taking turns every 15 s."""

    fills = True

    def __init__(self, bar, spec):
        self.bar = bar
        self.page_index = 0
        self.page_start_time = time.time()
        self.anim_start_time = 0
        self.is_animating = False

    def active(self, ctx):
        return bool(ctx.alert_active or ctx.overrides)

    def draw(self, canvas, x, y, w, h, ctx):
        bar = self.bar
        font = bar.font_alert
        baseline = y + (h // 2) + (font.height // 2) - 1
        if ctx.alert_active:
            if ctx.alert_toggle:
                _fill(canvas, x, x + w, y, h, bar.flash_bg)
                graphics.DrawText(canvas, font, x + 2, baseline, bar.white, ctx.alert_message)
            else:
                graphics.DrawText(canvas, font, x + 2, baseline, bar.red, ctx.alert_message)
            return
        msgs = ctx.overrides
        now = ctx.now
        if len(msgs) > 1 and now - self.page_start_time > PAGE_SEC and not self.is_animating:
            self.is_animating = True
            self.anim_start_time = now
        if self.is_animating:
            progress = (now - self.anim_start_time) / SLIDE_SEC
            if progress >= 1.0:
                self.is_animating = False
                self.page_index = (self.page_index + 1) % len(msgs)
                self.page_start_time = now
            else:
                curr_text, _ = _msg(msgs[self.page_index % len(msgs)])
                next_text, next_type = _msg(msgs[(self.page_index + 1) % len(msgs)])
                _fill(canvas, x, x + w, y, h, bar.bg_grey if next_type == "focus" else bar.bg_blue)
                offset = int(w * progress)
                graphics.DrawText(canvas, font, x + 2 - offset, baseline, bar.white, curr_text)
                graphics.DrawText(canvas, font, x + 2 + w - offset, baseline, bar.white, next_text)
                return
        text, kind = _msg(msgs[self.page_index % len(msgs)])
        _fill(canvas, x, x + w, y, h, bar.bg_grey if kind == "focus" else bar.bg_blue)
        graphics.DrawText(canvas, font, x + 2, baseline, bar.white, text)


def _msg(m):
    if isinstance(m, dict):
        return m.get("text", ""), m.get("type", "normal")
    return m, "normal"


WIDGETS = {"pickup": PickupWidget, "calendar": CalendarWidget}


class StatusBarRenderer(ModuleRenderer):
    def __init__(self, config):
        super().__init__(config)
        self.font = graphics.Font()
        font_path = self.config.get_font_path("bottom_bar")
        if font_path and os.path.exists(font_path):
            self.font.LoadFont(font_path)
        # labels and the calendar's text use the ticker's font ("top_bar")
        self.font_alert = graphics.Font()
        path_alert = self.config.get_font_path("top_bar")
        if path_alert and os.path.exists(path_alert):
            self.font_alert.LoadFont(path_alert)
        else:
            self.font_alert = self.font

        self.color = graphics.Color(*self.config.get_color("default_text"))
        self.white = graphics.Color(255, 255, 255)
        self.red = graphics.Color(255, 0, 0)
        self.flash_bg = graphics.Color(100, 0, 0)
        self.bg_blue = graphics.Color(0, 0, 100)
        self.bg_grey = graphics.Color(50, 50, 50)
        self.pickup_colors = {label: graphics.Color(*rgb) for label, rgb in PICKUP_COLORS.items()}

        st = sb.settings(self.config.modules.get("status_bar"))
        self.message = st["idle"]["text"]
        self.widgets = []                      # (place, widget), in list order
        seen = set()
        for spec in st["widgets"]:
            if not spec.get("on", True) or spec["type"] in seen:
                continue
            seen.add(spec["type"])
            if spec["type"] == "pickup":
                w = PickupWidget(self, spec, st["pickup_schedule"])
            else:
                w = WIDGETS[spec["type"]](self, spec)
            self.widgets.append((spec.get("place", "taskbar"), w))
        self._animating = False

    def update(self):
        pass

    def render(self, canvas, x, y, width, height, alert_active=False, alert_toggle=False, alert_message="",
               status_overrides=None):
        ctx = _Ctx()
        ctx.now = time.time()
        ctx.today = date.today().isoformat()
        ctx.alert_active = alert_active
        ctx.alert_toggle = alert_toggle
        ctx.alert_message = alert_message
        o = status_overrides
        ctx.overrides = o if isinstance(o, list) else [o] if isinstance(o, str) and o else []

        left, right = x, x + width             # the room still free: [left, right)
        filler, placed = None, []
        for place, w in self.widgets:
            if w.fills:
                if filler is None and w.active(ctx):
                    filler = w
                continue
            need = w.width(ctx)
            if need <= 0 or need > right - left:
                continue
            if place == "tray":
                placed.append((w, right - need, need))
                right -= need + WIDGET_GAP
            else:
                placed.append((w, left, need))
                left += need + WIDGET_GAP
        self._animating = bool(filler is not None and getattr(filler, "is_animating", False))
        # the room in the middle first, then the fixed widgets over whatever of its text ran past its edges
        if filler is not None:
            filler.draw(canvas, left, y, right - left, height, ctx)
        elif self.message:
            baseline = y + (height // 2) + (self.font.height // 2) - 1
            graphics.DrawText(canvas, self.font, left + 2, baseline, self.color, self.message)
        if placed:
            canvas.FillRect(x, y, left - x, height, BLACK)
            canvas.FillRect(right, y, x + width - right, height, BLACK)
            for w, wx, need in placed:
                w.draw(canvas, wx, y, need, height, ctx)

    def get_next_update_time(self):
        return time.time() + (0.03 if self._animating else 0.5)
