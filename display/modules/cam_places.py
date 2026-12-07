"""Intersections: a handful of chosen intersections, one a page, every view of each (NB, SB, EB, WB…) together.

``modules.webcams.places``: {"list": [{"name": "No. 3 Road at Westminster Highway", "city": "Richmond",
"views": [{"name": "… - Eastbound", "source": {still source}}]}], "view_sec": 5}.

A page fills its zone with pictures: one view large, the next ones (up to three) stacked beside it, the intersection's
streets on a shaded band along the bottom of the large one. Every ``view_sec`` the views move up one: the top small
one becomes the large one. Once every view of every intersection has been the large one, the screen is done.

    +--------------------------+---------+
    | SOUTHBOUND               |      WB |
    |                          +---------+
    |        (large view)      |      NB |
    | No. 3 Rd        RICHMOND +---------+
    | Westminster Hwy    . . . |      EB |
    +--------------------------+---------+

The stills come from the hub already cropped and sized (the camera grid's /api/webcams/grid.bin, one request per tile
size), fetched in the background ahead of the screen's turn and again every 50 s while it's up or next. Views that are down are left
out (their place beside the large view stays empty); an intersection with none up is skipped.
"""

from __future__ import annotations

import http.client
import json
import threading
import time
from urllib.parse import urlparse

from display.gfx import Color, graphics
from display.modules import cam_names
from display.modules.webcam_caption import _shade, _tw

VIEW_SEC = 5                 # each view is the large one this long
STRIP_MAX = 3                # small views beside the large one
STRIP_SHARE = 2 / 7          # of the zone's width (128 px of the wall's 448)
NARROW = 220                 # zones narrower than this (the right side) show the large view only
REFRESH_SEC = 50.0           # the hub answers with its last build and makes a new one for the next ask, so the
                             # asks before a turn (it's warmed two minutes ahead) end on pictures under a minute old
GIVE_UP_SEC = 45.0           # played with no tiles yet (never warmed): a few tile sizes, a slow camera in each
FONT_DIR = "fonts/alert/"
NAME_FONTS = ("9x15B", "7x13B", "6x10", "5x8")      # the streets: the biggest that fits
AMBER, WHITE, GREY, DIM = Color(255, 200, 40), Color(240, 240, 240), Color(150, 150, 150), Color(70, 70, 70)


def places_of(s) -> list:
    """The intersections that can play: [{"name", "city", "views": [{"name", "source"}]}], each with a view."""
    out = []
    for p in (s.get("list") if isinstance(s, dict) and isinstance(s.get("list"), list) else []):
        if not isinstance(p, dict):
            continue
        views = [{**v, "name": str(v.get("name") or "")} for v in (p.get("views") if isinstance(p.get("views"), list) else [])
                 if isinstance(v, dict) and isinstance(v.get("source"), dict)]
        if views:
            out.append({"name": str(p.get("name") or ""), "city": str(p.get("city") or ""), "views": views})
    return out


def view_sec_of(s) -> float:
    try:
        return max(1.0, min(60.0, float((s or {}).get("view_sec") or VIEW_SEC)))
    except (TypeError, ValueError):
        return float(VIEW_SEC)


