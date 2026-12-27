"""Live webcam video for the wall.

The Pi has no CPU to spare for decoding video, so the hub does it: one ffmpeg per source, started when someone
watches (the wall or the control panel) and stopped a little after the last one leaves. ffmpeg hands over raw
frames scaled to WORK_W wide (the "lo" picture: the panel's editor, snapshots, health, a stream's first seconds)
and, when a crop needs more detail than that, a "hi" picture at the resolution the crops need, up to the stream's
own (yt-dlp lists every resolution a YouTube stream has: 720p, 1080p, 4K...). A zoomed crop is never upscaled from a
small picture: at the most, one source pixel per LED. Hi frames are never kept: each consumer (one wall zone, crop
and colour, or a panel preview) gets its frame rendered from them as they're decoded (Feed.consumer), so a 4K stream
costs no more memory than a 480p one. Each wall zone playing a feed (up to MAX_HI_OUTS) gets its own hi picture, cut
and scaled to the zone by ffmpeg on its own pipe (plans), so per frame Python only sharpens a zone-sized picture: the
hub has one Python core for every feed, and a feed whose frames it can't keep up with plays slower than real time on
the wall until the Pi's buffer runs dry. When the whole frame at the detail needed is over HI_BUDGET pixels, the hi
picture is just the region the crops cover. A run restarted for more detail carries on from the frame it stopped at
(Feed._resume_point), so the restart doesn't show.

Segments: a live YouTube feed doesn't hand ffmpeg a URL. Feed._feed_segments reads the HLS playlist and feeds each
segment into ffmpeg's stdin as soon as it's listed, starting START_BACK_SEC behind the newest (YouTube keeps the last
minute or hour of them): a feed comes up with that much video at once and a restart is seamless. Frames go to the Pi
as they're decoded; it plays them from its own deep buffer at an even rate (display/modules/webcam.py).

YouTube's live HLS stops at 1080p; a live stream's 1440p and 4K exist only as DASH segments (VP9 WebM, numbered like
the HLS ones). Those are used only when a crop needs more than the HLS has, and only on the video engine, which also
crops and scales them (4K in software would take the N100's CPU).

Sources (``modules.webcams.cams.<id>.source``):
    {"type": "youtube", "url": "https://www.youtube.com/watch?v=…"}   live stream; resolved with yt-dlp
    {"type": "stream",  "url": "https://…/index.m3u8"}                HLS, MP4, MJPEG, RTSP… anything ffmpeg opens
    {"type": "drivebc", "id": 18}                                       a DriveBC highway camera (a still, every few min)
    {"type": "image",   "url": "https://…/cam.jpg", "refresh_sec": 60}  any still image, fetched again every refresh_sec
Stills become a feed too: the latest image is published every second (so viewers know it's alive) and fetched again
every refresh_sec; each frame carries the image's age for the caption.

A crop is ``{"x", "y", "w"}`` in fractions of the source frame (left edge, top edge, width); its height follows
from the zone's shape, so a crop never stretches the picture. No crop: the largest centred one that fits.
"""

import collections
import os
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlencode, urlparse

import numpy as np
from PIL import Image

WORK_W = 640                 # the lo picture is this wide; a crop that needs no more detail comes out of it
MIN_SOURCE_H = 720           # YouTube: never a smaller stream than this when it has one (480p is soft and blocky)
SWS = "flags=area+full_chroma_int+accurate_rnd"   # every CPU scale: plain averaging, colour at every output pixel
                             # (without full_chroma_int swscale's RGB has half the colour resolution across: 40 dB
                             # against a reference, 57 dB with it), exact rounding
GPU_SCALE = os.environ.get("BIGSCREEN_NO_GPU_SCALE") != "1"   # YouTube runs scale on the video engine (gpu_filter)
GPU_ERRORS = ("vulkan", "vk_error", "libplacebo", "hwmap", "init_hw_device")   # in a line of ffmpeg's: gpu_error
GPU_WARNINGS = ("warning", "finishme")   # … unless it's one of these (Mesa prints one at the start of every run)
GPU_KEEP = 6                 # a 4K run: the video engine scales a region down to no less than this many times the
                             # picture wanted, the CPU averages the rest (its scaler alone: 21 dB, soft and smeared;
                             # this: 48 dB at a third of a core; a region already smaller than that is only cropped)
DEFAULT_QUALITY_H = 1080     # a webcam with no quality of its own plays the stream's 1080p (or its best below): at
                             # the wall's size 1080p already gives ~8 px per LED, and 4K costs bandwidth and a DASH run
HALF_QUALITY_H = 720         # ... and 720p while every zone playing it is one side of the wall (HALF_W wide or less): still
                             # ~5.7 source pixels per LED there, and under half of 1080p's work for the video engine, whose
                             # scaling is what the hub's feeds share (two sides of webcams outran it at 1080p: every feed
                             # fell to ~20 fps and the Pi's buffers ran dry, 2026-12-18)
HALF_W = 224                 # a zone this wide or less is one side of the wall
OVERSAMPLE = 1.5             # a crop gets this many source pixels per LED pixel when the stream has them (then
                             # scaled down: sharper than 1:1, which shows the encoder's blocks)
HI_BUDGET = 1920 * 1088      # the hi picture is at most this many pixels (a 4K zoom gets just its region)
MAX_HI_OUTS = 3              # zones a run cuts and scales in ffmpeg, each on its own pipe (plans): more than this share one
                             # region scaled here. (One shared region for two zones, e.g. the left half at 224 px and the
                             # right at 223, was most of the frame: 1080p RGB into Python 30 times a second and scaled
                             # with PIL there, which starved every other feed of the hub's one Python core.)
RAISE_GAP = 15.0             # a running feed restarts for more detail at most this often (a crop being zoomed)
DRAFT_SETTLE = 1.5           # a preview's crop counts towards the detail needed once it's held still this long
HW_DEVICE = "/dev/dri/renderD128"   # the N100's video engine (VAAPI): decodes 4K for almost nothing
DEFAULT_SHARPEN = 0.1        # unsharp mask after scaling down (colour.sharpen; 0 = off): crisper edges on the LEDs
MAX_FEEDS = 6                # ffmpegs at once (the wall's list prepares a few ahead: display/modules/webcam.py LOOKAHEAD)
GRACE_SEC = 15.0             # a feed outlives its last viewer (or warm ask, every 10 s) by this long
STALL_SEC = 20.0             # nothing decoded for this long: restart ffmpeg
BUFFER_SEC = 3.5             # playout buffer for HLS (YouTube): longer than a segment, so fetching the next one never
                             # shows as a freeze
BUFFER_SEC_LIVE = 0.3        # … for sources that already arrive in real time (RTSP, MJPEG)
BUFFER_HEADROOM = 4.0        # frames kept beyond the buffer (about one long segment) before the oldest are dropped
RECENT_FRAMES = 90           # published frames kept per feed (3 s at 30 fps) for viewers catching up
BACKLOG_SEC = 26.0           # a wall zone's frames kept this long (Consumer): the Pi's stream, opened ~16 s before its
                             # turn, gets its whole 20 s buffer at once, in full detail, from a feed warmed for the zone
                             # (at least START_BACK_SEC: a first run's burst is kept whole)
DECODED_SEC = 6.0            # decoded frames kept per feed for the wall's stream, which takes them as decoded (the
                             # Pi evens them out): a new viewer starts with these, a slow one catches up through them
OPEN_SEC = 45.0              # … or no first frame this long after starting it
RESOLVE_TTL = 3 * 3600.0     # YouTube manifest URLs last ~6 h; resolve again after 3 (fewer lookups: see BOT_COOL)
BOT_COOL = 20 * 60.0         # YouTube asked the hub to prove it isn't a bot: no new lookups for this long
LOOKUP_ARGS = ("--extractor-args", "youtube:formats=incomplete")   # a live stream's DASH formats (1440p, 4K) too,
                             # beside its HLS ones (yt-dlp leaves them out by default: it can't download them whole)
SEG_TIMEOUT = 20.0           # a segment or playlist request gives up after this long
LAG_MAX_SEC = 120.0          # lag_of never says more than this (it travels in the frame header's u32 of ms)
EDGE_AHEAD_SEC = 15.0        # lag_of moves the live edge on by the time since it last moved, at most this (a stream
                             # that stopped being filmed doesn't seem ever further ahead)
START_BACK_SEC = 25.0        # a feed's first run starts this far behind the newest segment: the Pi's buffer fills at once
CATCHUP_SPEED = 1.5          # a run fed segments (HLS, DASH) catches up at most this many times real time (ffmpeg
                             # -readrate). Uncapped, a new feed caught up from START_BACK_SEC at 2-3x and took 2-3x its
                             # share of the video engine (1080p: 12% -> ~38% of render) just as the next webcams were being
                             # prepared beside the one playing (2026-12-20). ffmpeg 7.1 holds the input to a schedule set
                             # when the run starts, so this caps the catch-up (and the time just after a stall) only: at
                             # live each 5 s segment is still decoded in one burst. Keep it well above 1 + the Pi's
                             # LAG_FALL_MIN (display/modules/webcam.py), or a capped catch-up looks stuck there
PLAYLIST_EVERY = 10.0        # the playlist is read again this often (sooner when the next segment isn't on it yet)
SCHEMES = {"http", "https", "rtsp", "rtsps", "rtmp", "rtmps"}
PROTOCOLS = "http,https,tcp,tls,crypto,httpproxy,rtsp,rtsps,rtmp,rtmps,rtmpt"     # network only: no file:, data:
NOISE = ("frame=", "  ", "Input #", "Output #", "Stream mapping", "Press [q]")
SIZE_RE = re.compile(r"Stream #(\d+):\d+.*Video: rawvideo.*?, (\d+)x(\d+)")       # an output (0 lo, 1 hi)
SRC_RE = re.compile(r"Stream #0:\d+.*Video: (?!rawvideo)(\w+).*?, (\d{2,5})x(\d{2,5})")  # the input (native size)
FPS_RE = re.compile(r"(\d+(?:\.\d+)?) fps")


class SourceError(ValueError):
    pass


STILLS = ("drivebc", "image")
DRIVEBC_IMAGE = "https://www.drivebc.ca/images/{id}.jpg"


def check_source(src) -> tuple[str, str]:
    """(type, url) of a source dict, or SourceError."""
    if not isinstance(src, dict):
        raise SourceError("source must be an object")
    kind = src.get("type", "stream")
    if kind == "drivebc":
        cid = src.get("id")
        if not isinstance(cid, int) or isinstance(cid, bool) or cid <= 0:
            raise SourceError("a DriveBC camera needs its numeric id")
        return kind, DRIVEBC_IMAGE.format(id=cid)
    url = str(src.get("url", "")).strip()
    if kind not in ("youtube", "stream", "image"):
        raise SourceError("source type must be youtube, stream, image or drivebc")
    schemes = {"http", "https"} if kind == "image" else SCHEMES
    if urlparse(url).scheme.lower() not in schemes or not urlparse(url).netloc:
        raise SourceError("an image URL must be http(s)" if kind == "image" else "source URL must be http(s), rtsp or rtmp")
    return kind, url


def refresh_of(src) -> float:
    """How often a still is fetched again (s)."""
    try:
        return max(20.0, min(3600.0, float((src or {}).get("refresh_sec") or 60)))
    except (TypeError, ValueError):
        return 60.0


DRIVEBC_CAMERA = "https://www.drivebc.ca/api/webcams/{id}/"
UA = {"User-Agent": "BigScreen/2 (home LED wall)"}


def drivebc_meta(url):
    """(when the camera's current picture was taken, why it's unavailable or "") from DriveBC's camera API.
    DriveBC's image responses carry no Last-Modified, so the time comes from here."""
    from datetime import datetime

    import requests
    cid = url.rsplit("/", 1)[-1].split(".")[0]
    m = requests.get(DRIVEBC_CAMERA.format(id=cid), timeout=15, headers=UA).json()
    why = "camera offline" if m.get("is_on") is False else "camera stale" if m.get("marked_stale") else ""
    try:
        at = datetime.fromisoformat(m["last_update_modified"]).timestamp()
    except (KeyError, TypeError, ValueError):
        at = None
    return at, why


def fetch_still(kind, url, known_at=None, meta=True):
    """(RGB array WORK_W wide, the image's time) for a still source. DriveBC's caption strip (the bottom ~6 %) goes.
    For DriveBC, when the picture is still the one taken at known_at, nothing is downloaded: (None, known_at).
    meta=False skips DriveBC's camera API (thumbnails): the time is then the fetch time."""
    import io
    from email.utils import parsedate_to_datetime

    import requests
    dbc_at = None
    if kind == "drivebc" and meta:
        try:
            dbc_at, why = drivebc_meta(url)
        except Exception:                                   # the camera API is down: the image may still be fine
            dbc_at, why = None, ""
        if why and known_at is None:
            raise SourceError(why)
        if known_at is not None and dbc_at is not None and dbc_at == known_at:
            return None, known_at
    r = requests.get(url, timeout=15, headers=UA)
    r.raise_for_status()
    img = Image.open(io.BytesIO(r.content)).convert("RGB")
    w, h = img.size
    if kind == "drivebc":
        img = img.crop((0, 0, w, int(h * 0.94)))
        w, h = img.size
    img = img.resize((WORK_W, max(2, round(h * WORK_W / w / 2) * 2)), Image.LANCZOS)
    if dbc_at is not None:
        at = dbc_at
    else:
        try:
            at = parsedate_to_datetime(r.headers["Last-Modified"]).timestamp()
        except (KeyError, TypeError, ValueError):
            at = time.time()
    return np.ascontiguousarray(np.asarray(img), dtype=np.uint8), min(at, time.time())


# --- resolving -----------------------------------------------------------------------------------------------
_resolved: dict = {}         # youtube url -> lookup()
_yt_block = {"until": 0.0}   # no YouTube lookups before this (after a bot check)


class BotCheck(SourceError):
    """YouTube refused the hub as a suspected bot: the hub is throttled, the webcam isn't down."""


def is_bot_check(text) -> bool:
    """YouTube refusing the hub (or the hub's own pause after that): never a sign the webcam is down."""
    t = str(text or "").lower()
    return any(s in t for s in ("not a bot", "sign in to confirm", "http error 429", "bot check", "limiting the hub"))
_resolve_lock = threading.Lock()


def deno_path() -> str:
    """deno for yt-dlp's YouTube challenges (some streams fail without a JS runtime): $BIGSCREEN_DENO, the user-level
    install (~/.deno/bin, not on the service's PATH), or deno on the PATH. "" when there is none."""
    import shutil
    from pathlib import Path
    for cand in (os.environ.get("BIGSCREEN_DENO"), str(Path.home() / ".deno" / "bin" / "deno"), shutil.which("deno")):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return ""


def cookies_path():
    """The YouTube session the hub signs in with (tools/youtube_signin.py puts it there): a cookies.txt in the
    state's secrets folder, never in git."""
    from hub import paths
    return paths.SECRETS_DIR / "youtube-cookies.txt"


_yt_session = {"ended": None}    # the sign-in (its file's time) YouTube no longer accepts
_session_lock = threading.Lock()


def _signed_in_names(text) -> bool:
    """Does this cookies.txt still hold a YouTube sign-in? (yt-dlp drops those cookies when YouTube ends it.)"""
    names = {p[5] for p in (line.split("\t") for line in text.splitlines())
             if len(p) >= 7 and p[0].endswith("youtube.com")}
    return "LOGIN_INFO" in names and bool(names & {"SAPISID", "__Secure-1PAPISID", "__Secure-3PAPISID"})


