"""The status bar: the strip between the clock and the date, a row of widgets like a PC taskbar.

Settings: ``modules.status_bar`` (common/status_bar.py has the shape and the defaults); the widgets are in
status_widgets.py. Taskbar widgets line up from the left and tray widgets from the right, a thin line between
neighbours. List order is priority: when they don't all fit, the lowest-priority ones switch to their compact form
first, then take turns (6 s each, a 0.5 s slide) in one slot at the end of the taskbar, and any still too wide are
left out. A widget that fills (In progress) takes the room left over. Optional extras (Next meeting's countdown and
event name) get only room nothing else wants, so they are the first to go; the name takes as much of it as it can use. The meeting start alert takes over the whole
bar: drawn over everything, it grows out of the Next meeting widget's box and shrinks back into it when the alert
ends. With nothing to show at all, the idle look shows: a message, stars and a pixel cat, or nothing.

Each widget is drawn into its own box on a scratch strip and copied over, so nothing it draws can spill onto its
neighbours.
"""

import os
import time
import traceback
from datetime import date

import numpy as np

from common import status_bar as sb
from display.gfx import Canvas, graphics, resolve_asset
from display.modules import status_widgets as sw
from display.renderer import ModuleRenderer

BAR_H = 14


class _Ctx:
    __slots__ = ("now", "today")


class FontSet:
    """A main and a small font and where text sits in the 14-px strip, worked out from their metrics so any font is
    centred: the bar's rows 177-190 on the wall are centred on the clock's digits (179-188), so the default 5x7 text
    lands on rows 181-186, its chips on 178-189, and small text sits on the same baseline."""

    def __init__(self, main, small, ink, dim):
        self.main, self.small, self.ink, self.dim = main, small, ink, dim
        self.base = (BAR_H - main.height + 1) // 2 + main.baseline                 # main text baseline
        self.tbase = self.base                                                     # small text on the same baseline
        self.chip_top = max(0, self.base - main.baseline - 3)                      # a chip round main text
        self.chip_h = min(BAR_H - self.chip_top, main.height + 5)
        self.schip_top = max(0, self.tbase - small.baseline - 2)                   # round small text
        self.schip_h = min(BAR_H - self.schip_top, small.height + 3)
        self.two_lines = 2 * small.height + 1 <= BAR_H                             # weather's two small lines
        self.l1 = (BAR_H - 2 * small.height) // 2 + small.baseline
        self.l2 = self.l1 + small.height + 1
        # the degree sign is drawn, not taken from a font (many have none, or a blank one): its top level with the top
        # of the digits
        probe = Canvas(16, 40)
        graphics.DrawText(probe, main, 0, 30, graphics.Color(255, 255, 255), "8")
        rows = probe.buf.any(axis=(1, 2)).nonzero()[0]
        self.deg_top = max(0, self.base - (30 - int(rows[0]))) if len(rows) else 0