class Intersections:
    """Draws the ``intersections`` (one side), ``intersections_full``, ``intersections_tall`` and
    ``intersections_wall`` entries."""

    def __init__(self, hub_url, s):
        self.hub = urlparse(hub_url)
        self.places = places_of(s)
        self.view_sec = view_sec_of(s)
        self.tiles: dict = {}        # (zone w, zone h) -> {"at", "batch": {(place, view, w, h): array}, "busy"}
        self._plays: dict = {}       # zone -> {"play", "t0", "ready", "batch", "steps"}
        self._fonts: dict = {}
        self._text: dict = {}        # place index -> its streets, worked out once

    # --- geometry -------------------------------------------------------------------------------------------------
    @staticmethod
    def layout(w, h, n):
        """Where an intersection with ``n`` views draws: ((large w, large h), strip x, (small w, small h),
        [small tops]). The strip holds min(3, n - 1) views; with one view (or in a narrow zone) the large one takes
        the zone."""
        k = min(STRIP_MAX, n - 1) if w >= NARROW else 0
        if k <= 0:
            return (w, h), w, (0, 0), []
        sw = round(w * STRIP_SHARE)
        sh = (h - (k - 1)) // k
        tops = [round(i * (h - sh) / (k - 1)) if k > 1 else 0 for i in range(k)]
        return (w - sw - 1, h), w - sw, (sw, sh), tops

    def needs(self, w, h) -> dict:
        """{(tile w, tile h): [(place index, view index)]}: every tile a zone this size draws (each view large and
        small, laid out for the number of views the intersection has)."""
        out: dict = {}
        for pi, p in enumerate(self.places):
            big, _, small, tops = self.layout(w, h, len(p["views"]))
            for size in [big] + ([small] if tops else []):
                out.setdefault(size, []).extend((pi, vi) for vi in range(len(p["views"])))
        return out

    # --- fetching (never in a frame) ------------------------------------------------------------------------------
    def warm(self, zone=None):
        """The rotation says this screen is next: fetch its tiles for that zone now, in the background."""
        if zone and self.places:
            self._load((zone[2], zone[3]))

    def _load(self, size):
        got = self.tiles.get(size)
        if got and (got["busy"] or time.time() - got["at"] < REFRESH_SEC):
            return
        got = self.tiles.setdefault(size, {"at": 0.0, "batch": None, "busy": False})
        got["busy"] = True
        threading.Thread(target=self._fetch, args=(size, got), name="intersections", daemon=True).start()

    def _fetch(self, size, got):
        from display.modules.webcam import GRID_MAGIC, unpack_grid
        try:
            batch = {}
            for (tw, th), keys in self.needs(*size).items():
                cams = [{"source": self.places[pi]["views"][vi]["source"], "name": f"{pi}:{vi}"} for pi, vi in keys]
                conn = http.client.HTTPConnection(self.hub.hostname, self.hub.port or 80, timeout=90)
                conn.request("POST", "/api/webcams/grid.bin", body=json.dumps({"w": tw, "h": th, "grid": {"cams": cams}}),
                             headers={"User-Agent": "bigscreen-display", "Content-Type": "application/json"})
                r = conn.getresponse()
                body = r.read()
                conn.close()
                if r.status != 200 or body[:4] != GRID_MAGIC:
                    raise RuntimeError(f"hub {r.status}: {body[:200]!r}")
                for tile, name in zip(*unpack_grid(body)):          # only the views that are up come back
                    pi, vi = (int(x) for x in name.split(":"))
                    if tile is not None and tile.shape[:2] == (th, tw):
                        batch[(pi, vi, tw, th)] = tile
            got["batch"] = batch                                    # one swap: a page never mixes two fetches
            got["at"] = time.time()
        except Exception as e:
            print(f"[intersections] {e}")
            got["at"] = time.time() - REFRESH_SEC + 10              # try again in ~10 s
        finally:
            got["busy"] = False

    # --- playing --------------------------------------------------------------------------------------------------
    def steps(self, batch, w, h) -> list:
        """The pass as [(place index, [view indexes up], which of them is large)]: every view of every intersection
        in turn. A view counts as up when its large tile came."""
        out = []
        for pi, p in enumerate(self.places):
            big = self.layout(w, h, len(p["views"]))[0]
            up = [vi for vi in range(len(p["views"])) if (pi, vi, *big) in batch]
            out.extend((pi, up, k) for k in range(len(up)))
        return out

    def draw(self, c, zone, entry, transition):
        now = time.time()
        where = tuple(zone)
        p = self._plays.get(where)
        if transition or p is None or p["play"] != entry.get("_play"):
            p = self._plays[where] = {"play": entry.get("_play"), "t0": now, "ready": None}
        if not self.places:
            self._centre(c, zone, "No intersections chosen")
            return "skip" if now - p["t0"] > 4 else None
        size = (zone[2], zone[3])
        self._load(size)
        batch = (self.tiles.get(size) or {}).get("batch")
        if p["ready"] is None:
            if batch is None:                 # only when played before its tiles came (the rotation fetches ahead)
                self._centre(c, zone, "Fetching cameras" + "." * (1 + int(now * 2) % 3))
                return "skip" if now - p["t0"] > GIVE_UP_SEC else None
            # a pass plays the tiles it started with: a refresh meanwhile is for the next pass
            p["ready"], p["batch"], p["steps"] = now, batch, self.steps(batch, *size)
        if not p["steps"]:
            return "skip"
        i = int((now - p["ready"]) / self.view_sec)
        if i >= len(p["steps"]):
            p["ready"] = None                                   # another pass starts with the newest tiles
            i = len(p["steps"]) - 1
            self.draw_page(c, zone, p["batch"], *p["steps"][i])
            return "done"
        self.draw_page(c, zone, p["batch"], *p["steps"][i])
        return None

    def draw_page(self, c, zone, batch, pi, up, k):
        """One page: intersection ``pi`` with its views ``up`` (indexes), the ``k``-th of them large."""
        x, y, w, h = zone
        place = self.places[pi]
        big, sx, small, tops = self.layout(w, h, len(place["views"]))
        vi = up[k]
        tile = batch.get((pi, vi, *big))
        if tile is not None:
            c.Blit(tile, x, y)
        for j, top in enumerate(tops[:len(up) - 1]):            # the next views, in the order they'll be large
            vj = up[(k + 1 + j) % len(up)]
            t = batch.get((pi, vj, *small))
            if t is not None:
                c.Blit(t, x + sx, y + top)
            self._tag(c, x + sx + small[0], y + top, cam_names.tag_text(place["views"][vj].get("name") or ""), "5x8",
                      right=True)
        self._band(c, x, y, big[0], h, pi, place)
        self._tag(c, x, y, self._heading(place["views"][vi].get("name") or ""), "9x15B" if big[0] >= 200 else "6x10")

    # --- text -----------------------------------------------------------------------------------------------------
    def _font(self, name):
        f = self._fonts.get(name)
        if f is None:
            f = self._fonts[name] = graphics.Font()
            f.LoadFont(FONT_DIR + name + ".bdf")
        return f

    @staticmethod
    def _heading(name) -> str:
        """The large view's tag: "SOUTHBOUND", "LOOKING NORTH", "EAST", else "CAMERA 2" / "PANORAMA" (or nothing)."""
        p = cam_names.split(name)
        return (cam_names.dir_text(p, "full") or cam_names.view_text(p, "full")).upper()

    def _tag(self, c, x, y, text, font, right=False):
        if not text:
            return
        f = self._font(font)
        bw, bh = _tw(f, text) + 5, f.height + 1
        if right:
            x -= bw
        c.FillRect(x, y, bw, bh, Color(0, 0, 0))
        graphics.DrawText(c, f, x + 3, y + f.baseline + 1, AMBER, text)

    def _streets(self, pi, place, width):
        """The intersection's streets, one a line, and the biggest font both fit in (worked out once a width)."""
        key = (pi, width)
        hit = self._text.get(key)
        if hit is None:
            p = cam_names.split(place["name"])
            lines = [cam_names.short_street(s) for s in (p["street1"], p["street2"]) if s]
            font = next((n for n in NAME_FONTS if all(_tw(self._font(n), s) <= width for s in lines)), NAME_FONTS[-1])
            f = self._font(font)
            for i, s in enumerate(lines):                       # still too long in the smallest: cut to fit
                while s and _tw(f, s) > width:
                    s = s[:-1]
                lines[i] = s.rstrip()
            if len(self._text) > 64:
                self._text.clear()
            hit = self._text[key] = (lines, font)
        return hit

    def _band(self, c, x, y, w, h, pi, place):
        """The streets on a shaded band along the bottom of the large view; the city and which intersection of the
        handful this is (a row of dots) at its right."""
        small = self._font("5x8")
        city = place["city"].upper()
        n = len(self.places)
        dots = n * 7 - 3 if 1 < n <= 12 else 0
        side = max(_tw(small, city), dots)
        side = side + 8 if side and side + 8 < w // 2 else 0   # (a narrow zone keeps its width for the streets)
        lines, font = self._streets(pi, place, w - 8 - side)
        f = self._font(font)
        lh = f.height + 1
        bh = max(lh * len(lines) + 4, 22 if side else 0)
        by = y + h - bh
        _shade(c, x, by, w, bh, 0.45)
        for i, s in enumerate(lines):
            graphics.DrawText(c, f, x + 4, by + 3 + i * lh + f.baseline, WHITE, s)
        if side:
            rx = x + w - 4
            graphics.DrawText(c, small, rx - _tw(small, city), by + 3 + small.baseline, AMBER, city)
            for i in range(n if dots else 0):
                c.FillRect(rx - dots + i * 7, y + h - 8, 4, 4, AMBER if i == pi else DIM)

    def _centre(self, c, zone, text):
        f = self._font("5x8")
        x, y, w, h = zone
        graphics.DrawText(c, f, x + max(2, (w - _tw(f, text)) // 2), y + h // 2, GREY, text)