def _note_session(jar, at, sent, used, r):
    """After a run with the session: note when YouTube has ended it (the panel asks for a new sign-in), else keep the
    cookies YouTube renewed. The file keeps its time (when Scott signed in), and one replaced meanwhile (a new
    sign-in, another run) is left alone."""
    import tempfile
    from pathlib import Path
    if "cookies are no longer valid" in (r.stderr or ""):
        with _session_lock:
            if jar.read_bytes() != sent:                # renewed or replaced meanwhile: this says nothing about it
                return
            first, _yt_session["ended"] = _yt_session["ended"] != at, at
        if first:
            print("[webcams] YouTube has ended the hub's sign-in: run tools/youtube_signin.py", flush=True)
        return
    if r.returncode:
        return
    new = Path(used).read_bytes()
    if not _signed_in_names(new.decode("utf-8", "replace")):
        return
    with _session_lock:
        if _yt_session["ended"] == at:                  # YouTube took it after all
            _yt_session["ended"] = None
        if new == sent:
            return
        fd, name = tempfile.mkstemp(prefix=jar.name + ".", dir=jar.parent)      # (0600)
        tmp = Path(name)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(new)
            os.utime(tmp, (at, at))
            if jar.read_bytes() == sent:
                os.replace(tmp, jar)
        finally:
            tmp.unlink(missing_ok=True)


def _yt_dlp(*args, timeout=60):
    """yt-dlp, with deno for YouTube's challenges and the signed-in session when there is one (a copy per run:
    yt-dlp writes the jar back when it ends, and runs overlap; _note_session keeps what YouTube renewed)."""
    import tempfile
    deno = deno_path()
    js = ["--js-runtimes", f"deno:{deno}"] if deno else []
    jar, tmp = cookies_path(), None
    try:
        if jar.is_file():
            fd, tmp = tempfile.mkstemp(prefix="yt-cookies-", suffix=".txt")
            os.close(fd)
            with open(jar, "rb") as f:                  # (one open file: its time and its cookies belong together)
                at, sent = os.fstat(f.fileno()).st_mtime, f.read()
            with open(tmp, "wb") as f:
                f.write(sent)
            js += ["--cookies", tmp]
        # (warnings stay on: one of them is the only word that the session has ended)
        r = subprocess.run([sys.executable, "-m", "yt_dlp", "--no-playlist", *js, *args],
                           capture_output=True, text=True, timeout=timeout)
        if tmp:
            try:
                _note_session(jar, at, sent, tmp, r)
            except OSError as e:                        # never costs the lookup its answer
                print(f"[webcams] YouTube session not updated: {e}", flush=True)
        return r
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def youtube_state() -> dict:
    """For the panel: is the hub signed in to YouTube (and since when), and is YouTube refusing it now."""
    jar = cookies_path()
    try:
        at = jar.stat().st_mtime if jar.is_file() else None
    except OSError:
        at = None
    until = _yt_block["until"]
    return {"signed_in": at is not None, "signed_in_at": at,
            "session_ended": at is not None and _yt_session["ended"] == at,
            "blocked_until": until if until > time.time() else None, "blocked_why": _yt_block.get("why", ""),
            "blocks": _yt_block.get("count", 0)}


def youtube_check(url) -> dict:
    """Try YouTube again now (after signing in): forget the pause after a bot check and look ``url`` up afresh."""
    _yt_block["until"] = 0.0
    with _resolve_lock:
        _lookup_failed.clear()
    try:
        info = lookup(url, fresh=True)
        return {"ok": True, "title": info["title"], "formats": len(info["formats"]), **youtube_state()}
    except SourceError as e:
        return {"ok": False, "error": str(e), **youtube_state()}


def lookup(url, fresh=False, timeout=60) -> dict:
    """A YouTube stream's title, live status and every video resolution it has: {"title", "status", "formats":
    [{"url", "w", "h", "fps", "vcodec", "tbr", "audio"}], "at"}, smallest first. One yt-dlp lookup (what -g costs),
    kept RESOLVE_TTL."""
    with _resolve_lock:
        hit = _resolved.get(url)
        if hit and not fresh and time.time() - hit["at"] < RESOLVE_TTL:
            return hit
        failed = _lookup_failed.get(url)
        if failed and not fresh and time.time() - failed[0] < LOOKUP_RETRY:
            raise SourceError(failed[1])
    with _lookup_lock(url):
        with _resolve_lock:                             # another lookup of it may have just finished
            hit = _resolved.get(url)
            if hit and time.time() - hit["at"] < RESOLVE_TTL and (not fresh or time.time() - hit["at"] < 5):
                return hit
        try:
            return _lookup(url, timeout)
        except SourceError as e:
            if not isinstance(e, BotCheck):
                with _resolve_lock:
                    _lookup_failed[url] = (time.time(), str(e))
            raise


LOOKUP_RETRY = 60.0          # a stream whose lookup failed isn't looked up again for this long
_lookup_failed: dict = {}    # youtube url -> (when, why)
_lookup_locks: dict = {}


def _lookup_lock(url):
    with _resolve_lock:
        if len(_lookup_locks) > 200:
            _lookup_locks.clear()
        return _lookup_locks.setdefault(url, threading.Lock())


def cached(url):
    """lookup()'s answer if it's at hand, without asking YouTube (the panel's Picture numbers)."""
    with _resolve_lock:
        hit = _resolved.get(url)
        return hit if hit and time.time() - hit["at"] < RESOLVE_TTL else None


def _lookup(url, timeout):
    wait = _yt_block["until"] - time.time()
    if wait > 0:                                        # throttled: asking again only makes it last longer
        raise BotCheck(f"YouTube is limiting the hub (bot check); trying again in {int(wait // 60) + 1} min")
    try:
        r = _yt_dlp("-J", *LOOKUP_ARGS, url, timeout=timeout)
    except FileNotFoundError:
        raise SourceError("yt-dlp is not installed on the hub")
    except subprocess.TimeoutExpired:
        raise SourceError("YouTube took too long to answer")
    info = None
    if not r.returncode:
        try:
            import json
            info = json.loads(r.stdout)
        except ValueError:
            info = None
    if not isinstance(info, dict):
        lines = r.stderr.strip().splitlines() or ["yt-dlp failed"]
        err = next((s for s in reversed(lines) if s.startswith("ERROR")), lines[-1])     # (not a warning)
        if is_bot_check(err):
            _yt_block["until"] = time.time() + BOT_COOL
            _yt_block["why"] = err.replace("ERROR: ", "")[:200]
            _yt_block["count"] = _yt_block.get("count", 0) + 1
            print(f"[webcams] YouTube bot check: no lookups for {int(BOT_COOL // 60)} min ({err[:120]})", flush=True)
            raise BotCheck(err.replace("ERROR: ", "")[:300])
        raise SourceError(err.replace("ERROR: ", "")[:300])
    out = {"title": str(info.get("title") or ""), "status": str(info.get("live_status") or "NA"),
           "formats": formats_of(info), "at": time.time()}
    if not out["formats"]:
        raise SourceError("YouTube gave no video stream")
    if out["status"] not in ("is_live", "post_live", "NA", "None"):
        out["title"] = f"{out['title']} (not live: {out['status']})"
    with _resolve_lock:
        if len(_resolved) > 200:
            _resolved.clear()
        _resolved[url] = out
        _lookup_failed.pop(url, None)
    return out


def formats_of(info) -> list:
    """The video streams in yt-dlp's info, smallest first (video-only before muxed, 30 fps before 60, and H.264
    before VP9/AV1 at the same size: cheaper to decode without the video engine). A live stream's DASH formats
    ("dash": True: fetched a segment at a time, _feed_segments) are kept only where they're bigger than every HLS
    one, and only as WebM (each segment a whole file, so they simply join up)."""
    out, dash = [], []
    live = info.get("live_status") == "is_live"
    for f in info.get("formats") or []:
        try:
            w, h = int(f.get("width") or 0), int(f.get("height") or 0)
            fps = float(f.get("fps") or 0)
            tbr = float(f.get("tbr") or 0)
        except (TypeError, ValueError):
            continue
        vcodec = str(f.get("vcodec") or "none")
        u = str(f.get("url") or "")
        if w < 16 or h < 16 or vcodec == "none" or urlparse(u).scheme.lower() not in SCHEMES:
            continue
        adaptive = live and str(f.get("protocol") or "") in ("http", "https")
        if adaptive and (str(f.get("ext") or "") != "webm" or urlparse(u).scheme.lower() != "https"):
            continue                                       # (an MP4 one: its segments don't join up as they are)
        (dash if adaptive else out).append(
            {"url": u, "w": w, "h": h, "fps": fps, "vcodec": vcodec.split(".")[0], "tbr": tbr,
             "audio": str(f.get("acodec") or "none") != "none", "dash": adaptive})
    top_h = max((f["h"] for f in out), default=0)
    out += [f for f in dash if f["h"] > top_h]
    pref = {"avc1": 0, "h264": 0, "vp09": 1, "vp9": 1, "av01": 2}
    # 30 fps before 60 at the same size: the wall plays 30 (the panels' 60 Hz shows each frame twice), so a 60 fps
    # stream would be decoded only to drop every other frame
    out.sort(key=lambda f: (f["h"], f["audio"], f["fps"] > 31, pref.get(f["vcodec"], 3), -f["fps"], f["tbr"]))
    return out


def playable(formats, hw=None) -> list:
    """The formats this hub can play now: DASH ones only on the video engine (4K VP9 in software would take the
    CPU). ``hw``: hw_decode() when None."""
    if hw is None:
        hw = hw_decode()
    return [f for f in formats if hw or not f.get("dash")]


def native_of(formats):
    """The biggest of a stream's formats (its own resolution), or None."""
    return max(formats, key=lambda f: (f["h"], f["w"], f["fps"], -f.get("audio", False))) if formats else None


def pick_format(formats, need_w=0.0, min_h=MIN_SOURCE_H, snaps=()):
    """The smallest format at least need_w wide (and at least min_h tall when the stream has that), else the
    biggest. With ``snaps`` [(out_w, out_h, crop)] (Whole pixels crops), the smallest of those on which every one is
    still an exact multiple, if any is. None when there are none."""
    if not formats:
        return None
    top = native_of(formats)
    floor = min(min_h, top["h"])
    ok = [f for f in formats if f["w"] >= need_w and f["h"] >= floor]
    if snaps and ok:
        # the smallest on which the most of them are exact; none: the most detail (crop_box then snaps each to the
        # nearest whole multiple there), never the smallest (a 5:1 crop on 720p is 2.5 pixels per LED)
        best = max(sum(1 for ow, oh, c in snaps if snap_k(c, f["w"], f["h"], ow, oh)) for f in ok)
        if best:
            return next(f for f in ok if sum(1 for ow, oh, c in snaps if snap_k(c, f["w"], f["h"], ow, oh)) == best)
        return ok[-1]
    return ok[0] if ok else top


def is_snap(crop) -> bool:
    return isinstance(crop, dict) and bool(crop.get("snap")) and bool(crop.get("w"))


def choose_format(formats, wants, hw=None, quality=None, live=None):
    """The format a feed should decode for these consumers [(out_w, out_h, crop)]: the smallest playable one giving
    each crop OVERSAMPLE pixels per LED, on which every Whole pixels crop is still exact (4K and 1080p both are for
    a crop made on either: 4K is 2 x 2 of 1080p). ``quality`` (the webcam's own choice, quality_of): None (the
    default) is DEFAULT_QUALITY_H whatever the crops need; "auto": what the crops need; a height: at least that tall
    ("max": the biggest there is); "upto<height>" (set for every webcam: common/webcam_globals.py): the biggest
    no taller than that. ``live``: the zones playing it now or about to (Feed.live_wants): the default is
    HALF_QUALITY_H while every one of them is one side of the wall (default_height)."""
    fs = playable(formats, hw)
    if not fs:
        return None
    cap = cap_of(quality)
    if cap:
        fs = [f for f in fs if f["h"] <= cap] or fs[:1]
        quality = "max"
    if quality is None:
        quality = default_height(live)
        fs = [f for f in fs if f["h"] <= quality] or fs[:1]
    top = native_of(fs)
    need = max([need_of(top["w"], top["h"], ow, oh, {k: v for k, v in c.items() if k != "snap"}
                        if is_snap(c) else c) for ow, oh, c in wants] or [0.0])
    min_h = MIN_SOURCE_H
    if quality == "max":
        min_h = top["h"]
    elif isinstance(quality, int) and not isinstance(quality, bool):
        min_h = max(min_h, quality)
    return pick_format(fs, need, min_h, snaps=[w for w in wants if is_snap(w[2])])


def cut(x, y, w, h) -> str:
    """ffmpeg filters that cut region (x, y, w, h) out of a decoded 4:2:0 frame, ending in a comma. A plain crop at
    an odd x swaps the two colour signals of a hardware-decoded (NV12: U and V interleaved) frame: blue skin, orange
    sky. So an odd corner is cut from the even pixel before it, at full colour resolution (4:4:4), and trimmed
    there: exact, and the same for hardware and software decoding."""
    if not (x % 2 or y % 2):
        return f"crop=w={w}:h={h}:x={x}:y={y}:exact=1,"
    dx, dy = x % 2, y % 2
    return (f"crop=w={w + dx}:h={h + dy}:x={x - dx}:y={y - dy}:exact=1,"
            f"scale=iw:ih:flags=bilinear+accurate_rnd,format=yuv444p,"
            f"crop=w={w}:h={h}:x={dx}:y={dy}:exact=1,")


def hw_input(gpu=False) -> list:
    """ffmpeg's options for decoding on the video engine; ``gpu``: the frames stay there for gpu_filter (a Vulkan
    device on the same card as VAAPI's)."""
    if not gpu:
        return ["-hwaccel", "vaapi", "-hwaccel_device", HW_DEVICE]     # frames come back to memory by themselves
    return ["-init_hw_device", f"vaapi=va:{HW_DEVICE}", "-init_hw_device", "vulkan=vk@va", "-hwaccel", "vaapi",
            "-hwaccel_device", "va", "-hwaccel_output_format", "vaapi", "-filter_hw_device", "vk"]


def gpu_filter(out_w, out_h, region=None) -> str:
    """ffmpeg filters that turn a frame on the video engine, or ``region`` (x, y, w, h) of it, into an out_w x out_h
    RGB picture in memory (out_h may be an expression of iw and ih, for a whole frame whose size isn't trusted):
    libplacebo cuts it (any corner: no NV12 trouble), turns the stream's YUV into RGB by the stream's own
    matrix and range, and averages it down *in light*. swscale (SWS) averages the coded values, which aren't
    proportional to light: a lamp one source pixel wide among three dark ones comes out at 6 % of full brightness
    where the LED should give 25 %, so night scenes lost their lights and neon (measured on real streams: the wall
    put out 4-9 % less light, lights up to 50 levels too dark). "nearest" with libplacebo's anti-aliasing is plain
    averaging (the area filter): 43 dB against a float reference averaged in light, where SWS gets 27. No dithering:
    the picture is exactly the average, rounded. And it costs less than half the CPU of the swscale chain (32 % of an
    N100 core against 75 % for a 1080p30 run with both pictures)."""
    cut_ = "" if region is None else "crop_x={}:crop_y={}:crop_w={}:crop_h={}:".format(*region)
    return (f"libplacebo=w={out_w}:h={out_h}:{cut_}downscaler=nearest:"
            f"dithering=-1:format=rgba,hwdownload,format=rgba,format=rgb24")


LO_VAAPI = f"scale_vaapi=w={WORK_W}:h=-2:mode=hq:format=nv12,hwdownload,format=nv12,format=rgb24"   # _gpu_filters


def gpu_error(line) -> bool:
    """Is this line of ffmpeg's about the video engine's scaler going wrong? (No Vulkan driver, a device that won't
    open, a filter that can't be set up, a frame it can't map.) Not the driver's own warnings, which every healthy
    run prints."""
    text = line.lower()
    return any(s in text for s in GPU_ERRORS) and not any(s in text for s in GPU_WARNINGS)


