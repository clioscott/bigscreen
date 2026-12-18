"""A log of every DriveBC event seen in the DriveBC screen's area, kept on the hub for the panel's History tab.

Every fetch records each event in the area, whatever the screen's filters: when it was first and last seen,
what it was at its latest (road, direction, description, severity, closed), whether it made the wall, and each
time its description, severity or closure changed. An event is ongoing while the feed still lists it, and
ended once it drops out. Entries are kept for a year (at most MAX_EVENTS), in
``~/bigscreen-state/history/drivebc.json`` (not synced to the Pi).
"""

from __future__ import annotations

import time

from hub import paths
from hub.util import atomic_write_json, read_json

PATH = paths.STATE_DIR / "history" / "drivebc.json"
KEEP_SEC = 365 * 86400
MAX_EVENTS = 5000
MAX_CHANGES = 30
TRACKED = ("description", "severity", "closed")          # a change to any of these is noted in the event's timeline
FIELDS = ("type", "subtype", "kind", "severity", "closed", "category", "road", "route_at", "highways", "direction",
          "from", "to", "landmark", "where", "description", "created", "updated", "start", "end")


def category(it):
    """The History tab's filter group: closure, incident, condition, construction, planned or other."""
    if it.get("category") == "futureEvents":
        return "planned"
    if it.get("closed"):
        return "closure"
    t = it.get("type")
    if t == "INCIDENT":
        return "incident"
    if t in ("ROAD_CONDITION", "WEATHER_CONDITION"):
        return "condition"
    if t == "CONSTRUCTION":
        return "construction"
    return "other"


def _centre(it):
    pts = [p for p in ((it.get("geometry") or {}).get("points") or []) if len(p) >= 2]
    if not pts:
        return None
    return [round(sum(p[0] for p in pts) / len(pts), 4), round(sum(p[1] for p in pts) / len(pts), 4)]


def load():
    data = read_json(PATH, {}) or {}
    return data if isinstance(data.get("events"), dict) else {"events": {}}


def record(seen, shown_ids, now=None, took_over=()):
    """Note this fetch: ``seen`` is every event in the area (``item_of`` dicts), ``shown_ids`` those on the wall,
    ``took_over`` those that took the wall over. Returns the updated log."""
    now = now or time.time()
    log = load()
    ev = log["events"]
    here = set()
    shown_ids, took_over = set(shown_ids), set(took_over)
    for it in seen:
        iid = it.get("id")
        if not iid:
            continue
        here.add(iid)
        snap = {k: it.get(k) for k in FIELDS}
        old = ev.get(iid)
        if old is None:
            old = ev[iid] = {"id": iid, "first_seen": now, "changes": [], "shown": False, "took_over": False,
                             "ever_closed": False}
        else:
            diff = {k: snap[k] for k in TRACKED if snap[k] != old.get(k)}
            if diff:
                old["changes"] = (old.get("changes") or [])[-(MAX_CHANGES - 1):] + [{"at": now, **diff}]
        old.update(snap)
        old.update(last_seen=now, active=True, group=category(it), centre=_centre(it))
        old["ever_closed"] = bool(old.get("ever_closed") or it.get("closed"))
        old["shown"] = bool(old.get("shown") or iid in shown_ids)
        old["took_over"] = bool(old.get("took_over") or iid in took_over)
    for iid, e in ev.items():
        if e.get("active") and iid not in here:
            e["active"] = False
            e["ended"] = now                                  # dropped out of the feed (cleared or finished)
    keep = sorted((e for e in ev.values() if e.get("active") or now - (e.get("last_seen") or 0) < KEEP_SEC),
                  key=lambda e: -(e.get("last_seen") or 0))[:MAX_EVENTS]
    log = {"events": {e["id"]: e for e in keep}, "since": log.get("since") or now, "updated": now}
    atomic_write_json(PATH, log)
    return log


def listing(days=None, now=None):
    """The log for the panel, most recent first (ongoing ones by when they started)."""
    now = now or time.time()
    log = load()
    out = [e for e in log["events"].values() if not days or e.get("active") or now - (e.get("last_seen") or 0) < days * 86400]
    out.sort(key=lambda e: (not e.get("active"), -(e.get("ended") or e.get("last_seen") or 0) if not e.get("active")
                            else -(e.get("created") or e.get("first_seen") or 0)))
    return {"events": out, "since": log.get("since"), "updated": log.get("updated")}
