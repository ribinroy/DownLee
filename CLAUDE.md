# DownLee - Telegram Auto Downloader

## Project Overview

DownLee is a full-stack media download manager that automatically downloads files from Telegram channels and supports manual URL downloads via yt-dlp (1000+ sites). It provides a real-time web dashboard for monitoring and managing downloads.

## Architecture

```
Frontend (React/TypeScript/Vite)  <-->  Backend (Python/Flask)  <-->  PostgreSQL
                                    |
                     WebSocket (Socket.IO) for real-time updates
```

### Threading Model

```
Main Thread
  |- Flask thread (daemon) ........... REST API + WebSocket (SocketIO, threading mode)
  |- Event loop thread (daemon) ..... asyncio loop for yt-dlp subprocesses
  |- VPS threads (daemon) ........... one thread per SFTP transfer + hourly autoSync loop
  |- Job scheduler (daemon) ......... fires due maintenance jobs (backend/jobs.py)
  |- yt-dlp update (daemon) ......... only while one runs (backend/ytdlp_update.py)
  |- Download queue (daemon) ........ starts waiting downloads as slots free (backend/download_queue.py)
  |- Network watchdog (daemon) ...... resumes downloads the uplink interrupted
  |- Torrent watcher (daemon) ....... stops completed torrents from seeding
  '- Telegram thread (blocking) ..... Telethon client.start() - blocks main thread
```

### Entry Point

- `/main.py` - Root entry, imports `backend.main`
- `/backend/main.py` - Initializes DB, validates config, starts all threads

## Tech Stack

### Backend
- **Python 3.10+** with virtualenv at `./venv/`
- **Flask 2.3+** - REST API
- **Flask-SocketIO 5.5+** - WebSocket for real-time progress
- **SQLAlchemy 2.0+** - ORM (PostgreSQL via psycopg2-binary)
- **Telethon 1.28+** - Telegram client
- **yt-dlp** - URL-based downloads (installed separately, invoked via subprocess)
- **Prometheus client** - Metrics at `/metrics`

### Frontend
- **React 19** + **TypeScript 5.9**
- **Vite 7** - Build tool
- **Tailwind CSS 4** - Styling
- **Socket.IO client** - WebSocket
- **Recharts** - Analytics charts
- **Three.js** - 180/360 VR renderer (WebXR) inside the shared video player
- **Lucide React** - Icons

## Project Structure

```
/
|- main.py                          # Root entry point
|- requirements.txt                 # Python dependencies
|- .env                             # Configuration (gitignored)
|- .env.example                     # Config template
|- telegram_downloader.service      # systemd service file
|
|- backend/
|  |- main.py                       # App initialization & thread orchestration
|  |- config/__init__.py            # Environment config (from .env)
|  |- database/__init__.py          # SQLAlchemy models, DatabaseManager, migrations
|  |- web_app/                      # Flask app package (split by concern)
|  |  |- __init__.py                # WebApp class (composes route mixins) + public re-exports
|  |  |- base.py                    # Shared globals (socketio/web_app), JWT token_required
|  |  |- torrent.py                 # Client-agnostic torrent dispatchers + Transmission backend (add/list/session/telegram dirs)
|  |  |- qbittorrent.py             # qBittorrent WebUI API v2 backend (stdlib urllib + cookiejar)
|  |  |- rtorrent.py                # rTorrent XML-RPC backend (stdlib xmlrpc.client, basic auth)
|  |  |- torrent_pull.py            # "already pulled to DownLee?" matching (list annotation + auto-pull)
|  |  |- vps.py                     # VPS SSH/SFTP connection helpers
|  |  |- helpers.py                 # Misc helpers (candidate_file_paths)
|  |  '- routes/                    # Per-domain Flask route mixins (auth, downloads, url,
|  |                                #   analytics, settings, vps_settings, torrent, vps_browse, media,
|  |                                #   rename_rules, files, speedtest, vr, folder_options, duplicates, media_servers, speed_limits, disk_guard, status)
|  |- telegram_handler/__init__.py  # Telethon download handler (~436 lines)
|  |- ytdlp_handler/__init__.py     # yt-dlp subprocess handler (~604 lines)
|  |- vps_handler/__init__.py       # SFTP download handler + hourly autoSync
|  |- utils/__init__.py             # Helpers (resolve_spec, encryption, MIME types)
|  |- files.py                      # Filesystem service for the file explorer (mounts, listing, ops, thumbs)
|  |- movie_folders.py              # Per-destination-folder movie folders (ABC.mp4 -> ABC/ABC.mp4) + theme.mp3 via yt-dlp
|  |- media_servers.py              # Jellyfin/Plex: rescan a finished download's path (debounced worker, retries, path mappings)
|  |- download_rename.py            # Renaming a finished download on disk + its records (list action and explorer rename)
|  |- remote_files.py               # The VPS as a second explorer drive, over SFTP (`vps:` paths)
|  |- file_transfers.py             # Background copy/move jobs for the explorer (progress, cancel)
|  |- jobs.py                       # Maintenance job bodies + schedule store + JobScheduler thread
|  |- logsafe.py                    # Log redaction filter + rotating, owner-only log handler
|  |- netwatch.py                   # Connectivity probe + stall sweep -> resumes interrupted downloads
|  |- torrent_watch.py              # Polls the torrent clients; stops finished torrents from seeding
|  |- resume.py                     # Single resume path shared by /api/retry and the watchdog
|  |- download_queue.py             # Concurrency limits + the waiting line (QueueRunner thread)
|  |- bandwidth.py                  # Download speed limit: schedule + the token bucket every local download pays into
|  |- ytdlp_governor.py             # Holds a yt-dlp subprocess to that shared limit
|  |- ytdlp_update.py               # yt-dlp updates: look, wait, swap, check, roll back; journal for a cut-off one
|  |- ytdlp_gate.py                 # Keeps running yt-dlp processes and an update apart
|  |- ytdlp_plugins/                # The plugin it loads inside yt-dlp (yt_dlp_plugins/postprocessor/)
|  |- errors.py                     # Raw yt-dlp/Telegram/VPS errors -> plain words + the button that fixes them
|  |- disk_guard.py                 # Low-disk protection: free-space survey + ledger the queue decides with
|  |- heartbeat.py                 # What the worker loops report (turns, last error) + cleaning of error texts
|  |- status.py                    # The Status page: every item's state, checks run on demand and kept briefly
|  |- file_meta.py                  # Video metadata extraction (ffprobe)
|  |- duplicates.py                 # Duplicate finder: staged scan (size, edges, full hash) + checked delete
|  |- speedtest.py                  # Server -> internet speed test (LibreSpeed servers, own thread)
|  |- vr.py                         # HereSphere/DeoVR library feed: key, projection guess, the two JSON shapes
|  |- subtitles.py                  # Subtitle tracks (sidecar + embedded) served as WebVTT
|  |- seek_previews.py              # The player's seek-bar pictures: made while a video is open, one ffmpeg at a time
|  |- media_info.py                 # Full ffprobe details of one file, for the player's info (i) panel
|  |- audio.py                      # Audio-only downloads: settings, yt-dlp arguments, work folder, moving the result in place
|  |- browser_downloader.py         # Playwright fallback for yt-dlp
|  '- metrics/__init__.py           # Prometheus counters
|
|- frontend/
|  |- package.json
|  |- vite.config.ts
|  '- src/
|     |- main.tsx                   # React entry
|     |- App.tsx                    # Main app, routing
|     |- routes.ts                  # Route constants
|     |- api/
|     |  |- index.ts               # REST API client functions
|     |  |- files.ts               # File explorer transport + media URL builders
|     |  '- socket.ts              # WebSocket connection & event handlers
|     |- types/index.ts            # TypeScript interfaces
|     |- utils/format.ts           # Formatting helpers
|     |- pages/
|     |  |- DownloadsPage.tsx       # Main download list
|     |  |- VpsPage.tsx             # VPS file browser (watched folders)
|     |  |- ExplorerPage.tsx        # Local file explorer (all disks, live)
|     |  |- SettingsPage.tsx        # Settings tabs (password/sources/cookies/vps/jobs)
|     |  '- AnalyticsPage.tsx       # Charts & analytics
|     |- lib/fileClipboard.ts       # The explorer's clipboard, shared by the browser's tabs
|     '- components/
|        |- Layout.tsx              # Header, shared downloads state, secured toggle
|        |- DownloadItem.tsx        # Download list item (progress, thumbnails, actions)
|        |- ErrorNotice.tsx         # Why it failed: plain words, the fix, the original under Details
|        |- AddUrlModal.tsx         # URL download dialog (formats + magnet handoff)
|        |- GlobalAdd.tsx           # Mounted by Layout: floating + / queue / VPS buttons, Ctrl+V a link, drop a .torrent - on every page
|        |- LeaveGuard.tsx           # Mounted by Layout: asks before the tab closes while something is in progress
|        |- SourcesSettings.tsx     # Per-source specs (folder/quality/hidden)
|        |- VpsSettings.tsx         # SSH connection, torrent client, watched folders
|        |- FolderBrowser.tsx       # Reusable remote/local folder picker
|        |- explorer/               # File explorer: Sidebar, Toolbar, FileList,
|        |                          #   ContextMenu, PreviewModal, PropertiesModal,
|        |                          #   ProgressDock (copy/move/delete rings, bottom right)
|        |- LoginPage.tsx           # JWT auth login
|        |- StatsHeader.tsx         # Stats bar
|        |- ToDownloadPill.tsx      # Header "to download" figure + the per-disk space forecast
|        |- VrSettings.tsx          # Settings → VR headset: feed key + the two URLs
|        |- MediaServersSettings.tsx # Settings → Media servers: Jellyfin / Plex cards (address, key, path mapping, test, refresh now)
|        |- YtdlpUpdateCard.tsx     # Settings → Jobs: installed yt-dlp, update now, what it is doing, a rolled-back version
|        |- StatusSettings.tsx      # Settings → Status: is everything working, problems first
|        |- AudioSettings.tsx       # Settings → Audio: music folder, default format and quality
|        |- AudioPicker.tsx         # MP3/M4A + quality, shared by Settings → Audio and the add dialog
|        |- LowDiskSettings.tsx     # Settings → Storage: minimum free space per disk, live state of each
|        |- FolderSettings.tsx      # Settings → Movies & themes: movie folders / theme song / existing files per folder, Add a folder
|        |- DuplicateFinder.tsx     # Settings → Storage: scan for identical files, pick copies, delete
|        |- SpeedLimitSettings.tsx  # Settings → Speed limits: limit in force, overall limit, schedule rules
|        |- FolderActivity.tsx      # Settings → Folders → Activity: worker now + theme history table (theme_downloads)
|        |- StartAtModal.tsx        # Set / change / clear a waiting download's start time (StartAtPicker: the choices, shared with the add dialog)
|        |- ThemePickerModal.tsx    # Pick a movie's theme: YouTube results, a pasted link, or the next result
|        |- RenameDownloadModal.tsx  # Rename a finished download (stem only; what goes along; why not)
|        |- ThemeBadge.tsx          # Downloads list ♪ - the movie's theme, opens the picker
|        |- ThemePlayButton.tsx     # ▶ a saved theme.mp3 (one page-wide Audio)
|        |- VideoPlayerModal.tsx    # VideoPlayer over the whole page (dialog, focus, Escape)
|        |- VideoPlayer.tsx         # The player: one <video>, projection, subtitles, keys, when the controls show
|        |- player/                 # What is drawn over the picture: PlayerControls (all buttons),
|        |                          #   SeekBar (drag, preview bubble), PlayerMenu (sheet / popover)
|        |- VideoInfoPanel.tsx      # The (i) panel: every stream, the container, chapters - over the player
|        |- VRVideoPlayer.tsx       # Three.js 180/360/fisheye mono/SBS/TB renderer, gestures, WebXR, subtitle plane
|        |- ShortcutsHelp.tsx       # `?` on the downloads list: its keyboard shortcuts
|        |- Toast.tsx               # Toast notifications
|        |- Tooltip.tsx             # Tooltip component
|        '- ConfirmDialog.tsx       # Confirmation dialog
```

## Database Schema

### Tables

