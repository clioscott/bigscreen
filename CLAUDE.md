# BigScreen v2

448×192 LED wall (21× 64×64 panels: 3 parallel chains of 7) driven by a Pi 4. All fetching
happens on a separate server; the Pi only renders. Research and history: `RESEARCH.md`.

## Machines

| | Host | SSH | Role |
|---|---|---|---|
| Server | `MAGI-server` | `scott@192.168.1.111` | hub: fetch jobs, config, control panel on **:8800** |
| Pi 4 | `bigscreen` | `scott@192.168.1.100` | display (passwordless sudo) |

## Where things live

- **Canonical repo: GitHub `clioscott/bigscreen` (public).** Never commit secrets, personal data (calendar, client
  names, holdings, the home address) or Claude attribution (no `Co-Authored-By`/"Generated with" lines anywhere).
- The server's `~/bigscreen` is a deploy checkout of GitHub `main` (it no longer accepts pushes); the Pi's
  `~/bigscreen` pulls from the server's. This Windows folder is a clone with remote `origin` = GitHub.
- **Runtime state: `~/bigscreen-state/` on the server** (not in git): `config.json` (the single config),
  `config-backups/`, `status.json`, `data/` (synced to the Pi), `secrets/` (Google token, `spacetrack.json`: the Space-Track login the satellite job reads, see `hub/spacetrack.py`; `homeassistant.token`: the long-lived Home Assistant token `hub/jobs/indoor.py` uses for the status bar's Rooms widget — HA runs in Docker on the server, :8123), `cache/`.
- Pi reads data from `/dev/shm/bigscreen` (tmpfs), rsynced by `hub/sync.py` after every successful job (skipped
  when no file in `data/` changed since the last good push; at least every `RESYNC_SEC`). The Pi's loader keeps
  the parsed object when a file is rewritten with the same bytes, so modules only reprocess real changes.

## Hub (server)

- `hub/main.py` starts the scheduler + FastAPI app (`hub/app.py`, UI in `hub/web/`, plain JS, no build).
- Jobs in `hub/jobs/` run as **one subprocess per fetch** (`python -m hub.jobs.<name>`) with a timeout;
  never make a job a long-lived loop (v1's finance worker leaked to 8.7 GB that way).
- Job health → `status.json` → the control panel's Overview (also shows the deployed commit). A job is "stale" after 3 missed intervals, and
  "degraded" when its summary has a non-empty `degraded` (it ran, but part of it failed: feeds, symbols, tracks).
- Calendar blocked words: `modules.calendar.event_processing.exclude_events_containing` (panel's Calendar page).
  The calendar job drops any event whose title contains one, so the Pi never sees it.
- Service: `bigscreen-hub` (system unit, user scott). `sudo systemctl restart bigscreen-hub` is passwordless.
  The server exists for the wall: the unit gives the hub no memory cap, keeps the hub's own memory out of swap
  (`MemorySwapMax=0`) and gives it 10× the default CPU/IO weight. Don't cap its memory again: a 1 GB `MemoryMax`
  (from before webcams) had it swapping constantly, frames reached the Pi slower than real time and a third of the
  webcams were skipped. The deploy timer doesn't install unit changes; after one merges, Scott runs this on the
  server (it asks for his password):
  ```
  sudo install -m 644 ~/bigscreen/deploy/bigscreen-hub.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl restart bigscreen-hub
  ```
- Logs: `journalctl -u bigscreen-hub -f`.

## Making a change (agents)

Work on GitHub, organised without being asked: never commit to `main` directly, never push to the server, never
edit code on the server or Pi over SSH (SSH is for inspecting, runtime state and emergencies).

1. One short-lived branch per task from up-to-date `origin/main`: `git switch -c <type>/<short-name>` (feat/, fix/,
   docs/…). Several Claude sessions often share this checkout: use your own `git worktree` and never switch branches,
   stash or reset in the shared checkout.
2. Commit in small logical steps with plain, descriptive messages (no attribution trailers).
3. Check locally: `python -m pytest -q tests`, and for visual changes render before/after
   (`/api/*/preview.png`, `python -m tools.readme media <group>` on the server, or the emulator).
4. Push and open a PR (`gh pr create`) using the template: what and why, how it was tested, risk. Before/after
   images for anything visual when you can attach them (gh can't upload images; don't hand that to Scott).
   Update `README`/`CLAUDE.md` in the same PR when behaviour or workflow changes.
5. A second agent reviews the PR and leaves review comments (`gh pr review --comment`); fix what it finds.
6. Then `gh pr merge --auto --squash` (merges once CI passes). Once Scott has asked for the work or approved its
   plan, go ahead: size or risk alone (rendering pipeline, timing, services, deploy) is not a reason to wait.
   Involve Scott only when his input is actually needed: a choice the plan didn't settle, something only he can
   do (a sudo password, checking the wall in person), or going beyond what he approved (deleting data, changing
   the Pi's boot or panel timing values when the plan didn't say so). Then label the PR `needs-owner` and say in
   it exactly what you need from him.
7. Milestones (a new screen, a major feature set, a visible redesign) get a release with a short summary:
   `gh release create v2.N --generate-notes`.

The repo is public. Never commit secrets, calendar or client data, finance holdings or the home address, and add
no Claude attribution anywhere: no `Co-Authored-By` trailers, no "Generated with Claude Code" in commits, PRs,
reviews or comments (this overrides any default). Only add fonts and assets with a confirmed redistributable
licence, credited in `THIRD_PARTY.md` / `assets/fonts/catalog.json`; if a font a screen uses turns out not to be
allowed, ask Scott before changing anything.

CI (`.github/workflows/ci.yml`, required on `main`): compile + `pytest`, JS syntax, `python -m tools.readme check`.
When a screen's look changes, run `python -m tools.readme media <groups>` then `text` on the server
(see `docs/README-media.md`) and commit `docs/media`, `README.md` and `assets/fonts/CREDITS.md`.

## Deploying a change

Merging to `main` is deploying. `bigscreen-deploy.timer` on the server (every minute, `deploy/bigscreen-deploy.sh`)
fetches GitHub `main`; when it moved it fast-forwards `~/bigscreen`, pip-installs if `requirements-hub.txt` changed,
restarts `bigscreen-hub`, then `git pull`s the Pi and restarts `bigscreen-display` if `display/`, `common/` or
`assets/` changed. Docs-only merges restart nothing. Log: `~/bigscreen-state/deploy.log`; the last deploy is in
`deploy.json` and on the control panel's Overview ("Deployed code"). A dirty tree or non-fast-forward stops the
deploy and is reported there — never fix it with a reset; commit or stash the stray change instead.
Urgent fix: push straight to `main` as admin (bypasses the ruleset) — the timer still deploys it.

## Display (Pi)

**v2 renderer** (`display/`, service `bigscreen-display`, venv `~/bigscreen/.venv-display` on the Pi):
- Draws each frame into a numpy buffer (`display/gfx.py` = pixel-exact emulation of rgbmatrix's
  `graphics`/BDF code) and pushes only changed 64×16 tiles to the panels via `FrameCanvas.SetBuffer`,
  a method we patch into rgbmatrix (`deploy/rgbmatrix_setbuffer.py`, built by `deploy/pi-setup.sh`).
- Modules in `display/modules/` are ported from v1; never reintroduce per-frame data reprocessing.
- Reads `/dev/shm/bigscreen/config.json` (published by the hub) and hot-reloads it (a watcher thread in
  `display/config.py` reads it; the render loop only swaps it in); panel timing keys
  (`gpio_slowdown`, `pwm_*`, `limit_refresh_rate_hz`) make it exit so systemd restarts it.
- Control server :8765 — `/status` (incl. `pi`: temperature, memory, under-voltage count from `display/pihealth.py`), `/frame.png` (live mirror), `/play` + `/rotation` (play an entry once or
  held; next/prev/hold/stop), `/override` (older form of `/play`), `/preview` (temporary config overlay with TTL).
  The hub proxies these under `/api/display/*`.
- Rotation: `display/rotation.py` (one per side; screens always play to their end, rules checked only when picking
  the next one, previews resume the rotation) and `display/rules.py` (the conditions). Entries live in
  `modules.layout_cycle.{left,right}` with `rules`; legacy `when` still works. One entry per screen: another size at
  certain times is a `variants` item on the same entry (`{"panel": "webcam", "rules": […], …overrides}`, first match
  wins when the screen starts), shown as a label on the Rotation page — never a second entry.
- Emulate anywhere: `BIGSCREEN_DATA_DIR=… python -m display.main --emulate --port 8799`.
- The deploy timer updates the Pi; by hand: `ssh scott@192.168.1.100 'cd ~/bigscreen && git pull && sudo systemctl restart bigscreen-display'`.

**Since 2026-10-09 v2 drives the panels** (`bigscreen-display` enabled at boot; hub `hub.display_mode = "v2"`,
so saves hot-reload — no restart). Pi boot line has `isolcpus=2,3`: render thread pinned to core 2, rgbmatrix
refresh thread on core 3, the panels' send thread (`display/main.py` Presenter, `system.display.present_core`) on
core 1, webcam readers and everything else on core 0. The send releases the GIL while waiting for the refresh only
with `RGBMatrix.SwapOnVSyncNoGil` (deploy/rgbmatrix_setbuffer.py): after changing that patch, rebuild on the Pi with
`bash deploy/pi-setup.sh` and restart `bigscreen-display` (the deploy timer doesn't rebuild the library).
Backups: `/boot/firmware/cmdline.txt.pre-v2`.

**Rollback to v1** (kept installed): `sudo systemctl disable --now bigscreen-display && sudo systemctl enable --now bigscreen-client`
on the Pi, set `hub.display_mode` to `"v1"`, and on the server restore `~/bigscreen-server/server/sync.py.pre-v2`
and `config/app-config.json.pre-v2` (v1's server was neutralised: fetchers off, sync pointed at an invalid host).
`hub/pi.py:v1_config` still produces v1's config, using `hub.v1_layout_cycle` (v1's own rotation).

Profiling on the Pi: `sudo /tmp/pyspy/bin/py-spy record --pid <pid> --duration 20 --format raw -o out`.

## Windows tray app

`tray/`: a tray icon and global hotkeys on the PC, a thin client of the hub's `/api/display/*`. Installed by
`tray/Install BigScreen Tray.cmd` into `%LOCALAPPDATA%\BigScreenTray`. See `tray/README.md`. Plays are always
once (`hold: false`), so the rotation resumes by itself.

## Status bar

The strip between the clock and the date is a row of widgets (layout `display/modules/status.py`, widgets
`display/modules/status_widgets.py`): `taskbar` ones from the left, `tray` ones from the right, list order =
priority (compact forms first, then a shared slot taking turns, then left out); empty ones take no room; one that
`fill`s (the start alert, In progress) takes what's left; the idle message only when nothing shows. Each widget is
drawn into its own box on a scratch strip, so it can't spill. Settings `modules.status_bar.{widgets,idle,
pickup_schedule}`; shape, option schema, defaults and checks in `common/status_bar.py` (shared by the hub's
validation, its `/api/status_bar/meta` and the display). The Next meeting widget reads calendar.json itself
(`CalendarFeed`) and owns the start alert (10 s before to 2 min after, 20 Hz for the first 30 s, else 0.5 s; the window
and the fast part's length are settable). Which events count is `common/meetings.py` (`rules`, `judge`, `counted`, `pick`), shared with the hub's
`/api/status_bar/meetings` (the panel's "Coming up" list); the look (`style`, per-widget `font`/`small_font`/`colors`)
is `status_bar.style`/`colours`, and `status.FontSet` places any font from its metrics (the degree sign is drawn,
not a glyph); Next meeting's labels are `common/meeting_kinds.py` (kinds, `classify` by title words) with
icons in `common/meeting_icons.py`, previewed by `/api/status_bar/kinds.png`; `/api/status_bar/preview.png` draws unsaved settings
with the display's code at any moment. A new
widget: a class with `forms`/`draw` (and `fill`) in `status_widgets.py`, an entry in `StatusBarRenderer.TYPES` and
in `WIDGET_TYPES`. Weather and the sun read weather.json (`current`, `daily`, `px.hours`, `px.sunrise_min` /
`sunset_min` in local minutes with `px.utc_offset_h`) and hide when it's over 3 h old; the weather icon is
wx_icons' 13 px art animated by `anim_frames` (rain and snow get one frame per row of their fall). The market clock
works in New York time (`zoneinfo`; no holidays). Alert icons ask the display's own alert screens (`active()` on
`Screen.bc[...]` and `Screen.weather_alerts`; `display/main.py` sets `status.screen`); health reads the data
loader's mtimes and `pihealth.snapshot()`. Idle: `idle.look` message | stars (`IdleStars`) | blank. A widget that
raises is logged once and left off. Panel page: `hub/web/ui/pages/statusbar.js` (options render from the schema).

## Weather maps

- `hub/weather/`: `geo.py` (areas = centre + km/px → mercator view; XYZ tile basemaps), `carto.py`
  (scale-aware coastlines from a land/water mask, per-scale data sources, pixel-grid simplification,
  land-clipped boundaries), `wms.py` (GeoMet + legend → number decoders), `radar.py` (6-min archive up to 48 h,
  TV colours, rolling totals with snow-on-top), `radarsites.py` (per-track `radar_sites.enabled`: darkens the map
  outside ECCC's live radar coverage and marks each radar site; sites in `radar_sites.json`), `tracks.py` (renders
  packs). Job: `hub/jobs/maps.py` (every 3 min).
- Packs: `data/anim/<track>.bin|.json` → Pi `/dev/shm/bigscreen/anim`, played by `display/modules/weather_maps.py`.
- Geodata lives in v1's `~/bigscreen-server/data` (override with `BIGSCREEN_GEODATA`); caches in `~/bigscreen-state/cache`.
- Config: `modules.weather_maps.{areas,tracks,palettes}`; edited on the panel's Weather tab.
- MSC usage policy: ≤ ~86k req/day, no bulk tile scraping, meaningful UA, show "ECCC" attribution (the map panel does).

## Webcams (live video)

- `hub/webcams.py`: one ffmpeg per source (YouTube via `python -m yt_dlp`, or any URL ffmpeg opens), started when
  someone watches and stopped `GRACE_SEC` after the last viewer; frames decoded at 640 px wide as fast as they arrive
  (HLS lands a segment at a time) into a playout buffer, and `_pace` publishes them at an even 1/fps `BUFFER_SEC` behind.
  Don't go back to `-re`: it froze the picture while each next segment downloaded (the "stutter every few seconds").
  A cold YouTube feed takes ~4–5 s to its first frame, so the display warms the next one: when a screen is under
  `rotation.WARM_AHEAD` s from its end (or on its last pass) and the next entry is a webcam, it calls
  `/api/webcams/warm` every `WARM_EVERY` s, and the screen then opens on a picture.
  Each viewer gets its own crop/scale/colour. At most `MAX_FEEDS` at once.
- Segments (YouTube, live): the hub fetches them itself (`Feed._feed_segments`) and feeds each to ffmpeg as soon as
  it's listed, starting `START_BACK_SEC` (25) behind the newest (caught up at most `CATCHUP_SPEED` x real time, ffmpeg
  `-readrate`: uncapped catch-ups took 2-3x a feed's GPU share), so a feed arrives with a buffer's worth at once and a
  restart for more detail carries on seamlessly. The Pi plays every webcam from a deep buffer (`PLAY_BUFFER_SEC`) at
  exactly the feed's rate: never sped up or slowed down, nothing keeping webcams in line with each other or with live.
  Smooth beats live (Scott doesn't mind any delay): the Pi never drops a frame to make room. A full buffer makes its
  reader wait (the hub holds the frames: `BACKLOG_SEC`), and a backlog is read at most `INTAKE_SPEED` x real time
  (all at once, it stalled the draws and skipped frames at every webcam change). Its `/status` webcams show
  `lag_sec` (video the hub has yet to send), `held_sec`, `skipped` and `dry_runs`.
  (Deliberately dropped 2026-11: playing every webcam a fixed delay behind live froze and skipped whenever a frame
  came late. Don't bring back wall-clock due times or speed correction.)
- Never loading on screen: a warm (with the zone, crop and colour) makes the hub keep that zone's frames
  (`BACKLOG_SEC`), so the Pi's stream opens with a full buffer. The rotation keeps a finished screen up (at most
  `rotation.HOLD_READY_SEC`) until the webcam after it is buffered (`WebcamPanel.ready_for`); a list turn opens on its
  first buffered webcam, and passes a late one over for the next if that one is buffered (else the current one carries
  on). A reconnecting stream sends `back=` so it isn't sent the backlog again.
  A detail ("hi") picture serving one crop is cut and scaled by ffmpeg (`plan` "exact"); several: their region.
- YouTube bot checks ("Sign in to confirm you're not a bot"): the hub pauses lookups `BOT_COOL` and the Overview
  says so. Signing it in stops them: `python tools/youtube_signin.py` on Scott's PC opens Firefox in a profile of its
  own, then copies that profile's YouTube cookies over ssh to `~/bigscreen-state/secrets/youtube-cookies.txt`
  (never git) and calls `POST /api/webcams/youtube/check`. `_yt_dlp` passes a copy of it with `--cookies`. Cookies YouTube
  renews during a lookup are kept (`_note_session`; the file keeps the sign-in's time). When YouTube ends the sign-in
  the Overview asks for a new one, even while signed-out lookups still work.
- Webcams in space (`cams.<id>.space: "iss"`, the panel's Location → Space): `hub/jobs/iss.py` (every 10 min)
  propagates the ISS's elements (Space-Track's catalogue, `hub/spacetrack.py`) with sgp4 for 3 h (track every 10 s with sunlit/shadow, orbital
  sunrises/sunsets), names what's below (Natural Earth countries and seas, downloaded once to the cache), the zone below
  (timezonefinder), and the crew and expedition (corquaid's people-in-space list) → `data/iss.json`.
  `display/modules/space.py` makes the caption sections for the moment the video shows (35 s ago), interpolating the
  coordinates every frame. Flags are colour glyphs (`display/modules/flags.py`, `gfx.COLOR_GLYPHS`) drawn by DrawText.
- Caption flags (`display/modules/caption_flags.py`, `overlay.flags = {on, ids, corner, size, opacity}`; opacity
  0.1-1, default 0.8: blended over the video, the outline fading with them): a row of pixel flags in a corner,
  stacked on the caption (and its Japanese caption), or beside it (`corner: left | right`). `ids: null` is
  automatic: `common/flagplaces.py` works out the country and province/state/prefecture from the webcam's
  `country`/`region`, place text, time zone and coordinates, then picks the flags: in Canada/US/Japan the region's
  flag + the city's (a `city` flag whose name matches the place's first part), never the country's; Ireland: `ie` +
  Dublin's; elsewhere the country's. Defaults: 18 px, bottom right; every flag in a row is one size (18 or 23, no
  bigger countries: an old `size: "auto"` is 18). Flags draw only at full width and above the clock
  (`caption_flags.FLAG_SIZES_ON_WALL`, from `for_shape`'s `_size`), never on the sides or the whole wall. The flag set is **not in git** (r74n's state flags
  and some city/emblem artwork can't be published): `~/bigscreen-state/data/flags/` (`index.json` +
  `<id>_<18|23>.png`), synced to the Pi. It's made on Scott's PC
  (Pictures/pixel-flags-icons/mockups/tool/export_flagset.py) and copied there.
- ISS maps (`display/modules/issmap.py`): the full map plays in the ISS's turn while its video is unusable (night side
  with `daylight_only`, a blank/plain/frozen picture by when it's on screen — `Stream.blank_on_screen` — or no picture);
  `cams.<id>.map = {when_down (default on: never down/skipped), fixed (off: centred on the ISS), extras}`. The ISS's
  52° band stays clear of the caption (`View(reserve=)`). Small map: `overlay.minimap = {on, corner, opacity}` (continents only: `issmap.simple_coast`).
  Links are the real network: NASA = ISS → the newest TDRS that the ISS and a terminal see → White Sands/Guam, drawn
  only at AOS (NASA ISS Live via `hub/iss_live.py`, a hub thread on Lightstreamer's public ISSLIVE feed, served at
  `/api/iss/live`, polled by the Pi while the map is up); Russia (inferred) = straight down to a Russian station,
  else via Luch-5 to Shchyolkovo. Relay positions, Tiangong, docked ships: `hub/jobs/iss.py` → iss.json; aurora and
  city lights: `data/issmap/*.bin`. Extras (`issmap.EXTRAS`, panel `pages/iss_map_extras.js`) each on/off with
  settings; full-width zones (≥ `BIG_W`) get the big icons; the moving link data is drawn per frame (`issmap.flow`).
- **Space Map** (control panel "Space Map", route `#/iss-map`, `pages/space_map.js`; config `modules.iss_map`, panel
  `iss_map_tall`: made for above the clock only, the other `iss_map*` sizes still play but aren't offered). The ISS
  map as its own entry, with settings the webcam's map doesn't have (passed as `mapset`; the webcam's map passes
  None and draws as it always did): `map.views.<size>` (zoom, stretch, lat or automatic, lon, clear: `issmap.View`;
  automatic reaches `TOP_MIN` north and keeps the ISS's band off the caption), `links.<nasa|ru|cn>` (colours, style
  dots/dashes/comet/pulse/still, speed, direction, line), `relays`/`ground` (always | linked | hidden), `labels.<kind>`
  and `names` (`display/modules/maplabels.py`: name, flag, crew, place or auto = least overlap, edge = a 1 px black
  outline by default (icons are outlined too; no dark boxes); the ISS's: globe flag or US + Russian flags each in the
  label or by the icon, own text with {exp}/{crew}; AOS/LOS tag any side, text or signal icon), `sats.<layer>`
  (`display/modules/mapsats.py` + `common/satlayers.py`; job `hub/jobs/sats.py` fetches Space-Track's catalogue (login in `secrets/spacetrack.json`; never ask more often than `hub/spacetrack.py` does, accounts get suspended) and propagates each layer with (Satellites Overhead also has `others`, `rockets` and `debris`: everything else in the catalogue by kind, each object with its owner's flag from Space-Track's satellite catalogue, only the ones that come within 3,500 km of home; and `map.overhead.paths`: `trails` = a tail fading out behind each satellite on the map, `lines` = its whole way across, `none`)
  sgp4 every 10 min into `data/issmap/sats_<layer>.bin`, 30 s steps the Pi interpolates; laser trellis = likely
  neighbour links, redrawn every 5 s from a cached mask; orbit tracks = `tracks` satellites' whole ground tracks from
  `sats_<layer>.trk`, written by the job only when a map asks for them; trails = `trail` minutes: every satellite on
  the map in that time, the way it went (full for 60%, then fading), from positions the job keeps that much further
  back (`sats.trail_back`), cached every 5 s (`mapsats._trails_onto`); names + the operator's flag for any layer,
  only while at most `labels.sats.max` (5-150, default 40) of it are on the map, i.e. zoomed in, and
  `mapsats.NAMES_MAX` in all; `labels.sats.logo`: Starlink's swoosh glyph (`flags.logo_char`) for STARLINK-), `panels` (`display/modules/mappanels.py`: any number, each
  in one of nine places with its own fields from `FIELDS`, layout, font, colours, crew name style) and `units`.
  Its caption is its own (one line by default); the ISS webcam's is untouched. China's link: Tiangong → a Chinese
  station or a Tianlian II relay (inferred). Extra data in iss.json for the panels: `people`, `spacewx` (NOAA SWPC),
  `launches` (Launch Library 2, at most hourly). More NASA ISS Live items in `hub/iss_live.py ITEMS`; the hub keeps
  3 h of each reading (`iss_live.series`, `/api/iss/history?keys=`) for panel sparklines (`sparks`, `spark_min`,
  `spark_w`; the Pi fetches only the series its panels chart, every minute) and detects spacewalks from the
  crewlock pressure (`iss_live.eva`, kept in `cache/iss_eva.json`); a panel with `when: "eva"` shows only during one. `map.video` = {on, cam, pos, width, border, tag}: a small live
  picture of the ISS webcam in one of the nine places (`iss_panel._video`: its own `webcam.Stream` at that size with
  the full-width crop), only while usable (daylight with `daylight_only`, not `WebcamPanel._unusable`); the map keeps
  room for it only then (`mapset["_video_up"]`). The ISS webcam's own screen is unaffected.
- **Satellites Overhead** (panel page `#/sats-overhead`, the same `pages/space_map.js` via `makePage`; config
  `modules.sats_overhead`, same shape as `iss_map` plus `home` [lat, lon] and `map.overhead` = `issmap.OVERHEAD_DEFAULTS`;
  panels `sats_overhead*`, made for `_tall`): `IssMapPanel(key="sats_overhead")` draws the Space Map fixed over home
  on `issmap.OverheadView` (Web Mercator centred on home; its raster is only the zone, so any zoom costs the same).
  Zoom: `overhead.radius_km` (shows at least that far from home up and down) or 0 = fit the horizon ring of
  `overhead.layer` at `min_el`, or `overhead.ring_km` when set: `overhead_ring_deg`; what counts as seen stays the
  horizon) (`overhead_km_per_px`). Basemap per view: `hub/spacemap.py` (run by the `sats` job, and
  in the background for the panel preview's draft into `cache/overhead`) draws coasts, lake shores, country and province
  lines with `hub/weather/carto.py` (1 px at any scale; split at the date line) plus Black Marble lights fetched at the
  view's pixels → `data/issmap/ov_<w>x<h>_<W>_<cx0>_<lat>.bin` (`issmap.overhead_name`); the Pi uses it only for
  exactly its view, else the Natural Earth 110m lines (also past 80 km/px; the preview says so while a draft's is
  being drawn: `X-Basemap: drawing`). Bump `spacemap.RENDER_VERSION` after
  drawing changes. `extras.borders.provinces` toggles province lines. `mapset["_home"]` turns
  on the ring and house marker, `mapsats.draw(observer=)` (satellites past the horizon at `outside` brightness, trellis
  only between ones home sees, `near_km` from home, GPS lines from home, per-layer counts → panel fields `sats_up`,
  `sats_up_total`), and hides the ISS while it's out of view. Home: its own `home`, else `data/issmap/overhead.json`
  (`hub/jobs/sats.py` writes the weather alerts' home). Until saved it borrows the Space Map's satellites, links, labels
  and caption look (one-line caption). Layer heights: `common/satlayers.py` `alt_km`. Layers on in either map are fetched.
- 4K: YouTube's live HLS stops at 1080p; 1440p/4K exist only as DASH (VP9 WebM segments by sequence number). The
  lookup passes `youtube:formats=incomplete` to list them, which needs a current yt-dlp with yt-dlp-ejs and deno
  (`~/.deno/bin/deno` on the server, found by `deno_path`). A webcam plays 1080p by default (`DEFAULT_QUALITY_H`;
  no `quality` key); `cams.<id>.quality` = `"auto"` (what the crops need, up to 4K), `"max"` or a height opts in.
  DASH is used only when that asks for more than the HLS has, only with the video engine, fed into
  ffmpeg's stdin by `Feed._fetch_segments`.
- Picture quality (measured against a full-chroma area-averaged reference; keep it that way): the wall's frame is
  always cut from the stream's own pixels in one ffmpeg step (`plan(force=True)`, never through the 640-wide lo
  picture: 33 dB); every CPU scale uses `SWS` (`area+full_chroma_int+accurate_rnd`: 57 dB, without full chroma 40);
  a DASH run decodes and crops on the video engine but `scale_vaapi` never scales below `GPU_KEEP`× the picture
  (its scaler all the way: 21 dB, soft with smeared colour), the CPU averages the rest (`_dash_args`).
- Scaling in light: YouTube runs (HLS and DASH) cut and scale both pictures on the video engine with libplacebo over
  Vulkan (`gpu_filter`, `Feed._gpu_filters`; needs `intel_icd` Vulkan and ffmpeg's `libplacebo`). It averages in
  light, not coded values (swscale dims small lights and neon: up to 50 levels on real night streams; 43 dB against
  a float reference averaged in light, `SWS` 27), with plain averaging (`downscaler=nearest` + its anti-aliasing) and
  no dithering, at under half the CPU of the swscale chain. A run that won't open or breaks there puts that feed
  back on the CPU chain above (`_gpu_broken`); `BIGSCREEN_NO_GPU_SCALE=1` turns it off; `describe()` reports `gpu`.
  Other sources, software decoding and Python's `render()` (previews off the lo picture) still average coded values.
- API (`hub/app.py`): `/api/webcams/frames` (raw RGB for the Pi, 12-byte header per frame), `source.mjpeg` (crop
  editor), `preview` + `preview/{token}.mjpeg` (exact wall render incl. caption), `probe`, `status`.
- Display: `display/modules/webcam.py`, panels `webcam` (a side), `webcam_full`, `webcam_wall`; entry field `cam`.
  The Pi's reader thread runs on cores 0–1 and hangs up `IDLE_SEC` after the screen stops drawing it; a stream with no
  picture after `GIVE_UP_SEC` returns `"skip"` (display/rotation.py ends the screen at once).
- Captions per size: `cams.<id>.overlays = {side|full|tall|wall: overlay}` (and `iss_map.overlays`) give a size its
  own caption; `webcam_caption.for_shape(cam, shape)` is the webcam as that size sees it (cached), used by the Pi
  (`_draw_cam`, `iss_panel`) and the hub's previews. The panel edits the size picked under On the wall.
- Captions: `display/modules/webcam_caption.py` (its docstring lists every `overlay` key): one style, Tag, drawing
  `overlay.rows` (rows of pieces, a size per piece, separators as pieces; edited in `hub/web/ui/pages/caption_rows.js`). Sections (`Content`) are
  formatted once, then `_l_tag` draws the rows: an empty section drops with the separator before it; a row too wide
  drops its last pieces (its first is only cut), or wraps (`wrap`, up to `FIT_LINES`); a `spill` piece moves to the
  next row instead. Captions without rows get `legacy_rows` (the old headline/details settings, drawn as before);
  `POST /api/webcams/caption-rows` gives the editor those. `dropped_sections()` tells the panel what didn't fit. Captions render into a cached transparent layer (`_layer`). Weather and sunrise/sunset come from
  `hub/jobs/webcam_weather.py` (Open-Meteo, every 15 min, webcams with lat/lon) → `data/webcam_weather.json`.
  Re-render every layout after changes: `tests/test_webcams.py` renders them all; look at real frames before shipping.
- Config `modules.webcams`: `hub_url` (default `http://192.168.1.111:8800`), `cams.<id>` = label, place, credit, tz,
  lat, lon, fps, source, `crops.{left,right,full,wall}` = {x, y, w} fractions (height follows the zone), colour, overlay.
  Panel page: Webcams. Some YouTube streams need a JS runtime for yt-dlp: deno, installed user-level on the server
  (`curl -fsSL https://deno.land/install.sh | sh -s -- -y --no-modify-path` → `~/.deno/bin`, found by `deno_path()`).
- Still sources: `{"type": "drivebc", "id": N}` (a DriveBC camera) or `{"type": "image", "url", "refresh_sec"}`. A still
  feed publishes the latest image every second and fetches again every `refresh_sec`; for DriveBC the image time comes
  from `/api/webcams/{id}/` (its images have no Last-Modified) and a picture is downloaded only when it's new. Frames
  carry the image's age; captions show the exact capture time (`age` section, `taken_format`). Stills don't count
  against `MAX_FEEDS`.
- Traffic cams (Webcams page): `hub/traffic.py` groups DriveBC's cameras by bridge/tunnel (`CROSSINGS`: every camera
  on the crossing and its approaches, best view first) and by city (rough outlines in `BOUNDS` for the home cities,
  listed first; nearest centre for the rest); `/api/webcams/traffic`, thumbnails `/api/webcams/drivebc/{id}.jpg`.
  DriveBC mislabels some directions: `traffic.FACING` holds ones checked by eye, and `traffic.fix_all` is applied
  wherever the hub reads DriveBC's camera list (this page, the camera map, the DriveBC and Bridges jobs).
  The cities' own intersection cameras (`traffic.CITY_SOURCES`: City of Vancouver ~850 views from open data, City of
  Richmond ~600 from its camera map) are crawled daily in the background, cached in `cache/city_cams.json`, and join
  their city's tab as `image` sources; thumbnails `/api/webcams/city/{id}.jpg` (listed cameras only). The Map tab draws
  them as a layer (one marker per intersection, its views listed with Add); By city → "<city> on the map". The DriveBC camera map
  (`cameramap.js`) lives there now, with "Add as a webcam".
- Ready-made webcams: `hub/web/ui/pages/webcam_gallery.js` (YouTube ids; a restarted stream gets a new id). Cards show
  real frames from `/api/webcams/snapshot.jpg`, which never waits: the cached still (fresh or stale), else 503 +
  Retry-After while four background workers grab one (failures not retried for 10 min; `cache/webcam_snaps`), falling back to
  `/api/webcams/thumb/{id}.jpg` (YouTube's thumbnail, fetched by the hub).

## Webcams

- `hub/webcams.py` decodes (one ffmpeg per source) and crops; `display/modules/webcam.py` only blits; captions in
  `display/modules/webcam_caption.py`. Config: `modules.webcams.{cams, playlist, per_turn, grid}`.
- The rotation has one Webcams entry: a `webcam*` panel without `cam` plays `playlist` (order, `on`, `sec`; edited on
  the Webcams page), `per_turn` webcams a turn. An entry with `cam` still plays that one webcam (older rotations).
- Settings for every webcam (`common/webcam_globals.py`, the Webcams page's "For every webcam" card):
  `modules.webcams.global.{colour, sec, caption, flags, quality}`, each with `on`. A group that is on replaces those
  values on every webcam (picture; seconds in the list; where the caption sits and how it looks, not what it says;
  whether and where flags show, not which; the stream's best `up_to` 1080/1440/2160) except a webcam listing the
  group in `cams.<id>.own`. Nothing stored on a webcam changes. The Pi (`WebcamPanel`, `playlist_of`) and the hub
  (`_saved_quality`, the editor's preview, the Clarity lab) both go through `webcam_globals.cams_of` / `effective`;
  read webcams that way, not straight from `cams`, wherever those values matter. "Up to" reaches the hub as quality
  `"upto<height>"` (`webcams.cap_of`).
- Sizes: `webcam` (side), `_full`, `_tall` (over the ticker, clock strip stays: `Screen.tall_panels`), `_wall`.
- Intersections (`intersections`, `_full`, `_tall`, `_wall`; `display/modules/cam_places.py`): `modules.webcams.places`
  = `{list: [{name, city, views: [{name, source}]}], view_sec}`, chosen on the Webcams page's Intersections tab (search
  over `/api/webcams/traffic`, grouped by city + caption; DriveBC's crossings too). A page per intersection: one view
  large, the next up to three stacked beside it, moving up one every `view_sec`; "done" once every view was large.
  Tiles come from the camera grid's `/api/webcams/grid.bin`, one request per tile size (large, small), each view named
  `"<place>:<view>"`; fetched ahead of its turn (`_warm_next`) and every 50 s. Preview: `/api/webcams/places/preview.png`.
- Camera grid (`webcam_grid*`): stills only, tiles filling the frame (`rows`, `cols` or auto) revealed one per
  `interval_ms`, an intersection's views sharing one tile that loops through them every `view_ms`, sped up so every view shows
  before the tile is replaced (`group_views`, on;
  `cam_names.place_key`), each labelled (`display/modules/cam_names.py` splits names into streets and direction; `grid.label`:
  lines, dir tag/line/off, at, wording, size); `grid.near` adds every camera within a radius of a point, worked out by
  the hub each time; up to `GRID_MAX` (5000) cameras; cameras that are down, black, blank or frozen (2 h) are left
  out, and ones that miss a build's budget (10–60 s by list size, `_grid_budget`) show their tile from the last 5 min. The
  wall fetches the tiles 2 min before the grid's turn and the hub keeps the last tiles ready (5 min). The wall posts its grid to the hub, which sends all tiles and names at
  once (`/api/webcams/grid.bin`).
- City intersection cameras: crawlers in `hub/traffic.py` `CITY_SOURCES` (Vancouver, Richmond, Surrey, Township of
  Langley, SFU), re-crawled daily by the hub (`hub/app.py` `_city_lists`). Burnaby, Coquitlam, the North Shore, New West
  and Delta publish no intersection images (checked 2026-10-28); DriveBC covers their highways.

## Clarity lab

- Control panel page "Clarity lab" (`hub/web/ui/pages/clarity.js`): Scott tunes a webcam's picture on a loop of
  its own video, on the wall. He records a few seconds once, then changes settings and the wall follows (the page
  rebuilds a moment after each change). Two views: side by side (a slice he drags, A left and B right, each with
  its own settings; "Blind" hides which is which) and full frame (the webcam's own `crops.tall`, full width, one
  set of settings, as the rotation would play it, without the caption). Settings: source resolution, sharpness,
  brightness, contrast, saturation (the webcam's own, with the wall's maths) and lab-only ones the wall can't do
  yet (60 fps, dithering, other scalings). Scaling "As now" is the wall's own path: `webcams.hw_input(gpu=True)` +
  `gpu_filter` where `clarity.gpu_scaling()` holds, else the swscale chain (keep `scaled()` in step with
  `Feed._decode` when the wall's scaling changes); "Old" is always swscale, "Exact" a numpy linear-light average
  used as the reference. "Use for this webcam" writes resolution, sharpness and colour to
  the draft config. Don't replace this with fixed A/B presets or still images: he asked to pick and tweak himself.
- `hub/clarity.py` does the work in its own low-priority process (`python -m hub.clarity <spec.json>`, started by
  `POST /api/clarity/build`; progress in `cache/clarity_state.json`). A session in `cache/clarity/session` keeps
  the loop (the same HLS/DASH segment numbers per resolution, downloaded once) and each version's frames scaled to
  the zone but not yet sharpened, coloured or dithered, so a sharpness or colour change is ~0.5 s and a new
  resolution or view 2-6 s. The clip is `data/clips/clarity.bin|.json`; a rebuild swaps in under the running play.
  `levels(brightness)` is what the LED library shows for each 8-bit value (CIE curve to 11 bits, top 8 planes,
  rounded down): 147 distinct levels at brightness 85; `dither` steps only between levels the wall can show.
- `display/modules/clip.py`: panel `clip_tall` (entry field `clip`) blits a synced clip's frames, looping, at up to
  60 fps; nothing is scaled or captioned on the Pi. Clips sync with their own `--delete` rsync pass (`clips/`).
  The panel type is marked `lab` in `PANEL_TYPES` so the Rotation editor doesn't offer it.

## BC alert screens

Five full-wall takeovers beside the ECCC weather alert, each with its own job, display module, themes and panel page:
Alert Ready (`hub/jobs/naad.py`, live TCP listener `hub/bc/naad_listener.py` started by `hub.main`), DriveBC
(`drivebc.py`, Metro Vancouver only, webcam stills in `data/drivebc/`), earthquakes (`quakes.py`, USGS + NRCan),
tsunami (`tsunami.py`, NTWC + DFO gauges), wildfire (`wildfire.py`, BCWS/EMCR, SW BC + Okanagan).
- Display: `display/modules/bc_*.py` on the shared `bc_kit.py`; panels `naad_alert`, `road_alert`, `quake_alert`,
  `tsunami_alert`, `fire_alert`; rotation rules `naad|roads|quakes|tsunami|wildfire`. Samples render labelled SAMPLE.
- No clashes: NAAD drops ECCC messages and routes quake/tsunami/fire/road ones to those screens (cache
  `naad_routed.json`); the weather alert job leaves tsunami alerts to the tsunami screen.
- Maps: `hub/bc/maps.py` renders each screen's basemap into `data/bcmaps/` (bump `RENDER_VERSION` after changes).
  DriveBC's maps come from `hub/bc/trafficmap.py` instead (bump its `VERSION`): roads drawn at LED scale (tertiary
  only at ≤ 0.05 km/px), shield anchors and up to 9 street-name labels (tiny font, beside straight E–W/N–S stretches,
  else in the angle of a diagonal road; the display drops any that would touch the highlighted road or its UI).
- Reference place: every zoomed or cropped alert map keeps home in view, or, when fitting home would shrink the
  alert area too far (> 3× zoom-out, or below 30 px for tiny areas), the biggest nearby BC city; failing that it
  points to the nearest place from the map's edge. City list and rules: `common/places.py`; crops:
  `bc_kit.frame_crop` + `ref_marker`; the wildfire evacuation zoom: `places.zoom_area`.
- Live seismometers (quake screen): `hub/bc/seismo.py` thread reads 35 CN/UW channels from EarthScope SeedLink
  (`hub/bc/mseed.py`, no obspy), pushes station intensities + QEPB trace to `/bc_quake_obs` only while a quake is fresh,
  detects ≥ 4 triggered stations. Replay a recorded quake: `POST /api/bc/quakes/replay {"name": "orcas2025", "as": "quake|eew|detect"}`.
- Takeovers: `hub/bc/common.takeover` plays a panel once per new item id; set `BIGSCREEN_NO_PI=1` for dev runs.
- DriveBC history: every event in the area, whatever the filters, is logged by `hub/bc/road_history.py` to
  `~/bigscreen-state/history/drivebc.json` (a year, not synced to the Pi); `/api/bc/roads/history`, the panel's History tab.
- "Here & nearby" design (`display/modules/alert_ribbon.py`): the default for the ECCC alert (theme `t14`) and the
  wildfire screen (theme `ribbon`). Solid colour = in effect at home, dark = only nearby. "Here" is home inside the
  alert's own map area (`home`/`here`, set by the jobs; `alert_brief.covers_home` on the display), never the zone's
  name. Its small maps come from `hub/weather/minimap.py` (`data/minimaps/`, bump `VERSION` after changes). The text is
  always word for word: long ones get a narrower map, then parts. Nearby evacuation notices unchanged for 14 days
  (`stale`) stay off the full wall.
- Alert lifecycle (`display/modules/alert_life.py`, all six alert screens incl. the ECCC one): *new* → the full-wall
  entry jumps the queue (rotation priority token) and plays every page (`extra_pages`); *full* → full-wall in the
  rotation; after `modules.alert_lifecycle.full_showings` / `full_minutes` → *half*: the `<panel>_half` entries on
  the right (`bc_kit.HalfPanel` + each screen's `half_spec`). Rules take `"phase": "full"|"half"`; state in
  `/dev/shm/bigscreen-state/alert_life.json`. `tools/alert_lifecycle_rotation.py` set up the rotation entries.
- Highway shields: `assets/icons/shields/shields.json`, pixel-hinted per size by `tools/build_shields.py` from the
  Wikimedia SVGs (needs resvg-py, scikit-image; run outside the hub venv); drawn by `display/modules/shields.py`.

## Time zone map

US/Canada shaded by UTC offset with the time in each (BC, Alberta, the NWT and Manitoba stop changing clocks on
2026-11-01). Job `hub/jobs/timezones.py` (every 6 h) with `hub/timezones.py`: rules from the newest tzdata (PyPI
`tzdata`, cached in `cache/tzmap/tzdata/`, or the system's if newer), boundaries from timezone-boundary-builder
(shapefile fetched once per release, cut to `cache/tzmap/zones-<tag>.json.gz`), NE lines/lakes from the geodata.
Writes `data/tzmap.json` (zones, every distinct set of offsets for a year = "states", clock "changes", rule updates
between tzdata versions) and per-zone-size rasters `data/tzmap/<W>x<H>.{idx,lines}.bin`.
- Display: `display/modules/tzmap.py`, panels `timezones`, `timezones_full`, `timezones_wall`; colours by offset on
  the Pi, so colours and the lines between offsets are redrawn at every clock change. Canada and the US are kept
  apart (they follow different rules): Canada a shade brighter, the border a heavy line. The map fills its zone
  (half width, full width or whole wall) and carries the times as labels: each zone's time once per offset per
  country (`map_labels`, `map_label_hide`, lines from `map_label_lines`: time, offset from `home_zone`, UTC or any zone, name, day; home's time highlighted), optional
  city labels. The old list beside the map (Canada and US columns, a row per UTC offset or old zone) is behind
  `show_list`, off by default. Hawaii is left out (`hub/timezones.py` MAP_DROP); Alaska is on the map, cut off by
  the frame. `warn_days` before a change it also shows the upcoming map
  (zones with new rules hatched). An entry's `as_of` (epoch s) tests another moment (labelled TEST).
- Rotation rule `timechange` (`days_after`): a change is within the warning, or was under N days ago.
- Panel page "Time zone map": labels, names, places, colours, cities, preview by date, Test once / Hold.

## Forecast

Now, the hours ahead and the week on one page, drawn for the wall (`display/modules/forecast.py`; icons built per size
in `wx_icons.py`: 13, 17 and 32 px, small clouds and the moon by hand).
- Panels: `forecast` (one side: now, 8 hours, 7 days), `forecast_full` (now down the left, 12 hours over 7 day cards),
  `forecast_tall` (above the clock: 24 hours and more current conditions). Preview: `/api/forecast/preview.png?shape=`.
- Data: `weather.json`: `current` (SWOB, live) and `px` (`hub/jobs/ec_forecast.py`: hours as timestamps, each day's
  real overnight low from the night periods, sunrise/sunset, the local zone whatever ECCC calls it). v1's parser
  (`ec_weather.py`) still feeds the older `weather` / `weather_full` screens and is left as it was.
- The page is rendered once a minute (or when the data changes) and blitted; text is never cut: a long condition drops
  to a smaller face, then wraps (up to three lines). A forecast older than 3 h says so.

## Rules

- Display tuning values in `system.display` came from exhaustive hardware testing — don't change them casually.
- Never run anything heavy on the Pi; it has no CPU headroom.
- Reddit is not a usable source (RSS ends 2026-11-13; `.json` 403s). Headlines come from publisher RSS.