def default_height(live=None) -> int:
    """The source height a webcam with no quality of its own plays at: HALF_QUALITY_H while every zone playing it
    (``live`` [(out_w, out_h, crop)]) is one side of the wall, else DEFAULT_QUALITY_H (none known, or a Whole pixels
    crop among them: the default too)."""
    if live and all(int(w[0]) <= HALF_W and not is_snap(w[2]) for w in live):   # (a Whole pixels crop was set
                                                                                  # on the stream it's exact on)
        return HALF_QUALITY_H
    return DEFAULT_QUALITY_H


def cap_of(quality) -> int:
    """The height an "upto<height>" quality stops at, or 0 for any other quality."""
    if isinstance(quality, str) and quality.startswith("upto"):
        try:
            return max(0, int(quality[4:]))
        except ValueError:
            return 0
    return 0


def quality_of(values):
    """The quality asked of a stream by every saved webcam showing it (None: the default, "auto", "max" or a
    height): the most of them ("max", then the tallest, then "auto"), or None (the default, DEFAULT_QUALITY_H)."""
    best, auto, cap = None, False, 0
    for q in values:
        if q == "max":
            return "max"
        cap = max(cap, cap_of(q))
        if isinstance(q, int) and not isinstance(q, bool) and (best is None or q > best):
            best = q
        auto = auto or q == "auto"
    if cap and (best is None or cap >= best):            # (a webcam asking for a taller one than the cap gets it)
        return f"upto{cap}"
    return best if best is not None else "auto" if auto else None


def forced(quality) -> bool:
    """A height chosen for the webcam ("max" or a number): every crop is cut from that stream's own pixels."""
    return quality not in (None, "auto")


def resolve(kind, url, fresh=False, timeout=60, need_w=0.0, min_h=MIN_SOURCE_H) -> tuple[str, str]:
    """(media URL for ffmpeg, title). YouTube pages go through lookup(): the smallest stream that's at least need_w
    wide (pick_format), never a DASH one (ffmpeg can't open those by URL)."""
    if kind != "youtube":                               # streams and stills are used as given
        return url, ""
    info = lookup(url, fresh, timeout)
    return pick_format(playable(info["formats"], hw=False), need_w, min_h)["url"], info["title"]


_hw = {"failed": False}


def hw_decode() -> bool:
    """Can ffmpeg use the video engine? (The hub's user must be in the render group.)"""
    return not _hw["failed"] and os.path.exists(HW_DEVICE) and os.access(HW_DEVICE, os.R_OK | os.W_OK)


# --- DASH segments (a live stream's 1440p and 4K) -------------------------------------------------------------
SEG_TRIES = 3                # a segment request is tried this often (1 s, then 2 s apart) before the run gives up


def _retrying(fn, tries=SEG_TRIES):
    """fn() again after a blip: a timeout, a dropped connection, a cut-short read, 429 or 5xx. Other HTTP errors (403:
    the URL expired; 404: no such segment) are answers, raised at once."""
    import http.client
    for i in range(tries):
        try:
            return fn()
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500 or i == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.IncompleteRead,
                http.client.RemoteDisconnected):
            if i == tries - 1:
                raise
        time.sleep(1.0 + i)


def seg_head(url) -> int:
    """The newest segment's number (YouTube's X-Head-Seqnum, from a HEAD of the format's URL)."""
    def ask():
        req = urllib.request.Request(url, method="HEAD", headers=UA)
        with urllib.request.urlopen(req, timeout=SEG_TIMEOUT) as r:
            v = r.headers.get("X-Head-Seqnum")
        try:
            return int(v)
        except (TypeError, ValueError):
            raise SourceError(f"YouTube gave no segment number ({v!r})")
    return _retrying(ask)


def seg_get(url, n=None) -> bytes:
    """A segment: an HLS one by its URL, or DASH segment n of a format URL (a whole WebM file, ~5 s). A blip is
    retried (_retrying)."""
    if n is not None:
        url += ("&" if "?" in url else "?") + urlencode({"sq": n})

    def get():
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=SEG_TIMEOUT) as r:
            return r.read()
    return _retrying(get)


def write_all(sink, data) -> None:
    """All of data into a raw (unbuffered) pipe: one write() may take only part of it."""
    view = memoryview(data)
    while view:
        n = sink.write(view)
        if n is None:                                   # (non-blocking only; not for these pipes)
            time.sleep(0.01)
            continue
        view = view[n:]


def is_hls(url) -> bool:
    u = str(url or "")
    return "/hls_playlist/" in u or ".m3u8" in urlparse(u).path


def get_playlist(url) -> list:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=SEG_TIMEOUT) as r:
        return parse_playlist(r.read().decode("utf-8", "replace"), url)


def start_seq(segs) -> int:
    """Where a feed's first run starts: the segment START_BACK_SEC behind the end of the newest (or the oldest
    listed, when the playlist is shorter)."""
    back, pick = 0.0, segs[-1]
    for s in reversed(segs):
        pick = s
        back += s.dur
        if back >= START_BACK_SEC:
            break
    return pick.seq


class Seg(tuple):
    """One HLS segment: (seq, when its first frame was filmed (epoch s, or None), duration s, URL, after a
    discontinuity)."""
    seq = property(lambda s: s[0])
    pdt = property(lambda s: s[1])
    dur = property(lambda s: s[2])
    url = property(lambda s: s[3])
    disc = property(lambda s: s[4])


def parse_playlist(text, base="") -> list:
    """An HLS media playlist's segments, oldest first, each dated from EXT-X-PROGRAM-DATE-TIME (the tag dates the
    segment after it; the ones after that follow on by their durations)."""
    import datetime
    from urllib.parse import urljoin
    out, seq, pdt, dur, disc = [], 0, None, None, False
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            try:
                seq = int(line.split(":", 1)[1])
            except ValueError:
                pass
        elif line.startswith("#EXT-X-PROGRAM-DATE-TIME:"):
            try:
                pdt = datetime.datetime.fromisoformat(line.split(":", 1)[1].replace("Z", "+00:00")).timestamp()
            except ValueError:
                pdt = None
        elif line.startswith("#EXTINF:"):
            try:
                dur = float(line.split(":", 1)[1].split(",")[0])
            except ValueError:
                dur = None
        elif line.startswith("#EXT-X-DISCONTINUITY") and not line.startswith("#EXT-X-DISCONTINUITY-SEQUENCE"):
            disc = True
        elif line and not line.startswith("#"):
            d = dur if dur and dur > 0 else 5.0
            out.append(Seg((seq, pdt, d, urljoin(base, line), disc)))
            seq += 1
            pdt = pdt + d if pdt is not None else None
            dur, disc = None, False
    return out


# --- how much detail a crop needs -------------------------------------------------------------------------------
def crop_frac(src_w, src_h, out_w, out_h, crop=None):
    """The crop as fractions of the frame (x, y, w, h), as the wall cuts it (crop_box)."""
    l, t, r, b = crop_box(src_w, src_h, out_w, out_h, crop)
    return l / src_w, t / src_h, (r - l) / src_w, (b - t) / src_h


def need_of(src_w, src_h, out_w, out_h, crop=None) -> float:
    """How wide the whole frame must be decoded for this crop to get OVERSAMPLE source pixels per LED pixel. A
    "snap" crop needs the stream's own pixels, unscaled (its whole multiples are of those)."""
    if is_snap(crop):
        return 1e6
    return out_w / max(1e-3, crop_frac(src_w, src_h, out_w, out_h, crop)[2]) * OVERSAMPLE


