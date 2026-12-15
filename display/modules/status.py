"""The status bar: the strip between the clock and the date, a row of widgets like a PC taskbar.

Settings: ``modules.status_bar`` (common/status_bar.py has the shape and the defaults); the widgets are in
status_widgets.py. Taskbar widgets line up from the left and tray widgets from the right, a thin line between
neighbours. List order is priority: when they don't all fit, the lowest-priority ones switch to their compact form
first, then take turns (6 s each, a 0.5 s slide) in one slot at the end of the taskbar, and any still too wide are
left out. A widget that fills (the start alert, In progress) takes the room left over. With nothing to show at all,
the idle message shows.

Each widget is drawn into its own box on a scratch strip and copied over, so nothing it draws can spill onto its
neighbours.
"""

import os
import time
from datetime import date

from common import status_bar as sb
from display.gfx import Canvas, graphics, resolve_asset
from display.modules import status_widgets as sw
from display.renderer import ModuleRenderer

GAP = 3                        # each side of the line between two widgets
SEP = GAP + 1 + GAP
SEP_COLOR = (45, 45, 45)
DWELL_SEC, SLIDE_SEC = 6.0, 0.5    # the shared slot: each widget this long, then a slide to the next


class _Ctx:
    __slots__ = ("now", "today")


class StatusBarRenderer(ModuleRenderer):
    def __init__(self, config, loader=None):
        super().__init__(config)
        self.loader = loader
        self.font = graphics.Font()
        font_path = self.config.get_font_path("bottom_bar")
        if font_path and os.path.exists(font_path):
            self.font.LoadFont(font_path)
        self.tiny = graphics.Font()
        tiny_path = resolve_asset("fonts/tom-thumb.bdf")
        if tiny_path and os.path.exists(tiny_path):
            self.tiny.LoadFont(tiny_path)
        else:
            self.tiny = self.font
        self.color = graphics.Color(*self.config.get_color("default_text"))
        self._colors = {}
        self.feed = sw.CalendarFeed(self.config, loader)

        st = sb.settings(self.config.modules.get("status_bar"))
        self.message = st["idle"]["text"]
        self.widgets = []                      # (place, widget), in list (priority) order
        seen = set()
        for spec in st["widgets"]:
            if not spec.get("on", True) or spec["type"] in seen:
                continue
            seen.add(spec["type"])
            t = spec["type"]
            if t == "pickup":
                w = sw.PickupWidget(self, spec, st["pickup_schedule"])
            elif t == "next_meeting":
                w = sw.NextMeetingWidget(self, spec)
            elif t == "calendar":
                w = sw.InProgressWidget(self, spec)
            else:
                continue
            self.widgets.append((spec.get("place", "taskbar"), w))
        self._scratch = None
        self._animating = False

    def c(self, rgb):
        """A cached graphics.Color for an (r, g, b)."""
        col = self._colors.get(rgb)
        if col is None:
            col = self._colors[rgb] = graphics.Color(*rgb)
        return col

    def update(self):
        pass

    # -- layout ---------------------------------------------------------------
    def layout(self, ctx, width):
        """[(place, widget, form, w)] left to right per side, the shared slot's [(widget, form, w)], and which widget
        (if any) takes the room left over."""
        items = []
        for place, w in self.widgets:
            forms = w.forms(ctx)
            if forms:
                items.append({"place": place, "w": w, "forms": forms, "form": 0,
                              "fill": bool(getattr(w, "fill", None) and w.fill(ctx))})
        filler = next((it for it in items if it["fill"]), None)
        for it in items:
            if it is not filler:
                it["fill"] = False
        slot = []

        def need():
            shown = [it for it in items if it not in slot]
            n = len(shown) + (1 if slot else 0)
            total = sum(it["forms"][it["form"]] for it in shown) + SEP * max(0, n - 1)
            if slot:
                total += max(it["forms"][it["form"]] for it in slot)
            return total

        # 1. compact forms, lowest priority first (a filling widget keeps its form)
        for it in reversed(items):
            while need() > width and it["form"] < len(it["forms"]) - 1 and not it["fill"]:
                it["form"] += 1
        # 2. the shared slot: lowest-priority widgets take turns in one place (it needs two to be worth it)
        movable = [it for it in reversed(items) if not it["fill"]]
        if need() > width:
            for it in movable:
                slot.append(it)
                if len(slot) >= 2 and need() <= width:
                    break
            if need() > width or len(slot) < 2:
                slot = []
        # 3. still too wide: leave out the lowest-priority widgets
        for it in movable:
            if need() <= width:
                break
            if it in items:
                items.remove(it)
        if filler is not None and filler not in items:
            filler = None
        return items, slot, filler, need()

    # -- drawing --------------------------------------------------------------
    def render(self, canvas, x, y, width, height, *_legacy):
        ctx = _Ctx()
        ctx.now = time.time()
        ctx.today = date.today().isoformat()
        self.feed.refresh(ctx.now)
        items, slot, filler, used = self.layout(ctx, width)
        if self._scratch is None or self._scratch.width != width or self._scratch.height != height:
            self._scratch = Canvas(width, height)
        self._animating = any(getattr(it["w"], "is_animating", False) for it in items) or len(slot) > 1

        if not items:
            if self.message:
                baseline = y + (height // 2) + (self.font.height // 2) - 1
                graphics.DrawText(canvas, self.font, x + 2, baseline, self.color, self.message)
            return

        extra = max(0, width - used)
        shown = [it for it in items if it not in slot]
        left = [it for it in shown if it["place"] != "tray"]
        right = [it for it in shown if it["place"] == "tray"]
        boxes = []                                              # (item or "slot", box x, box w)
        cx = x
        for it in left:
            w = it["forms"][it["form"]] + (extra if it is filler else 0)
            boxes.append((it, cx, w))
            cx += w + SEP
        if slot:
            w = max(it["forms"][it["form"]] for it in slot)
            boxes.append(("slot", cx, w))
            cx += w + SEP
        rx = x + width
        for it in reversed(right):
            w = it["forms"][it["form"]] + (extra if it is filler else 0)
            rx -= w
            boxes.append((it, rx, w))
            rx -= SEP
        boxes.sort(key=lambda b: b[1])

        for i, (it, bx, bw) in enumerate(boxes):
            if it == "slot":
                self._draw_slot(canvas, slot, bx, y, bw, height, ctx, x)
            else:
                self._draw_clipped(canvas, [(it, bx)], bx, y, bw, height, ctx, x)
            if i + 1 < len(boxes) and boxes[i + 1][1] - (bx + bw) == SEP:     # neighbours: a line between them
                canvas.FillRect(bx + bw + GAP, y + 2, 1, height - 4, SEP_COLOR)

    def _draw_clipped(self, canvas, draws, bx, y, bw, h, ctx, x0):
        """Draw widgets (item, at x) into the box (bx, bw) only."""
        s = self._scratch
        sx = bx - x0
        s.buf[:, max(0, sx):sx + bw] = 0
        for it, at in draws:
            it["w"].draw(s, at - x0, 0, bw, h, ctx, it["form"])
        canvas.Blit(s.buf[:, max(0, sx):sx + bw], bx, y)

    def _draw_slot(self, canvas, slot, bx, y, bw, h, ctx, x0):
        order = list(reversed(slot))                            # back in priority order
        n = len(order)
        cyc = ctx.now / DWELL_SEC
        i = int(cyc) % n
        phase = (cyc % 1) * DWELL_SEC
        if phase > DWELL_SEC - SLIDE_SEC:
            off = round(bw * (phase - (DWELL_SEC - SLIDE_SEC)) / SLIDE_SEC)
            self._draw_clipped(canvas, [(order[i], bx - off), (order[(i + 1) % n], bx + bw - off)], bx, y, bw, h, ctx, x0)
        else:
            self._draw_clipped(canvas, [(order[i], bx)], bx, y, bw, h, ctx, x0)

    def get_next_update_time(self):
        return time.time() + (0.03 if self._animating else 0.5)
