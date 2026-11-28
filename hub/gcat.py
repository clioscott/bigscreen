"""Which satellites are still working: the active catalogue of GCAT, Jonathan McDowell's General Catalog of Artificial
Space Objects (planet4589.org/space/gcat, CC-BY: "data from GCAT (J. McDowell, planet4589.org/space/gcat)").

Space-Track's catalogue lists every satellite still in orbit, dead or alive, and doesn't say which is which. GCAT's
active list is the payloads that are, or may be, still in use (its author's judgement, brought up to date every so
often: a guess for the ones that never manoeuvre). Satellites Overhead's "other satellites" layer is cut to it
(hub/jobs/sats.py).

One plain file, asked for once a week (it changes slowly; one try a week whatever comes of it, given DEADLINE s
and no more: the satellites job has other things to do) → cache/gcat/active.tsv. Without it nothing is cut; nor
with one older than MAX_AGE, which would be hiding every satellite launched since (the job says how old it is)."""

from __future__ import annotations

import time

import requests

from hub import paths

URL = "https://planet4589.org/space/gcat/tsv/derived/active.tsv"
UA = {"User-Agent": "BigScreen/2 (home LED wall; satellites overhead)"}
TTL = 7 * 86400                  # s between fetches, and between tries
TIMEOUT = (10, 15)               # s to connect, s between pieces of the answer
DEADLINE = 30                    # s for the whole download
MAX_AGE = 60 * 86400             # a list older than this isn't used
OLD = 21 * 86400                 # ... and past this the job says it's getting old
MIN_ROWS = 3000                  # fewer than this isn't the list
ZOMBIE = "Z"                     # its TF column: still transmitting, long out of use (a 1965 weather satellite)

_parsed: dict = {}


def cache_dir():
    d = paths.CACHE_DIR / "gcat"
    d.mkdir(parents=True, exist_ok=True)
    return d


def active_file():
    return cache_dir() / "active.tsv"


def parse(text) -> set:
    """The US catalogue numbers of the active satellites in the list's text (its JCAT column: "S" and the number;
    the ones it calls zombies left out)."""
    out = set()
    cols = None
    for line in text.splitlines():
        if line.startswith("#"):
            if cols is None:
                cols = [c.strip() for c in line.lstrip("#").split("\t")]
            continue
        f = line.split("\t")
        if cols is None or len(f) < len(cols):
            continue
        r = dict(zip(cols, (x.strip() for x in f)))
        j = r.get("JCAT", "")
        if j[:1] == "S" and j[1:].isdigit() and r.get("TF") != ZOMBIE:
            out.add(int(j[1:]))
    return out


def _due(now) -> bool:
    for p in (active_file(), cache_dir() / "asked"):
        try:
            if now - p.stat().st_mtime < TTL:
                return False
        except OSError:
            pass
    return True


def refresh(now=None):
    """Fetch the list when the copy here is a week old (and it hasn't been asked for within the week)."""
    now = time.time() if now is None else now
    if not _due(now):
        return
    try:
        (cache_dir() / "asked").touch()
        until = time.monotonic() + DEADLINE
        r = requests.get(URL, headers=UA, timeout=TIMEOUT, stream=True)
        r.raise_for_status()
        parts = []
        for piece in r.iter_content(1 << 16):               # (one that trickles in is given up on)
            if time.monotonic() > until:
                return
            parts.append(piece)
        text = b"".join(parts).decode("utf-8", "replace")
        if len(parse(text)) < MIN_ROWS:
            return
        tmp = active_file().with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(active_file())
    except Exception:
        pass


def age(now=None):
    """How old (s) the list here is; None without one."""
    try:
        return max(0.0, (time.time() if now is None else now) - active_file().stat().st_mtime)
    except OSError:
        return None


def active(now=None):
    """The catalogue numbers of the active satellites (a set), from the list as last fetched; None without one, or
    with one older than MAX_AGE."""
    p = active_file()
    try:
        mt = p.stat().st_mtime
    except OSError:
        return None
    if (time.time() if now is None else now) - mt > MAX_AGE:
        return None
    hit = _parsed.get("active")
    if hit is None or hit[0] != mt:
        try:
            got = parse(p.read_text(encoding="utf-8"))
        except OSError:
            return None
        hit = _parsed["active"] = (mt, got if len(got) >= MIN_ROWS else None)
    return hit[1]