def plan(src_w, src_h, wants, force=False) -> dict | None:
    """The hi picture for these consumers [(out_w, out_h, crop)] of a src_w x src_h stream: None when the lo picture
    is enough, else {"full_w": the whole frame's width at this detail, "x", "y", "w", "h": the region in source
    pixels (the crops' region, or the whole frame when that's most of it), "out_w", "out_h": the hi
    picture's size}. Never more
    pixels than the source has."""
    if src_w < 16 or src_h < 16:
        return None
    if force:                                            # a feed's run: every crop from the stream's own pixels, in one
        full_w = float(src_w)                            # step (through lo, scaled twice, it came out soft: 33 dB)
    else:
        wants = [w for w in wants if need_of(src_w, src_h, *w) > WORK_W * 1.1]    # the rest come out of lo
        if not wants:
            return None
        full_w = min(float(src_w), max(need_of(src_w, src_h, *w) for w in wants))
    if not wants or full_w <= WORK_W * 1.1:
        return None
    # one crop needs it (the usual case: a webcam's crop above the clock): ffmpeg cuts it from the stream's own
    # pixels and scales it straight to the zone ("exact": the consumer's frame then needs no scaling here). A Whole
    # pixels crop cost ~1 core as a full-size region converted to RGB and averaged in Python; this, ~0.35.
    cut = {(ow, oh, crop_box(src_w, src_h, ow, oh, c)) for ow, oh, c in wants}
    if len(cut) == 1:
        (ow, oh, (l, t, r, b)), = cut
        if r - l >= ow and b - t >= oh:                  # (never scaled up)
            return {"full_w": src_w, "x": l, "y": t, "w": r - l, "h": b - t, "out_w": ow, "out_h": oh, "exact": True}
    k = full_w / src_w                                   # hi pixels per source pixel (<= 1: never upscaled)
    # just the crops' region (and a margin): every hi pixel costs a colour conversion in ffmpeg and a copy here, and
    # a Whole pixels crop above the clock made the whole 1080p frame the hi picture (~1 core per webcam; the region:
    # ~0.6). The whole frame only when the region is most of it anyway.
    boxes = [crop_frac(src_w, src_h, *w) for w in wants]
    m = 0.04
    x0, y0 = max(0.0, min(b[0] for b in boxes) - m), max(0.0, min(b[1] for b in boxes) - m)
    x1, y1 = min(1.0, max(b[0] + b[2] for b in boxes) + m), min(1.0, max(b[1] + b[3] for b in boxes) + m)
    if (x1 - x0) * (y1 - y0) > 0.85:
        x0, y0, x1, y1 = 0.0, 0.0, 1.0, 1.0
    area = (x1 - x0) * src_w * k * (y1 - y0) * src_h * k
    if area > HI_BUDGET:                                 # too big at this detail: a little less detail
        k *= (HI_BUDGET / area) ** 0.5

    def even(v):
        return int(v) // 2 * 2

    def even_up(v):
        return -(-int(-(-v // 1)) // 2) * 2
    x, y = even(x0 * src_w), even(y0 * src_h)
    w, h = min(src_w, even_up(x1 * src_w)) - x, min(src_h, even_up(y1 * src_h)) - y
    w, h = even(w), even(h)
    out_w = max(2, min(w, even(w * k + 1)))
    out_h = max(2, min(h, even(h * out_w / w + 1)))
    return {"full_w": round(src_w * out_w / w), "x": x, "y": y, "w": w, "h": h, "out_w": out_w, "out_h": out_h}


def plans(src_w, src_h, wants, force=False) -> list:
    """The hi pictures a run makes for these consumers: with ``force`` (a feed's run) and up to MAX_HI_OUTS zones,
    one "exact" picture per zone, cut from the stream's own pixels and scaled to the zone by ffmpeg, each on its own
    pipe, so nothing is scaled here; else [plan()] (one region, each consumer scaled from it here). [] when the lo
    picture is enough."""
    if force and src_w > WORK_W * 1.1 and src_h >= 16:
        cuts = []
        for ow, oh, c in wants:
            cut_ = (int(ow), int(oh), crop_box(src_w, src_h, ow, oh, c))
            if cut_ not in cuts:
                cuts.append(cut_)
        if 1 < len(cuts) <= MAX_HI_OUTS and all(r - l >= ow and b - t >= oh for ow, oh, (l, t, r, b) in cuts):
            return [{"full_w": src_w, "x": l, "y": t, "w": r - l, "h": b - t, "out_w": ow, "out_h": oh, "exact": True}
                    for ow, oh, (l, t, r, b) in cuts]
    p = plan(src_w, src_h, wants, force)
    return [p] if p is not None else []


def covers(p, src_w, src_h, want) -> bool:
    """Does hi plan p give this consumer [(out_w, out_h, crop)] what it needs: inside the region, enough detail?"""
    if p is None:
        return False
    if p.get("exact"):                                   # cut and scaled for one zone and crop: just that one
        return (want[0], want[1]) == (p["out_w"], p["out_h"]) and             crop_box(src_w, src_h, *want) == (p["x"], p["y"], p["x"] + p["w"], p["y"] + p["h"])
    fx, fy, fw, fh = crop_frac(src_w, src_h, *want)
    inside = fx * src_w >= p["x"] - 1 and fy * src_h >= p["y"] - 1 and (fx + fw) * src_w <= p["x"] + p["w"] + 1 \
        and (fy + fh) * src_h <= p["y"] + p["h"] + 1
    return inside and p["full_w"] >= min(src_w, need_of(src_w, src_h, *want)) * 0.9


config_needs = None          # hub/app.py: (type, url) -> [(out_w, out_h, crop)], every place the saved webcams with
                             # this source play: a feed starts with the detail they need (no restart once on screen)
config_quality = None        # hub/app.py: (type, url) -> the stream quality its saved webcams ask for (quality_of)


def quality_for(kind, url):
    try:
        return config_quality(kind, url) if callable(config_quality) else None
    except Exception:
        return None


# --- feeds -----------------------------------------------------------------------------------------------------
class Frame(np.ndarray):
    """A lo frame that knows its place in the decoded order (dseq), so a preview can find the hi render of it."""
    dseq = 0


def _key_of(w, h, crop, colour):
    c = crop if isinstance(crop, dict) and crop.get("w") else None
    return (int(w), int(h), None if c is None else (round(float(c.get("x", 0)), 5), round(float(c.get("y", 0)), 5),
                                                     round(float(c["w"]), 5), bool(c.get("snap"))),
            tuple(sorted((k, round(float(v), 3)) for k, v in (colour or {}).items())))


class Consumer:
    """One thing the feed renders for: a wall zone (fixed size, crop and colour) or a panel preview (its draft changes;
    ``ver`` counts the changes). Its frames are rendered as they're decoded, from the hi picture when there is one:
    ``frames`` holds (dseq, ver, frame) for DECODED_SEC."""

    def __init__(self, w, h, crop=None, colour=None, draft=False, maxlen=200):
        self.w, self.h, self.crop, self.colour = int(w), int(h), crop, colour
        self.draft = draft
        self.ver, self.changed = 0, time.time()
        self.refs = 0
        self.frames = collections.deque(maxlen=maxlen)
        self.lock = threading.Lock()

    def want(self):
        return (self.w, self.h, self.crop)

    def settled(self):
        return not self.draft or time.time() - self.changed >= DRAFT_SETTLE

    def set(self, w, h, crop, colour):
        """A preview's draft changed (its frames from before are re-rendered from lo until new ones come)."""
        if (int(w), int(h), crop, colour) != (self.w, self.h, self.crop, self.colour):
            with self.lock:
                self.w, self.h, self.crop, self.colour = int(w), int(h), crop, colour
                self.ver += 1
                self.changed = time.time()

    def add(self, dseq, ver, frame):
        with self.lock:
            if self.frames and dseq <= self.frames[-1][0]:     # (dseq only grows, across ffmpeg runs too)
                return
            self.frames.append((dseq, ver, frame))

    def _index(self, dseq):
        """Where dseq is (or would go) in frames. Numbers can have gaps (a frame lo never sent, a render that
        failed), so they're searched, not counted."""
        import bisect
        return bisect.bisect_left([f[0] for f in self.frames], dseq)

    def after(self, seq):
        """The first frame after dseq ``seq`` still kept: (dseq, frame), or None."""
        with self.lock:
            if not self.frames or self.frames[-1][0] <= seq:
                return None
            d, _, fr = self.frames[self._index(seq + 1)]
            return d, fr

    def oldest(self, back=None, fps=15):
        """The dseq a new stream starts after: just before the oldest kept, or (``back``: a stream reconnecting, its
        last frame this many seconds ago) about where it left off, so it doesn't replay seconds it has shown. Decoded
        frames come at the feed's fps (dseq counts them)."""
        with self.lock:
            if not self.frames:
                return None
            first = self.frames[0][0] - 1
            if back is None:
                return first
            return max(first, self.frames[-1][0] - int(max(0.0, back) * max(1, fps)))

    def for_dseq(self, dseq):
        """The render of decoded frame dseq with the current draft, or None (not rendered, or an older draft)."""
        with self.lock:
            if not self.frames:
                return None
            i = self._index(dseq)
            if i < len(self.frames) and self.frames[i][0] == dseq and self.frames[i][1] == self.ver:
                return self.frames[i][2]
        return None


class Feed:
    """One source decoded by one ffmpeg; the newest frame is always in ``frame`` (h, WORK_W, 3) uint8."""
    _lo_vaapi = False

    def __init__(self, kind, url, fps, refresh=60.0, zone=None):
        self.kind, self.url, self.fps = kind, url, fps
        self.frame = None
        self.seq = 0
        self.frame_t = 0.0
        self.size = None
        self.title = ""
        self.state = "starting"          # starting | live | retrying | stopped
        self.error = ""
        self.viewers = 0
        self.last_view = time.time()
        self.started = time.time()
        self.restarts = 0
        self._times = []
        self._proc = None
        self._restart = False
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._buf = collections.deque()  # decoded frames waiting for their turn (the pacer publishes them)
        self._buf_lock = threading.Lock()
        self.recent = collections.deque(maxlen=RECENT_FRAMES)
        self.decoded = collections.deque(maxlen=int(DECODED_SEC * max(1, fps)) + 1)   # (dseq, frame), as decoded
        self.dseq = 0   # (seq, frame) just published: a viewer that fell
                                                                # behind (a busy hub) catches up instead of skipping
        self._buffer_sec = BUFFER_SEC
        self._new_run = False
        self.decoded_t = 0.0
        self.underflows = 0
        self._health_t = 0.0             # last time what it shows was noted (note_health)
        self._stop = threading.Event()   # set by _run when the feed ends; the pacer exits on it
        self._waiters = set()            # (event loop, asyncio.Event) of async readers, woken on every frame
        self.image_t = None              # stills: when the current image was taken
        self.refresh = refresh
        self._still = None
        self.consumers = {}              # key -> Consumer (Feed.consumer)
        self._expected = {}              # key -> ((w, h, crop), until): a wall zone about to play it (expect)
        self.formats = []                # YouTube: every resolution the stream has (lookup)
        self.native = None               # the stream's own resolution: {"w", "h", "fps", "vcodec"}
        self.source = None               # what's being decoded now: {"w", "h", "fps", "vcodec"}
        self.hi = None                   # the hi picture now (plan()), or None: the lo one is enough
        self.extra = []                  # more exact hi pictures (plans()): one per other zone, each on its own pipe
        self._multi_broken = False       # a run with a picture per zone wouldn't open: one shared region (plan())
        self._resume = False             # the next run carries on where this one stopped (_kick: more detail, a
        self._last_run = None            # higher rate): the last run's notes (_decode, _feed_segments)
        self.hw = False                 # decoding on the video engine
        self._run_t = 0.0                # when the current ffmpeg started
        self._run_hi = False             # the current ffmpeg gives a hi picture (its reader renders the consumers)
        self._hi_broken = False          # a run with a hi picture wouldn't open: this feed sticks to lo
        self._lo_vaapi = False           # the run's lo picture is VAAPI's (_gpu_filters): no backlog from it
        self._dash_broken = False        # a DASH run wouldn't open: this feed sticks to HLS
        self.gpu = False                 # scaling on the video engine (gpu_filter)
        self._gpu_broken = False         # a run scaling there wouldn't open, or broke: this feed scales on the CPU
        self._gpu_trial = False          # … on trial: it didn't open for no reason given; if the CPU run doesn't open
                                         # either, the video engine wasn't the trouble and gets the feed back
        self._gpu_fails = 0              # runs in a row there that no segment reached (see _decode)
        self._fed = False                # this run's fetcher got a segment into ffmpeg
        self._seg_error = ""             # … or why it couldn't
        # YouTube: segments fetched here and fed to ffmpeg as they're listed (_feed_segments)
        self._seg = None                 # this run's segments ({"timing", "dash"}), or None: ffmpeg opens the URL
        self._seg_broken = False         # fetching segments didn't work for this stream: ffmpeg opens it
        self._next_seq = None            # the next segment to feed (a new run resumes the timeline from it)
        self._expired = False            # the run ended on an expired URL: look the stream up again, at once
        if zone:
            # the wall zone it's started for (w, h, crop, colour), known before the first run is chosen: expect() after
            # starting raced the lookup, which is instant once cached, so the first run had no zone (the default 1080p,
            # no hi picture: the zone's frames scaled here from lo, on the CPU) and restarted ~RAISE_GAP later for it
            self.expect(*zone)
        threading.Thread(target=self._run, name=f"webcam-{urlparse(url).netloc}", daemon=True).start()
        if kind not in STILLS:                              # stills publish directly
            threading.Thread(target=self._pace, name="webcam-pacer", daemon=True).start()

    # viewers -------------------------------------------------------------------------------------------------
    def attach(self):
        with self._lock:
            self.viewers += 1
            self.last_view = time.time()

    def detach(self):
        with self._lock:
            self.viewers = max(0, self.viewers - 1)
            self.last_view = time.time()

    def add_waiter(self, loop, event):
        with self._lock:
            self._waiters.add((loop, event))

    def remove_waiter(self, loop, event):
        with self._lock:
            self._waiters.discard((loop, event))

    def _cap(self):
        return int((self._buffer_sec + BUFFER_HEADROOM) * max(1, self.fps))

    def wanted(self):
        return self.viewers > 0 or time.time() - self.last_view < GRACE_SEC

    def raise_fps(self, fps):
        """Decode at least this fast (viewers wanting fewer frames skip some); restarts ffmpeg if it has to."""
        if self.kind in STILLS or fps <= self.fps:
            return
        self.fps = fps
        self._kick()

    def _kick(self):
        """Run again now (more detail, a higher rate), carrying on from the last frame decoded (_resume_point)."""
        proc = self._proc
        if proc is not None and proc.poll() is None:
            self._restart = self._resume = True
            proc.kill()

    def lag_of(self, dseq):
        """How far frame ``dseq`` is behind the newest video listed (s): the video still to come after it, which a run
        that started START_BACK_SEC back sends faster than it's filmed until it catches up. The Pi starts playing at a
        depth that counts it (display/modules/webcam.py Stream.current), so the catch-up never piles up past its
        buffer. The playlist is read only every PLAYLIST_EVERY while a run catches up, so the edge also moves on by the
        time since it was last seen to move (up to EDGE_AHEAD_SEC): the video filmed meanwhile is still to come too.
        0 when unknown (a run not fed by segments, which comes in real time)."""
        run = getattr(self, "_last_run", None) or {}
        edge, fps = run.get("edge"), run.get("fps") or 0
        if edge is None or fps <= 0:
            return 0.0
        edge += min(EDGE_AHEAD_SEC, max(0.0, time.time() - run.get("edge_t", time.time())))
        t = (dseq - run.get("base", 0) - 1 + run.get("skip", 0)) / fps   # frame k of a run: (skip + k - 1) / fps in
        return max(0.0, min(LAG_MAX_SEC, edge - t))                    # (an earlier run's frames: before its start)

    def _resume_point(self, prev):
        """Where a run started by _kick carries on: (segment to feed first, frames of it to drop), from the last run's
        notes ``prev`` ({"base", "fps", "fed": [(seq, start s, duration s)]}). Killing ffmpeg loses what it had read but
        not yet put out (the rest of the segment in flight, up to 5 s): the next run starting on the segment after it
        skipped that much video, a jump the wall showed ~17 times an hour. So the new run feeds the segment in flight
        again and drops the frames of it already shown: frame k of a run is k / fps seconds after its first segment's
        start (the fps filter puts out frames on that grid), and segments follow on by their durations. None: start
        as usual."""
        fed = (prev or {}).get("fed") or []
        fps = (prev or {}).get("fps") or 0
        done = self.dseq - (prev or {}).get("base", self.dseq)
        if not fed or fps <= 0 or done <= 0:
            return None
        t = (done + prev.get("skip", 0)) / fps          # (a run that was itself resumed dropped its first frames)
        for seq, start, dur in reversed(fed):
            if start <= t + 1e-6:
                if t > start + dur + 1.0:                 # past the last segment fed (not expected): start as usual
                    return None
                return seq, max(0, round((t - start) * max(1, self.fps)))
        return None

    # consumers (hub/app.py: the wall's stream, the panel's preview) ------------------------------------------
    def consumer(self, w, h, crop=None, colour=None, key=None, draft=False):
        """The consumer for this zone, crop and colour (shared by streams asking the same), its frames seeded from
        the lo frames already decoded so it starts with a backlog. Give it back with release()."""
        key = key or _key_of(w, h, crop, colour)
        with self._lock:
            c = self.consumers.get(key)
            new = c is None
            if new:
                keep = (self.decoded.maxlen or 200) if draft else int(BACKLOG_SEC * max(1, getattr(self, "fps", 15))) + 1
                c = self.consumers[key] = Consumer(w, h, crop, colour, draft, maxlen=keep)
            c.refs += 1
            # (not when the run's lo is VAAPI's (_lo_vaapi): the wall's first seconds would be its soft picture, not the
            # zone's own made in light; its frames start with the next one decoded)
            backlog = list(self.decoded) if new and not draft and not self._lo_vaapi else []
        if backlog:                                         # what's already decoded, from lo (a new run renders hi)
            ver, seeded = c.ver, []
            for d, fr in backlog:
                seeded.append((d, ver, render(fr, c.w, c.h, c.crop, c.colour)))
            with c.lock:
                first = c.frames[0][0] if c.frames else None
                for item in reversed(seeded):
                    if first is None or item[0] < first:
                        c.frames.appendleft(item)
        return c

    def release(self, c):
        with self._lock:
            c.refs -= 1
            if c.refs <= 0:
                for k, v in list(self.consumers.items()):
                    if v is c:
                        del self.consumers[k]

    def expect(self, w, h, crop=None, colour=None):
        """The wall will play this feed in a zone of this size, crop and colour soon (hub/app.py warm): it counts as
        playing it (live_wants) for GRACE_SEC, so the first run already decodes the detail it needs, and that zone's
        frames are made and kept (BACKLOG_SEC) from now on, so the Pi's stream starts with a full buffer at once. (Before,
        a warmed feed started with the 640-wide picture only and restarted for more as the wall's stream opened, and the
        stream only had the few seconds decoded since.)"""
        key = _key_of(w, h, crop, colour)
        with self._lock:
            if not hasattr(self, "_expected"):
                self._expected = {}
            had = self._expected.get(key)
            if had is not None:
                self._expected[key] = (had[0], time.time() + GRACE_SEC, had[2])
                return
        c = self.consumer(w, h, crop, colour, key=key) if hasattr(self, "consumers") else None
        with self._lock:
            had = self._expected.get(key)
            self._expected[key] = ((int(w), int(h), crop), time.time() + GRACE_SEC, had[2] if had else c)
        if had is not None and c is not None:                 # asked twice at once: one hold is enough
            self.release(c)

    def lined_up(self, now=None) -> bool:
        """A wall zone is about to play it (expect, not yet expired)."""
        now = now or time.time()
        with self._lock:
            return any(v[1] >= now for v in getattr(self, "_expected", {}).values())

    def _expire(self, now=None):
        """Expected zones past their time: no longer counted, their frames no longer kept for them."""
        now = now or time.time()
        with self._lock:
            expected = getattr(self, "_expected", {})
            gone = [k for k, v in expected.items() if v[1] < now]
            held = [expected.pop(k)[2] for k in gone]
        for c in held:
            if c is not None:
                self.release(c)

    def live_wants(self):
        """The zones playing this feed now (the wall's, a preview's draft once it's held still) or about to (expect),
        each once: what the hi picture is cut for. Planning it for every saved zone instead made it the whole frame,
        scaled down to fit: no Whole pixels crop was exact any more."""
        self._expire()
        with self._lock:
            expected = getattr(self, "_expected", {})
            wall = [c.want() for c in self.consumers.values() if not c.draft]
            wall += [v[0] for v in expected.values()]
            drafts = [c.want() for c in self.consumers.values() if c.draft and c.settled()]
        # the wall's zones when it plays this feed: a panel preview of another crop then comes out of lo (cutting one
        # region for both and scaling it here for each took ~1 core of the hub's and starved the other feeds)
        got = wall or drafts
        out, seen = [], set()
        for w in got:
            key = _key_of(w[0], w[1], w[2], None)
            if key not in seen:
                seen.add(key)
                out.append(w)
        return out

    def wants(self):
        """What the stream's resolution must serve: every saved place this source plays (config_needs) and every
        consumer now (a preview's draft once it's held still)."""
        out = []
        if callable(config_needs):
            try:
                out += list(config_needs(self.kind, self.url) or [])
            except Exception:
                pass
        with self._lock:
            out += [c.want() for c in self.consumers.values() if c.settled()]
        return out

    def _render_consumers(self, frame, dseq, hi=None, run=None, others=()):
        """Every consumer's frame for decoded frame dseq: from the hi picture when it covers the consumer, else
        from lo (``frame``; None: lo hasn't come, so only the ones hi covers). ``run``: (plan, source) of the
        ffmpeg run hi came from (a new run may have started meanwhile). ``others``: the run's other hi pictures
        (plans), whose own readers make the consumers they cover."""
        now = time.time()
        if now - getattr(self, "_expired_t", 0.0) >= 1.0:       # (a warm that isn't asked again lapses)
            self._expired_t = now
            self._expire(now)
        with self._lock:
            todo = list(self.consumers.values())
        p, src = run or (self.hi, self.source)
        src = src or {}
        for c in todo:
            ver, w, h, crop, colour = c.ver, c.w, c.h, c.crop, c.colour
            try:
                if hi is not None and covers(p, src.get("w", 0), src.get("h", 0), (w, h, crop)):
                    out = render_region(hi, p, src["w"], src["h"], w, h, crop, colour)
                elif any(covers(q, src.get("w", 0), src.get("h", 0), (w, h, crop)) for q in others):
                    continue
                elif frame is not None:
                    out = render(frame, w, h, crop, colour)
                else:
                    continue
            except Exception as e:                             # never stop the decoder over one consumer
                self.error = f"render: {type(e).__name__}: {e}"[:300]
                continue
            out.flags.writeable = False
            c.add(dseq, ver, out)

    def after(self, seq):
        """The first frame published after ``seq`` that's still kept: (its seq, frame), or None if there's none yet."""
        with self._cond:
            if self.seq <= seq or not self.recent:
                return None
            first = self.recent[0][0]
            i = max(0, seq + 1 - first)                     # fell further behind than kept: the oldest kept
            return self.recent[i] if i < len(self.recent) else None

    def decoded_after(self, seq):
        """The first decoded frame after ``seq`` still kept: (its dseq, frame), or None if there's none yet."""
        with self._cond:
            if self.dseq <= seq or not self.decoded:
                return None
            first = self.decoded[0][0]
            i = max(0, seq + 1 - first)
            return self.decoded[i] if i < len(self.decoded) else None

    def oldest_decoded(self):
        """The dseq just before the oldest decoded frame still kept (a new viewer starts there), or None."""
        with self._cond:
            return self.decoded[0][0] - 1 if self.decoded else None

    def wait(self, after_seq, timeout):
        """The next frame after ``after_seq``: (seq, frame), or (after_seq, None) on timeout."""
        with self._cond:
            if self.seq <= after_seq:
                self._cond.wait(timeout)
            if self.seq <= after_seq or self.frame is None:
                return after_seq, None
            return self.seq, self.frame

    def measured_fps(self):
        t = self._times
        return round((len(t) - 1) / (t[-1] - t[0]), 1) if len(t) > 2 and t[-1] > t[0] else 0.0

    def describe(self):
        return {"type": self.kind, "url": self.url, "fps": self.fps, "state": self.state, "error": self.error,
                "title": self.title, "size": self.size, "viewers": self.viewers, "measured_fps": self.measured_fps(),
                "age_sec": round(time.time() - self.frame_t, 1) if self.frame_t else None,
                "uptime_sec": round(time.time() - self.started), "restarts": self.restarts,
                "buffered_sec": round(len(self._buf) / max(1, self.fps), 1), "underflows": self.underflows,
                "still": self.kind in STILLS,
                "image_age_sec": round(time.time() - self.image_t) if self.image_t else None,
                "native": self.native, "source": self.source, "hi": self.hi, "extra": getattr(self, "extra", []),
                "hw": self.hw, "gpu": self.gpu,
                "consumers": len(self.consumers),
                "formats": [{k: f[k] for k in ("w", "h", "fps", "vcodec")} for f in self.formats]}

    # the ffmpeg loop ------------------------------------------------------------------------------------------
    def _playable(self, formats):
        # DASH: only by segments, on the video engine, and not after it failed for this feed
        return [f for f in playable(formats)
                if not (f.get("dash") and (self._dash_broken or self._seg_broken))]

    def _choose(self, fresh):
        """(media URL, title) for the next run, with self.source / self.native / self.hi / self._seg set for it.
        _seg: this run fetches the segments itself (``{"timing": HLS playlist URL, "dash": DASH format URL or
        None}``), or None: ffmpeg opens the URL (other sources; a stream whose segments couldn't be fetched)."""
        wants = self.wants()
        self._seg = None
        live = None
        if self.kind == "youtube":
            info = lookup(self.url, fresh)
            live = self.live_wants()                         # (after the lookup: the zone warm expects lands meanwhile)
            self.formats = self._playable(info["formats"])
            top = native_of(self.formats)
            self.native = {k: top[k] for k in ("w", "h", "fps", "vcodec")}
            fmt = choose_format(self.formats, wants, hw=True,          # (already only what this hub can play)
                                quality=quality_for(self.kind, self.url), live=live)
            self.source = {k: fmt[k] for k in ("w", "h", "fps", "vcodec", "dash")}
            media, title = fmt["url"], info["title"]
            hls = [f for f in self.formats if not f.get("dash") and is_hls(f["url"])]
            if info.get("status") == "is_live" and hls and not self._seg_broken:
                timing = fmt["url"] if not fmt.get("dash") else native_of(hls)["url"]
                if is_hls(timing):
                    self._seg = {"timing": timing, "dash": fmt["url"] if fmt.get("dash") else None}
        else:
            media, title = self.url, ""                      # its size is known once ffmpeg has opened it once
        src = self.source or {}
        live = self.live_wants() if live is None else live
        force = True                                         # the wall is always cut from the stream's own pixels
        many = not getattr(self, "_multi_broken", False)
        ps = (plans(src.get("w", 0), src.get("h", 0), live, force) if many else
              [p for p in [plan(src.get("w", 0), src.get("h", 0), live, force)] if p is not None]) \
            if src and live and not self._hi_broken else []
        self.hi, self.extra = (ps[0] if ps else None), ps[1:]
        return media, title

    def _wants_more(self) -> bool:
        """A consumer (or a saved crop) needs more detail, or a region, than the running ffmpeg gives, and the stream
        has it: run again (at most every RAISE_GAP)."""
        if time.time() - self._run_t < RAISE_GAP or not self.source or self._hi_broken:
            return False
        wants = self.wants()
        if not wants:
            return False
        src = self.source
        quality = quality_for(self.kind, self.url) if self.kind == "youtube" else None
        live = self.live_wants()
        if self.formats and (live or quality is not None):    # a bigger stream would give more (the default's
            # height follows the zones playing it: with none, e.g. in its grace time, it stays as it is)
            fmt = choose_format(self.formats, wants, hw=True, quality=quality, live=live)
            if fmt and (fmt["w"] > src["w"] or (quality != "auto" and fmt["w"] != src["w"])):
                return True                                   # (a quality chosen lower, or the default: down to it too)
        force = True                                          # the hi pictures: for the zones playing now (live)
        have = [p for p in [self.hi, *getattr(self, "extra", [])] if p is not None]
        lacking = [w for w in live if (force or need_of(src["w"], src["h"], *w) > WORK_W * 1.1)
                   and not any(covers(p, src["w"], src["h"], w) for p in have)]
        if not lacking:
            return False
        better = plans(src["w"], src["h"], live, force)
        return bool(better) and better != have

    def _run(self):
        if self.kind in STILLS:
            return self._run_still()
        backoff = 0
        fresh = False
        while self.wanted():
            try:
                media, title = self._choose(fresh or self._expired)
                self._expired = False
                self.title = title or self.title
                if not self.wanted():                  # yt-dlp can take a while; nobody may be left
                    break
                self._restart = False
                with self._lock:
                    self.state = "starting"            # the pacer makes it "live" with the first frame it shows
                got = self._decode(media)
                if self._restart:                      # more frames or more detail wanted: go again now
                    self.error = ""
                    continue
                if got:
                    backoff = 0
                fresh = self.kind == "youtube"         # a YouTube URL that stopped working may have expired
                if not self.error:
                    self.error = "the stream ended"
            except BotCheck as e:                      # the hub is throttled, not the webcam: not "down"
                self.error = str(e)
            except SourceError as e:
                self.error = str(e)
                note_health(self.kind, self.url, False, str(e))
            except Exception as e:                     # never let a feed thread die silently
                self.error = f"{type(e).__name__}: {e}"
            if not self.wanted():
                break
            with self._lock:
                self.state = "retrying"
            self.restarts += 1
            if self.restarts >= 3 and self.error and not is_bot_check(self.error):
                note_health(self.kind, self.url, False, self.error)     # it keeps failing: down
            delay = (5, 15, 30, 60)[min(backoff, 3)]
            backoff += 1
            end = time.time() + delay
            while time.time() < end and self.wanted():
                time.sleep(0.5)
        with self._lock:
            self.state = "stopped"
        self._stop.set()
        _forget(self)

    def _run_still(self):
        """A still source: fetch the image every refresh_sec, publish the latest one every second."""
        next_fetch, failures = 0.0, 0
        while self.wanted():
            now = time.time()
            if now >= next_fetch:
                try:
                    frame, at = fetch_still(self.kind, self.url, self.image_t if self._still is not None else None)
                    if frame is not None:                    # a new picture (DriveBC: only when it posted one)
                        frame.flags.writeable = False
                        self._still, self.size = frame, [frame.shape[1], frame.shape[0]]
                    self.image_t, self.error, failures = at, "", 0
                    next_fetch = now + self.refresh
                except Exception as e:
                    failures += 1
                    self.error = f"{type(e).__name__}: {e}"[:300]
                    next_fetch = now + min(300, 15 * failures)
                    if self._still is None:
                        with self._lock:
                            self.state = "retrying"
            if self._still is not None:
                with self._cond:
                    self.frame, self.frame_t = self._still, now
                    self.seq += 1
                    if self.state != "live":
                        self.state = "live"
                    waiters = list(self._waiters)
                    self._cond.notify_all()
                for loop, ev in waiters:
                    try:
                        loop.call_soon_threadsafe(ev.set)
                    except RuntimeError:
                        pass
                self._times = (self._times + [now])[-60:]
            self._stop.wait(1.0)
        with self._lock:
            self.state = "stopped"
        self._stop.set()
        _forget(self)

    def _args(self, media, hi_fd=None, hw=False, piped=None, gpu=False):
        """ffmpeg's command line: lo frames on pipe:1 and, with a hi plan, hi frames on hi_fd. ``piped``: the
        segments come in on stdin (_feed_segments): "ts" (HLS, MPEG-TS) or "dash" (WebM, decoded, cropped and
        scaled on the video engine). ``gpu`` (with hw): both pictures are cut and scaled on the video engine, in
        light (gpu_filter); the stream's size must be known (self.source)."""
        gpu = bool(gpu and hw)
        self._lo_vaapi = False                              # (_gpu_filters sets it for a run with hi pictures)
        # -nostats: the progress line ends in \r, which readline would keep growing for hours
        args = ["ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-loglevel", "info", "-protocol_whitelist", PROTOCOLS]
        if piped == "dash":
            return self._dash_args(args, hi_fd, gpu)
        scheme = urlparse(media).scheme.lower()
        if piped == "ts":
            args = args[:-1] + [PROTOCOLS + ",pipe"]
            self._buffer_sec = BUFFER_SEC
            if hw:
                args += hw_input(gpu)
            args += ["-readrate", str(CATCHUP_SPEED), "-f", "mpegts", "-i", "pipe:0"]
            return self._filters(args, hi_fd, gpu)
        if scheme in ("http", "https"):
            args += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5",
                     "-user_agent", "BigScreen/2 (home LED wall)"]
            if self.kind == "youtube" or ".m3u8" in media:
                # HLS arrives a segment (2-5 s) at a time and ffmpeg decodes each as soon as it lands: the pacer
                # (_pace) evens that out from a buffer. Starting two segments back fills the buffer at once; a run
                # started for more detail (frames already decoded) starts at the newest segment, which the old run
                # has usually decoded already: a few seconds replay then (only when a crop asks for more detail
                # than the saved ones, i.e. while one is being zoomed in the panel).
                # (Reading with -re instead froze the picture while every next segment downloaded.)
                args += ["-live_start_index", "-1" if self.decoded_t else "-2"]
                self._buffer_sec = BUFFER_SEC
            else:
                self._buffer_sec = BUFFER_SEC_LIVE
        elif scheme.startswith("rtsp"):
            args += ["-rtsp_transport", "tcp"]
            self._buffer_sec = BUFFER_SEC_LIVE
        if hw:
            args += hw_input(gpu)
        args += ["-i", media]
        return self._filters(args, hi_fd, gpu)

    def _outs(self, hi_fd):
        """[(plan, fd)]: the run's hi pictures (self.hi, then self.extra) and the pipe each goes out on."""
        fds = [] if hi_fd is None else list(hi_fd) if isinstance(hi_fd, (list, tuple)) else [hi_fd]
        ps = [p for p in [self.hi, *getattr(self, "extra", [])] if p is not None]
        return list(zip(ps, fds))

    @staticmethod
    def _graph(args, head, lo, his, hi_head=None):
        """ffmpeg's outputs: ``lo`` on pipe:1 and each of ``his`` [(filters, fd)] on its own pipe, all split from one
        decoded frame after ``head``; ``hi_head``: filters the hi pictures share after that split (once per frame)."""
        if not his:
            return args + ["-an", "-sn", "-dn", "-vf", f"{head},{lo}", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
        names = ["b"] + [f"b{i}" for i in range(1, len(his))]
        outs = ["hi"] + [f"hi{i}" for i in range(1, len(his))]
        if hi_head:
            graph = f"[0:v:0]{head},split=2[a][h];[h]{hi_head},split={len(his)}" + "".join(f"[{n}]" for n in names)
            graph += f";[a]{lo}[lo]"
        else:
            graph = f"[0:v:0]{head},split={len(his) + 1}[a]" + "".join(f"[{n}]" for n in names) + f";[a]{lo}[lo]"
        graph += "".join(f";[{n}]{f}[{o}]" for n, o, (f, _) in zip(names, outs, his))
        args = args + ["-filter_complex", graph, "-map", "[lo]", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
        for o, (_, fd) in zip(outs, his):
            args += ["-map", f"[{o}]", "-f", "rawvideo", "-pix_fmt", "rgb24", f"pipe:{fd}"]
        return args

    def _gpu_filters(self, args, hi_fd):
        """The filters of a run that scales on the video engine: each frame is mapped to Vulkan once, and each hi
        picture (plans, hi_fd) is cut and scaled from it there, in light (gpu_filter). The lo picture (pipe:1) too
        when it's the only one; beside hi pictures VAAPI's fixed scaler makes it (LO_VAAPI): libplacebo averaging the
        whole frame for it as well cost as much again as a zone's picture, and the hub's feeds share that engine. It
        serves the panel (previews, snapshots, the health check) and a zone the run's hi pictures don't cover yet
        (until _wants_more's restart adds it), never a new wall consumer's backlog (consumer)."""
        his = [(gpu_filter(p["out_w"], p["out_h"], (p["x"], p["y"], p["w"], p["h"])), fd) for p, fd in self._outs(hi_fd)]
        self._lo_vaapi = bool(his)
        if his:
            return self._graph(args, f"fps={self.fps}", LO_VAAPI, his, hi_head="hwmap=derive_device=vulkan")
        # (the whole frame whatever its size, like the CPU chain's scale=640:-2: the lookup's size isn't trusted here)
        lo = gpu_filter(WORK_W, f"trunc(ih*{WORK_W}/iw/2+0.5)*2")
        return self._graph(args, f"fps={self.fps},hwmap=derive_device=vulkan", lo, his)

    def _filters(self, args, hi_fd, gpu=False):
        """The filters after the input: the lo picture on pipe:1, and each hi one (plans) on its own pipe (hi_fd: one
        or a list). On the CPU (swscale), or with ``gpu`` on the video engine."""
        if gpu:
            return self._gpu_filters(args, hi_fd)
        lo = f"scale={WORK_W}:-2:{SWS},format=rgb24"
        his = []
        for p, fd in self._outs(hi_fd):
            crop = "" if (p["x"], p["y"], p["w"], p["h"]) == (0, 0, self.source["w"], self.source["h"]) else \
                cut(p["x"], p["y"], p["w"], p["h"])
            # (always through scale, at the same size too: it is what turns the stream's YUV into RGB, with SWS)
            his.append((f"{crop}scale={p['out_w']}:{p['out_h']}:{SWS},format=rgb24", fd))
        return self._graph(args, f"fps={self.fps}", lo, his)

    def _dash_args(self, args, hi_fd, gpu=False):
        """A DASH (4K) run: WebM segments on stdin. With ``gpu`` the video engine decodes, cuts and scales all the
        way, in light (gpu_filter). Without: it decodes and crops, and scales a big region part of the way with
        VAAPI's scaler (never below GPU_KEEP times the picture wanted), and the CPU averages that down to the
        picture (SWS); VAAPI's own scaler all the way came out soft with smeared colour (21 dB against a reference)."""
        self._buffer_sec = BUFFER_SEC                       # 5 s segments, like the HLS
        args = args[:-1] + [PROTOCOLS + ",pipe"]
        if gpu:
            return self._gpu_filters(args + hw_input(True) + ["-readrate", str(CATCHUP_SPEED), "-f", "matroska",
                                                              "-i", "pipe:0"], hi_fd)
        args += ["-hwaccel", "vaapi", "-hwaccel_device", HW_DEVICE, "-hwaccel_output_format", "vaapi",
                 "-readrate", str(CATCHUP_SPEED), "-f", "matroska", "-i", "pipe:0"]
        src = self.source

        def gpu(x, y, w, h, out_w, out_h, keep=GPU_KEEP):
            """Region (x, y, w, h) of the stream to out_w x out_h."""
            tail = f"hwdownload,format=nv12,{{}}scale={out_w}:{out_h}:{SWS},format=rgb24"
            if w > max(out_w, keep * out_w):               # big: the video engine scales it part of the way
                pw = max(2, keep * out_w // 2 * 2)
                ph = max(2, max(out_h, round(h * pw / w)) // 2 * 2)
                return f"crop=w={w}:h={h}:x={x}:y={y}:exact=1,scale_vaapi=w={pw}:h={ph}:mode=hq:format=nv12," +                     tail.format("")
            # else it only crops (scale_vaapi at the region's own size is what makes the crop happen there: hwdownload
            # alone ignores it), on even pixels (NV12); the CPU trims an odd edge. The whole frame is just fetched.
            x0, y0 = x // 2 * 2, y // 2 * 2
            x1, y1 = min(src["w"], -(-(x + w) // 2) * 2), min(src["h"], -(-(y + h) // 2) * 2)
            pre = "" if (x0, y0, x1, y1) == (0, 0, src["w"], src["h"]) else                 f"crop=w={x1 - x0}:h={y1 - y0}:x={x0}:y={y0}:exact=1,scale_vaapi=w={x1 - x0}:h={y1 - y0}:format=nv12,"
            trim = "" if (x0, y0, x1 - x0, y1 - y0) == (x, y, w, h) else                 cut(x - x0, y - y0, w, h)
            return pre + tail.format(trim)
        lo = gpu(0, 0, src["w"], src["h"], WORK_W, max(2, round(WORK_W * src["h"] / src["w"] / 2) * 2), keep=2)
        his = [(gpu(p["x"], p["y"], p["w"], p["h"], p["out_w"], p["out_h"]), fd) for p, fd in self._outs(hi_fd)]
        return self._graph(args, f"fps={self.fps}", lo, his)

    def _feed_segments(self, proc, run):
        """A run's input: the stream's segments in order into ffmpeg's stdin (each is a whole MPEG-TS or WebM file,
        so they simply join up), each as soon as it's on the playlist. The first run starts START_BACK_SEC behind the
        newest segment (YouTube keeps a minute to an hour of them), so a feed comes up with that much video at once,
        and from then on gets it as fast as it's filmed; the Pi plays it from its own buffer at an even rate. Later
        runs carry on from the next segment (_next_seq), so a restart for more detail is seamless (HLS and DASH
        number their segments alike). Ends the run (closing stdin) on a break in the stream's timeline (a new run
        starts clean on it), an expired URL, or an error."""
        seg, sink = self._seg, proc.stdin
        idx = {}                              # seq -> Seg (from the playlist)
        polled, prev = 0.0, None
        fed = run.setdefault("fed", [])       # (seq, start s, duration s) of each segment fed, for _resume_point
        t = 0.0                               # this run's timeline: where the next segment starts

        def edge():                           # the live edge on this run's timeline (lag_of): the end of the newest
            n = self._next_seq or 0           # segment listed, fed or not, and when it last moved (the stream goes
            e = t + sum(s.dur for k, s in idx.items() if k >= n)   # on being filmed between playlist reads)
            if run.get("edge") is None or abs(e - run["edge"]) > 0.5:
                run["edge"], run["edge_t"] = e, time.time()
        try:
            while proc.poll() is None:
                now = time.time()
                n = self._next_seq
                if n is None or n not in idx or now - polled > PLAYLIST_EVERY:
                    if n is not None and n not in idx and now - polled < 1.0:
                        time.sleep(0.5)                           # past the newest segment: wait for the next one
                        continue
                    segs = get_playlist(seg["timing"])
                    polled = time.time()
                    if not segs:
                        self._seg_broken, self._restart = True, True      # no segments: ffmpeg opens it instead
                        print(f"[webcams] no segments listed; ffmpeg opens {self.url[:80]}", flush=True)
                        return
                    idx.update((s.seq, s) for s in segs)
                    newest = segs[-1]
                    if seg["dash"] and not run.get("checked"):     # DASH is numbered by the HLS playlist: they
                        run["checked"] = True                     # must number their segments alike (5 s ones do)
                        head = seg_head(seg["dash"])
                        if abs(head - newest.seq) > 3:
                            self._dash_broken = self._restart = True
                            print(f"[webcams] DASH numbered unlike HLS ({head} vs {newest.seq}); HLS for "
                                  f"{self.url[:80]}", flush=True)
                            return
                    if n is None or (n not in idx and n < segs[0].seq):
                        self._next_seq = start_seq(segs)
                        run["skip"] = 0                           # (not where a resumed run meant to carry on)
                    for k in [k for k in idx if k < (self._next_seq or 0) - 2]:
                        del idx[k]
                    edge()
                    continue
                s = idx[n]
                if prev is not None and (s.disc or (s.pdt is not None and prev.pdt is not None
                                                    and abs(s.pdt - (prev.pdt + prev.dur)) > 1.0)):
                    self._restart = True                          # a break in the timeline: a new run starts on s
                    return
                try:
                    data = seg_get(seg["dash"], n) if seg["dash"] else seg_get(s.url)
                except urllib.error.HTTPError as e:
                    if e.code == 404:                             # gone (or never made): on to the next; ffmpeg's
                        self._next_seq, prev = n + 1, s           # fps filter holds the picture over the gap
                        if fed:                                   # (before the first one fed: ffmpeg's frames start
                            t += s.dur                            # at the first it gets, and so does the timeline)
                        else:                                     # the segment a resumed run meant to carry on in
                            run["skip"] = 0
                        edge()
                        continue
                    if e.code == 403:                             # the URL expired: look the stream up again
                        self._expired = self._restart = True
                        return
                    raise
                fed.append((n, t, s.dur))                         # (before: a run stopped while it's being read
                t += s.dur                                        # may have put out some of it already)
                try:
                    write_all(sink, data)
                except (BrokenPipeError, ValueError):             # ffmpeg ended (or was stopped)
                    return
                self._fed = True
                self._next_seq, prev = n + 1, s
                edge()
        except Exception as e:
            self._seg_error = self.error = f"segments: {type(e).__name__}: {e}"[:300]
        finally:
            try:
                sink.close()
            except Exception:
                pass

    def _decode(self, media) -> bool:
        """Run ffmpeg until the stream ends, stalls or nobody wants it. True if any frame arrived."""
        hw = hw_decode()
        dash = self.kind == "youtube" and bool((self.source or {}).get("dash"))
        if dash and (not hw or self._seg is None):      # DASH needs the video engine (gone since this run was
            self._restart = True                         # chosen?) and segments
            return False
        self._fed, self._seg_error = False, ""
        piped = "dash" if dash else "ts" if self._seg is not None else None
        # YouTube (H.264, VP9, AV1: all decoded on the video engine, sizes known): scaled there too
        gpu = bool(hw and GPU_SCALE and not self._gpu_broken and self.kind == "youtube"
                   and (self.source or {}).get("w") and (self.source or {}).get("h"))
        outs = [p for p in [self.hi, *getattr(self, "extra", [])] if p is not None] if self.hi is not None else []
        pipes = [os.pipe() for _ in outs]                # one per hi picture: (read end here, write end for ffmpeg)
        hi_rs, hi_ws = [r for r, _ in pipes], [w for _, w in pipes]
        try:
            args = self._args(media, hi_ws or None, hw, piped, gpu)
            proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
                                    stdin=subprocess.PIPE if piped else None, pass_fds=tuple(hi_ws))
        except BaseException as e:
            for r in hi_rs:
                os.close(r)
            if isinstance(e, FileNotFoundError):
                raise SourceError("ffmpeg is not installed on the hub")
            raise
        finally:
            for w in hi_ws:
                os.close(w)                              # the child has its own copy
        self._proc, self.hw, self.gpu = proc, hw, gpu
        self._run_hi = bool(hi_rs)
        self._run_t = time.time()
        self._new_run = True                       # the pacer restarts its clock (the fps may have changed)
        with self._buf_lock:
            self._buf.clear()                      # frames from a previous run would play out of order
        size_box, tail, src_box, gpu_errs = {}, [], [], []
        threading.Thread(target=self._stderr, args=(proc, size_box, tail, src_box, gpu_errs), daemon=True).start()
        threading.Thread(target=self._watchdog, args=(proc,), daemon=True).start()
        got = False
        base = self.dseq                           # this run's frame n is dseq base + n, in every picture
        # this run's notes: the segment feeder's (DASH numbering checked, the segments fed), and the frames to drop at
        # its start (a run carrying on from the last one: _resume_point)
        run = {"base": base, "fps": self.fps, "skip": 0}
        prev, resume = self._last_run, self._resume
        self._resume = False
        if piped and resume:
            at = self._resume_point(prev)
            if at is not None:
                self._next_seq, run["skip"] = at
        self._last_run = run
        if piped:
            threading.Thread(target=self._feed_segments, args=(proc, run), daemon=True,
                             name="webcam-segments").start()
        try:
            t0 = time.time()
            while 0 not in size_box or any(i + 1 not in size_box for i in range(len(hi_rs))):   # in ffmpeg's banner
                if proc.poll() is not None or time.time() - t0 > 45:
                    msg = (tail[-1] if tail else "ffmpeg could not open the stream")[:300]
                    if self._restart:                      # stopped on purpose (more frames or detail wanted;
                        return False                       # the segment feeder: a break, an expired URL)
                    if gpu:
                        # A run scaling on the video engine didn't open. ffmpeg said it was that (no Vulkan: it
                        # stops before it reads a segment; a filter that can't be set up): this feed scales on the
                        # CPU from now on. It didn't say, but a segment reached it, or it opened the URL itself, or
                        # no segment reached it twice running: the same run on the CPU as a trial; if that doesn't
                        # open either, the video engine wasn't the trouble and the feed goes back to it (below).
                        said = bool(gpu_errs)
                        self._gpu_fails = 0 if self._fed or not piped else self._gpu_fails + 1
                        if said or self._fed or not piped or self._gpu_fails >= 2:
                            self._gpu_broken, self._gpu_trial, self._gpu_fails = True, not said, 0
                            self._restart = True
                            self.error = msg
                            print(f"[webcams] no scaling on the video engine ({(gpu_errs[-1] if said else msg)[:120]}); "
                                  f"CPU for {self.url[:80]}", flush=True)
                            return False
                    elif self._gpu_trial:                  # the CPU run didn't open either: not the video engine
                        self._gpu_broken = self._gpu_trial = False
                    if piped and not self._fed:            # no segment reached ffmpeg: the fetching failed (a
                        self.error = self._seg_error or msg   # network blip), not ffmpeg or the video engine
                        return False
                    if dash:                             # the DASH run didn't open: HLS (up to 1080p) from now on
                        self._dash_broken = True           # (first: its errors name vaapi, but the HLS run will
                        self._restart = True               # tell whether the video engine itself works)
                        print(f"[webcams] DASH run failed ({msg[:120]}); HLS for {self.url[:80]}", flush=True)
                    elif hw and any(s in " ".join(tail).lower() for s in ("vaapi", "hwaccel", "hardware device")):
                        _hw["failed"] = True               # the video engine won't open: decode in software
                        print(f"[webcams] no hardware decoding ({msg[:120]}); software from now on", flush=True)
                        self._restart = True
                    elif len(hi_rs) > 1 and not self._multi_broken:   # a picture per zone didn't open: one
                        self._multi_broken = True                     # shared region next time (as before)
                        self._restart = True
                    elif hi_rs or self._run_hi:            # the two-picture run didn't open: lo only next time
                        self._hi_broken = True
                        self._restart = True
                    self.error = msg
                    return False
                time.sleep(0.05)
            self._gpu_trial = False                    # it opened (a trial on the CPU: so it was the video engine)
            self._gpu_fails = 0
            src = self.source or {}
            if gpu and src_box and src_box[0][1:] != (src.get("w"), src.get("h")):
                # not the size the lookup gave: the hi region would be cut from the wrong place without a word
                # (libplacebo doesn't mind a region outside the frame). The CPU chain fails on that, as before.
                self._gpu_broken = self._restart = True
                print(f"[webcams] the stream is {src_box[0][1]}x{src_box[0][2]}, not {src.get('w')}x{src.get('h')}; "
                      f"CPU for {self.url[:80]}", flush=True)
                return False
            if src_box and self.kind != "youtube":     # a plain stream: its size comes from ffmpeg
                codec, sw, sh = src_box[0]
                self.native = self.source = {"w": sw, "h": sh, "fps": self.native and self.native.get("fps") or 0,
                                             "vcodec": codec}
            w, h = size_box[0]
            self.size = [w, h]
            for i, (p, r) in enumerate(zip(outs, hi_rs)):
                hw_, hh = size_box[i + 1]
                others = [q for q in outs if q is not p]
                threading.Thread(target=self._read_hi, args=(proc, r, hw_, hh, base),
                                 kwargs={"plan": p, "others": others, "lo": i == 0, "run": run}, daemon=True,
                                 name="webcam-hi").start()
            hi_rs = []                                 # each hi reader closes its own
            n = w * h * 3
            k = dropped = 0
            while True:
                frame = np.empty((h, w, 3), np.uint8).view(Frame)   # read straight into the frame: no copies
                view = memoryview(frame.view(np.ndarray)).cast("B")
                got_n = 0
                while got_n < n:
                    r = proc.stdout.readinto(view[got_n:])
                    if not r:
                        if tail and not got:
                            self.error = tail[-1][:300]
                        if gpu and not self._restart and any(gpu_error(t) for t in tail):
                            self._gpu_broken = True        # it broke while running: this feed is back on the CPU
                            print(f"[webcams] scaling on the video engine broke ({tail[-1][:120]}); CPU for "
                                  f"{self.url[:80]}", flush=True)
                        return got
                    got_n += r
                if dropped < run["skip"]:                 # already shown by the run this one carries on from
                    dropped += 1
                    continue
                k += 1
                frame.dseq = base + k
                frame.flags.writeable = False             # shared by every reader once published
                with self._buf_lock:
                    self._buf.append(frame)
                    while len(self._buf) > self._cap():          # bounded memory, even while re-buffering
                        self._buf.popleft()
                with self._cond:                           # the wall's stream takes it now (not paced)
                    self.dseq = base + k
                    if self.decoded.maxlen != int(DECODED_SEC * max(1, self.fps)) + 1:
                        self.decoded = collections.deque(self.decoded, maxlen=int(DECODED_SEC * max(1, self.fps)) + 1)
                    self.decoded.append((self.dseq, frame))
                    self._cond.notify_all()
                if not self._run_hi:
                    self._render_consumers(frame, base + k)    # no hi picture: consumers from lo
                with self._cond:
                    waiters = list(self._waiters)
                for loop, ev in waiters:
                    try:
                        loop.call_soon_threadsafe(ev.set)
                    except RuntimeError:
                        pass
                self.decoded_t = time.time()
                if not got:
                    got, self.error = True, ""
        finally:
            for r in hi_rs:
                os.close(r)
            if proc.poll() is None:
                proc.kill()
            proc.wait()

    def _read_hi(self, proc, fd, w, h, base, plan=None, others=(), lo=True, run=None):
        """A hi picture's reader: the consumers it covers rendered from it as it's decoded (``lo``: the run's first
        hi picture, which also renders, from lo, the consumers no hi picture of the run covers; ``others``: the run's
        other hi pictures). One buffer, reused: hi frames are never kept. ``run``: the run's notes (frames to drop at
        its start, as the lo reader does)."""
        where = (plan or self.hi, self.source)
        n = w * h * 3
        buf = np.empty((h, w, 3), np.uint8)
        view = memoryview(buf).cast("B")
        k = dropped = 0
        try:
            with os.fdopen(fd, "rb", buffering=0) as f:
                while True:
                    got = 0
                    while got < n:
                        r = f.readinto(view[got:])
                        if not r:
                            return
                        got += r
                    if run is not None and dropped < run.get("skip", 0):
                        dropped += 1
                        continue
                    k += 1
                    self._render_consumers(self._lo_twin(base + k) if lo else None, base + k, hi=buf, run=where,
                                           others=others)
        except Exception as e:
            self.error = f"hi: {type(e).__name__}: {e}"[:300]

    def _lo_twin(self, dseq, timeout=0.5):
        """The lo frame dseq (the same picture: both come from one split in ffmpeg), waiting a little for it."""
        end = time.time() + timeout
        with self._cond:
            while True:
                if self.decoded and self.decoded[-1][0] >= dseq:
                    i = dseq - self.decoded[0][0]
                    return self.decoded[i][1] if 0 <= i < len(self.decoded) else None
                left = end - time.time()
                if left <= 0:
                    return None
                self._cond.wait(min(0.05, left))

    def _pace(self):
        """Publish buffered frames at an even 1/fps, _buffer_sec behind. (Re)starts once frames have been arriving
        for _buffer_sec, by time rather than count: an HLS segment lands all at once, and starting on its frame count
        alone would leave no margin before the next one (a freeze per segment). Ends when the feed stops."""
        t0, k, first = None, 0, None
        while not self._stop.is_set():
            if self._new_run:
                self._new_run, t0, first = False, None, None
            fps = max(1, self.fps)
            if t0 is None:
                with self._buf_lock:
                    n = len(self._buf)
                now = time.time()
                if not n:
                    first = None
                    self._stop.wait(0.02)
                    continue
                first = first or now
                if now - first < self._buffer_sec and n < 2 * self._buffer_sec * fps:
                    self._stop.wait(0.02)
                    continue
                t0, k = now, 0
            due = t0 + k / fps
            now = time.time()
            if due > now:
                self._stop.wait(min(0.1, due - now))
                continue
            with self._buf_lock:
                frame = self._buf.popleft() if self._buf else None
            if frame is None:                                     # ran dry: hold the picture and re-buffer
                if not self._new_run:                             # (a restart empties it on purpose)
                    self.underflows += 1
                t0 = first = None
                continue
            with self._cond:
                self.frame, self.frame_t = frame, now
                self.seq += 1
                self.recent.append((self.seq, frame))
                if self.state == "starting":
                    self.state = "live"
                waiters = list(self._waiters)
                self._cond.notify_all()
            for loop, ev in waiters:
                try:
                    loop.call_soon_threadsafe(ev.set)
                except RuntimeError:                              # that reader's loop is gone
                    pass
            self._times = (self._times + [now])[-60:]
            if now - self._health_t >= HEALTH_EVERY:          # what it shows: up, or black (down)
                self._health_t = now
                black = is_black(frame)
                note_health(self.kind, self.url, not black, "black" if black else "")
            k += 1
            if now - due > 1.0:                                   # the clock slipped (a long pause): start over
                t0, k = now, 0

    def _stderr(self, proc, size_box, tail, src_box=None, gpu_errs=None):
        for raw in iter(proc.stderr.readline, b""):
            line = raw.decode("utf-8", "replace").strip()
            if gpu_errs is not None and len(gpu_errs) < 8 and gpu_error(line):    # anywhere in the run's output:
                gpu_errs.append(line)                      # the last lines of a filter failure don't name the filter
            m = SIZE_RE.search(line)
            if m and int(m.group(1)) not in size_box:
                size_box[int(m.group(1))] = (int(m.group(2)), int(m.group(3)))
            elif src_box is not None and not src_box:
                m = SRC_RE.search(line)
                if m:
                    src_box.append((m.group(1), int(m.group(2)), int(m.group(3))))
            if line and not line.startswith(NOISE) and "Opening '" not in line:
                tail[:] = (tail + [line])[-8:]

    def _watchdog(self, proc):
        """Stop ffmpeg when nobody wants the feed any more, or when frames stopped coming (or never came:
        a stream that opens but sends nothing would otherwise block forever). Restart it when a consumer needs more
        detail than it gives (_wants_more)."""
        run_start = time.time()
        while proc.poll() is None:
            time.sleep(1.0)
            had_frame = self.decoded_t > run_start
            last = self.decoded_t if had_frame else run_start
            limit = STALL_SEC if had_frame else OPEN_SEC
            if not self.wanted():
                proc.kill()
            elif time.time() - last > limit:
                self.error = f"no picture for {int(limit)} s"
                proc.kill()
            elif had_frame:
                try:
                    more = self._wants_more()
                except Exception:
                    more = False
                if more:
                    print(f"[webcams] more detail wanted: restarting {self.url[:80]}", flush=True)
                    self._kick()


_feeds: dict = {}            # (type, url) -> Feed
_feeds_lock = threading.Lock()
_last_frames: "collections.OrderedDict" = collections.OrderedDict()   # (type, url) -> a stopped feed's last frame
LAST_FRAMES = 24             # kept (about 0.7 MB each)


def _forget(feed):
    with _feeds_lock:
        for k, f in list(_feeds.items()):
            if f is feed:
                del _feeds[k]
        if feed.frame is not None and feed.kind not in STILLS:
            key = (feed.kind, feed.url)
            _last_frames[key] = feed.frame
            _last_frames.move_to_end(key)
            while len(_last_frames) > LAST_FRAMES:
                _last_frames.popitem(last=False)


def still_for(src):
    """A picture of a live source to show while its feed starts, so a screen never opens on "loading": the last
    frame it decoded (when it last played), else its snapshot (the panel's thumbnail, any age; a stale one is
    refreshed in the background). None when there's neither. Never waits on the network."""
    try:
        kind, url = check_source(src)
    except SourceError:
        return None
    if kind in STILLS:
        return None
    with _feeds_lock:
        f = _feeds.get((kind, url))
        if f is not None and f.frame is not None:
            return f.frame
        hit = _last_frames.get((kind, url))
    if hit is not None:
        return hit
    try:
        jpg, _ = snapshot(src)
    except Exception:
        return None
    if not jpg:
        return None
    import io
    try:
        return np.ascontiguousarray(np.asarray(Image.open(io.BytesIO(jpg)).convert("RGB")), dtype=np.uint8)
    except Exception:
        return None


def feed(src, fps=15, viewer=False, zone=None) -> Feed:
    """The running feed for a source, started if needed (raises SourceError). One feed per source, decoding at
    the highest frame rate anyone asked for; viewers that want fewer thin it themselves (app.py min_gap). At
    MAX_FEEDS, a new one stops the longest-unwatched feed nobody is watching or has lined up (expect: the wall's
    other side preparing its next webcam); only a ``viewer`` (a stream opening now, not a warm ask) stops a lined-up
    one, when there's nothing else. ``zone`` (w, h, crop, colour): the wall zone it's for; a feed started now expects
    it before its first run is chosen (Feed: zone)."""
    kind, url = check_source(src)
    fps = 1 if kind in STILLS else max(1, min(30, int(fps or 15)))
    key = (kind, url)
    with _feeds_lock:
        f = _feeds.get(key)
        if f is not None and f.state != "stopped":
            f.last_view = time.time()
            f.raise_fps(fps)
            if kind in STILLS:
                f.refresh = refresh_of(src)
            return f
        live = [x for x in _feeds.values() if x.state != "stopped" and x.kind not in STILLS]
        if kind not in STILLS and len(live) >= MAX_FEEDS:
            idle = [x for x in live if x.viewers == 0]
            free = [x for x in idle if not x.lined_up()] or (idle if viewer else [])
            if not free:
                raise SourceError(f"already decoding {MAX_FEEDS} webcams")
            stale = min(free, key=lambda x: x.last_view)
            stale.last_view = 0                         # its watchdog stops it within a second
            _feeds.pop((stale.kind, stale.url), None)
        extra = {"zone": zone} if zone and kind not in STILLS else {}
        f = _feeds[key] = Feed(kind, url, fps, refresh_of(src), **extra)
        return f


def describe():
    with _feeds_lock:
        return [f.describe() for f in _feeds.values()]


# --- snapshots (the panel's gallery and list) -----------------------------------------------------------------
# Requests never wait for a grab: they get the cached still (fresh or stale) at once, or None while background
# workers grab it. A source that failed is not tried again for SNAP_RETRY, so dead streams cost nothing per page load.
SNAP_TTL = 3600.0            # a still older than this is refreshed (and served meanwhile)
SNAP_RETRY = 600.0           # after a failed grab
SNAP_KEEP = 500              # stills kept on disk (the gallery has ~100 webcams, plus DriveBC)
SNAP_WORKERS = 4             # grabs at once: each is ~5 s of yt-dlp + ~4 s of ffmpeg, mostly waiting on the network
_snap_queue: "queue.Queue" = queue.Queue()
_snap_busy: set = set()      # keys queued or being grabbed
_snap_failed: dict = {}      # key -> (when, error)
_snap_lock = threading.Lock()
_snap_workers: list = []


def _snap_path(kind, url):
    import hashlib

    from hub import paths
    d = paths.CACHE_DIR / "webcam_snaps"
    d.mkdir(parents=True, exist_ok=True)
    return d / (hashlib.sha1(f"{kind}|{url}".encode()).hexdigest()[:16] + ".jpg")


def snapshot(src):
    """(jpeg bytes or None, status): "fresh", "stale" (a refresh is queued), "pending" (being grabbed; ask again
    in a few seconds) or "failed: <why>" (not retried for SNAP_RETRY). Never blocks on ffmpeg."""
    kind, url = check_source(src)
    key = (kind, url)
    path = _snap_path(kind, url)
    data = age = None
    try:
        age = time.time() - path.stat().st_mtime
        data = path.read_bytes()
    except OSError:
        pass
    if data is not None and age < SNAP_TTL:
        return data, "fresh"
    with _snap_lock:
        failed = _snap_failed.get(key)
        recently_failed = failed and time.time() - failed[0] < SNAP_RETRY
        if not recently_failed and key not in _snap_busy:
            _snap_busy.add(key)
            _snap_queue.put(key)
            while len(_snap_workers) < SNAP_WORKERS:
                t = threading.Thread(target=_snap_worker, name="webcam-snap", daemon=True)
                t.start()
                _snap_workers.append(t)
    if data is not None:
        return data, "stale"
    if recently_failed:
        return None, f"failed: {failed[1]}"
    return None, "pending"


def _snap_worker():
    while True:
        key = _snap_queue.get()
        try:
            _grab(*key)
            with _snap_lock:
                _snap_failed.pop(key, None)
        except Exception as e:
            msg = str(e) if isinstance(e, SourceError) else f"no picture: {e}"
            with _snap_lock:
                _snap_failed[key] = (time.time(), msg[:200])
                if len(_snap_failed) > 500:
                    _snap_failed.clear()
        finally:
            with _snap_lock:
                _snap_busy.discard(key)


BLACK_LEVEL = 24             # a pixel brighter than this (its brightest channel) counts as lit
BLACK_LIT = 0.001            # a picture with fewer lit pixels than this share is black: strict, since a dark night
                             # scene still has a few (lights, sky glow, the encoder's noise); a dead feed has none


def is_black(frame) -> bool:
    """A feed that's down but still sending: an all-black (or nearly) picture. Looks at every 4th pixel."""
    if frame is None or not getattr(frame, "size", 0):
        return False
    sub = np.asarray(frame)[::4, ::4]
    return float((sub.max(axis=-1) > BLACK_LEVEL).mean()) < BLACK_LIT


def grab_frame(kind, url, timeout=40) -> np.ndarray:
    """One current picture from a source, as RGB (480 wide for live streams). SourceError when there's none.
    ``timeout`` bounds each step (yt-dlp, then ffmpeg; ffmpeg also gives up on a network read stalled for 15 s)."""
    if kind in STILLS:
        return fetch_still(kind, url)[0]
    import io
    media, _ = resolve(kind, url, timeout=timeout, need_w=480, min_h=0)   # one small picture
    args = ["ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-loglevel", "error", "-protocol_whitelist", PROTOCOLS]
    if urlparse(media).scheme.lower() in ("http", "https"):
        args += ["-rw_timeout", "15000000"]
    if kind == "youtube" or ".m3u8" in media:
        args += ["-live_start_index", "-1"]
    args += ["-i", media, "-frames:v", "1", "-vf", "scale=480:-2", "-f", "image2", "-c:v", "mjpeg", "-q:v", "4", "pipe:1"]
    try:
        r = subprocess.run(args, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise SourceError("no picture in time")
    if r.returncode or not r.stdout:
        raise SourceError((r.stderr.decode("utf-8", "replace").strip().splitlines() or ["no picture"])[-1][:200])
    return np.asarray(Image.open(io.BytesIO(r.stdout)).convert("RGB"))


_YT_ID = re.compile(r"(?:v=|youtu\.be/|/live/|/embed/|/shorts/)([A-Za-z0-9_-]{11})")


def youtube_id(url) -> str:
    """The 11-character video id in a YouTube URL, or "" (a channel's /live address has none)."""
    m = _YT_ID.search(str(url or ""))
    return m.group(1) if m else ""


def youtube_thumb(vid) -> bytes:
    """A live stream's current thumbnail from i.ytimg.com (refreshed by YouTube every few minutes)."""
    import requests
    for name in ("maxresdefault_live", "hqdefault_live", "mqdefault_live"):
        r = requests.get(f"https://i.ytimg.com/vi/{vid}/{name}.jpg", timeout=10, headers=UA)
        if r.status_code == 200 and len(r.content) > 2000:
            return r.content
    raise SourceError("no thumbnail")


# --- health from what the feeds do (hub/jobs/webcam_health.py leaves YouTube to this) ----------------------------
HEALTH_EVERY = 60.0          # a playing feed's picture is checked for black this often
_health_seen: dict = {}      # (type, url) -> (up, why) last written to at least one webcam
_health_lock = threading.Lock()


def note_health(kind, url, up, why=""):
    """A feed's own verdict: up (a lit picture), or down (black, or failing again and again). Written to
    data/webcam_health.json for every webcam with this source, only when it changes; never blocks the feed.
    A verdict that reached no webcam (a URL tried in the panel before it's saved) is forgotten, so the next one
    is written once the webcam has that source."""
    if not up and is_bot_check(why):                  # the hub is throttled, not the webcam
        return
    key, val = (kind, url), (bool(up), "" if up else str(why)[:200])
    with _health_lock:
        if _health_seen.get(key) == val:
            return
        _health_seen[key] = val
    threading.Thread(target=_write_health, args=(kind, url, *val), name="webcam-health", daemon=True).start()


def _write_health(kind, url, up, why):
    written = False
    try:
        written = _store_health(kind, url, up, why)
    except Exception as e:
        print(f"[webcams] health not written: {e}", flush=True)
    if not written:
        with _health_lock:
            if _health_seen.get((kind, url)) == (up, why):
                del _health_seen[(kind, url)]


def _store_health(kind, url, up, why) -> bool:
    """Write one verdict for every webcam with this source; False when none has it."""
    from hub import config, paths, sync
    from hub.util import atomic_write_json, read_json
    cams = ((config.load().get("modules") or {}).get("webcams") or {}).get("cams") or {}
    ids = []
    for cid, cam in cams.items():
        try:
            if isinstance(cam, dict) and check_source(cam.get("source")) == (kind, url):
                ids.append(cid)
        except SourceError:
            pass
    if not ids:
        return False
    path = paths.DATA_DIR / "webcam_health.json"
    now = time.time()
    with _health_lock:
        data = read_json(path, {}) or {}
        for cid in ids:
            old = data.get(cid) if isinstance(data.get(cid), dict) else {}
            since = old.get("since") if old.get("up") == up and old.get("since") else now
            data[cid] = {"up": up, "why": why, "since": since, "checked": now, "by": "feed", "url": url}
        atomic_write_json(path, data)
    sync.push_data()
    return True


# --- fetch every feed (the panel's "Fetch all feeds") ----------------------------------------------------------
FETCH_GAP = 2.5              # seconds between webcams: one at a time, never a burst (YouTube bot checks)
_fetch_all = {"running": False, "done": 0, "total": 0, "results": {}, "stopped": "", "started": 0.0, "finished": 0.0}
_fetch_lock = threading.Lock()


def fetch_all_status() -> dict:
    with _fetch_lock:
        return {**_fetch_all, "results": dict(_fetch_all["results"])}


def start_fetch_all(cams: dict) -> dict:
    """Fetch every webcam's feed now, one after another: a YouTube lookup (kept RESOLVE_TTL, so the wall then starts
    it with no lookup) and a fresh thumbnail. Stops at a YouTube bot check rather than pushing on. In the background;
    fetch_all_status() follows it."""
    with _fetch_lock:
        if _fetch_all["running"]:
            return {**_fetch_all, "results": dict(_fetch_all["results"])}
        todo = [(cid, cam.get("source")) for cid, cam in cams.items() if isinstance(cam, dict)]
        _fetch_all.update(running=True, done=0, total=len(todo), results={}, stopped="", started=time.time(),
                          finished=0.0)
    threading.Thread(target=_fetch_all_run, args=(todo,), name="webcam-fetch-all", daemon=True).start()
    return fetch_all_status()


def _fetch_all_run(todo):
    try:
        for i, (cid, src) in enumerate(todo):
            wait = _yt_block["until"] - time.time()
            res = {"ok": False, "msg": ""}
            try:
                kind, url = check_source(src)
                if kind == "youtube" and wait > 0:
                    raise BotCheck(f"YouTube is limiting the hub (bot check); try again in {int(wait // 60) + 1} min")
                if kind == "youtube":
                    _, title = resolve(kind, url)
                    res = {"ok": True, "msg": "ready" + (f": {title}"[:120] if "not live" in title else "")}
                    if "not live" not in title:
                        note_health(kind, url, True)        # it came up: no longer "down"
                elif kind in STILLS:
                    _, at = fetch_still(kind, url)
                    res = {"ok": True, "msg": f"still from {int(max(0, time.time() - at) // 60)} min ago"}
                else:
                    res = {"ok": True, "msg": "ready"}
                try:
                    _grab(kind, url)                    # the list's thumbnail (YouTube: from i.ytimg.com)
                except Exception:
                    pass
            except BotCheck as e:
                with _fetch_lock:
                    _fetch_all["results"][cid] = {"ok": False, "msg": str(e)[:200]}
                    _fetch_all["done"] = i + 1
                    _fetch_all["stopped"] = str(e)[:200]
                return
            except Exception as e:
                res = {"ok": False, "msg": (str(e) or type(e).__name__)[:200]}
            with _fetch_lock:
                _fetch_all["results"][cid] = res
                _fetch_all["done"] = i + 1
            if i + 1 < len(todo):
                time.sleep(FETCH_GAP)
    finally:
        with _fetch_lock:
            _fetch_all["running"] = False
            _fetch_all["finished"] = time.time()


GRID_DARK, GRID_FLAT = 12.0, 4.0     # mean level below this: black; spread below this: one flat colour (a placeholder)
GRID_FROZEN_SEC = 2 * 3600          # a still that hasn't changed for this long is a broken camera


def grid_usable(frame, taken=None, now=None):
    """Is this still worth a grid tile? Not when it's black, one flat colour (an "offline" card), or frozen for hours.
    Night pictures are dark but not black: street lights and headlights keep them well above GRID_DARK."""
    if frame is None:
        return False
    if taken is not None and (now or time.time()) - taken > GRID_FROZEN_SEC:
        return False
    sample = frame[::6, ::6].astype(np.float32)
    return float(sample.mean()) >= GRID_DARK and float(sample.std()) >= GRID_FLAT


def grid_tile_work(src, crop, w, h):
    """One camera grid tile, start to finish (fetch, check, crop and scale): run in a worker process (hub/app.py
    _grid_pool), so the grid's thousands of stills never hold up the hub's webcam video. None: down or unusable."""
    try:
        kind, url = check_source(src)
    except SourceError:
        return None
    if kind not in STILLS:
        return None
    frame, taken = fetch_still(kind, url, meta=False)
    return render(frame, w, h, crop) if grid_usable(frame, taken) else None


def grid_worker_init():
    """Grid workers run at a lower priority than the hub: video first."""
    try:
        os.nice(10)
    except (AttributeError, OSError):
        pass


def _grab(kind, url):
    import tempfile
    if kind in STILLS:
        import io
        frame, _ = fetch_still(kind, url)
        out = io.BytesIO()
        Image.fromarray(frame).resize((480, round(frame.shape[0] * 480 / frame.shape[1]))).save(out, "JPEG", quality=85)
        path = _snap_path(kind, url)
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as tmp:
            tmp.write(out.getvalue())
        os.replace(tmp.name, path)
        return
    vid = youtube_id(url) if kind == "youtube" else ""
    if vid:                                             # YouTube's own image server: no yt-dlp (no bot checks)
        jpg = youtube_thumb(vid)
        path = _snap_path(kind, url)
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as tmp:
            tmp.write(jpg)
        os.replace(tmp.name, path)
        return
    media, _ = resolve(kind, url, need_w=480, min_h=0)
    args = ["ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-loglevel", "error", "-protocol_whitelist", PROTOCOLS]
    if kind == "youtube" or ".m3u8" in media:
        args += ["-live_start_index", "-1"]
    args += ["-i", media, "-frames:v", "1", "-vf", "scale=480:-2", "-f", "image2", "-c:v", "mjpeg", "-q:v", "4", "pipe:1"]
    r = subprocess.run(args, capture_output=True, timeout=40)
    if r.returncode or not r.stdout:
        raise SourceError((r.stderr.decode("utf-8", "replace").strip().splitlines() or ["no picture"])[-1][:200])
    path = _snap_path(kind, url)
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as tmp:
        tmp.write(r.stdout)
    os.replace(tmp.name, path)
    stills = sorted(path.parent.glob("*.jpg"), key=lambda p: p.stat().st_mtime)
    for old in stills[:-SNAP_KEEP]:
        old.unlink(missing_ok=True)


# --- crop, scale, colour --------------------------------------------------------------------------------------
def fit_crop(src_w, src_h, out_w, out_h) -> dict:
    """The largest centred crop with the output's shape."""
    aspect = out_w / out_h
    w = min(1.0, (src_h * aspect) / src_w)
    h = w * src_w / aspect / src_h
    return {"x": round(max(0.0, (1 - w) / 2), 5), "y": round(max(0.0, (1 - h) / 2), 5), "w": round(w, 5)}


def crop_box(src_w, src_h, out_w, out_h, crop=None) -> tuple[int, int, int, int]:
    """Pixel box (l, t, r, b) for a crop dict, clamped inside the frame, keeping the output's shape. A crop with
    "snap" (Whole pixels in the panel) that comes out within a pixel or two of k times the output is made exactly that
    (k x k stream pixels per LED, on whole pixels), so it scales down by plain averaging; from a smaller picture (the
    640-wide one) it's cut as usual."""
    c = crop if isinstance(crop, dict) and crop.get("w") else fit_crop(src_w, src_h, out_w, out_h)
    aspect = out_w / out_h
    w = max(8.0, min(float(c["w"]) * src_w, float(src_w), src_h * aspect))
    k = snap_k(c, src_w, src_h, out_w, out_h)
    if k:
        w, h = float(k * out_w), float(k * out_h)
        x = min(max(0, round(float(c.get("x", 0)) * src_w)), src_w - k * out_w)
        y = min(max(0, round(float(c.get("y", 0)) * src_h)), src_h - k * out_h)
        return int(x), int(y), int(x + w), int(y + h)
    k = snap_k(c, src_w, src_h, out_w, out_h, loose=True)
    if k:                                                # set on another resolution: the nearest whole multiple on
        cw = float(c["w"]) * src_w                       # this one, about the same centre (a 4:1 crop of 1080p is
        ch = cw / aspect                                 # 5.33:1 on 1440p: 5:1 there)
        cx = float(c.get("x", 0)) * src_w + cw / 2
        cy = float(c.get("y", 0)) * src_h + ch / 2
        x = min(max(0, round(cx - k * out_w / 2)), src_w - k * out_w)
        y = min(max(0, round(cy - k * out_h / 2)), src_h - k * out_h)
        return int(x), int(y), int(x + k * out_w), int(y + k * out_h)
    h = w / aspect
    x = min(max(0.0, float(c.get("x", 0)) * src_w), src_w - w)
    y = min(max(0.0, float(c.get("y", 0)) * src_h), src_h - h)
    return int(round(x)), int(round(y)), int(round(x + w)), int(round(y + h))


def snap_k(crop, src_w, src_h, out_w, out_h, loose=False) -> int:
    """For a "snap" crop: the whole number of stream pixels per LED it was set to on this picture, or 0 (not a snap
    crop, or this picture isn't the one it was set on: the 640-wide one, another resolution). ``loose``: the nearest
    whole multiple on this stream for a crop set on another resolution, when that's within SNAP_LOOSE of its width
    (never on the 640-wide picture, whose crops must keep their framing)."""
    if not (isinstance(crop, dict) and crop.get("snap") and crop.get("w")):
        return 0
    want = float(crop["w"]) * src_w
    k = round(want / out_w)
    if loose:
        if src_w <= WORK_W:
            return 0
        while k > 1 and (k * out_w > src_w or k * out_h > src_h):
            k -= 1
        ok = k >= 1 and k * out_w <= src_w and k * out_h <= src_h and abs(k * out_w - want) <= SNAP_LOOSE * want
        return k if ok else 0
    if k < 1 or abs(k * out_w - want) > max(2.0, 0.004 * want) or k * out_w > src_w or k * out_h > src_h:
        return 0
    return k


SNAP_LOOSE = 0.15            # a Whole pixels crop moves to another resolution's nearest whole multiple within this


def _resample(box, out_w, out_h):
    """Plain averaging (BOX) for a box exactly k times the output on whole pixels; bilinear otherwise."""
    bw, bh = box[2] - box[0], box[3] - box[1]
    k = round(bw / out_w)
    whole = all(abs(v - round(v)) < 1e-6 for v in box)
    if k >= 1 and whole and abs(bw - k * out_w) < 1e-6 and abs(bh - k * out_h) < 1e-6:
        return Image.BOX
    return Image.BILINEAR


def adjust(arr, brightness=1.0, contrast=1.0, saturation=1.0):
    """CSS filter maths (brightness(), contrast(), saturate()), so the panel's preview matches the wall."""
    if brightness == 1.0 and contrast == 1.0 and saturation == 1.0:
        return arr
    a = arr.astype(np.float32) * (brightness / 255.0)
    if contrast != 1.0:
        a = (a - 0.5) * contrast + 0.5
    if saturation != 1.0:
        s = saturation
        m = np.array([[0.213 + 0.787 * s, 0.715 - 0.715 * s, 0.072 - 0.072 * s],
                      [0.213 - 0.213 * s, 0.715 + 0.285 * s, 0.072 - 0.072 * s],
                      [0.213 - 0.213 * s, 0.715 - 0.715 * s, 0.072 + 0.928 * s]], np.float32)
        a = a @ m.T
    return (np.clip(a, 0, 1) * 255 + 0.5).astype(np.uint8)


def sharpen_of(colour) -> float:
    """How much to sharpen (0 off .. 2): colour.sharpen, DEFAULT_SHARPEN for video with no setting of its own
    (colour given), none for the camera grid's stills (colour None)."""
    if colour is None:
        return 0.0
    try:
        return max(0.0, min(2.0, float(colour.get("sharpen", DEFAULT_SHARPEN))))
    except (TypeError, ValueError):
        return DEFAULT_SHARPEN


_kernels: dict = {}


def _sharpen_kernel(a):
    """An unsharp mask as one 3 x 3 kernel: the picture plus ``a`` times (picture - its 1-2-1 blur). Within a level
    of PIL's UnsharpMask(radius 1) and 4-5x faster (it ran for every frame of every stream: 17 % of the hub's CPU)."""
    k = _kernels.get(a)
    if k is None:
        from PIL import ImageFilter
        k = _kernels[a] = ImageFilter.Kernel((3, 3), [-a / 16, -2 * a / 16, -a / 16, -2 * a / 16, 1 + 12 * a / 16,
                                                      -2 * a / 16, -a / 16, -2 * a / 16, -a / 16], scale=1)
    return k


def _finish(img, colour) -> np.ndarray:
    """Sharpen (an unsharp mask at the LEDs' own scale: edges stay crisp after scaling down) and colour."""
    amount = sharpen_of(colour)
    if amount > 0:
        img = img.filter(_sharpen_kernel(round(amount, 2)))
    c = colour or {}
    return adjust(np.asarray(img), float(c.get("brightness", 1)), float(c.get("contrast", 1)),
                  float(c.get("saturation", 1)))


def render(frame, out_w, out_h, crop=None, colour=None) -> np.ndarray:
    """One output frame: (out_h, out_w, 3) uint8."""
    h, w = frame.shape[:2]
    box = crop_box(w, h, out_w, out_h, crop)
    img = Image.fromarray(np.asarray(frame)).resize((out_w, out_h), _resample(box, out_w, out_h), box=box,
                                                    reducing_gap=None if _resample(box, out_w, out_h) == Image.BOX
                                                    else 2.0)
    # (Lanczos: twice the time, no visible difference at the wall's size; this runs for every frame of every webcam)
    return _finish(img, colour)


def render_region(hi, p, src_w, src_h, out_w, out_h, crop=None, colour=None) -> np.ndarray:
    """One output frame from a hi picture: ``hi`` is plan ``p``'s region of a src_w x src_h stream. The crop is cut
    exactly as render() would from the whole frame; at one source pixel per LED it's a straight copy (no blur). An
    "exact" plan's hi picture is already this frame (cut and scaled by ffmpeg)."""
    if p.get("exact") and hi.shape[:2] == (out_h, out_w):
        return _finish(Image.fromarray(np.array(hi)), colour)      # (a copy: the hi reader reuses its buffer)
    l, t, r, b = crop_box(src_w, src_h, out_w, out_h, crop)
    hh, hw = hi.shape[:2]
    sx, sy = hw / p["w"], hh / p["h"]
    box = (max(0.0, (l - p["x"]) * sx), max(0.0, (t - p["y"]) * sy),
           min(float(hw), (r - p["x"]) * sx), min(float(hh), (b - p["y"]) * sy))
    x0, y0 = max(0, int(box[0]) - 2), max(0, int(box[1]) - 2)        # just the box (and the filter's margin)
    x1, y1 = min(hw, int(box[2]) + 3), min(hh, int(box[3]) + 3)
    part = np.ascontiguousarray(hi[y0:y1, x0:x1])
    box = (box[0] - x0, box[1] - y0, box[2] - x0, box[3] - y0)
    rs = _resample(box, out_w, out_h)
    img = Image.fromarray(part).resize((out_w, out_h), rs, box=box, reducing_gap=None if rs == Image.BOX else 2.0)
    return _finish(img, colour)


# --- wire format to the Pi -------------------------------------------------------------------------------------
MAGIC = b"BSWC"
HEADER = 12                  # MAGIC, width u16, height u16, ms u32 (big-endian): a still's age, a video frame's lag_of
PLACEHOLDER_AGE = 0xFFFFFFFF  # the age of the still sent while a feed starts: a placeholder, not part of the video


def pack(arr, age_ms=0) -> bytes:
    """A frame for the Pi (display/modules/webcam.py Stream)."""
    h, w = arr.shape[:2]
    head = MAGIC + w.to_bytes(2, "big") + h.to_bytes(2, "big") + min(int(age_ms), 2**32 - 1).to_bytes(4, "big")
    return head + arr.tobytes()