**`downloads`** - Main download tracking
- `id` (PK), `message_id` (UUID or Telegram ID), `file`, `status`, `progress`, `speed`
- `downloaded_bytes`, `total_bytes`, `pending_time`
- `downloaded_from` ('telegram' or domain name like 'youtube.com')
- `url` (source URL for yt-dlp), `author`, `error`
- `file_meta` (JSON: video/audio codec, resolution, bitrate)
- `thumb_count`, `status_msg_id`
- `dest_base` (destination folder a VPS transfer was started with, when it isn't derivable from the source spec - e.g. a torrent client's `local_dir`; a resume reads it back so it can't restart into the wrong folder)
- `deleted_at` (soft delete), `file_deleted` (physical file removed)
- `file_count` (files in a VPS folder pull - e.g. a multi-file torrent - set when the transfer plans its work, backfilled by the `check_files` job for older pulls; NULL for a single file)
- `file_status` (JSON object `{path: 'paused'|'skipped'}` - per-file decisions in a VPS folder pull, paths relative to the pull's top folder; a file with no entry is fetched normally, and every run - resume, retry, queue start - honours it. Replaced the older `paused_files` list column; `_run_migrations()` copies those lists across as `{path: 'paused'}`, and the old column is left unused)
- `vr_projection` (a manual VR projection pick from the web player - 'flat', '180-sbs', '360-mono', ... - shared with the headset feed; NULL = guess from the filename)
- `subfolder` (the folder of its own a movie was written into - `ABC` for `<dest>/ABC/ABC.mp4` - when its destination has movie folders on; decided when the record is created so a resume lands in the same place; NULL = straight in the destination. `candidate_file_paths()` / `find_file()` look there first, flat as a fallback. See *Movie folders*)
- `start_at` ("download later": UTC, not before then; see *Download later*), `format_height` (height of the picked yt-dlp format, for when `format_id` is gone by the time it starts)
- `audio` (only the sound was asked for: `mp3:best`, `m4a:192`, ... - `{format, quality}` in `to_dict()`; NULL = a normal download. Its folder is in `dest_base`. See *Audio-only downloads*)
- `queue_position` (rank in the download queue while `waiting` *or* `downloading` - running ones keep a rank so a reorder can put a waiting one ahead of them; cleared when it leaves both), `format_id` (the yt-dlp format picked, so a queued or resumed download fetches that quality)
- `created_at`, `updated_at`

**`settings`** - Key-value store (VPS connection, torrent client config, etc.; secrets Fernet-encrypted)
- `id` (PK), `key` (unique), `value` (text), `updated_at`

**`download_type_maps`** - Per-source download specs
- `id` (PK), `downloaded_from` (unique among live rows), `is_secured` (hide from default view), `folder`, `quality`
- `deleted_at` (soft delete)

**`vps_watch_folders`** - Watched VPS folders
- `id` (PK), `path` (remote), `host`/`port`/`username` (owning connection)
- `auto_sync` (hourly auto-download of new files), `folder` (local destination), `is_secured`
- `deleted_at` (soft delete: removal stamps it, every query filters it out; re-adding a path creates a fresh row)

**`rename_rules`** - Filename rewrite rules
- `id` (PK), `name`, `pattern` (regex), `replacement`, `enabled`, `position` (lower runs first)
- `source` (limit to one `downloaded_from`; NULL = all), `stop_on_match`
- `deleted_at` (soft delete; a delete also stamps `updated_at` so the compiled-rule cache token moves)

**`users`** - Authentication
- `id` (PK), `username` (unique), `password_hash` (bcrypt; legacy SHA-256 auto-upgraded on login)
- `token_version` - bumped to invalidate every outstanding access token
- Default credentials: admin/admin (created on first run, forced change)

**`user_sessions`** - One row per signed-in device (refresh-token backing)
- `id` (PK), `user_id`, `refresh_jti` (unique, rotated on each use), `expires_at`, `revoked_at`
- `user_agent`, `ip`, `created_at`, `last_used_at`

Note: legacy `labels`/`source_labels` tables and `downloads.label_id` may still exist in older DBs but are unused (the labels feature was reverted; see `_migrate_labels_to_specs()`).

**`theme_downloads`** - One row per theme-song fetch (movie folders; see *Movie folders & theme songs*)
- `id` (PK), `download_id` (the download it belongs to; NULL when none is known), `movie_dir`, `query` (the search, or the picked URL)
- `status` (`running` | `done` | `not_found` | `failed` | `no_title` | `error` | `cancelled`), `forced` (fetch again / picked by hand), `replaced`
- `video_id`, `video_title`, `video_url`, `video_channel`, `duration` (s, the video's), `size` (bytes of theme.mp3), `error` (yt-dlp's last lines)
- `clip_start` (s into the video theme.mp3 starts), `clip_from` (`most_replayed` - YouTube's replay heatmap - or `start`)
- `started_at`, `finished_at`; a log - never soft-deleted

**`speed_tests`** - One row per speed-test run (see *Network speed tests*)
- `id` (PK), `kind` ('browser' = a device ↔ this box, 'internet' = this box → the internet), `at`
- `ping_min`/`ping_avg`/`ping_max`/`ping_jitter` (ms), `download_mbps`, `upload_mbps`, `download_bytes`, `upload_bytes`
- `client` (browser: the user agent; internet: the ISP), `ip` (browser: the device; internet: the box's public address), `meta` (JSON: test server, location)
- Hard-deleted on request; no soft delete - a measurement is not a record anyone depends on

**`bot_queries`** - Bot chat commands
- `id` (PK), `key` (unique among live rows), `command`, `deleted_at` (soft delete; renaming onto a live key soft-deletes the one replaced)

**Soft deletes.** `downloads`, `vps_watch_folders`, `download_type_maps`, `rename_rules` and `bot_queries` are never hard-deleted: a delete stamps `deleted_at` and every read filters on `deleted_at IS NULL`. Where a column has to be unique (`downloaded_from`, `key`) it is a **partial unique index over live rows** (`uq_*_live`), not a plain constraint - otherwise a deleted row would block re-adding the same source or key forever. Settings kept as JSON blobs (VPS connection, torrent client config, Telegram channels) are still replaced outright.

### Migrations
- Handled in `DatabaseManager._run_migrations()` using ALTER TABLE statements
- Inspects existing columns and adds missing ones

## API Routes

### Auth
Access/refresh token pair. Access tokens are short (`ACCESS_TOKEN_MINUTES`, default 30) and carry a `tv` claim compared against `users.token_version` on every request, so revocation is instant. Refresh tokens (`REFRESH_TOKEN_DAYS`, default 30) are backed by a `user_sessions` row and rotate on each use; replaying a superseded one revokes the session (theft detection). Passwords are bcrypt (cost 12, SHA-256 pre-hash), with legacy SHA-256 digests upgraded transparently on next successful login.
- `POST /api/auth/login` - `{token, refresh_token, expires_in, user, must_change_password}`; rate limited per IP + username (`web_app/ratelimit.py`)
- `POST /api/auth/refresh` - Rotate; returns a new pair
- `POST /api/auth/logout` - Revoke this session (takes `refresh_token`)
- `POST /api/auth/logout-all` - Bump `token_version` + revoke all sessions
- `GET /api/auth/sessions` / `DELETE /api/auth/sessions/<id>` - Active devices
- `GET /api/auth/media-token` - `typ:'media'` token, valid only on the stream/thumb routes (`media_token_required`), so no API token ends up in a URL
  - **Client side it must never go missing.** Media URLs are built synchronously at render from `localStorage`, so a missing or expired token becomes `?token=` and a 401 on every `<video>`/`<img>`. An access-token refresh doesn't bump `token_version`, so it leaves the media token alone (it used to delete it with nothing re-minting until a reload - every preview broke 30 min into a session). `startMediaTokenKeeper()` (mounted in `App` while signed in) re-mints 10 min before the token's own `exp` (`MEDIA_TOKEN_HOURS`, default 12), checking every minute and on tab focus/visibility (phones suspend timers). `getMediaToken()` returns null for an expired token; the explorer preview re-mints and reloads once on a media error, and the play buttons `await ensureMediaToken()` first.
- `GET /api/auth/verify` - Validate token
- `POST /api/auth/password` - Change password (min 8 chars; bumps `token_version`, revokes other sessions, returns a fresh pair)

### Downloads
- `GET /api/downloads` - List (search, filter, sort, paginate, `include_hidden`); each item is annotated with computed `hidden` + `dest_folder`. `filter=on_disk` keeps finished downloads whose file/folder is still on disk - checked live (`local_copy_exists`), correcting `file_deleted` on rows that disagree; the downloads page's "On disk" select, and the realtime `download:new` patch skips that list
- `GET /api/stats` - Aggregate statistics. Queue figures: `running_bytes` (left on running), `waiting_bytes`, `remaining_bytes` (both), `running_count`/`waiting_count`, `unsized_count` (running/waiting rows with no `total_bytes` yet - not in the totals) and `eta_seconds` = `remaining_bytes` over the running speed, so the ETA includes the waiting line. Scheduled downloads are in none of these: `scheduled_bytes`/`scheduled_count`/`scheduled_unsized`/`next_start_at`. The header's yellow pill shows `remaining_bytes` ("+" when `unsized_count`), its panel split by `utils/queueStats.ts` (`components/ToDownloadPill.tsx`: hover or tap also shows every disk's free space now and once the whole queue is done - `diskForecast()` over the disk guard's `queue_bytes`, read only while open; secured downloads count, secured-only disks aren't listed). A VPS pull admitted as `waiting` with no size (a folder) is measured in the background with `du -sb` (`VpsDownloader._measure_waiting()`), written only while it is still waiting and unsized, so the transfer's own plan is never overwritten
- `GET /api/authors` - Distinct author list
- `GET /api/analytics` - Time-series & breakdown analytics
- `GET /api/downloads/<id>/files` - The files inside a VPS pull and how far each is locally: `{source: live|vps|local, is_dir, error, files: [{path, size, local_size, state: done|downloading|partial|pending|on_disk}]}` (`VpsDownloader.file_listing()`). A running transfer answers from its own plan (`self.plans`, which knows the file being written); otherwise the plan is rebuilt over the pooled SFTP session; with the VPS unreachable only the local side is listed (`on_disk`). `_plan()` is shared with the transfer itself, so the view and the pull can't disagree about where a file lands. **Rename rules apply differently per pull** - a single-file pull renames the file, a folder pull only its top folder - so a file pulled on its own first sits under its renamed name (`ep 01.mkv`) while the folder pull looks for `ep.01.mkv`. `existing_variant()` (`web_app/helpers.py`) resolves that: for a folder pull's files (and the torrent details' on-disk check) a missing path falls back to the renamed name if that exists, so the copy already there counts as done - or is resumed - instead of being fetched again beside it. UI: a "N files" link on a VPS row with `file_count > 1` opens `TransferFilesModal` (unfinished files first, filter box past 8, polled every 3s while downloading); `download:files` `{message_id, file_count}` tells the list as soon as a pull has counted its files
- `POST /api/downloads/<id>/files/status` - `{paths, status: 'paused'|'skipped'|null}` -> `{file_status, status, restarted: started|waiting|null}`; `status` is required (null clears). Saved on the record and applied live (`VpsDownloader.set_files_status()` edits the dict the running transfer reads): marking the file being written raises `_FileSkipped` from the progress callback, so its bytes are kept and the transfer moves to the next file. The transfer runs in **passes**, so a file cleared after its turn went by is fetched by the next pass. **Paused vs skipped**: a paused file holds the pull back - when every file still missing is paused, the pull itself is `paused`; a skipped file is left out - it doesn't count toward `total_bytes`/progress, and a pull whose only missing files are skipped finishes `done`. Missing files that nobody marked make it `stopped`, since that wasn't the user's call. For a pull that isn't running, the route settles its status from what is left (`remaining()`, which needs the VPS side; out of reach, the status is left alone): skipping the last missing file marks it `done`, pausing it marks it `paused`. `paused` is never auto-resumed (watchdog), like a paused Telegram download. Clearing a file of a stopped/failed/paused/done pull restarts it through `_restart_vps_pull()` (`admit_existing()` + `resume_download()`, the retry button's path). The row's Resume on a paused VPS pull (`/api/resume`) and the queue's `resume_all()` clear the **paused** entries first - resuming the pull means resuming its files, or it would start and pause again at once - while skipped files stay skipped. UI: the modal's Action column - ⏸/▶ and ⏭ skip per unfinished file, ↺ to include a skipped one again, and 👁 on a finished file (`local_path` in the listing): a video plays in `VideoPlayerModal` via the explorer's stream route, anything else opens in the file explorer with the file selected. Pause/skip buttons are hidden when only the local side could be listed; view still works
- `GET /api/downloads/<id>/rename` - what a rename would touch: `{name, ext, is_dir, path, folder, sidecars}`, or the reason it can't be done (404/409/403). `POST` `{name}` - rename it on disk and in the list -> `{renamed, download, path, folder, sidecars, note}` (see *Renaming a download*)
- `POST /api/retry` - Restart a failed/stopped download from the bytes on disk (via `backend/resume.py`; 400/404/500 carry the reason, plus `error_info` when it is known)
- `POST /api/stop` - Stop active download
- `POST /api/pause` / `POST /api/resume` - Telegram only
- `POST /api/delete` - Soft delete

### Download Queue
- `GET /api/queue` - `{limits, max_limit, active: {total, telegram, ytdlp, vps}, running, waiting, scheduled, resumable}` (`scheduled` = put off to a `start_at` still ahead, next first, not in `waiting`; rows carry `hidden`, waiting ones also `hold` - `{kind: low|size, disk, message, ...}` or null, see *Low-disk protection*; `resumable` = stopped + paused)
- `PUT /api/queue/limits` - any of `{global, telegram, ytdlp, vps}`; a per-source `null` removes that cap
- `POST /api/queue/reorder` - `{message_ids}` over running + waiting, first to run first -> `{requeued, errors, ...queue}`
- `POST /api/queue/start-now` - `{message_id}`, past the limits but not past the disk guard (400 with the reason)
- `PUT /api/queue/start-at` - `{message_id, start_at: ISO with offset | null}` for a waiting download -> the queue (400 with the reason: passed, over a year ahead, no offset, not waiting)
- `POST /api/queue/stop-all` - stop every running and waiting download -> `{stopped, errors, ...queue}`
- `POST /api/queue/resume-all` - queue every stopped/paused one again (not failed) -> `{queued, ...queue}`

### Rename Rules
- `GET/POST /api/settings/rename-rules`, `PUT/DELETE /api/settings/rename-rules/<id>`, `POST .../reorder`
- `POST /api/settings/rename-rules/test` - Preview against real filenames; pass `rule` to preview an unsaved draft alone
- `POST /api/settings/rename-rules/apply` - `{dry_run}`; defaults to a dry run returning the full before/after plan

### URL Downloads (yt-dlp)
- `POST /api/url/check` - Check URL & get available formats; unsupported -> `{supported: false, error, error_info?}` (see *Error explanations*)
- `POST /api/url/download` - Start download with format selection; optional `start_at` (ISO with offset) schedules it instead; optional `audio` `{format?, quality?, folder?}` saves only the sound (what is left out comes from Settings → Audio; 400 with the reason for a bad folder). `/api/url/check` answers `audio: {aac, only, size: {mp3, m4a}, folder}`, or null for a link without sound
- `GET /api/jobs/ytdlp-version` - `{version}`
- `POST /api/jobs/ytdlp-upgrade` `{retry_skipped?}` - start an update and answer at once: `{started, ...}` plus what `GET /api/jobs/ytdlp-update` gives: `{running, phase: checking|preparing|waiting|installing|verifying|rolling_back|null, target, waiting_for, last: {status, message, from, to, at}|null, last_update, skipped: {version, reason, at}|null}` (see *yt-dlp updates*)

### Per-Source Specs (Mappings)
- CRUD at `/api/mappings` and `/api/mappings/<id>` (folder, quality, is_secured per source)

### VPS (SSH/SFTP)
- `GET/POST/DELETE /api/settings/vps` - Connection config (password encrypted at rest)
- `POST /api/settings/vps/test` - Test SSH connection
- `POST /api/settings/vps/browse` / `POST /api/settings/local/browse` - Remote/local folder listing
- `GET/POST /api/settings/vps/folders`, `PATCH/DELETE /api/settings/vps/folders/<id>` - Watched folders (PATCH: `auto_sync`, `folder`, `is_secured`)
- `GET /api/settings/vps/folders/<id>/delete-impact` - `{count, sample}` of downloads hidden only by this folder. `DELETE` refuses with 409 + `unhide` while that count is non-zero unless `?confirm_unhide=1`; the Settings dialog shows the impact and sends the flag once the user confirms
- `GET /api/vps/files` - Live listing of watched folders
- `GET /api/vps/usage` - Seedbox usage, cached 60s (`?refresh=1` bypasses). Two different things, which the UI must not blur: **the account** (`disk` - the per-user `quota -w` figure a seedbox actually bills against, falling back to `df` when no quota is set; `traffic`/`clients` - the torrent clients' own cumulative counters) and **the shared machine** (`server.volume`/`load`/`net`, every tenant combined). Per-account traffic is not exposed on a seedhost box at all (no vnstat, no accounting file), so the client counters are the closest honest substitute and are labelled as such. One SSH session runs every probe (`vps_usage_snapshot()` in `web_app/vps.py`, marker-split output). `net` counters are since boot, so `rx_rate`/`tx_rate` come from the delta against the previous poll - absent on the first call, and skipped if the counters went backwards (reboot) or the window is under 5s. UI: `components/VpsUsageBar.tsx`, a strip above the VPS page tabs - quota bar + up/down totals, with the per-client split and the muted server-health row behind a chevron.
- `POST /api/vps/download` - Download a file/directory to the home server
- `POST /api/vps/delete-remote` - Delete on the VPS

### Torrent Clients (Transmission, qBittorrent and rTorrent on the VPS)
- **All three clients are configurable and live simultaneously** (`CLIENTS` in `web_app/torrent.py`). Config is a nested `torrent_config` setting: `{transmission:{url,username,password_enc,download_dir,incomplete_dir,local_dir,stop_on_complete,auto_pull,auto_pull_since,hidden}, qbittorrent:{...}, rtorrent:{...}, telegram_default}`. A legacy flat Transmission config auto-migrates on read (`read_torrent_settings()` in `web_app/torrent.py`).
- `web_app/torrent.py` provides **client-agnostic dispatchers** (`torrent_test/add_magnet/list/control/get/set_location/telegram_dirs`, `apply_torrent_session`) that take an explicit client and route to the Transmission backend (in the same file), the qBittorrent backend (`web_app/qbittorrent.py`) or the rTorrent backend (`web_app/rtorrent.py`). Everything keys torrents by **hash** (Transmission RPC accepts hashes as `ids`; qBittorrent and rTorrent are hash-native), so one code path drives all three.
- `GET /api/settings/torrent` - Both clients' config (passwords never exposed) + `telegram_default`
- `POST /api/settings/torrent` - Save one client (`{client, url, username, password?, download_dir?, incomplete_dir?}`); Transmission URL normalized to the RPC endpoint, qBittorrent uses the base WebUI URL; password encrypted at rest
- `DELETE /api/settings/torrent?client=...` / `POST /api/settings/torrent/telegram-default` (`{client|null}`)
- `POST /api/settings/torrent/test` - `{client, ...}` connectivity check (Transmission session-get / qBittorrent version)
- `POST /api/torrent/add` - Send a magnet (`{magnet, client, download_dir?}`); falls back to the client's configured `download_dir` when none given
- `GET /api/torrent/list?client=...` - Live status of that client's torrents (normalized shape: name, hash, status label, percent, down/up rate, size, ETA, download dir, error, peers/seeds, `force_start`). **`completed` is a distinct status from `stopped`**: a finished torrent that is no longer seeding is done, not paused, and with the torrent watcher stopping seeds on completion that is the normal end state - labelling it "Paused" reads like something went wrong. qBittorrent already draws the line (`stoppedUP`/`pausedUP` vs `stoppedDL`/`pausedDL`); Transmission reports one `stopped` for both, so `_transmission_normalize()` derives it from the percentage plus `downlee` - the VPS→DownLee transfer that already pulled it (`{id, message_id, status, progress}` or null), matched on `<download_dir>/<name>` with a basename fallback (a Telegram-flow pull may have been taken from the temp dir). The VPS panel uses it to show **Downloaded** / live % / a retry instead of offering the pull again, so the state survives a reload.
- `GET /api/torrent/details?client=...&hash=...` - one torrent in depth, the same shape from both clients (`torrent_details()` dispatcher -> `transmission_details` / `qbit_details`): `{torrent: <normalized row>, files: [{index, path, size, downloaded, percent_done, wanted, priority: skip|low|normal|high|max}], info: {ratio, uploaded, downloaded, added_date, done_date, comment, private, piece_size, piece_count, trackers: [{host, seeds, leeches, message}]}}`. Clients mark "unknown" with -1 (counts, ratio, dates) - reported as `null`; an unwanted Transmission file reads as priority `skip`, which is what qBittorrent's 0 means; qBittorrent's `** [DHT] **`/PeX/LSD pseudo-trackers are dropped. 404 once the torrent is gone. UI: clicking a row in `TorrentStatusPanel` (anywhere but its own buttons) opens `TorrentDetailsModal` - stats, files with per-file bars (filter box past 8 files) and trackers, refreshed every 5s until complete. File paths are shown below their shared top folder (`commonRoot()`, `utils/torrent.ts`) - **not** below the torrent's name: a client can rename a torrent while its folder on disk keeps the original name.
- `POST /api/torrent/rename` - `{client, hash, name, path?}`: rename one file (`path` = its full path from details) or, without `path`, the torrent (`torrent_rename()`). The name must be one path component (`clean_torrent_name()` - no `/`, `..` or NUL). **A torrent rename means different things per client** (`TORRENT_RENAME_RENAMES_FOLDER`, surfaced in details as `rename_renames_folder`): Transmission has no separate label - the name *is* the top-level path, so `torrent-rename-path` on it renames the folder on the VPS; qBittorrent's `rename` changes only the display name. File renames change the file on disk in both (`torrent-rename-path` / `renameFile`). The modal edits names in place (pencil on hover, always visible on touch; Enter or blur saves, Escape cancels without closing the modal), says which kind of torrent rename it is, and warns when a folder rename would break the "already pulled to DownLee" match - that match is by `<download_dir>/<name>`.
- `POST /api/torrent/files/priority` - `{client, hash, indices:[int], priority}`: skip files or set their priority (`torrent_set_file_priority()`). **The levels differ per client** (`FILE_PRIORITIES`): Transmission `skip|low|normal|high` (`torrent-set` `files-unwanted`, or `files-wanted` + `priority-<level>` - one call, so re-prioritising a skipped file also un-skips it), qBittorrent `skip|normal|high|max` (`filePrio` codes 0/1/6/7). A level the client lacks is a 400, not a silent nearest match; details carry `priorities` so the UI only offers real ones. The modal sets them per file (a select on each row) or in bulk - checkboxes, a select-all that follows the filter ("sample" -> select all -> Skip), and a bar pinned to the bottom of the scroll area that collapses to nothing when unused. Applied optimistically, then refetched so the client's own view wins.
- `POST /api/torrent/files/download` - `{client, hash, indices:[int]}` -> `{started, errors}`: pull single files of a torrent to DownLee, each as its own VPS download (`vps_downloader.start_download`). The remote path is `<download_dir>/<file.path>` (both clients report file paths relative to it), and the local `dest` keeps the torrent's tree - `<local_dir or vps spec folder>/<torrent folder>/<sub dirs>` - so a single file lands exactly where a whole-torrent pull would put it; it's stored as `dest_base`, so a resume lands there too. **The torrent need not be finished, only the file.** Until the torrent completes, both clients keep even finished files in their temp dir and move everything at the end, so the route stats each file over SFTP at its final path and then every temp dir (`torrent_temp_dirs()`: qBittorrent's per-torrent `temp_dir` from the row, the configured `incomplete_dir`, the Telegram progress dir, Transmission's live session `incomplete-dir`). The record always keeps the **final** path; on "no such file" the VPS handler asks `locate_torrent_file()` for the temp-dir copy, so a resume works on either side of the client's move (an SFTP read already open survives the move - an open handle keeps the inode). Paths with `..`/absolute components are refused (they come from torrent metadata and get joined onto a local folder). Details annotate each file with its own `downlee` (exact path match only - no basename fallback, or every `sample.mkv` would light up). A **finished pull whose local copy has since been deleted counts as not pulled** (`local_copy_exists()`, `web_app/helpers.py`, checked on every list/details call - same for the torrent-level `downlee`), so the button is offered again; `vps_handler.start_download()` then retires the stale record instead of refusing with "already downloaded". autoSync still skips any path with a live record, so deleting a file locally never makes it come back on its own. **Bytes already on the home server count as pulled** even with no record for them: details mark a file `downlee: {status:'done', on_disk:true, id:null}` when `<base>/<file.path>` is at least its size, the list does the same for a finished torrent whose local folder holds `total_size` bytes (e.g. pulled file by file), and `files/download` returns such a file in `skipped` instead of starting a transfer. A partial local file is pulled normally - the handler resumes it. Inside the VPS handler, a whole-torrent pull and a per-file pull of the same file can't both write it: `_claim()` makes the second wait for the first, then counts what it wrote and fetches only the rest. UI: a per-file DownLee button in `TorrentDetailsModal` (pulled ✓ / live % from the downloads socket / retry / offer) plus a "To DownLee" action in the bulk selection bar.
- `POST /api/torrent/action` - `{client, action:start|force-start|stop|remove|verify, hashes:[str], delete_data?}` (legacy `ids` still accepted as hashes). **`force-start`** jumps the client's own download queue - Transmission `torrent-start-now` instead of `torrent-start`, qBittorrent `setForceStart` (a per-torrent flag, not a verb, so it is set and then the torrent is started). A plain start only queues a torrent, which on a busy seedbox looks like nothing happened. The panel offers it per row (⚡, hidden once a torrent is complete - there it would only force seeding) and for a bulk selection.
  **Order matters on qBittorrent**: a plain start *clears* the force flag, so the backend starts first (covering a stopped torrent) and forces after - doing it the other way round is a silent no-op. That same fact makes the button a toggle: a forced torrent's ⚡ sends a plain `start` to un-force it.
  The normalized shape carries `force_start` - qBittorrent reports it per torrent (plus the `forcedDL`/`forcedUP` states as a second witness), while Transmission has **no persistent forced flag** (`torrent-start-now` jumps the queue once and nothing records it), so it is `None` there. The UI only lights up on `=== true`: null is "can't tell", not "not forced". A forced row also gets a "Forced" badge, since the status label still just reads "downloading", and the panel's status dropdown carries a **`Forced (n)`** entry (reserved value `@forced`, so it can't collide with a real status) to list just those - shown only when there are any, which means never on Transmission.
- **`To be downloaded (n)`** (reserved value `@todo`) is the other pseudo-status: finished on the VPS but not yet pulled to DownLee - the queue of things still to fetch. A failed or stopped transfer counts, because the file still is not here. `downleeState()` derives the transfer state (server's `downlee` match, overridden by the WebSocket-fed downloads list while a pull runs) and `isPendingPull()` the predicate; both the filter and the row read them, so the count and what the row shows cannot drift.
- `POST /api/settings/torrent/stop-on-complete` - `{client, enabled}`; its own route so the toggle doesn't round-trip (and risk clobbering) the whole client config
- `POST /api/settings/torrent/auto-pull` - `{client, enabled}` (default off). Switching it on stamps `auto_pull_since` (unix s; re-enabling keeps the first stamp, disabling drops it); a full config save carries both over. See *Auto-pull* below
- `POST /api/settings/torrent/hidden` - `{client, hidden}` (default off; carried over by a full save like `stop_on_complete`). A hidden client is left out of the VPS page tabs and the add dialog's client picker unless secured items are shown (double-click Live, the same `showSecured` that reveals secured sources); Settings and the Telegram routing still list it, and a bookmarked tab URL falls back to Files
- Temp folder: `apply_torrent_session()` pushes the incomplete/temp dir (Transmission `session-set incomplete-dir`; qBittorrent `setPreferences temp_path`), applied on config save + re-applied before each add. The client downloads into the temp dir, then moves to the torrent's download dir on completion.
- Frontend: Settings → VPS shows a `TorrentClientCard` per client; the VPS page has per-client tabs (Files · Transmission · qBittorrent), each its own `TorrentStatusPanel` (hash-based multi-select). Pasted magnets pick the client in `AddUrlModal`.

#### rTorrent

`web_app/rtorrent.py`, XML-RPC through stdlib `xmlrpc.client` (no new
dependency). rTorrent only speaks SCGI itself; a seedbox exposes it over HTTP as
an `/RPC2` mount or ruTorrent's `plugins/rpc/rpc.php` proxy, behind ruTorrent's
basic auth. `normalize_client_url()` points a bare `.../rutorrent/` URL at that
plugin and keeps anything else. Credentials go in an `Authorization` header from
a custom transport, never the URL (a password with `@`/`:` would need escaping).
Every failure is a `ValueError` with a reason (401 → wrong login, 404 → "no RPC
endpoint at that URL", faults → `rTorrent: <faultString>`).

- **List** is one `d.multicall2` over view `main`. The timestamp fields
  (`d.timestamp.finished/started`, ruTorrent's `d.custom=addtime`) fault the
  whole call on a build without them, so it retries with `CORE_FIELDS` and
  remembers that endpoint (`_core_only`).
- **Status is flags**: hashing → `checking`; stopped (`d.state` 0) or paused
  (`d.is_active` 0) → `completed` when complete, else `stopped`; running →
  `seeding`/`downloading`. `d.message` is tracker chatter while running, so it
  is only reported as `error` on a stopped/checking torrent.
- **Paths**: for a multi-file torrent `d.directory` is its own folder
  (`download_dir` = its parent, `content_path` = it); for a single file it is
  the folder holding it. File paths in details get the top folder prefixed, as
  the shared shape expects.
- **Hashes** are upper-case in rTorrent; rows report lower-case like the other
  clients, calls send upper-case.
- **What it lacks** - and the UI hides rather than letting it 400, from one
  frontend table (`TORRENT_CLIENTS` in `utils/torrent.ts`: `forceStart`,
  `rename`, `tempDir`, URL label/help): no temp folder (`incomplete_dir`
  ignored, session apply and `set_location` are no-ops - the data is already
  final), no force-start (it is a plain start; `force_start` is `None`), no
  renames (refused with a reason), file priorities `skip|normal|high` only,
  stats are since rTorrent started. **Remove with data** erases the torrent and
  then deletes its `content_path` over the VPS SFTP connection
  (`vps_downloader.delete_remote`), since `d.erase` keeps the files.
- Control commands for many hashes go in one `system.multicall`; a failed entry
  doesn't stop the rest, and the first fault is raised after they ran.
- Frontend: every client picker, card and tab loops over `TORRENT_CLIENTS`
  (VPS page tabs at `/vps/<client>` (a strip that scrolls sideways on a phone and keeps the active tab in view), Settings cards, the Telegram fallback and
  per-channel pickers, the add dialog), so a fourth client is one entry there
  plus a backend module.

#### Torrent watcher (stop seeding on completion)

`backend/torrent_watch.py` is a daemon thread (started in `backend/main.py`)
that polls every configured client each `TORRENT_WATCH_INTERVAL` (30s) and
stops any torrent that has finished. It exists because a seedbox keeps every
completed torrent uploading by default, and once the files are pulled to
DownLee that upload is only spending the VPS's bandwidth.

- **It waits for `seeding`/`seed-wait`, never the raw percentage.** Both clients
  download into a temp dir and move the files as part of completing; during that
  move the torrent is not seeding yet (qBittorrent reports `moving`, normalized
  to `checking`). Acting on `percent_done >= 100` would race the move, and the
  VPS→DownLee pull would then chase files in flight between two directories.
- **It stops a given torrent once.** The `(client, hash)` pairs it has acted on
  are held in memory, so restarting a completed torrent by hand sticks instead
  of being undone on the next tick. The set is intersected with what each poll
  saw, so removed torrents don't accumulate.
- **Per-client, because seeding is a tracker requirement.** `stop_on_complete`
  lives in each client's sub-config (`stop_on_complete_enabled()` in
  `web_app/torrent.py`, **default on**), toggled on the `TorrentClientCard` in
  Settings → VPS. A full config save carries the flag over rather than resetting
  it. `TORRENT_WATCH=0` disables the thread outright.
- A client being unreachable is logged at debug and retried next tick; a failed
  stop is not marked handled, so it is retried too.

#### Auto-pull (finished torrent -> DownLee, unattended)

The same watcher tick also pulls: with `auto_pull` on for a client, a torrent
that finishes on the VPS is handed to `vps_downloader.start_download(<content_path>,
total_size, dest=<local_dir or None>)` - exactly what the panel's "To DownLee"
button does, so the queue, resume, the watchdog and rename rules all apply, and
the transfer appears in the downloads list through the usual `download:new`.
Nothing torrent-related runs on the home server: the watcher only talks to the
client's WebUI/RPC and then SFTP.

- **Only what finishes after it was switched on**: `done_date >= auto_pull_since`.
  The normalized torrent shape carries `done_date` for this (Transmission
  `doneDate`, qBittorrent `completion_on`, rTorrent `d.timestamp.finished`;
  0 = not finished/unknown). With no finish time (an older rTorrent), a torrent
  the watcher itself saw unfinished and now sees finished counts as finishing
  now (`_seen_incomplete`, in memory) - one already finished when first seen is
  left alone. Switching
  it on must not pull the client's whole history; a config with the flag but no
  stamp pulls nothing.
- **Ready = `seeding`/`seed-wait`/`completed` at 100%**, never the raw percentage
  alone (same move race as the stop). `completed` is where the stop leaves it;
  pull runs before stop on a tick.
- **Never a second pull.** Matching lives in `web_app/torrent_pull.py`, shared
  with the list route's `downlee` annotation (moved out of the route closure so
  the two can't disagree): a torrent with any VPS transfer record - by path,
  basename fallback - is skipped, **soft-deleted records included**
  (`vps_transfer_index(include_deleted=True)`), because deleting a download is a
  decision the automation must not undo. Bytes already on disk count too
  (`fully_on_disk`). The list annotation still ignores deleted records, so the
  button is offered again by hand.
- Refused starts (VPS not configured, SFTP down, raising handler) are retried on
  later ticks up to `MAX_PULL_ATTEMPTS` (5), then logged and dropped; no web app
  wired yet (startup) is not an attempt. `_pulled`/`_pull_attempts` are in memory
  and pruned to what the client still lists, like `_handled`.
- UI: a "Pull to DownLee when complete" switch on each `TorrentClientCard`
  (`useSetAutoPull`), saved on flip, naming the local folder it lands in.

### Scheduled Jobs

Maintenance jobs can run unattended on a time of day plus a set of weekdays.
`backend/jobs.py` owns all of it; `backend/main.py` starts a `JobScheduler`
daemon thread alongside the Flask/asyncio/VPS threads.

- **The job bodies live in `jobs.py`, not in the route.** `run_job(job_id)` backs
  both the "Run now" button and a scheduled run, so the two can never drift -
  a scheduled job behaving differently from its manual twin would be a miserable
  bug to chase. `JOBS` maps id -> `{label, run, summarize}`; adding a job means
  adding an entry there and rendering `<JobSchedule jobId=...>` next to its button.
- **Schedules are one JSON blob** in the settings table (`job_schedules`), keyed
  by job id: `{enabled, time 'HH:MM', days [0-6], last_run, last_status,
  last_summary, armed_at, retry_at, chosen, options}`. Saving one job writes all
  of them, so `chosen` marks an entry somebody actually set: an unchosen one
  still shaped like the old "off, 03:00, every day" gets its job's `default`.
- **A job that can take hours has `start` and `running`** next to `run`: the
  scheduler only starts it on its own thread and goes on to the others. A result
  can carry `retry_after` (seconds) -> `retry_at`, a run on any day outside the
  weekly slots, as long as the schedule is on; `failed(result)` makes an outcome
  that didn't raise count as `error`.
- **Job options** are a job's own switches, declared with their defaults in
  `JOBS[id]['options']` and saved in its schedule entry (`PUT
  /api/jobs/schedules/<id>` `{options: {...}}`; an unknown key is a 400, an
  options-only save doesn't re-arm). `job_option(id, key)` reads one and falls
  back to the default if the store can't be read. UI: `<JobOption>` (in
  `JobSchedule.tsx`). The one so far: **`sync_thumbnails.after_download`**
  (default on) - "Take screenshots after each download". Off, a finished
  video gets its metadata but no screenshots
  (`file_meta.thumbnails_after_download()`, checked in
  `poll_and_extract_meta` and Telegram's `_post_restart_meta`) until the Sync
  thumbnails job runs - so schedule it. Monday = 0, matching `datetime.weekday()`. Times are
  the **server's** local wall clock (the API returns `tz` so the UI can say which).
- **Catch-up**: a slot missed while the service was down runs on the next tick
  after startup. On a home server, "the 3 AM sweep never happened because you
  rebooted at 2:55" is worse than it running late.
- **`armed_at` vs `last_run`**: every save marks an already-passed slot as handled,
  so enabling a job at 22:00 with a 03:00 time (or moving the time earlier) waits
  for tomorrow instead of firing on the spot. That marker is deliberately *not*
  `last_run`, which would make the UI report a run that never happened.
- The scheduler ticks every 30s, survives a failing job (logged, recorded as
  `last_status: 'error'`, other jobs still run), and records every outcome.
- UI: `components/JobSchedule.tsx` under each job in Settings -> Jobs - a toggle,
  a `<input type="time">`, seven day chips, and next/last run. Every control saves
  on change; the server echoes back the recomputed next run.

### yt-dlp updates

Job `ytdlp_upgrade`, **on by default, Sundays 05:00**. `backend/ytdlp_update.py`;
the button (`start()`) and the scheduler run the same `run_job('ytdlp_upgrade')`
on a thread. Outcomes are in the `ytdlp_update` setting: `last`, `last_update`
(the last new version), `skipped`.

- **`backend/ytdlp_gate.py`: everything that starts yt-dlp goes through `gate`**
  (`with gate.use():` on a thread, `await gate.enter()` / `gate.leave()` on the
  loop) - a new call must too, or an update can swap the files under it. An
  update closes it only when nobody is inside, and waiting for that holds nobody
  back. It stays closed for the swap and the checks (~10 s); meanwhile downloads
  and themes wait, a link check or search gives up after 60 s with a reason.
- **Order**: look (pip dry run) -> download the wheels, try the *old* version,
  back up -> wait for the gate, up to 2 h -> journal, install offline -> check ->
  keep or go back. No free moment (`postponed`) and no internet (`offline`) are
  not errors; both try again after 3 h.
- **The version comes from the index, never from `pip install --upgrade`**:
  offline that exits 0 with "nothing to do", i.e. "up to date".
- **yt-dlp-ejs goes along** when it is installed: each yt-dlp accepts one version
  of it (YouTube needs it) and pip doesn't move it, since it is an extra. One that
  fell behind is brought along even without a new yt-dlp.
- **`check()`** needs no internet: a web server on 127.0.0.1 with a WAV on it, and
  yt-dlp run on it as a download (through the real `YtdlpGovernor`, so the plugin
  has to load *and* be paid through), an audio-only one, a link check, a theme and a
  search. The
  options come from `YtdlpDownloader.download_args()` / `check_args()` and
  `movie_folders.theme_args()` / `search_args()`, `audio.ytdlp_args()` - **put new options there**, so
  they are tried too. A failed check runs once more, and one the old version
  failed as well doesn't count. What it can't see: whether a site works.
- **Going back copies files, not pip**: everything the changed packages own (from
  their RECORD) is in `<venv>/.ytdlp-update/backup`. A version that failed its
  checks is `skipped` until a newer one is out or "Try again"; one that failed
  only to *install* is tried again. A yt-dlp that doesn't start at all is
  installed anew, skipped or not.
- **Cut off halfway**: `journal.json` is written (fsync) before the first change
  and removed once the result is on disk. `recover()` in `main()`, before anything
  uses yt-dlp, restores when it finds one. The `lock` file is held through pip
  (inherited), so a pip that outlived DownLee is waited for.
- **Tests**: the autouse `ytdlp_env` fixture (conftest) points it at an empty
  folder, refuses pip and only records `start()` - the job is on by default, so
  any scheduler tick in a test could otherwise update the real venv.

## File Explorer (local disks)
Live filesystem access - every call reads the disk, nothing is indexed or cached.
- `GET /api/files/roots` - Sidebar places, grouped `drive` / `folder` / `configured`: every real mount from `/proc/mounts` with live capacity, then Home + `DOWNLOAD_DIR`, then DownLee's own destination folders (source mappings, VPS watch-folder destinations, torrent `local_dir`); `?include_hidden=true` includes secured ones
- `POST /api/files/list` - `{path?, show_hidden?}` -> entries + `writable`, `usage`, `mount`, `trash`
- `POST /api/files/rename` - `{path, name}` -> `{entry, downloads, warnings}`: the downloads at or below the path follow (see *Renaming a download*)
- `POST /api/files/mkdir` / `delete` (`{paths, permanent?}`) / `transfer` (`{paths, dest, move}`) / `upload` (multipart)
- `GET /api/files/transfers` - local copy/move jobs (running + finished in the last 10 min); `GET /api/files/transfers/<id>/files` (`{files: [{path, rel, size, state, rename, error?, done?}], counts, truncated}`); `POST /api/files/transfers/<id>/files/pause` (`{paths, paused: bool}` -> fresh listing + `changed`; 409 once finished); `POST /api/files/transfers/<id>/cancel`; `POST /api/files/transfers/ack` (`{ids}`); `DELETE /api/files/transfers/<id>` (finished only, else 409)
- `POST /api/files/search` (recursive, capped by results **and** a wall-clock deadline), `POST /api/files/size` (on-demand `du`), `POST /api/files/text` (preview head)
- `POST /api/files/thumb/warm` - `{paths}`; queue a page of previews on the generation pool and return at once
- `POST /api/files/thumb/status` - `{paths}` -> `{states}` (`ready`/`quick`/`pending`/`waiting`/`none`); the open grid's poll, and the "folder is still open" signal for the idle sheet upgrade
- `GET /api/files/stream|download|thumb?path=` - `@media_token_required`, range-streamed; `thumb` is a cached JPEG (Pillow for images, a 2x2 ffmpeg contact sheet for video)

### Video Streaming
- `GET /api/video/check/<id>` - What is on disk for a download: `{exists, kind: 'video'|'dir'|'file', path, parent, size}`. The downloads list's view button uses `kind` to decide - play a video inline, or send a folder pull / non-video file to the file explorer (`/files?path=...`, plus `&select=<path>` for a single file, which `ExplorerPage` highlights and scrolls to, then drops). Keeps `file_deleted` honest for folders too, which the old video-only check always marked as missing.
- `GET /api/video/stream/<id>` - Range-request video streaming
- `GET /api/video/subtitles/<id>` - Subtitle tracks of a finished download (see **Video player** below); `GET /api/video/subtitle/<id>?track=` serves one as WebVTT (`@media_token_required` - it is a `<track src>`). The explorer twins are `POST /api/files/subtitles` `{path}` and `GET /api/files/subtitle?path=&track=`
- `GET /api/video/info/<id>` - Full technical details of a finished download's file for the player's info panel (`backend/media_info.py`, ffprobe run live): `{file: {name, path, size, modified}, container: {format, format_long, duration, bitrate, tags}, streams: [{index, type, codec, profile, language, title, default, forced, bitrate, + video: width/height/aspect/fps/pix_fmt/bit_depth/color_*/hdr/attached_pic, + audio: channels/channel_layout/sample_rate}], chapters: [{start, end, title}]}`. `hdr` is 'HDR10 (PQ)' / 'HLG' / 'Dolby Vision'; MKV's per-stream bitrate comes from its `BPS` tag. 404 missing, 422 not media, 504 probe timeout. The explorer twin is `POST /api/files/info` `{path}` (local only; a `vps:` path is a 400)
- `POST /api/video/seek-previews/<id>` `{at?}` -> `{state: working|waiting|done|none, version, duration, interval, frames: [{n, at}]}` and `GET /api/video/seek-preview/<id>?n=` (`@media_token_required`, a JPEG; 404 until made) - the seek bar's pictures; see *Seek previews*. Explorer twins: `POST /api/files/seek-previews` `{path, at?}` (local only, a `vps:` path is a 400) and `GET /api/files/seek-preview?path=&n=`
- `GET /api/video/thumbs/<id>` - Thumbnail list
- `GET /api/video/thumb/<id>/<filename>` - Single thumbnail

### Settings
- `GET/POST /api/settings/cookies` - yt-dlp cookies
- `GET/PUT /api/settings/audio` - `{folder, is_default, default_folder, problem, format, quality, formats, qualities}`; PUT any of `{folder (null = default), format, quality}`
- `GET/PUT /api/settings/disk-guard` - low-disk protection: `{enabled, min_free, disks: {mount: bytes|null}}` in, `{enabled, min_free, default_min_free, disks: [{path, readable, total, free, sources, override, min_free, resume_at, low, running, to_come, holding, queue_bytes, queue_unsized}]}` out (`?include_hidden=1` adds secured destinations)
- `POST /api/jobs/sync-thumbnails` - Regenerate download thumbnails, clean orphans, prune the file explorer's thumbnail cache, and delete every seek preview (`seek_previews_deleted`/`seek_previews_freed`)
- `POST /api/jobs/theme-sync` - Movie folders: drop theme.mp3 of deleted movies (and empty folders), queue missing themes (job `theme_sync`, daily by default; see *Movie folders & theme songs*)
- `POST /api/jobs/check-files` - Look on disk for every finished download's file/folder (`local_copy_exists`) and set `file_deleted` to match, both ways -> `{checked, present, missing, marked_missing, restored}` (job `check_files`, schedulable)
- `GET/PUT /api/settings/hidden-tabs` - `{hidden: [tab ids]}`: settings tabs kept out of the sidebar until the secured view is unlocked (triple-click the header's Live pill, or Ctrl+X - the same `showSecured` that reveals secured sources). One `hidden_settings_tabs` setting, so every device hides the same tabs; ids are the frontend's (`TAB_IDS`), the server only checks their shape, so a new tab needs no backend change. UI: Settings → **Visibility** (`components/SettingsVisibility.tsx`), itself only shown while unlocked - a switch per tab, saved optimistically. Rule in `utils/settingsTabs.ts`. While locked, the page shows no tabs until the list has loaded (no flash of hidden ones), never draws a hidden tab's panel, and sends a hidden tab's URL to the first tab still shown. Concealment only, like secured sources: every route behind a hidden tab still needs the login.
- **The settings sidebar is grouped** (`SETTINGS_GROUPS`, `utils/settingsTabs.ts`): headings only, tab ids and URLs are unaffected. **A new tab has to be put in a group there** or it isn't shown (a test checks). The active tab's group is always open, the others open on a click; on a phone the groups are one strip and the open group's tabs a second one, and tapping a group goes to its first tab. A group whose tabs are all hidden isn't shown
- `GET /api/jobs/schedules` - Every job with its schedule, last outcome and next fire time (plus the server's `tz`)
- `PUT /api/jobs/schedules/<job_id>` - `{enabled?, time? 'HH:MM', days?: [0-6], options?: {...}}` (Monday = 0)
- `GET /api/settings/media-servers` - `{servers: [{kind: jellyfin|plex, configured, url, has_token, enabled, full_scan_fallback, path_mappings: [{from, to}], last: {at, status: ok|skipped|retrying|error, message, scope: paths|full|null}|null, pending}]}`; the key itself is never returned (see *Media server refresh*)
- `PUT /api/settings/media-servers/<kind>` (any of `{url, token, enabled, full_scan_fallback, path_mappings}`; what isn't sent is kept) / `DELETE` - the server's new state
- `POST /api/settings/media-servers/<kind>/test` `{url?, token?}` -> `{success, name, version, libraries: [{name, paths}]}` or `{success: false, error}`; `POST .../<kind>/refresh` - full scan now, the outcome in `last`

### Status (Settings → Status)
- `GET /api/status` (`?include_hidden=1`) - `{now, items: [{id, group: connections|system|workers, label, state: ok|problem|not_set_up|off|unknown, message, detail, last_error: {at, message}|null, checked_at, tab, checking}]}`; times are unix seconds. `POST /api/status/check` checks again now, same answer. 503 `database_down` when the login itself can't be checked (see *Status page*)

### Duplicate finder (Settings → Storage)
See *Duplicate finder* below. All take the secured view as `include_hidden`.
- `GET /api/duplicates` - `{scan: <progress>|null, defaults: [{path, sources}], default_min_size, readonly}`
- `POST /api/duplicates/scan` - `{folders, min_size?}` (409 while one runs) · `POST /api/duplicates/cancel`
- `GET /api/duplicates/results?search=&offset=&limit=` - `{scan_id, groups: [{id, size, reclaimable, copies}], total, files, reclaimable}`
- `POST /api/duplicates/delete` - `{scan_id, paths, permanent?}` -> `{results, errors, bytes, freed}`; trash by default

### Network speed tests (Settings → Network)
Two links, measured separately, both recorded in the **`speed_tests`** table
so every device sees one shared history.

- **This device ↔ server** - the ceiling for streaming and the explorer.
  `web_app/routes/speedtest.py` is deliberately dumb and behind
  `@token_required` (an open bandwidth sink is a gift to anyone who finds the
  port): `GET /api/speedtest/ping` (answers at once, `no-store`),
  `GET /api/speedtest/download?size=` (streams one reused 1 MB block of
  `os.urandom` noise up to 4 GB - generating noise per chunk would make the
  CPU the bottleneck), `POST /api/speedtest/upload` (reads the body in 1 MB
  chunks and discards it, returns `{bytes, seconds}`). **The browser does all
  the timing** (`api/speedtest.ts`): 8 pings after an uncounted warm-up
  request; a download read through a `ReadableStream` for up to 8 s then
  aborted; an upload of a 256 MB noise `Blob` via XHR (fetch has no upload
  progress), same deadline. `utils/speedtest.ts` turns samples into figures -
  `throughputMbps` skips the first 0.3 s (TCP slow start), `recentMbps` is the
  live number. The outcome is posted to `POST /api/speedtest/results`; the
  device (`User-Agent`) and its address come from the request, not the body.
  The Python server itself tops out around a few Gbit/s, which the page says.
- **Server → internet** - what downloads can reach. `backend/speedtest.py`
  runs it on a daemon thread (`InternetSpeedTest`, one at a time); the page
  starts it with `POST /api/speedtest/internet`, polls `GET` every 500 ms for
  `{phase, live_mbps, progress, result, error, meta}` and can `DELETE` to
  cancel. It goes against the **public LibreSpeed servers**
  (`librespeed.org/backend-servers/servers.php`, cached an hour, three
  built in as a fallback) - *not* `speed.cloudflare.com`, which sits behind
  bot protection, 403s `/meta` and stalls non-browser callers mid-transfer.
  The nearest server is picked by pinging them all in parallel (phase
  `servers`), `getIP.php?isp=true` names the ISP, then 8 pings on one
  kept-alive connection, `garbage.php?ckSize=100` read in 1 MB chunks and
  re-requested until the 8 s deadline, and back-to-back **4 MB** POSTs to
  `empty.php` - the biggest body every public server accepts (some sit
  behind an 8 MB nginx limit; a bigger blob 413s). All stdlib
  `http.client`, each network function monkeypatchable so the tests fake
  them. The result row carries the ISP as `client`, the public IP, and
  `{server, server_url, location}` as `meta`.
- `GET /api/speedtest/results?kind=browser|internet&limit=` (newest first) and
  `DELETE /api/speedtest/results/<id>`. `DatabaseManager.add_speed_test /
  get_speed_tests / delete_speed_test`.
- UI: `components/SpeedTestSettings.tsx` - a card per link with a live
  Mbit/s figure and progress bar, and one history table (filter by link,
  device named from the user agent by `describeClient()`, delete per row).

### Monitoring
- `GET /metrics` - Prometheus (no auth)

## WebSocket Events (Backend -> Frontend)

- `download:new` - New download added
- `download:progress` - Progress update (throttled to 1/sec)
  - `{message_id, progress, downloaded_bytes, total_bytes, speed, pending_time}`
- `download:status` - Status change (downloading -> done/failed/stopped)
  - `{message_id, status, error?, error_info?}`
- `download:deleted` - Soft delete notification
- `download:renamed` - A download's file was renamed (list, explorer, or the rename rules' apply): `{id, message_id, file, subfolder?, file_deleted?, theme?}`, matched by `id`; `{bulk: true, count}` when a renamed folder moved more than 50 - refetch
- `download:theme` - A movie's theme song started/finished/failed `{message_id, theme}` (a `theme_downloads` row)
- `stats` - Updated aggregate stats
- `disk:hold` - A disk went into or out of hold `{disk, held, low, count, free, min_free}`; one per disk
- `queue:changed` - Limits, order or the waiting line changed (no payload; the page refetches `/api/queue`)

## Configuration

All config via `.env` file at project root (loaded by python-dotenv):

| Variable | Default | Description |
|----------|---------|-------------|
| `API_ID` | required | Telegram API ID |
| `API_HASH` | required | Telegram API Hash |
| `CHAT_ID` | required | Telegram chat to monitor |
| `DOWNLOAD_DIR` | `./downloads` | Root download directory |
| `WEB_PORT` | `4444` | Web server port |
| `WEB_HOST` | `0.0.0.0` | Web server bind address |
| `DATABASE_URL` | `postgresql://...` | PostgreSQL connection string |
| `MAX_RETRIES` | `6` | Download retry attempts |
| `SCREENSHOTS_DIR` | `DOWNLOAD_DIR/.thumbs` | Thumbnail storage |
| `JWT_SECRET` | auto-generated, persisted to `.jwt_secret` | App secret: JWT signing + Fernet key for stored secrets |
| `EXPLORER_READONLY` | `0` | Refuse every file-explorer write (rename/delete/move/copy/upload/mkdir) |
| `NET_WATCHDOG` | `1` | Resume downloads the network interrupted (see below) |
| `NET_PROBE_INTERVAL` | `20` | Seconds between connectivity probes |
| `NET_STALL_SECONDS` | `600` | Restart a download frozen this long; `0` disables |
| `NET_PROBE_HOSTS` | `1.1.1.1:53,8.8.8.8:53` | `host:port` pairs the probe TCP-connects to |
| `THUMB_WORKERS` | cores - 1 (max 4) | Explorer thumbnail generation pool width |
| `TORRENT_WATCH` | `1` | Run the torrent watcher thread (stop seeding on completion) |
| `TORRENT_WATCH_INTERVAL` | `30` | Seconds between torrent-client polls |

## Error explanations

`backend/errors.py` turns the errors yt-dlp, Telethon and paramiko raise into
`error_info`: `{code, title, hint, action: {kind, label, tab?} | null}`. One
ordered table (`RULES`), **first match wins**, so a specific cause goes above the
generic one its message also contains. A message no rule matches has no
`error_info` and is shown exactly as it is: a wrong cause is worse than a cryptic
line. Messages that name two causes themselves ("deleted or geo-restricted") are
left alone too (`_UNDECIDED`).

- **Computed when read, never stored.** `annotate()` stamps rows
  (`_annotate_downloads`), `status_payload()` builds every `download:status`
  event, `with_info()` wraps API answers, `in_words()` is one line for a Telegram
  message. `downloads.error` keeps the raw text, so a new rule also explains old
  failures. All of them send the text through `clean()`, which cuts credentials.
- **A `failed` event must carry its error**: the page replaces the row's error
  with whatever the event says, nothing included.
- **Matching** runs on `_subject()`: links, quoted absolute paths, yt-dlp's
  `[site] id:` prefix and "Attempt n/m failed:" are cut out first, as they are
  somebody else's words. Rules can be limited to one handler (`sources`).
- **yt-dlp's own reason is kept**: `failure_reason()` collects its `ERROR:` lines
  (and the "cookies are no longer valid" warning); when the browser fallback fails
  too, its error is appended after `FALLBACK_MARK` and never explained.
- A refused restart says why through `resume.restart_failure()` (Telegram's
  `restart_errors`), and the row gets its previous error back.
- **Actions** are resolved by `hooks/useErrorAction.ts`: `settings` (a tab),
  `upgrade_ytdlp` (as hidden as the Jobs tab; it starts the update and follows it), `retry`, `quality` (opens the add
  dialog through `lib/addUrl.ts`). One that leads nowhere - no such handler here,
  or a settings tab hidden while locked - is no button. So **a hint never names a
  settings tab**; only the button does.
- UI: `components/ErrorNotice.tsx` on the row (failed: red, with the fix; another
  status: a grey note about an earlier attempt; done: nothing) and in the add
  dialog; toasts carry the title and the button (`ToastData.action`).
- **Adding a rule**: take the message from the library's source or real output, and
  add it whole to `tests/test_errors.py`, with a lookalike that must not match.
- Not covered: theme-song, file-explorer and VPS-page errors.

## Network Watchdog & Resume

A home uplink drops for ten seconds and nothing recovers on its own. Each
handler fails differently - Telethon burns its retry budget and the record goes
`failed`, a yt-dlp subprocess exits, an SFTP transfer dies on a socket error -
and the worst case is silent: the TCP connection is gone but nothing raises, so
the transfer sits at 47% forever. That is what "the downloads look paused" is.

- **`backend/resume.py` is the single resume path.** `resume_download(download,
  force)` dispatches to the owning handler; `/api/retry` and the watchdog both
  call it, so an automatic recovery can't drift from the button. Everything
  resumes from the bytes already on disk (Telethon seeks past the partial file,
  yt-dlp runs with `-c`, SFTP resumes at the local size).
- **`force` is the difference between dead and wedged.** Without it a transfer
  still registered as running is left alone; with it the in-flight task is
  cancelled *and awaited* before the replacement starts - skipping that wait
  gives you two writers on one partial file, or lets the old task's cleanup
  deregister the new download.
- **`backend/netwatch.py`** is a daemon thread (started in `backend/main.py`
  alongside the Flask/asyncio/VPS/job threads) doing two things, both on
  observed trouble rather than guesswork:
  - *Reconnects*: TCP-probes `NET_PROBE_HOSTS` every `NET_PROBE_INTERVAL`. On
    the link dropping it snapshots every running download's byte count; on it
    returning it waits `RECONNECT_GRACE` (30s - Telethon often recovers by
    itself) and then resumes the ones that failed or never moved again.
  - *Restarts*: a service or machine restart leaves every in-flight download
    marked `downloading` with nothing behind it - the process that was
    transferring is gone, so the row sits at its last percentage looking
    paused. On the first online tick those orphans are resumed. Telethon may
    still be connecting, so a Telegram one is retried across
    `STARTUP_RESUME_ATTEMPTS` ticks and only then marked `failed` - an honest
    failure with a retry button beats a row that claims to be downloading
    forever. Resuming without `force` is safe for a download a user started
    seconds earlier: every handler reports "already running" and declines.
  - *Stalls*: a download still marked `downloading` whose byte count hasn't
    changed for `NET_STALL_SECONDS` is force-restarted. A blip shorter than the
    probe interval never registers as an outage but still kills the socket -
    the common case. Downloads past 99% are skipped (yt-dlp muxing moves no
    bytes for minutes on a big file).
- **`stopped` and `paused` are decisions, not failures**, and are never
  auto-resumed.
- Supporting fixes, all aimed at failing *fast* instead of hanging: the SFTP
  transport sets a 30s keepalive, yt-dlp runs with `--socket-timeout 30` plus
  explicit retries, and the Telegram per-attempt backoff grew from a flat 5s to
  5/10/20/40/60s so `MAX_RETRIES` isn't burnt inside half a minute.

## Download Queue

Local downloads (Telegram, yt-dlp, VPS->home SFTP - not torrents, which run on
the VPS) are capped: a **global limit** (default 3) plus an optional **cap per
source**, kept in the `download_limits` setting. `backend/download_queue.py`
owns all of it.

- **There is no queue table.** The queue is the `downloading` + `waiting` rows
  of `downloads` ordered by `queue_position` (`QUEUED_STATUSES`).
  `_apply_download_update()` in the database layer clears the position whenever
  a row leaves both, so stop, delete and finishing can never leave a stale place
  in line.
- **One line, running included.** A reorder ranks running and waiting
  downloads together; walking the new order, the ones that fit the limits are
  the ones that should run (`_run_set`). A waiting download dragged above a
  running one takes its slot: the running one is sent back to waiting with its
  bytes kept (`stop_one_download(requeue=True)`), lowest-ranked first, and only
  as many as were promoted - so a download started past the limit with "start
  now" isn't knocked out by an unrelated reorder. A requeue **waits for the
  handler to exit** and then restores the rank: yt-dlp and VPS write `stopped`
  on their way out, which would otherwise land after `waiting` (dropping it out
  of line) and clear its position. Running rows left out of a reorder request
  stay ahead of it, never silently bumped.
- **Admission is atomic with record creation.** Each handler's start path calls
  `admit(source, create)`, which decides running-or-waiting and creates the row
  under one lock - otherwise two arrivals at once both take the last slot. A
  newcomer also doesn't jump a waiting download that could take the slot.
- **Starting a waiting download is a resume** (`resume_download(...,
  count_retry=False)`), the same path as the retry button and the watchdog -
  Telegram re-fetches the message, yt-dlp uses the stored `format_id`, VPS the
  stored `dest_base`. A queued Telegram download replies "⏳ Waiting (#n in
  queue)" in the chat; that becomes the status message the restart edits.
- **A full source cap skips, it doesn't block**: the runner walks the line in
  order and starts the first download that fits, so a VPS cap of 1 doesn't
  hold a Telegram download behind a waiting VPS pull. A handler that isn't
  ready (Telethon still connecting) is skipped the same way rather than failing
  its downloads; one that refuses a start fails it with a reason.
- `QueueRunner` ticks every 3s (a download ends in a dozen places across three
  handlers; polling beats hooking them all) and `kick()` wakes it at once after
  stop/pause/delete/limit changes. Lowering a limit never stops a running
  download. `/api/retry` and Telegram `/api/resume` go through
  `admit_existing()`, so with no free slot they join the back of the line.
- **Stop all / resume all.** `stop_all()` empties the waiting line first,
  under the lock (so the runner can't start one of them in the gap the first
  stopped download leaves), then stops running ones in parallel through the
  route's own `stop_one_download()` - the same work as each row's stop button;
  a VPS stop waits for its thread, so ten in series would take minutes.
  `resume_all()` puts stopped + paused downloads back in the line, oldest first,
  rather than resuming them directly: resume-all on twenty must not start
  twenty. Failed ones are left to their own retry - a failure has a reason.
- UI: `components/DownloadQueue.tsx` - a floating button (on every page, via
  `GlobalAdd`) stacked above the VPS and + buttons showing `running/total`, also shown (as a pause icon with a
  count) while anything is stopped, so resume-all stays reachable after
  stop-all. It opens a modal (bottom sheet on a phone): Stop all (with an
  inline confirm) / Resume all, an "At once" stepper, per-source caps behind
  the sliders button, the running downloads with live bars (`useRealtime`
  patches the queue cache's `running` on every progress event) and the
  waiting line as **one sortable list** with a dashed line between them - drag
  the grip across it to swap (@dnd-kit, pointer + keyboard; only the grip
  drags, so a phone can still scroll), ⚡ to start now, ✕ to leave the queue. Secured sources' rows are counted, not named, unless secured items are
  shown. List rows show "Waiting · #n", read live from the queue query
  (`useQueuePlace`).

### Download later

A `waiting` download with a `start_at` still ahead (`is_scheduled()`). Set in
the add dialog (yt-dlp URLs) or on any waiting row - Telegram and VPS included;
not for torrents, which don't run here.

- **Out of the line until its time**: `pump()`, `admit()` and `_run_set()` skip
  it, so it blocks nobody, takes nobody's slot in a reorder and isn't looked at
  by the disk guard. `admit(..., start_at=)` creates it without giving it a slot.
- **At its time it joins the back of the line** as if added at that moment:
  `_release_due()` (first thing in every `pump()`) clears `start_at` and ranks it
  last, the earliest time first. Limits and the disk guard then apply as usual.
  There is no timer - a time that passed while the server was down is released on
  the first tick after startup.
- **What uses the time up**: starting, finishing or failing
  (`SCHEDULED_STATUSES` in `_apply_download_update()`), Start now, clearing it
  (back of the line), and Retry/Resume of that one download - asking for it means
  now. **A stop or pause keeps it**, so Resume all after Stop all schedules it
  again (or just queues it, if the time has passed); pausing/skipping files of a
  VPS pull doesn't touch it either (`admit_existing(keep_schedule=True)`).
  Start now refused by the disk guard leaves it scheduled.
- **Times**: stored in UTC; the API takes ISO with an offset only, refuses the
  past (2 minutes' grace, which means now) and more than a year ahead. The browser
  picks and shows its own local time (`utils/startAt.ts`): "02:00" today/tonight,
  "Tue 14:00" within a week, never "tomorrow" (a page stays open past midnight).
- **yt-dlp reads the page again when it starts**, so expired media links don't
  matter. If the picked `format_id` is gone, `format_selector()` takes the best
  quality up to `format_height` before falling back to the best there is. A
  directly pasted file link that expires does fail, with a retry button.
- The theme song waits too (`_joined()` sends the `start` event). The reply to a
  Telegram download reads "Waiting until ..." in the server's time zone.
- UI: violet everywhere. Row: "Starts 02:00" + a clock button; queue modal: its
  own section, and a badge on the floating button; header: a count beside the "to
  download" figure (a corner badge on a phone - the header has no spare width),
  whose panel names the size and the next start. The per-disk forecast there does
  count scheduled downloads. No event of its own: `queue:changed` + `stats`.

## Audio-only downloads

The add dialog's "Audio only" saves a link's sound as MP3 or M4A with cover and
tags (title, artist, album, date - what yt-dlp knows). `backend/audio.py` owns
it; the yt-dlp handler runs it. Settings → **Audio** (tab id `audio`) is one
`audio_settings` setting `{folder, format, quality}`: default `mp3`, `best`,
`DOWNLOAD_DIR/Music`.

- **The choice lives on the record** (`downloads.audio` + `dest_base`), decided
  when it is created, so queue, start time, requeue, retry and a restart never
  read the settings again. `file` is the final name from the start.
- **One music folder for every source, except a secured one**: its audio goes to
  that source's own folder, since the music folder is in plain view. A folder
  picked in the dialog always wins.
- **The folder** (`folder_problem()`) must be absolute, not the OS's, and
  writable. A missing one is only created inside `DOWNLOAD_DIR`; elsewhere it is
  taken for an unmounted disk and the download fails with that reason.
- **It works in `<folder>/.downlee-audio-<message_id>/`** and moves the result
  out at the end, so a source file, cover or half-converted song never shows up
  as music. `prepare()` drops what an interrupted conversion wrote and keeps the
  downloaded bytes, `finish()` moves (a name taken meanwhile becomes " (2)" and
  emits `download:renamed`), `discard()` goes with a delete. The disk guard and
  the renamer look there for its bytes, not at a song of the same name.
- **Quality**: AAC goes into an M4A as it is, whatever the quality. Otherwise
  `best` is LAME V0 for MP3 and 256K for M4A.
- **A failed cover or tag isn't a failure**: yt-dlp exits 1, but success is the
  `DOWNLEE_AUDIO` line (`--print after_move`) naming a file of the right type.
  M4A covers need **mutagen** (requirements.txt); without it yt-dlp falls back to
  ffmpeg, whose cover some players don't show.
- **Progress** stops at 98.9 while bytes arrive; 99 means ffmpeg is converting,
  shown as "Converting…" (`isConverting()`, `utils/audio.ts`). Stopping kills
  yt-dlp's whole process group, or its ffmpeg would go on.
- **Never a movie**: no movie folder, theme or screenshots, no browser fallback.
  Jellyfin/Plex are still told.
- The folder is a configured destination ("Audio") in the explorer sidebar, the
  disk guard and the duplicate finder, but not under Movies & themes
  (`configured_destinations(audio=False)`).

## Download Speed Limits

Settings → **Speed limits** (tab id `speed`). One ceiling for all running local
downloads together - Telegram, yt-dlp, VPS SFTP; not torrents, which run on the
VPS. `backend/bandwidth.py` owns the settings, the schedule and the bucket.

- **Settings**: one `speed_limits` JSON blob, `{limit, rules: [{id, enabled,
  start, end, days, limit}]}`, limits in **bytes/s** (null = unlimited, floor
  50 KB/s; the UI's MB is 1024² like every other size in the app).
- **Precedence: the first enabled rule in the list covering now wins,
  outright**; limits are never combined, and a rule saying "unlimited" beats the
  base limit. No rule matching -> the base `limit`. A window belongs to the day
  it **starts** on (Mon 22:00-06:00 runs into Tuesday), its end is exclusive,
  start == end is 24 hours. Server local time, Monday = 0.
- **Routes**: `GET /api/settings/speed-limits` -> the settings plus `current`
  `{limit, rule_id}` (null id = the base), `next` `{at, limit, rule_id}` (the
  next time the *limit* changes, not merely the rule), `now`, `tz`. `PUT` takes
  `limit` and/or `rules` (the whole ordered list) and answers the same shape.
- **The bucket is post-paid and first come first served.** A handler writes what
  it received, then `limiter.acquire(n)` (thread) / `await acquire_async(n)`
  (event loop) waits while the bucket is overdrawn; nothing received is dropped,
  so resume is untouched. Payments go in 128 KB slices so different chunk sizes
  get equal shares. Sleeps are at most 0.25 s and re-read the limit each time:
  a save, a schedule boundary, a stop or a pause applies at once. With no limit
  it costs a clock read. `limiter` is a process global that caches the settings;
  conftest resets it per test.
- **SFTP** also shrinks its request window under a limit (`_batch_size()`), or
  8 MiB would arrive at line speed and then sit there. Keepalives come from
  paramiko's own thread. **Telethon** has no request outstanding while a chunk
  waits. A slowed download can outlive its Telegram file reference (hours), so a
  retry after `FileReferenceExpiredError` refetches the message's media.
- **yt-dlp** can't change `--limit-rate` once running, and restarting it loses
  the bytes of a server without ranges. Instead `YtdlpGovernor` puts a small
  plugin on its `PYTHONPATH` that replaces `FileDownloader.slow_down`: after each
  block it reports the size over an inherited socketpair and waits for the grant
  from the shared bucket. It is loaded on every run so a limit switched on later
  reaches running downloads; without a limit it is one non-blocking read per
  block. Limits of it: anything yt-dlp hands to **ffmpeg** (some live streams)
  is not limited; if a yt-dlp ever breaks the plugin (an update is rolled back for
  that, but not one done by hand), `--limit-rate`
  (passed when a limit is in force at launch) still caps that process, unshared
  and fixed, and a warning is logged. The browser fallback is limited only in
  its direct (aiohttp) download, not when Chromium fetches the file. Theme songs
  and URL checks are not counted.
- **The watchdog**: recorded progress of a slowed download can stand still for
  longer than `NET_STALL_SECONDS` (yt-dlp reports tenths of a percent - 50 MB on
  a 50 GB file). `limiter.quiet_for(message_id)` says when it last received bytes
  under the limit, and the stall sweep and the post-outage check leave it alone
  while that is recent. One that really died receives nothing and is restarted.
- UI: `components/SpeedLimitSettings.tsx`, `hooks/useSpeedLimits.ts` (optimistic,
  saves run one at a time as each carries the whole rule list),
  `utils/speedLimits.ts`. Numbers and times save on blur/Enter, not per key press,
  since every save applies to running downloads. A new rule starts switched off.

## Low-disk protection

Settings → **Storage** (tab id `storage`, `components/LowDiskSettings.tsx`).
`backend/disk_guard.py` knows about disks; `download_queue.py` decides with it.
One `disk_guard` setting: `{enabled, min_free, disks: {mount point: bytes}}`.
**On by default, 10 GB per disk**: a full system disk takes PostgreSQL down with
the downloads, and 10 GB covers the database, logs and one yt-dlp merge while
not mattering on a media disk. A minimum of 0 leaves a disk unprotected.

- **Look, then lock.** `survey(rows)` does all the disk work *before* the queue
  lock is taken: destination folder (`movie_folders.destination_base()`, so
  `dest_base`, watched folders and mappings all count) -> mount point + free
  space, and the bytes of a partial already there. Each folder is probed on its
  own thread with a 2s deadline. `Ledger` is the arithmetic that runs under the
  lock, in the same critical section that hands out the slot: running downloads'
  remaining bytes are booked on their disk, then `free - booked - need` must
  stay at or above the minimum. Handlers pass `admit(..., target={...})`, since
  the record doesn't exist yet when its disk is looked at.
- **Fails open.** A disk that errors or doesn't answer is not guarded; one stuck
  probe isn't repeated until it returns.
- **One filesystem is one disk** however often it is mounted (`_disk_of()`, by
  `/dev/...`), or its free space would be promised twice.
- **A full disk skips, it doesn't block**: `pump()` walks past a held download,
  and a newcomer isn't kept behind one. A small download can therefore pass a
  big one waiting for room on the same disk.
- **Unknown size** counts as 1 GB. The running check catches a big one.
- **While running** (`QueueRunner.tick()`, every 3s): a disk below its minimum
  is `low`, and `send_back_low()` puts its downloads back to `waiting` through
  `stop_one_download(requeue=True)` - rank and bytes kept, off the runner's
  thread. It stays low until minimum + `resume_margin()` (1 GB, or 10% of the
  minimum if more), so it doesn't flap. A yt-dlp download at 99%+ is joining its
  streams and is left to finish. `stop_one_download(requeue=True)` doesn't
  overwrite a download that finished, or that the user paused, meanwhile.
- **Nothing fights it**: retry/resume go through `admit_existing()`, and the
  watchdog asks `hold_for_space()` before restarting anything - a dead download
  on a full disk joins the line instead.
- **Start now passes the limits, not the disk**: it is refused with the reason,
  since it would be sent straight back. Lower that disk's minimum to override.
- **Telling people**: reasons live in memory (`reason_for()`; the next tick
  rebuilds them after a restart) and reach the row and the queue modal as `hold`
  on `/api/queue`'s waiting rows. `transitions()` emits `disk:hold` once per
  disk going into or out of hold -> one toast (`utils/diskGuard.ts`).
- yt-dlp names a stream's file `Title.f137.mp4`; `resume_download()` strips that
  marker (`FORMAT_PART`), or a requeued download would restart under a doubled
  name beside its own partial.
- Not covered: explorer copies/uploads and theme songs. Nothing is ever deleted.
- Tests: the autouse `roomy_disks` fixture fakes `_read_space`, so no test
  depends on the machine's free space.

## Download Flow

### Telegram Downloads
1. Telethon monitors `CHAT_ID` for new messages with attachments
2. Determines target folder by MIME type (Videos/Images/Documents)
3. Checks `DownloadTypeMap` for custom folder/quality overrides
4. Creates DB record, starts `client.download_media()` with progress callback
5. Emits `download:progress` via WebSocket (throttled 1/sec)
6. On completion: extracts metadata, generates thumbnails, emits `download:status`

### URL Downloads (yt-dlp)
1. Frontend calls `/api/url/check` -> runs `yt-dlp --dump-json --no-download`
2. User selects format, calls `/api/url/download`
3. Backend spawns `asyncio.create_subprocess_exec("yt-dlp", ...)`
4. Parses stdout for progress regex, emits WebSocket updates
5. Tracks in `download_tasks` dict (key: message_id, value: asyncio.Task)

### VPS Downloads (SFTP)
1. VPS page lists watched folders live over SFTP (`/api/vps/files`)
2. `POST /api/vps/download` -> `vps_handler.start_download()` runs the transfer in a daemon thread (paramiko is sync), resuming partial files
3. Destination resolved via `resolve_spec('vps', path=remote_path)`: watched folder's `folder` -> 'vps' source mapping -> `DOWNLOAD_DIR/VPS`
4. autoSync: hourly scan of `auto_sync` folders on the active connection, downloads files that appear after the baseline snapshot

### Magnet Links (Transmission / qBittorrent)
1. AddUrlModal detects `magnet:` input -> user picks the target client -> `POST /api/torrent/add` (`{magnet, client, download_dir?}`)
1b. A `.torrent` file reaches the same panel two ways: the modal's upload button, or **dropping the file anywhere in the app** (window-level drag listeners in `components/GlobalAdd.tsx`, mounted once by `Layout`, with a depth-counted overlay; non-`.torrent` drops flash a rejection instead of letting the browser navigate to the file). **Adding a download works on every page**: `GlobalAdd` also owns the floating + (and the queue and VPS buttons stacked above it - the VPS one hidden on the VPS page itself), the add dialog's state, and paste-a-link (Ctrl+V outside an input/textarea/select opens the dialog with the text). Two escape hatches keep it from fighting a page: an element that takes file drops itself carries `data-own-drop` (`OWN_DROP_ATTR`; the explorer's upload area while writable) and drags/drops over it are left alone - the overlay steps aside there; and a page that uses Ctrl+V itself cancels the keydown (the explorer's file clipboard does), which stops the browser firing the paste event, and a paste already `defaultPrevented` is ignored. **Multiple files at once** are taken: every `.torrent` in the drop is collected (and the upload button is `multiple`), handed to the modal as `initialFiles` — keyed on the array, so a second drop onto an open modal replaces the batch — and posted to `POST /api/torrent/add-file` (multipart) **serially**, one file per request. Each add is an upload plus a client round-trip, and firing ten at a seedbox WebUI at once is a good way to get some rejected. Each file gets its own row (sending / sent / already added / error) and a failure never abandons the rest of the batch; pressing send again retries only the failed ones. A `batchRunning` flag backs the disabled state because the mutation's `isPending` goes false *between* files, which would otherwise re-enable the button mid-batch and allow a parallel run.
2. Backend dispatches via `torrent_add_magnet(client, ...)` (Transmission RPC or qBittorrent WebUI) with optional `download-dir` (e.g. a watched folder, so autoSync fetches the result)
3. No local download record is created — the torrent lives on the VPS
4. **Telegram-sourced magnets**: a magnet link posted in a monitored channel is detected in `telegram_handler._handle_new_file()` and handed off to the client resolved by **`torrent_client_for_chat(event.chat_id)`** — the channel's own `torrent_client` (stored per-channel in the `telegram_channels` settings JSON, set via `PATCH /api/settings/telegram/channels/<id>`) if set, else the global **`telegram_default`** fallback (`get_telegram_default()`); if neither is set the bot replies that no client is configured. Routed via `torrent_telegram_dirs(client)` to `<base>/telegram/downloads` (temp in `<base>/telegram/progress`), where `<base>` is the client's configured `download_dir` (or, if blank, a sibling of the client's own default download dir), auto-started, and the bot replies with the torrent name. The per-torrent temp dir is applied right before the add. A background task (`_track_torrent_progress`, given the client) polls the client (`torrent_get()`) every 15s and live-edits that reply (`` `name` download progress: xx% ``) until the torrent completes, errors, or is removed (capped at ~12h). On completion the message becomes a `Reply "download" to this message to download it to DownLee` prompt and the (chat_id, msg_id)→{candidates,...} is recorded in `_pending_downlee`. Replying "download" to that prompt (`_maybe_handle_downlee_reply`, checked at the top of `_handle_new_file`) starts `vps_downloader.start_download()` to pull the completed files VPS→DownLee. On completion the tracker also issues `torrent_set_location()` (move) to force files out of the temp dir, and the DownLee trigger resolves the real remote path over SFTP (`_resolve_existing_remote` tries the final dir then the temp dir) so it works whether or not the client moved the files. The torrent's live name is used, since a magnet's name is a placeholder until metadata arrives. (Replies are used rather than reactions — reaction updates aren't reliably delivered, esp. to bot accounts.) After starting, `_track_downlee_progress` polls the transfer's DB record and live-edits the same Telegram message with `xx%` until done/failed.

### Spec Resolution (folder/quality/hidden)
- `backend/utils.resolve_spec(source, path=None)` reads `download_type_maps` (+ longest-prefix `vps_watch_folders` match for VPS paths)
- `hidden` is computed at query time in `WebApp._annotate_downloads()` — never stamped on downloads, so spec changes apply retroactively

## Frontend Data Layer (TanStack Query)

All API access goes through **React Query** (`@tanstack/react-query`):
- Singleton client in `frontend/src/lib/queryClient.ts` (global `staleTime` 5 min, `gcTime` 10 min, `refetchOnWindowFocus` false, `retry` 1); provider in `main.tsx`.
- Central key registry `frontend/src/api/queryKeys.ts` (`qk.*`). Mutations invalidate by **prefix** (`['torrent']`, `['vps']`, `['telegram']`, `['downloads']`) so a change refreshes every dependent screen.
- Per-domain hooks in `frontend/src/hooks/` (`useDownloads`, `useTorrents`, `useVps`, `useTelegram`, `useSettings`, `useMisc`) wrap the `api/index.ts` fetchers — queries via `useQuery`/`useInfiniteQuery`, writes via `useMutation` with `onSuccess` invalidation. `api/index.ts` remains the transport layer.
- **Realtime** (`hooks/useRealtime.ts`, mounted once in `Layout`): Socket.IO events **patch the query cache** via `setQueryData` (no refetch) — `download:new/progress/status/deleted/meta` update the `['downloads']` infinite-query pages; `stats` updates `qk.stats()`; a (re)connect invalidates once to resync.
- **The downloads list keeps its scroll position** across pages: `DownloadsPage` saves `window.scrollY` into Layout's `downloadsScroll` ref when it unmounts (Layout also holds the filters and loaded pages, so the rows are there at once) and restores it on mount; a `?q=` link starts at the top. The search box is focused with `preventScroll`, or it would undo it.
- **The downloads list by keyboard**: see *Downloads list shortcuts* below.
- Live panels use `refetchInterval` (torrent list 20s) instead of `setInterval`.
- Imperative/on-demand calls stay direct (FolderBrowser `browseVps`/`browseLocal`, `checkVideoFile`, URL builders, `setToken`).

## Downloads list shortcuts

↓/J and ↑/K move, Enter plays or opens, O opens the folder, F2 renames, R
retries (or resumes a paused one), S stops, Delete deletes after asking, `/`
goes to the search box, Esc leaves it (or the list), `?` lists them.
`hooks/useListKeys.ts` owns the highlight and the one key listener;
`utils/listKeys.ts` holds the decisions (pure, tested) and `SHORTCUTS`, which
`components/ShortcutsHelp.tsx` shows - a new key is added in both `KEYS` and there.

- **One path with the buttons.** `offeredActions()` (`utils/downloadActions.ts`)
  says what a row offers; `DownloadItem` draws its buttons from it and its
  `act(action)` calls the same handlers. Where there is no button, `whyNot()`
  gives the reason and one short toast says it. A new row action goes there, not
  into a second condition.
- **The highlight is the real focus**: rows are `role="listitem"` with a roving
  `tabIndex`, the active one `aria-current`. It shows only once a key is used
  (`pointerdown` or focus elsewhere ends it), and without it no action key does
  anything. The page still focuses the search box on load: Down goes into the
  list, Esc just leaves. The keyboard enters at the row last used if it is on
  screen (`downloadsRow` in Layout, so also after another page), else the first
  one on screen.
- **It follows the download, not the position**; if that one goes, the next row,
  and in a new search/filter/sort the first.
- **Any open layer blocks every key**, whoever opened it: `overlayOpen()` looks
  for `role="dialog|alertdialog|menu|listbox"` or `data-blocks-keys`. So **every
  modal needs its role** - a test fails for a `fixed inset-0` component without
  one. The listener is capturing, so it asks before the dialog's own Escape has
  taken it off the page. When a dialog closes and the focus falls to the body,
  the row takes it back (MutationObserver on the body's children).
- Keys are told by `e.key` (`/` and `?` may need Shift or AltGr), letters by
  position only on layouts without Latin ones. Ctrl/Cmd/Alt, Shift+letter, IME
  composition and typing are left alone; key repeat only moves. Enter on a
  focused button or link stays that button's.
- Scrolling keeps a row below the header (`data-page-header`) and above the
  floating buttons it would lie under (`data-floating-button`, measured).
- While keys are in use (`lib/inputMode.ts`) a row sliding under a resting mouse
  doesn't open its thumbnail preview; in an open preview only ←/→ step through.
- The hints (in the empty search box, and the keyboard button beside the sort
  selects) are `sm:` and `pointer-fine:` only - nothing on phones or tablets.

## PWA

The frontend is an installable PWA. `frontend/vite.config.ts` holds a small build-time plugin (`serviceWorker()`) that emits `dist/sw.js` with the real content-hashed precache list and a cache name derived from it. Strategies: `/api`, `/socket.io` and `/metrics` are never cached (auth, live progress, range-request video); navigations are network-first with the cached shell as offline fallback; `/assets/*` is cache-first (immutable); everything else same-origin is stale-while-revalidate.

Registration lives in `frontend/src/lib/pwa.ts` (skipped in dev). A waiting worker fires `downlee:update-ready`; `Layout` shows a Reload pill rather than auto-refreshing. Manifest + icons are in `frontend/public/` (regenerate icons from `logo.png`). Flask sets the cache headers and the `.webmanifest` MIME type in `WebApp.setup_routes`.

## Rename Rules

User-defined regexes rewrite a download's filename **before the transfer starts**, so files are written under their final name from the first byte — nothing is renamed mid-flight and no partial file is orphaned under an old name. `backend/rename.py` owns the engine; `rename_rules` table holds the rules (pattern, replacement, enabled, position, optional `source`, `stop_on_match`).

- **Rules match the stem only.** The extension is split off and reattached, so the natural `(?<=\w)[._](?=\w)` "dots to spaces" rule can't turn `Movie.mkv` into `Movie mkv`.
- **An extension is `file_extension()`, not `Path.suffix`:** a dot followed by 1-5 letters/digits at the end. `Path.suffix` takes everything after the last dot, so a seedbox folder named `www.UIndex.org  -  Title 2025` would hide all but `www.UIndex` from the rules and get its tail re-attached as an "extension".
- `rename_for_download(name, source)` is the handler entry point: never raises, and **always sanitizes** — the input is a Telegram attachment name, a remote SFTP basename or a yt-dlp title, all attacker-influenced and all joined onto a directory.
- Applied at three points, each before any byte is written: `telegram_handler._handle_new_file` (before `open(path)`), `vps_handler.start_download` (threaded through `_local_destination(local_name=...)`, which renames the *top-level* item so a directory pull becomes `Show S01/ep01.mkv`), and `ytdlp_handler.start_download` (before the `-o` template, so yt-dlp's own `.part` already carries the final name).
- Compiled rules are cached against `get_rename_rules_token()`; edits call `invalidate_rules_cache()`. Patterns are validated on save (regex + replacement backrefs) and run under a 2s timeout, since a user regex can backtrack catastrophically.
- `apply_to_existing(dry_run)` replays the chain over **completed downloads only**, so it can never race a running transfer. Collisions resolve via `unique_name()` (" (2)") rather than aborting the batch.

Routes in `web_app/routes/rename_rules.py`; UI in `frontend/src/components/RenameRulesSettings.tsx` (Settings → Renaming), which previews rules against real filenames from the library and requires a dry run before it will touch anything.

## Renaming a download

`backend/download_rename.py`: the pencil on a finished row (`RenameDownloadModal`,
`rename_download()`) and the file explorer's rename (`rename_path()`), over
one engine so the two can't drift.

- **A record is located, not stored as a path**, so following a rename means
  finding every finished record whose located path (first existing
  `candidate_file_paths()`, literal or with symlinks resolved - never the bare
  filename) is at or below the renamed one, and setting the fields that
  locate the new path: `file`, `subfolder`, and **`dest_base` as the pin**
  when the settings no longer lead there (a renamed destination or parent
  folder, or a same-named file in a folder looked in first). `dest_base` wins
  for every source, not only VPS (`find_file()` takes it too). Each result
  is checked to resolve before anything is touched. `url` never changes.
- **Order**: refusals -> disk -> one transaction (`db.apply_rename()`:
  records + `theme_downloads.movie_dir`) -> `download:renamed`. A failure on
  disk or in the database renames everything back; if even that fails, the
  error names what was left where. Nothing is ever overwritten (`_taken()`
  tells a case-only rename on a case-insensitive disk from another file).
- **From the list**: the stem is edited, the extension fixed; `clean_name()`
  refuses separators, control characters, empty and too long names and drops
  what a Windows share refuses. Sidecars named after the video go along (a
  whitelist of types beside a loose file, everything in its own folder; not a
  longer-named neighbour's, none when two videos share the stem). A movie
  folder is renamed with its film only if it is the film's alone - no other
  video at any depth, no other download's file, not a configured
  destination; otherwise just the file. A VPS folder pull renames its top
  folder (refused when that is a destination folder).
- **From the explorer**: exactly the path asked for, no sidecars, extension
  free. A folder that is, or contains, a configured destination may be
  renamed: its finished downloads are pinned, **the settings keep the old
  path** (the next download recreates it) and `warnings` says so in a toast.
  A file no download points at is renamed as before (`fs.rename`).
- **Unfinished downloads refuse** (409): not `done` can't be renamed from the
  list, and nothing in either entrance may rename a path holding an
  unfinished download's bytes (yt-dlp's `.part` names included) - a resume
  finds them by name. A failed/stopped one with no bytes doesn't block, nor
  does one whose file a finished download has since fetched.
- **The movie-folder worker is held** (`mf.hold(paths)`): no theme/organise
  job starts there during the rename, running ones get `HOLD_WAIT` (5s) and
  then the rename answers "try again"; waiting theme jobs are moved to the
  new folder. `_folder_lock` covers the daily job, which organises off the
  worker.
- **VR**: a projection guessed from the filename is pinned to
  `vr_projection` when the new name has no tags; a lens profile (MKX200...)
  can't be, so `note` says so.
- **Still counted as pulled**: `pulled_copies()` finds files pulled one by one
  wherever they are now (a whole-torrent pull and `fully_on_disk()` count
  them), and `pulled_folder()` maps a torrent's files onto its renamed folder.
- Cost: `get_download_locations()` reads only the locating columns; 5000
  records take ~0.05s for a file, ~1s for a library folder.
- Explorer *moves*, deletes and copies don't update records.

## File Explorer

A real file manager over the home server's own disks, at `/files` (`ExplorerPage`).
Everything is read **live from disk on every request** - there is no index, no DB
table and no cache, so a file dropped in over SMB shows up on the next listing and
a pulled USB drive disappears from the sidebar.

- `backend/files.py` is the whole filesystem layer: mounts, listings, mutations,
  search, sizes, thumbnails. `web_app/routes/files.py` is transport only - parse,
  dispatch, map `FsError` to a status code.
- **Roots** are grouped for the sidebar. `drive`: every real mount from
  `/proc/mounts` (minus pseudo filesystems, snap loop mounts and OS partitions),
  each with live `shutil.disk_usage` drawn as a capacity bar. `folder`: Home and
  `DOWNLOAD_DIR`. `configured`: the destinations the rest of DownLee writes to -
  per-source mapping folders, VPS watched-folder destinations, a torrent client's
  `local_dir` - assembled in the route (`_configured_roots()`), which has the DB
  at hand, so `files.py` stays pure filesystem. Folders that no longer exist are
  dropped, duplicates merge and list what points at them ("youtube.com, vimeo.com").
  Destinations of `is_secured` sources/watched folders are omitted unless
  `?include_hidden=true` (the page passes the Layout's `showSecured`), and a
  folder that a plain source also points at still shows but drops the secured
  name from its note. The sidebar marks two things, not one: the root you are
  *at* (exact path, bright accent) and the root you are *inside* (longest path
  prefix, dim accent), resolved per group - so a folder deep on a disk lights up
  both its drive and the DownLee folder pointing there. Exact matches win the
  prefix contest first, otherwise standing on a mount point would highlight `/`.
- **Reads go anywhere** the service account can reach. **Writes** go through
  `guard_write()`: anything on a mount other than `/` is fair game (that is where
  a media library lives), while `PROTECTED_ROOTS` on the root filesystem
  (`/usr`, `/etc`, `/boot`, ...) is refused. `guard_target()` additionally refuses
  to unlink or rename a mount point itself. `EXPLORER_READONLY=1` refuses every
  write outright.
- **Delete is a trash move by default**, into `<mount>/.downlee-trash` - per mount,
  so it stays a rename instead of copying 50 GB across drives, and stays
  recoverable. Root-filesystem deletes park in `BASE_DIR/.trash`. `permanent: true`
  unlinks for real. A permanent folder delete **keeps going past failures** (`_remove_tree()`):
  plain `rmtree` stopped at the first folder Plex or a torrent client owns and left half a
  folder behind with one opaque error, so instead everything removable goes and the
  result comes back `partial` with the count left and the blocking folders named
  (parents' ENOTEMPTY is a consequence and isn't reported). A delete hands over
  to a **progress ring** at once (see the progress dock below): the selection is
  cleared, so the bar is free again, and several deletes can run side by side - a
  path already being deleted is filtered out of a second one rather than sent
  twice. A delete has no progress of its own, so its ring spins; clicking it
  expands a card naming what goes, how (trash / permanent / the VPS) and for how
  long it has run. The bar carries both deletes -
  Trash and a solid red Delete (permanent; "Delete on VPS" for a VPS selection,
  which has no trash). The trash path is reported by `/api/files/list` (only once it
  exists) and linked in the sidebar.
- **Copy/move are background jobs** (`backend/file_transfers.py`). A local
  `transfer` starts a `TransferJob` on its own daemon thread and the route waits
  `TRANSFER_INLINE_WAIT` (1s) - a small paste still answers finished in one round
  trip (`{results, errors, job, running: false}`); a big one answers
  `running: true` and carries on. The job first walks the sources to plan
  bytes/files (`status: 'preparing'`), then copies every file through
  `job.copy_file` (4 MB chunks: byte counter, current file, cancel check), passed
  to `shutil.copytree`/`shutil.move` as `copy_function`. A same-disk move is a
  rename and plans zero bytes, so its progress goes by items. Cancel raises
  `TransferCancelled` (not an `OSError`, so copytree doesn't swallow it) and the
  partial target - always a fresh `unique_name` - is removed; the source is
  untouched. End states: `done` / `partial` / `failed` / `cancelled`.
  - **Per-file states.** `transfer_plan()` (in `files.py`) returns every file
    to copy in sorted walk order, with `rel` = where it lands under the
    destination; a same-disk move is one `rename` row for the whole item, and
    symlinks inside a folder aren't listed (copytree recreates them, never
    through `copy_function`). Each file goes `pending` -> `copying` -> `done` /
    `failed` (a per-file OSError, which copytree records and moves past);
    `transfer()` calls `job.end_item()` after each item, which marks an item
    that failed up front `skipped` (with its reason) and a cancelled item's
    files `cancelled` - its partial target is deleted, copied files included.
    Anything never reached ends `skipped`. States are kept for
    `MAX_TRACKED_FILES` (20k); past that the counters still count, and the
    listing says `truncated`.
  - **Per-file pause / resume.** A paused file is *set aside*, never blocking
    the rest: `copy_file` sees it in `_paused` (before its turn, or between
    chunks mid-copy), keeps the bytes written, records it in `_deferred`, and
    returns as if done so copytree moves on. After `transfer()` returns, the
    job's **second pass** (`_drain()`) copies resumed files from their kept
    size (`ab` + seek), and while every file left is paused the job sits in
    status **`paused`** (still active: polled, cancellable, in the bar) on a
    condition that `set_paused()`/`cancel()` notify. Cancel discards the
    set-aside partials; items already complete stay. **Cross-disk moves with a
    job are copy-then-`release_source()`**, not `shutil.move`: shutil.move
    rmtrees the source right after copying, which would delete a file paused
    before it was copied. The source goes once all its files are in, and is
    kept if any failed (shutil.move's own rule). Same-disk moves are renames
    and have nothing to pause.
  - The listing is **its own route**, polled (1.5s)
    only for the job the modal is showing - a 20k-file plan has no business on
    the 1s list poll.
  - **Jobs are the server's, not the tab's**, kept in memory (a restart kills
    the copying thread anyway). `GET /api/files/transfers` is the source of
    truth, so a reload, another tab or another device sees the same jobs and
    progress. Finished jobs are listed for 10 minutes. `acknowledged` records
    that some page showed the outcome: the explorer acks when it toasts a
    finish, gets a finished job back inline, or opens the details modal - so a
    copy that ended while no tab was watching still shows up on the next load.
  - UI: `useFileTransfers()` polls every 1s while a job runs. Running jobs and
    unacknowledged finished ones are **rings in the progress dock**
    (`components/explorer/ProgressDock.tsx`): fixed at the bottom right, in a
    row that grows leftwards from the app's + button (`flex-row-reverse`,
    wrapping upwards on a narrow screen) - one ring per job and per delete,
    filled to the job's %, with the % (or a pause / check / warning icon) in
    the middle and a copy / move / trash badge. Clicking a job's ring opens
    `TransfersModal` on **that job's tab** (`initialId`) - **one tab per job**
    when there are several (status icon + %, else defaulting to the first
    running one), and for the selected job: bytes
    done/total, files, speed, time left, the file being written with its own
    bar, per-item errors, Cancel / dismiss, a link to the destination, and the
    **file list** - every planned file with its state (copying first, then
    failed, to copy, copied; `sortTransferFiles()`), state chips with counts,
    a filter box past 8 files, and at most 300 rows rendered. While the job
    runs each row has ⏸ (pending/copying) or ▶ (paused) - `canPauseFile` /
    `canResumeFile` - and the chip row offers Pause n / Resume n over what the
    chips + filter show. The answer is the fresh listing, written straight into
    the query cache. A job seen running that finishes is toasted and
    the listing refreshed; the toast is clickable (`ToastData.onClick`) and
    opens the same modal.
- **The clipboard is shared by the browser's tabs** (`lib/fileClipboard.ts`): copy
  or cut in one, paste in another. It is `{paths, move}` in `localStorage`
  (`downlee:file-clipboard`); the `storage` event updates the other tabs' bars. It
  survives a reload and leaving the page, and goes with ✕, a pasted cut, or
  signing out (`clearToken()`). A finished move clears it only if it is still what
  was moved (`clearFileClipboardIf()`): another tab may have copied something
  meanwhile. If it can't be stored it still works within its tab.
- **Closing or reloading the tab asks first while something is in progress**
  (`components/LeaveGuard.tsx`, on every page): an unfinished copy/move (a paused
  one too) or any mutation in flight - an upload, a delete, a `.torrent`. Local
  downloads don't count; they run on the server for hours. The dialog's text is
  the browser's, which also shows it only once the page has been clicked or typed
  in. Signed out it never asks. A same-tab link to a file needs the `download`
  attribute, or the click counts as leaving.
- **Bounded work**: recursive search and folder sizes both stop on a wall-clock
  deadline as well as a result cap, because "search from the root of a 20 TB array"
  is a reasonable thing to ask a web request to do exactly once.
- **Thumbnails** (`/api/files/thumb`) are cached under `SCREENSHOTS_DIR/.explorer`,
  **named after the file's content, not its path**: `sha1(THUMB_VERSION, size,
  first 64 KB, last 64 KB)` (`_thumb_key()`). A rename, a move to another folder
  or disk, or a copy keeps the name, so the preview follows the file instead of
  being regenerated at the new path and orphaned at the old one (an 8K sheet is
  seconds of ffmpeg); replacing a file changes its bytes and invalidates it, and
  a `THUMB_VERSION` bump orphans every entry at once. The 128 KB read is
  memoised in memory by `(version, dev, inode, mtime, size)` - capped at 50k -
  so the grid's 5s polls don't re-read disks and a same-disk rename doesn't
  even re-read. An unreadable file gets no key and no preview.
  That name is a one-way hash, so each `<sha1>.jpg` gets a `<sha1>.json`
  sidecar naming its source, version and layout - without it nothing could ever
  tell a live entry from a dead one. When a file is seen at a path its sidecar
  doesn't name, the sidecar is re-pointed (`_adopt()`, checked once per
  `(name, path)` per process). `prune_thumb_cache()`, run by
  `POST /api/jobs/sync-thumbnails` (`explorer_pruned`/`explorer_kept`/
  `explorer_freed`/`explorer_migrated` in its stats), keeps an entry whose file
  is still at its sidecar's path; one whose file is gone from there - moved or
  deleted, indistinguishable from the cache - is stamped `missing_since` and
  kept for `MISSING_GRACE_SECONDS` (30 days) so a moved file can be seen at its
  new home and adopted, then deleted. Seeing the file again (or finding it
  back at its path) clears the stamp. Also dropped: entries with no sidecar or
  a retired version, sidecars with no thumbnail and any `.tmp` a killed ffmpeg
  left behind. **v2 entries were path-keyed** (`LEGACY_THUMB_VERSION`,
  `_legacy_key()`): one is renamed to its content name, not regenerated - on
  the next view of its file (`_migrate_legacy()`) or by the cleanup, which
  counts it as `migrated` (and drops it if a copy of the file already has a v3
  entry).
  They are only requested in **grid** view - a 500-file list would otherwise
  start 500 ffmpeg runs.
  - **An image is one scaled frame (Pillow); a video is a 2x2 contact sheet.**
    A fixed "5 seconds in" lands on a fade-in, a studio card or plain black on
    most films; four frames at 20/40/60/80% of the runtime say what a clip
    actually is. The four frames are tiled into one JPEG, so it is one cache
    entry - and one HTTP request instead of four (without Pillow, one ffmpeg
    `xstack`s four inputs instead). No duration (a stream, a broken
    container) falls back to a single frame repeated across the sheet, so a
    video preview is always the same shape and the client needs no negotiation.
  - **Two passes for video: one frame first, the sheet when idle.** An 8K
    10-bit HEVC keyframe costs ~2s of CPU on this box however many threads it
    gets, so the first preview is a single keyframe (at 40%) tiled into the
    sheet's shape (sidecar `stage: 'quick'`) and a folder fills in ~4x sooner.
    A `thumb-upgrade` daemon thread replaces quick entries in place with the
    four-frame sheet, one at a time, only when the pool has nothing in flight,
    the CPU was >50% idle over the last 3s tick (iowait counts as busy), and the
    folder was polled via `/thumb/status` in the last 30s - the grid polls every
    5s while the tab is visible, so leaving the folder stops its upgrades. The
    grid bumps a per-path revision when a state turns `ready`, reloading that
    cell. A sheet that fails leaves the quick frame and marks it final.
  - **Every grab decodes exactly one keyframe on one thread**
    (`-threads 1 -skip_frame nokey -noaccurate_seek`). Accurate seeking used
    to decode from the previous keyframe to the mark - on VR files with 10s
    GOPs, up to 600 8K frames per point - and never finished inside the 60s
    timeout. Sheet frames are grabbed by four ffmpegs in parallel and tiled
    with Pillow (7.4s vs 14.7s for one four-input process). ffmpeg runs at
    `nice 19` and `ionice -c2 -n7` (not the idle class, which made a cold
    frame 6.8s instead of 3.0s).
  - **A thumb request never holds a connection for long.** `thumbnail(wait=4)`
    returns `PENDING` and the route answers 503 + `Retry-After`; the `<img>`
    retries with backoff. Holding the browser's ~6 per-origin slots on minutes
    of ffmpeg starved every other request in the tab - video playback and
    `/api/files/list` sat pending. Failures are remembered for 10 minutes, and
    files modified in the last 60s (still downloading) are skipped, not failed.
  - **Generated on a bounded pool** (`THUMB_WORKERS`, default cores-1) with an
    in-flight map keyed by cache name, so two viewers opening one folder do the
    work once instead of running two ffmpegs onto the same output path. Output
    goes to a `.tmp` and is `os.replace`d into place: a reader sees a whole
    thumbnail or none, never the half that a concurrent request used to get.
  - **`POST /api/files/thumb/warm`** (`{paths}`, capped at 300, `vps:` entries
    skipped) is what makes the pool pay off. The browser runs ~6 requests per
    origin, so a grid of 100 videos would trickle in six at a time however idle
    the machine is; the grid hands its first ~60 entries over in one call and
    the `<img>` requests that follow mostly hit a finished file. Only the first
    screens, because the pool is FIFO - warming a whole 400-file folder would
    queue everything the user is looking at behind everything they are not,
    and past that `loading="lazy"` already requests in scroll order.
  - Frontend: `.thumb-sheet` in `index.css`. The sheet is an `<img>` (so
    `loading="lazy"` and the onError fallback to a kind icon still work) sized
    to twice the cell and cropped with `object-fit: cover`, panned by a
    `transform` - a 2x2 sheet has the same aspect ratio as one tile, so a
    quadrant is exactly the centre crop a single-frame thumbnail used to be,
    portrait clips included. Hover runs a `steps(1)` keyframe animation through
    all four: a scrub preview with no JS and no second request, off under
    `prefers-reduced-motion` and on coarse pointers.
  - **A cell never shows a broken image, and never stays stuck on its icon.**
    The kind icon holds the cell until the `<img>` fires `load` (the img is
    `invisible` until then): between retries an `<img>` sits in its error
    state, which browsers draw as a broken image. The grid also waits for a
    media token before rendering any preview (`useMediaTokenReady()`, which
    calls `ensureMediaToken()`), since the URL is built at render and a first
    visit used to send every request with an empty `token=` and 401. And a
    cell that used up its retries (`THUMB_RETRIES`) is brought back when the
    status poll reports its preview `ready`/`quick` - read per cell from the
    latest poll, not only from a state *change*, because a preview that was
    already done by the first poll never changes again and the poll stops
    (that cell used to stay an icon until a page reload). Bounded by
    `THUMB_RESCUES` (2) so a preview the browser can never load doesn't cycle.
- **Streaming/download by path** reuse `helpers.range_response()` (shared with the
  per-download video route) and sit behind `@media_token_required`, so no API token
  ever lands in a URL.
- Frontend: `hooks/useFiles.ts` (React Query, `staleTime: 0` - a disk is always
  stale; every mutation invalidates the whole `['files']` tree), `api/files.ts`
  transport, and `components/explorer/*`. `ExplorerSidebar` renders bare content;
  the page supplies the chrome - a pinned 64-wide column at `lg`, a hamburger
  drawer below it (kept mounted so it slides, `inert` while closed), since stacked
  above the list it ate the top of every folder on a phone. Below `sm` the toolbar's
  seven action buttons collapse the same way, into one overflow menu (reusing
  `FileContextMenu`, whose items gained an `active` flag for the toggles) that also
  carries sorting - the list header can only sort by name at that width. The page is
  pinned to the viewport below the header (`h-[calc(100dvh-...)]`, flex column), so the
  document never scrolls: only the listing box does, with the list's column header
  pinned above its rows, and the lg sidebar scrolls on its own if it overflows. The
  selection/clipboard bar floats over the bottom of the listing rather than taking
  a row; the list pads its end by the bar's measured height (`--bar-h`, a
  ResizeObserver - it wraps to two lines on a phone) so the last row stays reachable.
  Both animate (200ms, off under `prefers-reduced-motion`): the bar is kept mounted
  (`inert` while hidden) and shows a snapshot of its last content while fading out,
  the padding transitions with it, and a list scrolled to the bottom is held there
  while the padding grows so the last rows ride up above the bar. The current directory lives in the URL
  (`/files?path=...`), so browser back/forward is the explorer's history.
  **Going back keeps the scroll**: `ExplorerPage` remembers each folder's `scrollTop`
  by path (in memory, for as long as the page is open; not while filtered or searching)
  and restores it in a layout effect once that folder's listing is in - browser
  back/forward, Up, Backspace and breadcrumbs alike. Opening a folder from the list
  forgets its entry, so that always starts at the top.
  **A plain click always opens; ctrl/⌘-click selects** (shift-click for a range),
  even with something already selected - a selection left by a right-click, a
  rename or a `?select=` link used to put the list in "selection mode", so the
  next click on a folder ticked it instead of going in. On touch, **press-and-hold
  selects** (`useRowPress` in `FileList.tsx`, 450 ms, cancelled by any real pointer
  movement, and it swallows the `click` that follows the hold), and only a
  selection *started by a hold* makes further taps tick items off
  (`holdModeRef`, cleared once the selection is empty) - a phone has no ctrl key.
  Rows and grid cells highlight on hover (a cyan edge / border) and use a pointer
  cursor, since a click opens them. Everything else is desktop
  standard: right-click menu, F2 rename, Delete to trash (Shift+Delete permanent),
  Ctrl+A/C/X/V, Enter to open, Backspace for up, drag-and-drop upload. On coarse
  pointers the native contextmenu is suppressed (the hold is the select gesture)
  and the row's ⋮ button opens the menu instead.

## Video player (flat + VR + subtitles)

`components/VideoPlayer.tsx` is the one player everything uses - the downloads
list (`VideoPlayerModal`), the transfer-files modal and the explorer preview
(`FilePreviewModal` hands a video to `VideoPlayerModal`).
**One hidden `<video>` element carries the stream, the subtitle `<track>`s and
the position; the three.js renderer (`VRVideoPlayer`) draws it for every
projection, flat included**, as a `VideoTexture` - so every file opens in the
same player with the same overlay controls, and a projection switch never
reloads or rewinds. The browser's native controls are never shown.

- **Full bleed.** `VideoPlayerModal` is `fixed`, `100dvh`, black, no card: the
  picture reaches every edge and everything else is over it, inside the
  safe-area insets. It is a dialog - focus moves in on open, Tab stays in
  (`trapTab`), and focus goes back on close. An iPhone has no element
  fullscreen; there the button is simply absent and the page is already full.
- **Renderer and controls are separate.** `VRVideoPlayer` draws the picture and
  owns the gestures on it and the headset session (`onTap`, `onXr`);
  `components/player/PlayerControls.tsx` is every button, reading the element
  through `useVideoState`. `timeupdate` therefore re-renders the controls only.
- **Everything is on screen at 360px; there is no "more" menu.** Same elements
  at every width, reordered by CSS: on a phone, time + mute + volume above the
  seek bar and the buttons below it; from `sm` one row. The phone's bottom row at
  its fullest is 4 x 44 + 3 x 48 = 320px of the 336 available - **a new button
  there needs a new place**. Info, speed, subtitles and view are icon buttons;
  the last three carry the current choice as a **badge** under the icon
  (`projectionBadge()`: "Flat", "180 SBS", "Fisheye"; `subtitleBadge()`: "Off",
  "EN"; "1.5×") in a fixed 48px button, so a longer choice never moves the
  others. The full name is the `aria-label`/tooltip; "auto" (the detected
  projection) is marked in the menu only. Each opens `PlayerMenu`: a bottom
  sheet below `sm`, a popover over its button above. iOS ignores `volume`
  writes, so `canSetVolume()` drops the slider there; mute stays.
- **When the controls show** (`useIdleControls`): always while paused, a menu or
  the details are open, the bar is dragged, or a mouse rests on them; otherwise
  3 s after the last mouse move, key or focus. "Rests" means it moved there:
  `pointerenter`/`leave` also fire when the bar appears or hides under a still
  mouse, and acting on those kept the controls up forever. Hidden controls let taps
  through but stay focusable, so Tab brings them back; the bars' gradient padding
  always lets them through. The big centre play button (with
  ±5 s) is for coarse pointers, and for everyone while paused.
- **Flat is a fitted plane, not a sphere.** `fitFlatPlane()` (`utils/vr.ts`)
  sizes a unit plane `FLAT_DISTANCE` in front of the camera to the video's
  aspect ratio within the view (`object-fit: contain` in world units),
  refitted on resize and on `loadedmetadata`. OrbitControls are reset to the
  straight-ahead pose and disabled while flat - a sphere may have left the
  camera turned, and dragging a flat picture around makes no sense.
- **Keys** (`VideoPlayer`): space/K play, ←/→ ±5s, M mute, F fullscreen; left
  alone in form fields, with Ctrl/Cmd/Alt, and Space on a focused button (a mouse
  click never leaves the focus on one). The seek bar is a `role="slider"` with
  Home/End/PageUp/PageDown/↑/↓. **In a video the arrows are the player's**: the
  explorer pages to the previous/next file on ←/→ only for non-video files; a
  video has chevrons at the sides. **Escape** closes, in order: the open menu or
  details panel, fullscreen, the player.
- **Seek bar** (`SeekBar.tsx`): a 44px strip; a drag seeks once, on release, and
  hover or drag shows a bubble with the time and the nearest picture, clamped to
  the bar. A picture further than one interval away is not shown - the right one
  isn't made yet. Stereo files show the left eye by cropping in CSS.
- **Gestures on the picture** (`utils/playerGestures.ts` holds the decisions,
  pure and tested; the renderer only wires pointer events to them):
  - *Single tap* (touch/pen) shows or hides the controls, once `DOUBLE_TAP_MS`
    (280) has passed without a second tap - so a double tap never flickers them,
    and the second tap can't land on a button the first one revealed. A mouse
    click does nothing; moving it shows them.
  - *Double tap* - left third seeks back 5 s, right third forward 5 s, the
    middle toggles playback. `TapDetector` reads taps from raw pointer
    down/up (any pointer type), since `dblclick` is unreliable on touch
    screens; a drag, a long press or a second finger is never a tap.
  - *Vertical swipe on the right third* sets the volume - **switched off**
    (`VOLUME_SWIPE = false` in `VRVideoPlayer.tsx`; the code is intact, and its
    tests run again with `it.skipIf` once it is flipped back): half the picture's
    height sweeps the full range, and raising it unmutes. The swipe is taken
    from OrbitControls by setting `controls.enabled = false` for the rest of
    that touch (it checks `enabled` on move, not on up, so it still cleans
    up its pointer capture), re-enabled on the pointer's up unless flat. A
    horizontal drag there still rotates the sphere; the direction is settled
    once by the first 10 px of movement.
  - *Wheel or two-finger pinch zooms a VR video* by changing the camera's
    `fov` (30..110°; the camera sits at the sphere's centre, so OrbitControls'
    dolly - moving it - would be wrong, and `enableZoom` stays off). The
    wheel listener is native and non-passive (React's is passive) so the
    page doesn't scroll under the player. A flat plane resets the fov to
    `FOV` and ignores both.
  - Each gesture flashes a label in its zone (`role="status"`: "+5 s",
    "Volume 60%", "Zoom 1.5×") that fades on its own (`hud-fade` in
    `index.css`). The picture is `touch-none` so the browser never scrolls
    or double-tap-zooms instead.

- **Projection** (`utils/vr.ts`): `flat`, or `180|360|fisheye` × `mono|sbs|tb`.
  `detectProjection(name, aspect)` guesses from the filename tags VR files
  carry (`_180`, `_LR`/`_SBS`/`_3DH`, `_TB`/`_OU`, `_360`, `VR`, and the
  fisheye lens tags); the aspect ratio only settles the layout once the name
  says VR at all - a square untagged clip is not a 180° film. **A lens tag
  makes it `fisheye-*`** (stereo settled as for 180°: SBS/TB tags, else the
  aspect, else side by side), and names the field of view the frame is drawn
  with (`detectLens()` / `fisheyeFov()`, the same table as `backend/vr.py`
  `LENSES`): MKX200 → 200°, MKX220/VRCA220 → 220°, RF52/FISHEYE190 → 190°,
  plain FISHEYE → 180°; a fisheye picked by hand on an untagged name is 180°
  (`FISHEYE_FOV`). A manual pick is remembered per
  filename in `localStorage` (`rememberProjection`), cleared by picking the
  detected one again. The view menu marks the guess "auto".
- **The sphere** (`VRVideoPlayer.tsx`): an inverted `SphereGeometry` with
  `phiStart = 3π/2 - phiLength/2` so the middle of the frame is straight ahead
  (-Z, where a headset looks at session start); 180° is half a sphere. Stereo
  is two meshes with the UVs halved onto each eye's part of the frame (left
  eye = left half / top half), on three's WebXR layers (left 1, right 2); the
  desktop camera also takes layer 1 so it shows the left eye. Mono sits on
  layer 0.
- **Fisheye** (`fisheyeGeometry()`): each eye's square of the frame is a
  circular *equidistant* fisheye image. The mesh is a spherical cap of the
  lens's fov around -Z (a `SphereGeometry` theta cap rotated from +Y, inverted
  like the sphere), and each vertex's UV comes from its direction
  (`fisheyeUv()`, pure and tested): the angle θ off the axis lands at radius
  θ / (fov/2) × 0.5 from the image centre, at the direction's azimuth. UVs
  follow positions, so there is no seam; a 200°/220° lens is a cap past the
  hemisphere. Stereo halving and the layers are the sphere's (`halveUv()`).
  The fov arrives as the `fisheyeFov` prop (`VideoPlayer` passes
  `fisheyeFov(name)`).
- **The three.js renderer is a lazy chunk** (~0.5 MB) that the list and the
  login page never load. Fetching it at the moment VR is switched on is what
  the "Loading VR player" screen was, so `lib/vrPreload.ts` fetches it early
  instead: on `requestIdleCallback` after sign-in (`App`) and when any
  `VideoPlayer` mounts. The `Suspense` fallback is still there for a cold
  cache on a slow link.
- **Fullscreen** is the whole player's (`wrapRef` in `VideoPlayer`), controls,
  menus and details included.
- **WebXR**: `renderer.xr.enabled`, `setAnimationLoop` (not rAF), a headset
  button shown only when `navigator.xr.isSessionSupported('immersive-vr')`
  resolves true. Drag (OrbitControls) outside a session, head tracking inside.
- **Looking around by moving the phone** (`utils/gyro.ts`, pure quaternion maths;
  wired in `VRVideoPlayer`, reported through `onGyro` like `onXr`). **On by itself
  on a touch device** for every VR projection, in the page as in fullscreen; the
  button in the **top** bar (the phone's bottom row is full) switches it off,
  remembered per browser (`downlee:gyro`). Elsewhere it starts off.
  - **The sensor only runs while a VR video plays** (`sensorWanted`; battery):
    not for a flat one, not on pause, not in a headset session. On pause the view
    stays and can be dragged. A restarted sensor has a new compass direction, so
    `resumeAnchor()` keeps the view's.
  - The view is `base` x the device's rotation. `base` is taken at the first
    reading, so the picture stays where it is however the phone is held; a drag
    changes `base`. OrbitControls is off from that reading on, and gets the view
    back through the camera's position, which levels the horizon - so off and on
    again re-centres.
  - Browsers give the sensor **only over HTTPS** (or localhost): over plain HTTP
    there is no button. Android/desktop show it once a real reading arrives; iOS
    can't be probed, so there it shows on any touch device and needs a tap for
    permission.
- **Details (i)**: a button in the bar (shown when the player has a `subtitles`
  source - a download id or an explorer path, the same thing the details are
  probed from) opens `VideoInfoPanel`: the summary line ("4K · HEVC 10-bit
  HDR10 · 2:04:11 · 23.4 GB"), the file and container, every video/audio/
  subtitle stream (attachments - MKV fonts - are counted, not listed) and the
  chapters. Fetched only when opened (`useMediaInfo`, 10 min stale),
  formatting in `utils/mediaInfo.ts`. It is drawn **inside the player's box**
  (`absolute inset-0` in the `relative` wrapper), not as a second modal, so it
  works in fullscreen and the video keeps playing underneath. Escape is caught
  on `window` in the capture phase and stopped there, so it closes the panel
  and not the surrounding `VideoPlayerModal`; a new file closes it.
- **Subtitles**: the backend lists tracks - sidecars next to the file whose
  name starts with its stem (`Movie.en.srt`, `Movie.de.forced.ass`) plus the
  container's text tracks via ffprobe (bitmap PGS/DVD are left out) - and
  serves any of them as **WebVTT**, the only format a `<track>` takes:
  `.srt` converted in pure Python (`srt_to_vtt`), `.ass`/`.ssa` and embedded
  tracks through ffmpeg, cached under `SCREENSHOTS_DIR/.subs` keyed by the
  file's identity + track (demuxing a 50 GB MKV once is fine, every play is
  not). Track ids are `f:<sidecar name>` / `s:<n>` (n-th subtitle stream,
  bitmap ones counted so `-map 0:s:n` lands); a sidecar id is validated
  against the video's folder and stem before anything is read. The chosen
  track is `hidden` - still firing `cuechange`, not painted onto the `<video>`,
  which nobody sees - and the cue text is drawn on a canvas plane parented to
  the camera, so it stays in front of you however you turn, headset included.
  It shrinks to a portrait phone's narrower view, and in a short one (a phone on its
  side) moves up out of the controls' way while they show. `backend/subtitles.py`
  owns it; `web_app/helpers.subtitle_response()` is shared by both route pairs.

### Seek previews

`backend/seek_previews.py`; `hooks/useSeekPreviews.ts` on the client.

- **Made only while a video is open.** The player starts asking on `loadeddata`
  (so it never delays the first frame, and a file the browser can't play gets
  none) and polls every 2 s while the answer is `working`. That poll is also the
  "still watching" signal: 10 s (`PRESENCE_SECONDS`) without one and the work stops
  after the frame in hand; what was made is kept. No job, download hook or folder
  listing ever makes one.
- **Spacing** is defined there and nowhere else - the API returns `interval` and
  each frame's `at`, and the client uses those: `SEEK_PREVIEW_INTERVAL` (300 s),
  tightened for a shorter video to give `SEEK_PREVIEW_MIN_COUNT` (10) pictures, never
  below `SEEK_PREVIEW_MIN_INTERVAL` (10 s). 50 minutes and up are plain 5-minute
  steps. Each picture is from the *middle* of its interval.
- **One daemon thread, one ffmpeg at a time**, the explorer thumbnails' single
  keyframe / one thread / nice + ionice technique, nearest the playback position
  first, open videos taking turns. It adds `-copyts`: without it ffmpeg drops the
  keyframe before the mark (negative timestamp) and decodes on to the next, or
  yields nothing after the last one.
- **Cache**: `SCREENSHOTS_DIR/.seek/<content key>-<spacing>/<n>.jpg` + `meta.json`
  (the duration), keyed like the explorer thumbnails, so two viewers (or a renamed
  file) share it. The whole frame is stored, both eyes; the client crops.
  Written to a temp file and renamed. Failures are remembered for 10 minutes (three
  in a row give up on the file); an unknown duration is `none`; a file written to
  in the last minute is `waiting`.
- **Cleanup**: the `sync_thumbnails` job calls `clear()`, which deletes all of them
  under the module's lock, leaving a frame being written alone. They are made again
  on the next open.

## VR headset feed (HereSphere / DeoVR)

Settings → VR headset. HereSphere and DeoVR have a "Web stream" box: given a
URL they fetch JSON describing a library and play the files themselves with
the headset's hardware decoder - what an 8K HEVC file needs and a browser
doesn't have. `backend/vr.py` builds that JSON from the finished downloads;
`web_app/routes/vr.py` serves it.

- **The key is the credential.** The apps can't do a JWT login, so a 16-char
  url-safe key lives in the `vr_feed` setting (`{key, username,
  include_secured, created_at}`) and sits in the URL: `/vr/<key>/heresphere`
  and `/vr/<key>/deovr` (a bare `/vr/<key>` answers in HereSphere's format
  when the request carries its `HereSphere-JSON-Version` header, else
  DeoVR's). Media URLs inside the feed carry a media token
  minted per response as the key's owner (`mint_media_token`, same `typ:
  'media'` claims the browser uses, `MEDIA_TOKEN_HOURS`), so the stream /
  thumb / subtitle routes need no change, a disabled key stops new feeds at
  once, and "sign out everywhere" (token_version) kills every token already
  handed out. A bad key answers 401 with the app's own denied shape
  (`access: -1` / `authorized: '-1'`) so the headset shows a message, not a
  spinner. `GET/POST /api/settings/vr` (`{action: regenerate|disable}` or
  `{include_secured}`); secured sources are out unless the key was made to
  include them. Each URL has a QR button (`QrDialog` in `VrSettings.tsx`),
  drawn in the page by `qrcode.react` - the URL is a credential, so never by an
  online service.
- **Two formats, one library.** Field names are from DeoVR's app doc and
  XBVR's HereSphere implementation (the de-facto reference; the spec isn't
  published), and the tests pin them. HereSphere: `{access, library:[{name,
  list:[urls]}]}` + per video `projection` (perspective / equirectangular /
  equirectangular360 / fisheye), `stereo`, `fov`, `lens` (Linear / MKX200 /
  MKX220 / VRCA220), **`duration` in ms**, `media[].sources[]`,
  `subtitles[{name, language, url}]` (the WebVTT routes), `tags`, every
  `write*` false; the response carries `HereSphere-JSON-Version: 1`. DeoVR:
  `{scenes:[{name, list:[{title, videoLength (s), thumbnailUrl,
  video_url}]}], authorized}` + per video `encodings[0].videoSources`,
  `screenType` (flat / dome / sphere / fisheye / mkx200 / rf52),
  `stereoMode` (sbs / tb / off), `is3d` - and **no subtitle field**. Groups:
  All videos · VR · one per source. Only finished single-file videos still on
  disk (`library_downloads`); folder pulls are left out.
- **Projection is shared with the web player.** `detect_projection` is a
  port of `utils/vr.ts`: a lens tag (MKX200/220, VRCA220, RF52, FISHEYE190,
  FISHEYE) makes it `fisheye-mono|sbs|tb` with the lens's fov, which maps to
  HereSphere `projection: 'fisheye'` + `lens` (MKX200/MKX220/VRCA220, else
  Linear) + `fov`, and DeoVR `screenType` `mkx200`/`rf52`/`fisheye`. A
  fisheye pick on a name with no lens is plain FISHEYE at 180°; an
  equirect pick drops the name's lens (`projection_for`).
  A manual pick in the player is saved to **`downloads.vr_projection`**
  (`GET/PUT /api/downloads/<id>/projection`, optimistic in
  `useSaveDownloadProjection`) and wins over the guess in both the player
  and the feed; an explorer path has no row, so it keeps the browser-only
  memory. Absolute URLs honour `X-Forwarded-Proto/Host`.
- PLAY'A and players without a web library read SMB/DLNA, not this feed.

## Duplicate finder

Settings → **Storage** (tab id `storage`). `backend/duplicates.py` owns it;
one scan at a time on its own daemon thread, scan and results in memory (a
reload or another device sees them, a service restart drops them).

- **Stages**: same size -> same first + last 64 KB -> same BLAKE2b of the
  **whole** content. Only the last makes a group; nothing weaker is reported.
  Biggest files first, so a cancelled scan (which keeps its confirmed groups)
  has found what matters. A file is compared with its listing (size, mtime,
  inode) on open and after hashing, and dropped if it changed.
- **Low priority**: idle I/O class + nice 19 for the scan thread only
  (`ioprio_set` through ctypes), plus a pause of 25% of each read's own
  duration - that part works on disks whose scheduler ignores I/O classes.
- **One copy = one inode.** Hard links are other names of the same copy; a
  copy with a link count above 1 can only be the one that stays, since deleting
  a name frees nothing. Folders are visited once by `(dev, inode)`, which
  covers overlapping choices and bind mounts. FAT/exFAT have no stable inodes
  (`UNSTABLE_INODE_FS`): there only the first mount is walked and the delete
  re-check falls back to the edge hash.
- **Left out**: symlinks, hidden files and folders, trash, `SCREENSHOTS_DIR`,
  OS folders, partial files, paths of downloads that aren't `done`, sources of
  a running explorer copy/move (a move deletes its source at the end), anything
  with an mtime *or ctime* in the last 2 minutes. Network mounts and stacked
  ones (`fuse.*` such as mergerfs, overlay) are refused/skipped: one file shows
  up there under two inodes, and deleting "one" would delete both.
- **Hidden rule**: the nearest configured destination above a file decides
  (`Visibility`), plus the actual files of hidden downloads that landed in a
  shared folder. A locked scan doesn't read them; a locked view of an unlocked
  scan drops those copies, never hints at them, and can't delete them.
- **`delete()` checks, per file, right before it goes**: the path is in this
  scan's results; a copy of the group that isn't being deleted is still as it
  was scanned; the file itself too (stat last); not the same inode; no other
  hard links; not in use. Then `files.delete()`, so its guards, read-only mode
  and the trash apply. Selecting every copy of a group is refused outright. A
  file that changed leaves the results and never counts as the survivor.
- UI: `components/DuplicateFinder.tsx`, selection rules in
  `utils/duplicates.ts`. "Select all but the oldest / newest / those in a
  folder" only ticks boxes, for the groups on screen (30 per page); a new filter
  clears the selection.

## The VPS as an explorer drive

The seedbox shows up in the file explorer's sidebar as a drive alongside the
local disks, browsable in the same UI. `backend/remote_files.py` is the whole
remote half; `files.py` stays pure local filesystem, which is what keeps it
simple.

- **Remote paths carry a `vps:` prefix** (`vps:/home6/user/downloads`), and
  `routes/files.py` dispatches list/search/size/text/delete on it. Everything
  above the transport - the URL, breadcrumb, selection, clipboard, context menu
  - already treats a path as an opaque string, so the frontend needed almost
  nothing. `vps:~` is the sidebar root: "wherever this login lands", which only
  the far end can resolve.
- **Copying VPS -> local is a download, not a copy.** A `transfer` with remote
  sources hands off to `vps_handler.start_download()`, so a paste into a local
  folder gets a real download record with progress, resume and the watchdog
  behind it. Doing it inline would block the request for however long a 50 GB
  folder takes. The UI says "Copy (paste locally to download)" and reports that
  the transfer *started*.
- **Read-mostly by design.** No remote rename/mkdir/upload and no remote-to-remote
  copy (SFTP has no server-side copy); those routes refuse a `vps:` path with a
  reason rather than failing obscurely. Remote delete works and is **always
  permanent** - the local trash is a per-mount rename, which has no equivalent
  on someone else's box, and inventing a hidden trash dir in a seedbox home
  would be worse than saying so. The dialog says "Delete on the VPS".
- **No thumbnails or streaming remotely.** A grid view would pull hundreds of
  files across the internet to make JPEGs; only text preview is cheap enough.
- **One pooled SSH session** (`vps_session()` in `web_app/vps.py`). Logging in
  costs ~0.6s against a listing's ~0.15s, so reconnecting per click would spend
  four fifths of the time on handshakes; measured 0.71s cold, 0.12s warm. It is
  handed out under a lock (paramiko channels aren't safe to share), dropped
  after `IDLE_TIMEOUT` (120s) so a closed tab isn't holding a connection open on
  the seedbox, and `close_pooled_session()` is called when the VPS config
  changes. A non-`ValueError` inside the session drops it rather than handing
  the next caller a half-dead channel.
- The sidebar capacity bar reuses the account quota, cached 60s, filled in by
  the first listing rather than by `/api/files/roots` (which must not wait on an
  SSH login during a page load).
- **The tree stops at the login home.** Above it is the provider's shared
  `/homeN`, which the account cannot list, so a remote listing reports
  `parent: null` at home (the toolbar's Up button and Backspace are already
  guarded on it) and `home` - the top of the tree - which the breadcrumb uses so
  it never renders a crumb that can only fail. `_io_error()` maps `EACCES` to a
  403 "Permission denied", because reporting an unreadable directory as "not
  found" sends you hunting for a folder that is really just someone else's.
- **The breadcrumb is prefix-aware.** `path.split('/')` on `vps:/home6/...`
  yields targets like `/vps:` and a root button pointing at the *local* `/`, so
  `splitPrefix()` strips the scheme, crumbs are built below `home`, and every
  target gets the prefix put back.

## Movie folders & theme songs

Settings → **Movies & themes** (tab id `folders`). Options are kept **per destination folder** (one
`folder_options` setting: `{"/mnt/newhdd/To6": {movie_folders, theme_song,
include_existing}}`, exact folder, normalised), not per source - several
sources (a mapping, watched folders, a torrent client's `local_dir`) can point
at one folder, and it is the folder that is a movie library.
`backend/movie_folders.py` owns all of it; `web_app/routes/folder_options.py`
is the transport.

- **`movie_folders`**: a video downloaded into the folder is written to
  `<folder>/<stem>/<stem>.<ext>`. Each handler asks `movie_subfolder(folder,
  filename)` when it creates the record (Telegram `_handle_new_file`, yt-dlp
  `start_download`, VPS `start_download`) and stores the answer in
  `downloads.subfolder`; every later run (restart, resume, retry, queue start)
  reads the record, never the option, so a partial file is never orphaned by
  a toggle. The VPS handler turns it into `local_name = <sub>/<name>` for
  `_local_destination()`; yt-dlp puts it in the `-o` template's directory.
  **Not wrapped**: an episode (`S01E02`, `1x02`, `Season 1`), a non-video, a
  VPS folder pull (it already has a folder - a pull whose name looked like a
  video but turns out to be a directory clears its `subfolder`), and anything
  landing deeper than the folder itself (a torrent's single file pulled into
  `<folder>/<torrent>/`).
- **The downloads list keeps working** because `candidate_file_paths()` (and
  `file_meta.find_file(subfolder=)`) put `<base>/<subfolder>/<file>` first for
  every base and keep the flat paths as a fallback - play, thumbnails, the
  explorer link, "on disk", the VR feed and `check_files` all go through it.
  The `file` column stays a bare filename.
- **`theme_song`** (needs `movie_folders`; switching that off clears it):
  yt-dlp searches `ytsearch5:"<title> <year> theme song"` (title and year
  guessed by `movie_title()` - site prefixes, `.`/`_`, bracket groups and
  quality tags stripped, cut at the year), keeps the first result of 30 s -
  10 min (`--match-filter`, `--max-downloads 1`), extracts mp3 into a hidden
  `.theme-*` temp folder and moves `theme.mp3` into the movie folder - the
  name Plex/Jellyfin play as theme music. The temp folder is chmodded to
  755 (`mkdtemp` makes it 700): Jellyfin runs as its own user, and a folder
  in the library it can't read makes its watcher throw and stop watching
  the whole library. The mp3 is **cut to 90 s
  (`THEME_CLIP_SECONDS`) from the most replayed part**: the run also prints
  the video's YouTube "Most replayed" heatmap (`--print
  after_move:DOWNLEE_HEATMAP\t%(heatmap)j`, no extra request), and
  `most_replayed_start()` picks the 90 s window with the most replays x
  overlap - *not* the single top point, which is often the last seconds
  (people skip to the climax: on the Interstellar theme the top point is
  241-244 s, the best window 154-244 s). `_cut()` (ffmpeg, separate so tests
  fake it) makes the clip with a 1.5 s fade-in when it starts mid-song and a
  4 s fade-out. **No heatmap** (small videos have none), a broken one, or a
  failed cut -> from 0:00; ffmpeg failing outright keeps the whole song.
  The row records `clip_start` + `clip_from` (`most_replayed` | `start`),
  shown in the history as "from 2:34 · most replayed". A folder that already has one is
  skipped; a search that found nothing isn't repeated for 6 h (`_failed`, in
  memory).
- **When it runs**: the handlers call `download_event(message_id,
  'start'|'done')` - at record creation (and Telegram's restart) and from
  each handler's `emit_status(..., 'done')`. It only queues; everything runs
  on **a small pool of daemon workers** (`_Worker`, deduplicated by job key), so a handler
  never waits on yt-dlp or a file move. The worker runs **`WORKERS` (3)
  threads**, so three themes are fetched at once; two jobs for one key (one
  movie folder) never run side by side - the second waits on a condition
  for the first. The activity carries `running` (every job running, oldest
  first) besides `current` (the first of them). A movie in its own folder gets its
  theme at **start**; a VPS folder pull gets one at **done**, once it is on
  disk and holds a video (two levels deep).
- **`include_existing`** (default off): the files already in the folder are
  organised the same way - `organize_folder()`: every loose top-level video
  (not an episode) moves into `<stem>/` with its sidecars (`ABC.en.srt`,
  `ABC.nfo`, `ABC-poster.jpg` - never another video), and done download
  records pointing at a moved file get their `subfolder` set. Left alone,
  with the reason: files of a download that isn't `done` (Telegram writes to
  the final name from the first byte), files modified in the last 60 s,
  a target already there, a file in the way. With `theme_song`, every movie
  folder in it without `theme.mp3` gets one queued. It runs when the option
  is switched on (the UI first shows a dry run - `POST
  /api/settings/folders/organize` - in a confirm dialog) and then on every
  start/done event of a download into the folder.
- **Every theme fetch is a row in `theme_downloads`** (see the schema),
  written `running` before yt-dlp starts and updated with the outcome, linked
  to the download it belongs to - the one passed by the download event, else
  `download_for_dir()` (a download written into that folder, or a folder pull
  that is it). A fetch with nothing to do (theme already there, a miss in the
  last 6 h) is reported but not logged: the table is what got fetched when.
  Each change emits **`download:theme`** `{message_id, theme}`, which
  `useRealtime` patches onto the row (a miss never replaces a saved theme on
  the row), and `GET /api/downloads` carries each page row's `theme`
  (`get_latest_themes()`: the latest *done* row wins over a later miss).
- **The theme table is where fetches are watched.** Rows still `running`
  come first (`get_theme_downloads()` orders them ahead), with a spinner and
  a live timer in the **Status** column (one column for state: waiting /
  fetching m:ss / saved + "took" / not found + why); the jobs still waiting
  (worker memory, not the table) are drawn above them as "Waiting · #n"
  rows, when the filter (All / In progress) and search let them through.
  The Now card keeps only organising, the counts and Stop. A row left
  `running` by a dead process is closed at startup (`_run_migrations`:
  `cancelled`, "Interrupted by a restart"). A saved theme has a ▶
  (`ThemePlayButton`): one page-wide `Audio`, so starting one stops the
  other; it plays `<movie_dir>/theme.mp3` through the explorer's stream
  route (media token, `&v=<row id>` against a stale cache) and stops when
  the page goes.
- **Settings → Folders has two views** (`?view=activity` in the URL):
  *Folders* (the switches) and *Activity* (`components/FolderActivity.tsx`):
  **Now** - the worker's running job (elapsed), the line behind it and the
  folders organised since start (in memory, `GET .../activity`) - and the
  **theme history** from the table (`GET .../themes?limit&status=done|failed|running&search`):
  when, the movie folder (+ open in the explorer), the song (YouTube link,
  channel, length, size), the result (+ yt-dlp's last lines on a miss, "by
  hand" for a forced/picked one) and **the download it belongs to**, linked
  as `/?q=<file>` - `DownloadsPage` applies a `?q=` as its search and drops it.
- **Changing a theme.** Per history row and from the downloads list's **♪
  badge** (`components/ThemeBadge.tsx`, `themeBadge()`: green saved /
  spinning / amber not found / muted "no theme yet" on a finished movie in
  its own folder): `ThemePickerModal` searches YouTube on open with the
  automatic query (`POST .../theme/search` `{path|download_id, query?}` ->
  `search_themes()`, a flat `--dump-json` search, ~3 s), lets the query be
  edited, takes a picked result or any pasted link (`POST .../theme`
  `{path|download_id, url}` - fetched as it is, no search or length filter),
  or "next result": the same route without `url` fetches again **skipping
  every video already taken for that folder** (`get_theme_video_ids()`, from
  the table, so it survives restarts; `& id != '...'` in the match filter,
  `ytsearch` widened by as many). The current `theme.mp3` is only replaced
  once the new one is in hand.
- **Sync themes / Stop.** A folder card with themes on has **Sync themes**
  (`POST .../sync-themes` `{path}` -> `sync_themes()`): a theme queued for
  every movie folder in it without `theme.mp3` (`missing_themes()`, the same
  scan `organize_folder()` uses) - nothing is moved, unlike
  `include_existing`. The Activity view's **Stop** (`POST .../stop` ->
  `stop()` -> `_Worker.cancel()`) drops every waiting theme/organise job
  (download events stay - they are bookkeeping) and kills the yt-dlp the
  running one waits on: `_run()` is a `Popen` registered in `_procs`, a kill
  from stop raises `Cancelled`, and the job's row ends `cancelled` (no 6 h
  "nothing found" memory; the badge reads it as "no theme yet"). Queue items
  carry their entry id, so a dropped job still in the `queue.Queue` is
  skipped and the same key can be queued again.
- **yt-dlp needs node and ffmpeg by absolute path.** The service runs with
  `PATH` = the venv's bin only, so a bare `--js-runtimes node` finds no
  runtime and `-x`/merging fail with "ffmpeg not found".
  `utils.ytdlp_tool_args()` (`find_tool()`: `shutil.which`, then
  `/usr/local/bin`, `/usr/bin`, `/bin`, `/snap/bin`) gives
  `--js-runtimes node:<path> --ffmpeg-location <path>`; every yt-dlp call
  (theme fetch and search, URL check, URL download) passes it.
- **Which folders are listed**: every destination a source writes to -
  source mappings, VPS watched folders' local folder, each torrent
  client's `local_dir` (`configured_destinations()`) - plus any folder that
  has options. Secured sources, secured watched folders **and hidden
  torrent clients** count as secured: left out until the secured view is
  unlocked (the explorer sidebar's `_configured_roots()` follows the same
  rule). **Add a folder** picks any folder on the server (`FolderBrowser`
  over `browseLocal`) and saves it with `movie_folders` on - a folder with
  every option off is not kept, so switching all off removes a hand-added
  one ("Added by hand" = nothing points at it).
- **Daily theme sync** (job `theme_sync`, Settings → Jobs, **on by
  default** at 04:00 - `JOBS[...]['default']`, used until a schedule is
  saved; `POST /api/jobs/theme-sync` runs it now). `resync_all()`: for
  every folder with movie folders on, `remove_orphan_themes()` deletes
  `theme.mp3` from a movie folder that no longer holds a video - and the
  folder itself once empty - skipping one still arriving (a download not
  `done` writing into it, or a `.part`-style file in it); then, as a
  download event would, organises loose movies (with "the files already
  there") and queues the missing themes.
- Routes: `GET /api/settings/folders?include_hidden=` (destinations from
  mappings, watched folders and torrent `local_dir`s with what points at
  each - secured names only when unlocked - plus any folder with options
  that nothing points at any more), `PUT /api/settings/folders` `{path,
  movie_folders?, theme_song?, include_existing?}` -> `{path, options,
  organizing}`, `POST /api/settings/folders/organize` `{path, dry_run=true}`
  -> `{moved, skipped, themes}` or `{queued}`, `GET .../activity`,
  `GET .../themes`, `POST .../theme` `{path|download_id, url?}` ->
  `{started, path, current, queued, recent}`, `POST .../theme/search`,
  `POST .../sync-themes` `{path}` -> `{themes, started, ...activity}`,
  `POST .../stop` -> `{cancelled, stopped, ...activity}`.
- Tests: an autouse `movie_worker` fixture (conftest) swaps the worker for a
  recorder and `_cut` for a copy (`worker.cuts` records the starts), so no test starts a thread that outlives its database or a real
  yt-dlp search; `_run` is faked where a theme fetch is exercised.

## Media server refresh (Jellyfin / Plex)

Settings → **Media servers** (tab id `media-servers`). A finished download is
announced to every enabled server, so the title shows up without waiting for
its scheduled scan. `backend/media_servers.py` owns it;
`web_app/routes/media_servers.py` is the transport. Two settings:
`media_servers` (config, key Fernet-encrypted) and `media_server_status` (last
outcome per server) - separate, so the worker never rewrites the config.

- **Trigger**: `movie_folders.download_event(id, 'done')` calls
  `download_finished()`, which covers Telegram, yt-dlp and VPS whatever the
  folder's options; so does the file-status route when skipping the last
  missing file finishes a pull. A saved theme, an organise run that moved
  something and a rename that downloads followed call `path_changed()`. All of them only drop a note in memory.
- **Worker**: one lazy daemon thread; `tick(now)` does the work, so the tests
  drive it without a thread or a clock (`autostart=False`). Notes are debounced
  30 s after the last one, at most 120 s after the first. The download's path
  is looked up **then**, not when noted, so a movie organised in between is
  found where it is.
- **Targeted, else full.** The server lists its libraries' folders. A mapped
  path inside one: Jellyfin `POST /Library/Media/Updated` with all paths, Plex
  `POST /library/sections/<id>/refresh?path=<folder>` per folder (a loose file
  means its folder; 404/405 retries as the GET older servers take). A path
  outside them all - usually a missing mapping - means a full scan, unless
  `full_scan_fallback` is off (then `skipped`); so do more than `MAX_PATHS`.
  Jellyfin accepts any path with a 204, which is why the libraries are
  checked first. It also waits its own `LibraryMonitorDelay` (60 s by default)
  before looking.
- **Path mappings** (`{from: DownLee, to: server}`, longest prefix wins,
  Windows targets keep their backslashes). Test connection lists the library
  folders as the server sees them, which is what `to` has to match.
- **Retries**: no answer, 5xx and 429 are tried again after 1, 5 and 15 min,
  then recorded as `error`; the missed paths go along with the next finished
  download (in memory - a restart drops them). A rejected key, a redirect or a
  404 isn't retried. The download is never affected.
- **The key** goes out only as a header (Jellyfin `Authorization: MediaBrowser
  Token="..."` - `X-Emby-Token` and `api_key` are its legacy forms; Plex
  `X-Plex-Token`). Redirects and proxies are not followed, exceptions are
  turned into our own words (`http.client` quotes a rejected header), and a
  stored key is refused for a new address until it is typed again. Status
  messages count paths, never name them - a download may be secured.
- Tests: the autouse `media_worker` fixture (conftest) gives every test a
  threadless worker and makes any unfaked `_request` fail.

## Status page

Settings → **Status** (tab id `status`, second in the list so `/settings` and the
hidden-tab fallback still land on Password). One list that says whether
everything works: internet, Telegram, the VPS, each torrent client, Jellyfin /
Plex, the database, yt-dlp, ffmpeg and the background workers.
`backend/status.py` decides; `backend/heartbeat.py` is what the workers write to.

- **Workers report from their own loop**: `heartbeat.register(id, every=)` on
  the thread, then `begin` / `fail(error)` / `end` around each turn, and
  `doing(id, label, limit)` around a long job. `judge()` turns that into a
  state: thread gone, one turn running past `stuck_after`, no turn for twice
  its interval (at least a minute more), or three failed turns in a row (one for the
  hourly autoSync) are problems. A single failure stays `ok` and is shown as the
  last error. **A new worker loop needs these calls and a line in
  `_Snapshot._parts()`.** The functions never raise and ignore a worker that
  didn't register. Errors a loop swallows itself have to be passed to `fail()`
  too (autoSync's failed login was only logged). The movie-folder pool has
  `_Worker.health()` instead (several threads, started on demand); the asyncio
  loop behind yt-dlp is asked to run a callback.
- **Checks run only when the page asks** (`_Checks`), each on its own thread. A
  request waits 1s for them, then answers with `checking: true` on the rest and
  the page asks again every second (else every 30s, not in a background tab).
  Past its deadline a check is a problem, "didn't answer", and never runs twice
  at once. Results are kept 60s (yt-dlp 15 min) and dropped when the settings
  they belong to change (`tag`). Check again skips that, within 3s of itself.
- **Few logins**: the VPS goes over the explorer's pooled session
  (`vps_session`); a torrent client the torrent watcher polls anyway reports
  through `heartbeat.observe()` and isn't asked; a rejected login is left alone
  for 10 min (qBittorrent bans addresses that keep trying).
- **Taken as known, not checked**: internet is the watchdog's last probe (left
  out with `NET_WATCHDOG=0`), a media server is how its last refresh went. A
  scheduled job whose last run failed is the Job scheduler's problem.
- **Texts are cleaned before they are kept** (`safe_text`): logins, tokens,
  addresses past the host, SQL and - for worker errors - file paths, which may
  be secured. The full text is in the log. Hidden torrent clients and secured
  autoSync folders only count with `include_hidden`.
- With the database down no login can be checked, so the routes answer 503
  with that reason and the page shows it.
- UI: `components/StatusSettings.tsx`, `hooks/useStatus.ts`, `utils/status.ts`
  (problems first, then groups). The link to a fix is only drawn when that
  settings tab is currently shown.
- Not covered: per-transfer threads, the thumbnail pool, seek previews.
- Tests: the autouse `_reset_status` fixture clears both modules' memory.

## Logging

`backend/logsafe.py` owns log setup; `setup_logging()` in `backend/main.py` just
calls `logsafe.install(LOG_FILE)`.

- **Credentials are redacted before they reach a handler.** `media_token_required`
  exists so no token lands "in a URL, browser history or an access log", but
  Werkzeug logs the full request line - query string included - which defeated
  exactly that. A media token is good for `MEDIA_TOKEN_HOURS` of arbitrary file
  read as the service user, so a world-readable log of them is a credential store.
  `RedactSecretsFilter` rewrites `token=`, `password=`, `api_key=` and friends
  (`SECRET_PARAMS`) to `[redacted]`.
- It filters the **formatted** message, not `record.msg`: Werkzeug passes the
  request line as a positional arg, so inspecting `msg` alone would miss every
  one. The filter sits on the **handler** as well as the root logger, because a
  filter on a logger does not apply to records propagated up to it.
- **Rotating and owner-only**: `RotatingFileHandler` at 10 MB x 5 (this replaced
  a 70 MB unrotated file), `chmod 600` on the log and `750` on `logs/`.
- `scrub_file()` redacts a log that was already written. It rewrites the **same
  inode** rather than renaming: the running process holds an open descriptor, so
  replacing the file would leave the service logging to an orphan. Redaction only
  shortens a line, so the content always fits, and the handler appends, so later
  writes land at the new end.

## Key Patterns

- **Shared state**: `download_tasks = {}` dict passed to all handlers
- **WebSocket broadcast**: `get_socketio().emit(event, data)` from any module
- **Soft deletes**: `deleted_at` timestamp, never hard delete
- **Progress throttling**: 1-second minimum interval between updates
- **JWT auth**: All API routes use `@token_required` (except `/metrics`); media routes use `@media_token_required`, which also accepts a `?token=` media token
- **CORS**: closed by default to `CORS_ORIGINS` (Vite dev ports); Socket.IO uses a callable origin check so same-origin handshakes always pass (`_socketio_origin_allowed`)
- **Frontend serves from Flask**: Built `frontend/dist/` served as static files

## UI Patterns

- **Transient status and contextual actions float; they never take a row.**
  Anything that comes and goes - a selection's actions, a clipboard, an
  operation in progress ("Deleting…"), a queue's summary - goes in a floating
  bar or button over the content, not a new row that shoves the list down and
  leaves an empty band when it disappears. If a floating surface already exists
  on the page, put the new state *inside* it rather than adding a second one.
  Examples: the file explorer's selection bar (selection and clipboard share
  one pill), its progress dock (copies, moves and deletes as rings beside the +
  button, details on click) and the queue button (the running/total count,
  with the details in a modal).
  - **The content clears it instead of hiding under it.** The scrolling list
    pads its end by the floating element's measured height (a ResizeObserver
    into a CSS variable, since it can wrap to two lines on a phone), so the
    last row can always be scrolled above it.
  - **It animates both ways** (opacity + a short slide, ~200ms, off under
    `prefers-reduced-motion`): keep it mounted and `inert` while hidden, and
    let it show a snapshot of its last content while fading out, so it doesn't
    go blank mid-fade. Clear the state that drives it in the same render as
    whatever ends it, or it flashes its previous content for a frame.
  - **Notifications float too, and there is one kind.** The result of an
    action is the same toast as "Download Complete" (`components/Toast.tsx`,
    bottom-right), never a banner row and never a new notification component:
    call `notify({type, title, message?})` from `lib/notify.ts` - a
    module-level store, so a page, a mutation callback or a modal in a portal
    can raise one without a callback threaded down to it. Follow the toast's
    shape: a short title ("Moved to trash", "Delete failed") and the detail as
    `message` (the count, the filename, the error), not one long sentence as
    the title. Layout renders the single `ToastContainer`, stacked above modals
    (`z-[130]`) so a modal's own action can report back.
  - **Errors and failed loads are toasts too** ("Failed to fetch" included).
    A component holding an error/success *state* keeps it and calls
    `useErrorToast(error, 'Title')` / `useSuccessToast(success, 'Title')`
    (`lib/notify.ts`) instead of rendering a row: they toast when the value
    turns truthy or changes message, not on every render or every failed poll
    repeating the same error, and again after a reset. Where a failed load
    leaves nothing to show, the content area says so itself ("Couldn't load
    this folder") - that is the content's own empty state, not an extra row.
    Left inline on purpose: the login form (outside the app shell), the
    add-URL dialog's URL validation, the rename-rule editor's regex error, the
    folder picker's per-folder errors and the thumbnail-sync stats report.
  - Persistent page chrome (search, toolbars, column headers) stays put; only
    what is transient floats. A message that belongs to one form field (a
    validation error, a "Test connection" result next to its button) stays next
    to that field - it isn't a notification.

## Tests

**Workflow for every change** (the user's standing instruction):
1. Build the **whole feature** - backend, frontend, realtime, docs - not a slice of it.
2. Then run both suites (`pytest`, `npm test`, plus `tsc -b --noEmit`).
3. For each failure, decide whether the change explains it. If it does, update the test to the new behaviour. If it doesn't, the logic is wrong: fix the code, not the test, so tests never start failing for no clear reason.
4. Only then add or extend tests for the new behaviour, and run everything again.
5. Update this file.

```bash
./venv/bin/python -m pytest      # backend  (tests/)
cd frontend && npm test          # frontend (src/**/*.test.ts)
make coverage                    # both, with reports: htmlcov/ and frontend/coverage/
```

Coverage as of November 2026: backend **97%** (every module above 80% except
`subtitles.py`/`routes/files.py` at 72-83%); frontend **39%** overall but
~99% on the logic layers (`api/`, `hooks/`, `utils/`) - what is left is the
large page-sized components (`DownloadItem`, `AddUrlModal`, `Layout`,
`VpsSettings`, the pages). A change to a logic module should keep its file
near full coverage; the big components are tested by use.

**CI** (`.github/workflows/ci.yml`) runs on every push to a pull request and
on `main`: three separate status checks - `Types` (`tsc -b --noEmit`),
`Frontend tests` (vitest) and `Backend tests` (pytest, with ffmpeg
installed so nothing is skipped). A new push to the same PR cancels the run
for the old commit. Mergeability is enforced by **branch protection** on
GitHub (Settings → Branches → `main` → require status checks), not by the
workflow itself; ESLint is deliberately not a job while the 18 pre-existing
lint errors in the big components stand, or every PR would be red.

Test tooling is in `requirements-dev.txt` (pytest, pytest-cov) and the
frontend's devDependencies (`@vitest/coverage-v8`); `.coveragerc` omits
`backend/main.py` (the thread wiring can't run under a test) and
`vitest.config.ts` scopes coverage to `src/**` minus tests and the entry.

- **Nothing in the suite touches the real deployment.** `tests/conftest.py`
  redirects `DOWNLOAD_DIR`, `SCREENSHOTS_DIR` and `DATABASE_URL` to a temp
  directory *before* `backend.config` is imported - that module creates its
  directories at import time, so the import order in conftest is load-bearing.
- **Nothing touches the network.** A seedbox, a Telegram account and two torrent
  clients are not fixtures. `FakeSFTP` (conftest) drives the remote-drive tests
  from a dict tree, including a `restricted` directory that resolves but refuses
  to be listed - which is exactly how the shared `/homeN` above a seedbox account
  behaves, and what the 403-vs-404 test depends on.
- **Route tests run the real `WebApp`** against SQLite (`app`/`client`/`auth`
  fixtures), with the downloaders left unwired on purpose: a route that needs
  one should say so with a clear error rather than reach a live Telegram client
  or a seedbox from a test. Two fixtures exist only for isolation - bcrypt's
  cost factor is dropped to 4 (cost 12 turned a 1s run into a minute, same code
  path, different work factor), and the process-global login rate limiter is
  cleared between tests, since every test logs in from 127.0.0.1 as admin and
  one lockout test would otherwise lock out everything after it.
- Frontend logic that lived inside JSX was extracted so it can be tested
  directly: `buildCrumbs`/`splitPrefix` (ExplorerToolbar), `downleeState`/
  `isPendingPull` (TorrentStatusPanel), `isTorrentFile`, `magnetName`.
- Vitest config is separate from `vite.config.ts` so a build never loads the
  test setup (and the service-worker plugin never runs in a test).

## Development Commands

`make up` takes a fresh clone to a running app (check tools -> venv + deps +
yt-dlp -> `.env` -> PostgreSQL user/db -> frontend build -> run); each step is
its own target and skips itself when done. `scripts/bootstrap_env.py` writes
`.env` with generated secrets and **never overwrites an existing one** (a new
`JWT_SECRET` would log everyone out and make every stored secret
undecryptable); `scripts/ensure_db.py` creates only what is missing, only on a
local server, and never changes an existing user's password. yt-dlp is
installed into the venv because `YtdlpDownloader.YTDLP_PATH` is
`venv/bin/yt-dlp`. `make service` writes a unit for the current checkout and
user (`SERVICE=` to name it - this deployment's is `telegram-downloader`).

```bash
# Backend
source venv/bin/activate
python main.py

# Frontend
cd frontend
npm install
npm run dev          # Dev server (hot reload)
npm run build        # Build to frontend/dist/

# Service
sudo systemctl start telegram_downloader
sudo systemctl status telegram_downloader
```

## Startup Greeting

`send_startup_greeting()` announces the service in every monitored chat on each authorization. Three ways to mute one start, all folded into `TelegramDownloader.skip_greeting` in `__init__`:

1. `python main.py --no-greeting` / `-n` (argparse in `backend/main.py`)
2. `SKIP_STARTUP_GREETING=1` (env, via `backend/config`)
3. `touch .skip-greeting` then restart — `_consume_greeting_sentinel()` deletes the file as it reads it

Only (3) works with `systemctl restart`, which runs the unit's `ExecStart` and never sees CLI flags. The flag is one-shot: `send_startup_greeting` clears it after suppressing once, so a later web login in the same process still greets.

## Deployment

- Runs as systemd service (`telegram_downloader.service`)
- User: `hs`, WorkingDirectory: `/home/hs/telegram-auto-downloader`
- Uses virtualenv at `./venv/`
- Frontend must be pre-built (`npm run build`) - Flask serves the dist

## Adding New Download Sources

To add a new download source (pattern established by telegram_handler and ytdlp_handler):

1. Create `backend/<source>_handler/__init__.py`
2. Implement download logic with progress tracking
3. Use `get_socketio().emit()` for real-time updates
4. Create DB records via `DatabaseManager` with appropriate `downloaded_from` value
5. Add API routes in `web_app/__init__.py` or a new blueprint
6. Wire into `backend/main.py` thread orchestration
7. Add frontend components and API client functions