class StatusBarRenderer(ModuleRenderer):
    TYPES = {"calendar": sw.InProgressWidget, "weather": sw.WeatherWidget, "sun": sw.SunWidget,
             "clock": sw.ClockWidget, "market": sw.MarketWidget, "alert_icons": sw.AlertIconsWidget,
             "health": sw.HealthWidget, "rooms": sw.RoomsWidget}

    def __init__(self, config, loader=None):
        super().__init__(config)
        self.loader = loader
        self.screen = None                     # the display's Screen (its alert screens), set by display.main
        self.preview = False                   # drawn by the hub for the control panel (no Pi to ask about)
        self._colors = {}
        self._fonts = {}
        self._fontsets = {}
        section = self.config.modules.get("status_bar")
        st = sb.settings(section)
        look = self.look = st["style"]
        self.bg = sb.hex_rgb(look["background"])
        self.ink, self.dim = sb.hex_rgb(look["text"]), sb.hex_rgb(look["dim"])
        self.line_color = sb.hex_rgb(look["separator"])        # a widget can ask for a line with the bar's off
        self.edges = (look["edge_left"], look["edge_right"])
        self.line_inset = look["line_inset"]
        self.gap = look["gap"]
        self.sep = 2 * self.gap + 1                             # the bar's room between neighbours
        self.slot_after = (self.gap, bool(look["separators"]))       # the shared slot keeps the bar's spacing
        self.dwell, self.slide = look["dwell_s"], min(look["slide_s"], look["dwell_s"] / 2)
        self.font = self._font(look["font"]) or self._font_cfg()
        self.tiny = self._font(look["small_font"]) or self._font(sb.STYLE_DEFAULTS["small_font"]) or self.font
        self.fs = self.fontset({})
        raw_style = (section or {}).get("style") if isinstance(section, dict) else None
        # the idle message keeps the wall's default text colour unless the bar's text colour is set
        chosen = isinstance(raw_style, dict) and sb.hex_rgb(raw_style.get("text")) not in (None, sb.hex_rgb(sb.STYLE_DEFAULTS["text"]))
        msg = self.ink if chosen else self.config.get_color("default_text")
        self.color = graphics.Color(*msg)
        self.feed = sw.CalendarFeed(self.config, loader)

        self.idle_look = st["idle"]["look"]
        self.message = st["idle"]["text"] if self.idle_look == "message" else ""
        self.idle_stars = sw.IdleStars() if self.idle_look == "stars" else None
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
            elif t in self.TYPES:
                w = self.TYPES[t](self, spec)
            else:
                continue
            w.after = sb.after(spec, look)     # (space each side, line?) before its right-hand neighbour
            w.box = sb.box(spec)               # its padding and nudges
            self.widgets.append((spec.get("place", "taskbar"), w))
        self._scratch = None
        self._animating = False
        self._takeover_box = None              # the start alert's widget box when last seen (x, w)

    def _font_cfg(self):
        f = graphics.Font()
        path = self.config.get_font_path("bottom_bar")
        if path and os.path.exists(path):
            f.LoadFont(path)
        return f

    def _font(self, rel):
        """A font under assets/fonts (loaded once), or None when it's "" or can't be loaded."""
        if not rel or not sb.font_ok(rel):
            return None
        if rel not in self._fonts:
            f = None
            path = resolve_asset("fonts/" + rel)
            if path and os.path.exists(path):
                try:
                    f = graphics.Font()
                    f.LoadFont(path)
                    if not f.height or f.height > BAR_H:           # too tall for the strip
                        f = None
                except Exception:
                    f = None
            if f is None:
                print(f"[STATUS] font {rel!r} not usable on the bar; using the bar's own")
            self._fonts[rel] = f
        return self._fonts[rel]

    def fontset(self, spec):
        """The fonts a widget draws with: its own ``font`` / ``small_font`` or the bar's."""
        main = self._font(spec.get("font")) or self.font
        small = self._font(spec.get("small_font")) or self.tiny
        key = (id(main), id(small))
        if key not in self._fontsets:
            self._fontsets[key] = FontSet(main, small, self.ink, self.dim)
        return self._fontsets[key]

    def colours(self, spec):
        return sb.colours(spec)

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
            try:
                bx = getattr(w, "box", None) or {}
                pad = bx.get("pad_left", 0) + bx.get("pad_right", 0)
                forms = [int(f) + pad for f in w.forms(ctx) if f > 0]
                fill = bool(forms and getattr(w, "fill", None) and w.fill(ctx))
            except Exception:
                self._failed(w)
                continue
            if forms:
                items.append({"place": place, "w": w, "forms": forms, "form": 0, "fill": fill})
        filler = next((it for it in items if it["fill"]), None)
        for it in items:
            if it is not filler:
                it["fill"] = False
        slot = []

        def need():
            order = self._order(items, slot)
            total = sum(self._sep(b) for b in order[:-1])
            for b in order:
                total += max(it["forms"][it["form"]] for it in slot) if b == "slot" else b["forms"][b["form"]]
            return total

        # 1. compact forms, lowest priority first
        for it in reversed(items):
            while need() > width and it["form"] < len(it["forms"]) - 1:
                it["form"] += 1
        # 2. the shared slot: lowest-priority widgets take turns in one place (it needs two to be worth it; the
        #    filling widget keeps a place of its own)
        movable = list(reversed(items))
        if need() > width:
            for it in (m for m in movable if m is not filler):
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
        # 4. room freed by the slot or by leaving widgets out goes back to full forms, highest priority first
        for it in items:
            while it["form"] > 0:
                it["form"] -= 1
                if need() > width:
                    it["form"] += 1
                    break
        if filler is not None and filler not in items:
            filler = None
        # 5. optional extras (Next meeting's countdown and name) only in room nothing else wants: every widget at its full
        #    form and the filling widget's whole text fit first; highest priority first. The first thing to go.
        spare = width - need()
        if filler is not None and getattr(filler["w"], "want", None):
            try:
                bx = getattr(filler["w"], "box", None) or {}
                want = int(filler["w"].want(ctx)) + bx.get("pad_left", 0) + bx.get("pad_right", 0)
                spare -= max(0, want - filler["forms"][filler["form"]])
            except Exception:
                self._failed(filler["w"])
        for it in items:
            fn = getattr(it["w"], "optional_w", None)
            if fn is None or it in slot or it["form"] != 0:
                continue
            try:
                ex = fn(ctx) or 0
                lo, hi = (int(ex[0]), int(ex[1])) if isinstance(ex, tuple) else (int(ex), int(ex))
            except Exception:
                self._failed(it["w"])
                continue
            if 0 < lo <= spare:                  # (least worth having, all of it): as much as there is
                give = min(max(lo, hi), spare)
                it["forms"] = [it["forms"][0] + give] + it["forms"][1:]
                spare -= give
        return items, slot, filler, need()

    @staticmethod
    def _order(items, slot):
        """The boxes left to right: taskbar widgets, the shared slot ("slot"), tray widgets."""
        shown = [it for it in items if it not in slot]
        return ([it for it in shown if it["place"] != "tray"] + (["slot"] if slot else [])
                + [it for it in shown if it["place"] == "tray"])

    def _after(self, box):
        return self.slot_after if box == "slot" else getattr(box["w"], "after", self.slot_after)

    def _sep(self, box):
        """The room between a box and its right-hand neighbour: its space each side and a pixel for the line."""
        return 2 * self._after(box)[0] + 1

    def _failed(self, w):
        """A widget that raised is left off the bar (logged once) rather than taking the frame down."""
        if not getattr(w, "_logged_failure", False):
            w._logged_failure = True
            print(f"[STATUS] {type(w).__name__} failed, left off the bar:\n{traceback.format_exc()}")

    # -- drawing --------------------------------------------------------------
    def render(self, canvas, x, y, width, height, *_legacy, now=None):
        """Draw the bar; ``now`` (a timestamp) draws it as it would be then (the control panel's preview)."""
        ctx = _Ctx()
        ctx.now = time.time() if now is None else now
        ctx.today = date.today().isoformat() if now is None else date.fromtimestamp(now).isoformat()
        self.feed.refresh(ctx.now)
        x0, full_w = x, width
        el, er = self.edges
        el = min(el, width)
        x, width = x + el, max(0, width - el - er)               # the bar's margins
        items, slot, filler, used = self.layout(ctx, width)
        width, x = full_w, x0
        if self._scratch is None or self._scratch.width != width or self._scratch.height != height:
            self._scratch = Canvas(width, height)
        self._animating = any(getattr(it["w"], "is_animating", False) for it in items) or len(slot) > 1
        for it in items:
            it["w"].slot_turn = None            # set by _draw_slot for the widgets taking turns there
        tk = self._takeover(ctx)
        if tk:
            self._animating = True

        if not items and tk is None:
            if self.idle_stars is not None:
                self._animating = True
                s = self._scratch
                s.FillRect(0, 0, width, height, self.bg)
                self.idle_stars.draw(s, 0, 0, width, height, ctx.now)      # on the strip: it can't spill
                canvas.Blit(s.buf[:height, :width], x, y)
                return
            if self.message:
                f = self.font                    # on the widgets' baseline (kept inside the strip), then nudged
                s = self._scratch
                s.FillRect(0, 0, width, height, self.bg)
                baseline = max(f.baseline, min(self.fs.base, height - (f.height - f.baseline))) + self.look["idle_y"]
                graphics.DrawText(s, self.font, 2 + el, baseline, self.color, self.message)
                canvas.Blit(s.buf[:height, :width], x, y)
            elif self.bg != (0, 0, 0):
                canvas.FillRect(x, y, width, height, self.bg)
            return

        if self.bg != (0, 0, 0):
            canvas.FillRect(x, y, width, height, self.bg)
        extra = max(0, width - el - er - used)
        order = self._order(items, slot)
        n_right = sum(1 for b in order if b != "slot" and b["place"] == "tray")
        left, right = order[:len(order) - n_right], order[len(order) - n_right:]

        def box_w(b):
            if b == "slot":
                return max(it["forms"][it["form"]] for it in slot)
            return b["forms"][b["form"]] + (extra if b is filler else 0)

        boxes = []                                              # (item or "slot", box x, box w)
        cx = x + el
        for b in left:
            boxes.append((b, cx, box_w(b)))
            cx += box_w(b) + self._sep(b)
        rx = x + width - er
        for j in range(len(right) - 1, -1, -1):
            rx -= box_w(right[j])
            boxes.append((right[j], rx, box_w(right[j])))
            if j:
                rx -= self._sep(right[j - 1])
        boxes.sort(key=lambda b: b[1])

        for i, (it, bx, bw) in enumerate(boxes):
            if it == "slot":
                self._draw_slot(canvas, slot, bx, y, bw, height, ctx, x)
            else:
                self._draw_clipped(canvas, [(it, bx)], bx, y, bw, height, ctx, x)
            gap, line = self._after(it)
            if line and i + 1 < len(boxes) and boxes[i + 1][1] - (bx + bw) == self._sep(it):   # neighbours
                li = min(self.line_inset, (height - 1) // 2)
                canvas.FillRect(bx + bw + gap, y + li, 1, height - 2 * li, self.line_color)

        if tk:                                                  # the start alert, over everything
            w, f = tk
            # it grows out of the widget's box; with none now (nothing under the alert, or no room), the last one
            own = next(((bx, bw) for it, bx, bw in boxes
                        if (it["w"] is w if it != "slot" else any(s["w"] is w for s in slot))), None)
            if own is not None:
                self._takeover_box = own
            own = own or self._takeover_box or (x + el, 0)
            lo, hi = x + el, x + width - er
            left = round(own[0] + (lo - own[0]) * f)
            right = round(own[0] + own[1] + (hi - own[0] - own[1]) * f)
            if right > left:
                s = self._scratch
                sx, sw = left - x, right - left
                s.buf[:, sx:sx + sw] = self.bg
                try:
                    w.draw_takeover(s, sx, 0, sw, height, ctx)
                except Exception:
                    self._failed(w)
                canvas.Blit(s.buf[:height, sx:sx + sw], left, y)

    def _takeover(self, ctx):
        """(widget, how far it covers the bar 0-1) for a widget taking the bar over (the start alert), or None."""
        for _place, w in self.widgets:
            fn = getattr(w, "takeover", None)
            if fn is None:
                continue
            try:
                f = fn(ctx)
            except Exception:
                self._failed(w)
                continue
            if f is not None:
                return w, f
        return None

    def _draw_clipped(self, canvas, draws, bx, y, bw, h, ctx, x0):
        """Draw widgets (item, at x) into the box (bx, bw) only."""
        s = self._scratch
        sx = bx - x0
        s.buf[:, max(0, sx):sx + bw] = self.bg
        lo, hi = max(0, sx), min(s.width, sx + bw)
        for it, at in draws:
            w = it["w"]
            bxs = getattr(w, "box", None) or {}
            pl, pr = bxs.get("pad_left", 0), bxs.get("pad_right", 0)
            dx, dy = bxs.get("nudge_x", 0), bxs.get("nudge_y", 0)
            before = s.buf[:, lo:hi].copy()
            try:
                w.draw(s, at - x0 + pl + dx, 0, max(0, bw - pl - pr), h, ctx, it["form"])
            except Exception:
                self._failed(w)
            # keep only what it drew inside its own area (its box less the padding; during a slot slide, its half),
            # so padding stays clear and a slide never spills into the other widget
            a, b = max(lo, at - x0 + pl), min(hi, at - x0 + bw - pr)
            keep = s.buf[:, a:b].copy() if b > a else None
            s.buf[:, lo:hi] = before
            if keep is None:
                continue
            if dy:                               # move what it drew up or down
                moved = np.empty_like(keep)
                moved[:] = self.bg
                if dy > 0:
                    moved[dy:h] = keep[:h - dy]
                else:
                    moved[:h + dy] = keep[-dy:]
                keep = moved
            s.buf[:, a:b] = keep
        canvas.Blit(s.buf[:, max(0, sx):sx + bw], bx, y)

    def _draw_slot(self, canvas, slot, bx, y, bw, h, ctx, x0):
        order = list(reversed(slot))                            # back in priority order
        n = len(order)
        dwell, slide = self.dwell, self.slide
        cyc = ctx.now / dwell
        i = int(cyc) % n
        phase = (cyc % 1) * dwell
        # which of its turns each widget is on (a widget with turns of its own, Rooms, moves on once per turn)
        order[i]["w"].slot_turn = int(cyc) // n
        order[(i + 1) % n]["w"].slot_turn = (int(cyc) + 1) // n
        if slide > 0 and phase > dwell - slide:
            off = round(bw * (phase - (dwell - slide)) / slide)
            self._draw_clipped(canvas, [(order[i], bx - off), (order[(i + 1) % n], bx + bw - off)], bx, y, bw, h, ctx, x0)
        else:
            self._draw_clipped(canvas, [(order[i], bx)], bx, y, bw, h, ctx, x0)

    def get_next_update_time(self):
        return time.time() + (0.03 if self._animating else 0.5)
