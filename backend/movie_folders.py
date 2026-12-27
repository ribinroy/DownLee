"""Movie folders: a folder of its own per movie, and its theme song.

Switched on per **destination folder** (not per source - several sources can
point at one folder, and it is the folder that is a movie library). For a
folder with `movie_folders` on, a video downloaded into it is written to
`<folder>/<name>/<name>.<ext>` instead of `<folder>/<name>.<ext>`; with
`theme_song` on too, yt-dlp finds the movie's theme on YouTube and keeps it
next to the film as `theme.mp3` - the name Plex and Jellyfin play as theme
music.

- **Decided once, when the download is created.** The handler asks
  `movie_subfolder()` and the answer is stored on the record
  (`downloads.subfolder`), so a resume, retry or queue start writes to the
  same place even if the option changed in between, and every path lookup
  (`candidate_file_paths`, `find_file`) can find the file again.
- **A download that already is a folder is left as it is.** A VPS folder pull
  (a torrent's `Movie.2024.1080p/`) keeps its own folder; it only gets the
  theme, and only once it turns out to hold a video.
- **Episodes are not movies.** A name with `S01E02` / `1x02` stays flat.
- **Only the folder itself.** A file landing deeper - a single file of a
  multi-file torrent pulled into `<folder>/<torrent>/` - is already in a
  folder of its own and is left alone.
- **Existing files** (`include_existing`, default off): files already sitting
  in the folder are moved into folders of their own (sidecars - `ABC.en.srt`,
  `ABC.nfo` - go with them) and their records follow, and every movie folder
  in it without a theme gets one. Nothing that belongs to a download still in
  progress, nothing modified in the last minute, and nothing that would
  overwrite is touched.
- **When it runs.** Everything happens on one background worker, so a
  handler never waits on it: when a download into such a folder **starts**
  (the theme of a movie written into its own folder is fetched right away)
  and again when it **ends** (a folder pull's theme, once it is known to hold
  a video). With `include_existing` on, both moments also organise the rest
  of the folder. Every step skips what is already done, so running twice is
  harmless.
"""
import functools
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from backend import media_servers
from backend.heartbeat import describe
from backend.utils import find_tool, ytdlp_tool_args
from backend.ytdlp_gate import gate

logger = logging.getLogger(__name__)

SETTING_KEY = 'folder_options'
OPTION_KEYS = ('movie_folders', 'theme_song', 'include_existing')
THEME_NAME = 'theme.mp3'
# A theme is a song, not a two-hour soundtrack compilation or a 5-second clip.
THEME_MIN_SECONDS = 30
THEME_MAX_SECONDS = 600
# ...and the saved theme.mp3 is cut to this, with a short fade-out: a theme
# plays while a library page is open, not for the whole of a 5-minute suite.
THEME_CLIP_SECONDS = 90
THEME_FADE_SECONDS = 4
THEME_TIMEOUT = 300
# Theme fetches (and folder organising) run this many at a time.
WORKERS = 3
# A movie whose theme couldn't be found isn't searched again on every event.
THEME_RETRY_SECONDS = 6 * 3600
# A file this fresh may still be being written by something DownLee doesn't
# know about (an SMB copy) - left for a later run.
SETTLE_SECONDS = 60

VIDEO_EXTENSIONS = {'.mp4', '.mkv', '.avi', '.mov', '.wmv', '.flv', '.webm',
                    '.m4v', '.ts', '.m2ts', '.mpg', '.mpeg', '.3gp', '.ogv'}

_EPISODE = re.compile(r'(?i)\bS\d{1,2}[ ._-]?E\d{1,3}\b|\b\d{1,2}x\d{2,3}\b|\bSeason[ ._-]?\d{1,2}\b')
_YEAR = re.compile(r'[\[(]?\b(19[2-9]\d|20[0-4]\d)\b[\])]?')
_QUALITY = re.compile(
    r'(?i)\b(2160p|1080p|720p|576p|480p|4k|uhd|hdr10?|dv|web[ -]?dl|web[ -]?rip|webrip|web|'
    r'blu[ -]?ray|bdrip|brrip|hdrip|dvdrip|dvdscr|hdtv|remux|x264|x265|h ?264|h ?265|hevc|'
    r'avc|aac|ac3|dts|ddp?5 ?1|atmos|10bit|proper|repack|extended|unrated|imax|multi|dual)\b')
_SITE_PREFIX = re.compile(r'(?i)^\s*(www\.)?[\w-]+\.(org|com|net|to|me|cc|io|tv|ws|se|club|xyz)\s*-\s*')
_BRACKETS = re.compile(r'\[[^\]]*\]|\{[^}]*\}')


# --------------------------------------------------------------------------
# Options
# --------------------------------------------------------------------------

def normalize(path) -> str:
    """One spelling per folder, so `/mnt/x/` and `/mnt/x` share options."""
    text = str(path or '').strip()
    if not text:
        return ''
    return os.path.normpath(text)


def _defaults():
    return {key: False for key in OPTION_KEYS}


def all_options() -> dict:
    """{folder: {movie_folders, theme_song, include_existing}} as saved."""
    from backend.database import get_db
    try:
        raw = get_db().get_setting(SETTING_KEY)
        data = json.loads(raw) if raw else {}
    except Exception:  # noqa: BLE001 - a broken blob must not stop a download
        return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    for path, opts in data.items():
        if isinstance(opts, dict) and normalize(path):
            out[normalize(path)] = {**_defaults(), **{k: bool(opts.get(k)) for k in OPTION_KEYS}}
    return out


def options_for(folder) -> dict:
    """The options of exactly this folder (all off when it has none)."""
    key = normalize(folder)
    return all_options().get(key, _defaults()) if key else _defaults()


def set_options(folder, **changes) -> dict:
    """Change one folder's options; returns the folder's options after.

    A theme needs a folder of its own to sit in, so switching movie folders
    off switches the theme off too, and switching the theme on switches
    movie folders on. A folder with everything off is dropped from the blob."""
    from backend.database import get_db
    key = normalize(folder)
    if not key or not os.path.isabs(key):
        raise ValueError('An absolute folder path is required')
    data = all_options()
    opts = {**_defaults(), **data.get(key, {})}
    for name in OPTION_KEYS:
        if name in changes and changes[name] is not None:
            opts[name] = bool(changes[name])
    if changes.get('theme_song'):
        opts['movie_folders'] = True
    if not opts['movie_folders']:
        opts['theme_song'] = False
        opts['include_existing'] = False
    if any(opts.values()):
        data[key] = opts
    else:
        data.pop(key, None)
    get_db().set_setting(SETTING_KEY, json.dumps(data, sort_keys=True))
    return opts


# --------------------------------------------------------------------------
# Keeping a rename and the background work apart
# --------------------------------------------------------------------------

# Held while files are moved around in library folders: by the organiser and
# the theme clean-up (which also run off the worker, from the daily job) and
# by a rename (backend/download_rename.py).
_folder_lock = threading.RLock()
# How long a rename waits for the worker before it says "try again".
HOLD_WAIT = 5


class FolderBusy(Exception):
    """The background worker is at work in a folder about to be renamed."""


def _folder_locked(fn):
    @functools.wraps(fn)
    def locked(*args, **kwargs):
        with _folder_lock:
            return fn(*args, **kwargs)
    return locked


@contextmanager
def hold(paths):
    """Keep the worker off `paths` while they are renamed: a theme fetched
    into a folder that is renamed meanwhile would bring the old one back.
    Raises FolderBusy when a job there doesn't end within HOLD_WAIT."""
    with _worker.hold([str(p) for p in paths]):
        if not _folder_lock.acquire(timeout=HOLD_WAIT):
            raise FolderBusy('Movie folders are being organised - try again in a moment')
        try:
            yield
        finally:
            _folder_lock.release()


def folder_renamed(old, new):
    """Point what the worker remembers about a folder at its new name.
    Called inside hold()."""
    old, new = str(old), str(new)
    with _failed_lock:
        for key in [k for k in _failed if _within(k, old)]:
            _failed[new + key[len(old):]] = _failed.pop(key)
    for entry in _worker.take_themes(old):
        target = new + entry['target'][len(old):]
        request_theme(target, Path(target).name, force=bool(entry.get('force')), url=entry.get('url'))


def _within(path, folder) -> bool:
    return path == folder or path.startswith(folder.rstrip('/') + '/')


# --------------------------------------------------------------------------
# Names
# --------------------------------------------------------------------------

def is_video_name(name: str) -> bool:
    return Path(name or '').suffix.lower() in VIDEO_EXTENSIONS


def is_episode(name: str) -> bool:
    return bool(_EPISODE.search(name or ''))


def _stem(name: str) -> str:
    from backend.rename import file_extension
    ext = file_extension(name)
    return name[:-len(ext)] if ext else name


def movie_subfolder(folder, filename: str):
    """The folder of its own `filename` gets inside `folder`, or None when it
    is written straight into `folder` (option off, not a video, an episode)."""
    if not filename or not options_for(folder)['movie_folders']:
        return None
    if not is_video_name(filename) or is_episode(filename):
        return None
    from backend.rename import sanitize_filename
    stem = _stem(filename).strip()
    sub = sanitize_filename(stem) if stem else ''
    return sub or None


def movie_title(name: str):
    """(title, year) guessed from a release name.

    `The.Matrix.1999.1080p.BluRay.x264` -> ('The Matrix', '1999');
    `www.UIndex.org  -  Thunderbolts 2025 1080p` -> ('Thunderbolts', '2025');
    `2001 A Space Odyssey (1968)` -> ('2001 A Space Odyssey', '1968')."""
    text = _stem(name or '') if is_video_name(name or '') else (name or '')
    text = _SITE_PREFIX.sub('', text)
    text = re.sub(r'[._]+', ' ', text)
    year = None
    for match in _YEAR.finditer(text):
        if match.start() > 0:          # a title may itself start with a year
            year = match.group(1)
            text = text[:match.start()]
            break
    quality = _QUALITY.search(text)
    if quality and quality.start() > 0:
        text = text[:quality.start()]
    text = _BRACKETS.sub(' ', text)
    # Cutting at a year or quality tag can leave half a bracket behind
    text = re.sub(r'[\[\](){}]', ' ', text)
    text = re.sub(r'\s+', ' ', text).strip(' -_.')
    # Nothing but tags ("1080p") is no title to search for
    if not _QUALITY.sub('', text).strip(' -_.'):
        text = ''
    return (text or None), year


def theme_query(name: str):
    title, year = movie_title(name)
    if not title:
        return None
    return f"{title} {year} theme song" if year else f"{title} movie theme song"


# --------------------------------------------------------------------------
# Theme songs
# --------------------------------------------------------------------------

_failed = {}                 # movie dir -> when a fetch last failed
_failed_lock = threading.Lock()


def _ytdlp_path():
    from backend.ytdlp_handler import YtdlpDownloader
    return YtdlpDownloader.YTDLP_PATH


THEME_FADE_IN_SECONDS = 1.5


def _clip_args(start: float = 0) -> list:
    """ffmpeg options cutting THEME_CLIP_SECONDS from `start`, fading out over
    the last THEME_FADE_SECONDS - and in, when it starts mid-song (a shorter
    song ends before the fade-out starts and is left whole)."""
    fade_out = f'afade=t=out:st={THEME_CLIP_SECONDS - THEME_FADE_SECONDS}:d={THEME_FADE_SECONDS}'
    filters = ([f'afade=t=in:st=0:d={THEME_FADE_IN_SECONDS}'] if start > 0 else []) + [fade_out]
    return (['-ss', f'{start:.2f}'] if start > 0 else []) + ['-t', str(THEME_CLIP_SECONDS), '-af', ','.join(filters)]


def most_replayed_start(heatmap, duration=None, window: float = None):
    """Where the THEME_CLIP_SECONDS stretch with the most replays starts, from
    YouTube's "Most replayed" heatmap ([{start_time, end_time, value}]) - or
    None when there is no usable heatmap.

    Not simply the top point: that is often the last seconds (people skip to
    the climax), which would make a 3-second theme. Every window starting at
    a heatmap point is scored by replays x overlap, and the best one wins."""
    window = THEME_CLIP_SECONDS if window is None else window
    try:
        points = [(float(p['start_time']), float(p['end_time']), float(p['value']))
                  for p in heatmap or [] if p and p.get('value') is not None]
    except (TypeError, ValueError, KeyError, AttributeError):
        return None
    points = [p for p in points if p[1] > p[0]]
    if not points:
        return None
    end = max(float(duration or 0), max(p[1] for p in points))
    if end <= window:
        return 0.0                          # the whole song fits

    def score(start):
        stop = start + window
        return sum(max(0.0, min(stop, e) - max(start, s)) * v for s, e, v in points)

    starts = sorted({s for s, _e, _v in points if s + window <= end + 0.01} | {0.0, end - window})
    best = max(starts, key=lambda s: (score(s), -s))    # a tie goes to the earlier start
    return round(max(0.0, best), 2)


def _heatmap(stdout: str):
    for line in (stdout or '').splitlines():
        if line.startswith('DOWNLEE_HEATMAP\t'):
            try:
                return json.loads(line.split('\t', 1)[1])
            except ValueError:
                return None
    return None


def _cut(source: Path, target: Path, start: float) -> bool:
    """theme.mp3 from the full download: THEME_CLIP_SECONDS from `start`,
    with the fades. Separate so the tests can fake ffmpeg."""
    ffmpeg = find_tool('ffmpeg') or 'ffmpeg'
    cmd = [ffmpeg, '-y', '-v', 'error', '-nostdin', '-i', str(source), *_clip_args(start),
           '-c:a', 'libmp3lame', '-q:a', '0', str(target)]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning(f"[theme] ffmpeg could not cut {source}: {e}")
        return False
    if result.returncode != 0 or not target.exists() or target.stat().st_size == 0:
        logger.warning(f"[theme] ffmpeg could not cut {source} from {start}s: {_tail(result.stderr)}")
        return False
    return True


def _clip(full: Path, heatmap, duration, detail: dict) -> Path:
    """Cut the theme from the most replayed stretch, else from 0:00; the
    full song as a last resort (ffmpeg failing twice). -> the file to keep."""
    start = most_replayed_start(heatmap, duration)
    out = full.with_name('clip.mp3')
    if start is not None and _cut(full, out, start):
        detail['clip_start'], detail['clip_from'] = start, 'most_replayed'
        return out
    if _cut(full, out, 0):
        detail['clip_start'], detail['clip_from'] = 0.0, 'start'
        return out
    detail['clip_start'], detail['clip_from'] = 0.0, 'start'
    return full


class Cancelled(Exception):
    """The Stop button killed the yt-dlp this job was waiting on."""


_procs = set()               # yt-dlp processes running now, for stop()
_procs_lock = threading.Lock()


def _run(cmd, timeout):
    """subprocess.run that stop() can kill; separate so the tests can fake
    yt-dlp. A run killed by stop() raises Cancelled."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    proc.cancelled = False
    with _procs_lock:
        _procs.add(proc)
    try:
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise
    finally:
        with _procs_lock:
            _procs.discard(proc)
    if proc.cancelled:
        raise Cancelled('Stopped')
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def _kill_running() -> int:
    with _procs_lock:
        procs = list(_procs)
    for proc in procs:
        proc.cancelled = True
        try:
            proc.kill()
        except OSError:
            pass
    return len(procs)


# yt-dlp prints this once the mp3 is in place, so the activity view can say
# which video was taken. Tab-separated: none of the fields can hold a tab.
_PICKED = 'DOWNLEE_THEME\t%(title)s\t%(webpage_url)s\t%(duration)s\t%(channel)s\t%(id)s'
# ...and YouTube's "Most replayed" heatmap, as JSON ("null" when the video has none)
_HEATMAP = 'DOWNLEE_HEATMAP\t%(heatmap)j'


def _picked(stdout: str):
    for line in (stdout or '').splitlines():
        if line.startswith('DOWNLEE_THEME\t'):
            parts = (line.split('\t') + [''] * 6)[1:6]
            title, url, duration, channel, video_id = parts
            try:
                seconds = int(float(duration))
            except ValueError:
                seconds = None
            return {'title': title or None, 'url': url or None, 'id': video_id or None,
                    'duration': seconds, 'channel': None if channel in ('', 'NA') else channel}
    return None


def _tail(text: str, lines: int = 6) -> str:
    """The last lines of yt-dlp's output - why it found nothing."""
    kept = [line for line in (text or '').splitlines() if line.strip()]
    return '\n'.join(kept[-lines:])


# While yt-dlp itself is being updated a theme waits: a minute as a rule, a few
# when the new version has to be rolled back.
THEME_GATE_WAIT = 900


def theme_match(skip=()) -> str:
    """Which search results are taken: the right length, and none of `skip`."""
    return (f'duration >= {THEME_MIN_SECONDS} & duration <= {THEME_MAX_SECONDS}'
            + ''.join(f" & id != '{vid}'" for vid in skip))


def theme_args(folder) -> list:
    """yt-dlp's options for a theme, which an update tries the new version
    with too (backend/ytdlp_update.py)."""
    return [
        '--max-downloads', '1', '--no-playlist', '--no-mtime',
        '-x', '--audio-format', 'mp3', '--audio-quality', '0',
        *ytdlp_tool_args(), '--socket-timeout', '30',
        '--print', f'after_move:{_PICKED}',
        '--print', f'after_move:{_HEATMAP}',
        '-o', str(Path(folder) / 'theme.%(ext)s'),
    ]


def search_args() -> list:
    return ['--flat-playlist', '--dump-json', '--no-warnings', '--socket-timeout', '30', *ytdlp_tool_args()]


def fetch_theme(movie_dir, name: str = None, force: bool = False, detail: dict = None,
                skip_ids=None, url: str = None) -> str:
    """Download the theme of the movie in `movie_dir` as `theme.mp3`.

    -> 'exists' | 'done' | 'not_found' | 'failed' | 'recent_failure' | 'no_title'.
    The first YouTube result of the right length wins. Fetched into a hidden
    temp folder and moved into place at the end, so a half-converted file is
    never left under the name a media server picks up - and with `force` the
    theme already there is only replaced once a new one is in hand.

    `detail`, when given, is filled with what happened - the query, the
    video taken, yt-dlp's last words on a failure - for the activity view.
    `skip_ids` are YouTube ids not to take (the ones taken before, when
    fetching again), so a wrong song is followed by the next result.
    `url` is a video the user picked: taken as it is, no search, no length
    filter (implies `force`)."""
    detail = {} if detail is None else detail
    force = force or bool(url)
    movie_dir = Path(movie_dir)
    target = movie_dir / THEME_NAME
    if target.exists() and not force:
        return 'exists'
    key = str(movie_dir)
    with _failed_lock:
        failed_at = None if force else _failed.get(key)
    if failed_at and time.time() - failed_at < THEME_RETRY_SECONDS:
        detail['retry_at'] = failed_at + THEME_RETRY_SECONDS
        return 'recent_failure'
    query = url or theme_query(name or movie_dir.name)
    detail['query'] = query
    if not query:
        return 'no_title'

    skip = [vid for vid in (skip_ids or []) if vid and re.fullmatch(r'[\w-]+', vid)]
    if skip:
        detail['skipped_videos'] = len(skip)

    movie_dir.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix='.theme-', dir=movie_dir))
    # mkdtemp makes it 0700; a media server watching the library (Jellyfin
    # runs as its own user) then fails to read it and drops its watcher.
    os.chmod(tmp, 0o755)
    try:
        source = [url] if url else [f'ytsearch{5 + len(skip)}:{query}', '--match-filter', theme_match(skip)]
        cmd = [_ytdlp_path(), *source, *theme_args(tmp)]
        try:
            with gate.use(THEME_GATE_WAIT):
                result = _run(cmd, THEME_TIMEOUT)
        except (OSError, subprocess.SubprocessError) as e:
            logger.warning(f"[theme] yt-dlp could not run for {movie_dir}: {e}")
            detail['error'] = str(e)
            result = None
        if result is not None:
            detail['video'] = _picked(result.stdout)
        got = tmp / THEME_NAME
        if got.exists() and got.stat().st_size > 0:
            got = _clip(got, _heatmap(result.stdout) if result is not None else None,
                        (detail.get('video') or {}).get('duration'), detail)
            detail['replaced'] = target.exists()
            os.replace(got, target)
            detail['size'] = target.stat().st_size
            with _failed_lock:
                _failed.pop(key, None)
            logger.info(f"[theme] {query!r} -> {target}")
            return 'done'
        with _failed_lock:
            _failed[key] = time.time()
        if result is not None:
            logger.info(f"[theme] nothing usable for {query!r} (exit {result.returncode})")
            detail['error'] = (_tail(result.stderr) or _tail(result.stdout)
                               or ('That video could not be fetched' if url else 'No video of the right length'))
            return 'not_found'
        return 'failed'
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


SEARCH_RESULTS = 8


def search_themes(query: str, limit: int = SEARCH_RESULTS) -> list:
    """YouTube results for a theme search, for picking one by hand:
    [{id, title, url, duration, channel}]. Flat (no per-video page loads),
    so it answers in a few seconds. Raises ValueError with yt-dlp's reason."""
    query = (query or '').strip()
    if not query:
        raise ValueError('Nothing to search for')
    cmd = [_ytdlp_path(), f'ytsearch{max(1, min(int(limit), 20))}:{query}', *search_args()]
    try:
        with gate.use():
            result = _run(cmd, 90)
    except (OSError, subprocess.SubprocessError) as e:
        raise ValueError(f'yt-dlp could not run: {e}')
    out = []
    for line in (result.stdout or '').splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        vid = item.get('id')
        url = item.get('webpage_url') or item.get('url') or (f'https://www.youtube.com/watch?v={vid}' if vid else None)
        if not url:
            continue
        try:
            duration = int(float(item['duration'])) if item.get('duration') is not None else None
        except (TypeError, ValueError):
            duration = None
        out.append({'id': vid, 'title': item.get('title'), 'url': url, 'duration': duration,
                    'channel': item.get('channel') or item.get('uploader')})
    if not out and result.returncode:
        raise ValueError(_tail(result.stderr) or 'Search failed')
    return out


def _holds_video(folder: Path, depth: int = 2) -> bool:
    try:
        for entry in folder.iterdir():
            if entry.is_file() and is_video_name(entry.name):
                return True
            if depth > 1 and entry.is_dir() and not entry.name.startswith('.'):
                if _holds_video(entry, depth - 1):
                    return True
    except OSError:
        return False
    return False


# --------------------------------------------------------------------------
# Downloads
# --------------------------------------------------------------------------

def destination_base(download: dict):
    """The folder a download is written into (before any subfolder)."""
    from backend.config import DOWNLOAD_DIR
    from backend.utils import resolve_spec
    if download.get('dest_base'):
        return Path(download['dest_base'])
    source = download.get('downloaded_from') or 'telegram'
    spec = resolve_spec(source, path=download.get('url') if source == 'vps' else None)
    if spec.get('folder'):
        return Path(spec['folder'])
    return DOWNLOAD_DIR / ('VPS' if source == 'vps' else 'Videos')


def movie_dir_for(download: dict, phase: str):
    """The movie folder a theme belongs in for this download, or None.

    A movie written into its own folder has it from the start. A VPS folder
    pull is only known to be a film once it is on disk and holds a video, so
    it qualifies when it ends."""
    base = destination_base(download)
    name = download.get('file') or ''
    if download.get('subfolder'):
        return base / download['subfolder']
    if (phase == 'done' and download.get('downloaded_from') == 'vps'
            and name and not is_video_name(name) and not is_episode(name)):
        folder = base / name
        if folder.is_dir() and _holds_video(folder):
            return folder
    return None


def _active_paths() -> set:
    """Paths owned by downloads that aren't finished - never moved."""
    from backend.database import get_db
    from backend.web_app.helpers import candidate_file_paths
    out = set()
    for d in get_db().get_all_downloads():
        if d.get('status') == 'done' or not d.get('file'):
            continue
        for p in candidate_file_paths(d, d['file']):
            out.add(str(p))
    return out


def _sidecars(folder: Path, stem: str, video: Path):
    """Files that belong to a movie: `ABC.en.srt`, `ABC.nfo`, `ABC-poster.jpg`
    - never another video."""
    out = []
    for entry in folder.iterdir():
        if entry == video or not entry.is_file() or is_video_name(entry.name):
            continue
        if entry.name.startswith(stem + '.') or entry.name.startswith(stem + '-'):
            out.append(entry)
    return out


def missing_themes(folder, active=None) -> list:
    """Movie folders directly in `folder` that hold a video and have no
    theme.mp3 yet (episodes and folders still being written left out)."""
    folder = Path(normalize(folder))
    if not folder.is_dir():
        return []
    active = _active_paths() if active is None else active
    return [str(entry) for entry in sorted(folder.iterdir())
            if entry.is_dir() and not entry.name.startswith('.') and not is_episode(entry.name)
            and not (entry / THEME_NAME).exists() and str(entry) not in active
            and _holds_video(entry)]


def sync_themes(folder) -> dict:
    """The Sync themes button: queue a theme for every movie folder in
    `folder` without one - nothing is moved. -> {themes: [dir], queued: n}."""
    themes = missing_themes(folder)
    return {'themes': themes, 'started': sum(1 for path in themes if request_theme(path))}


PARTIAL_SUFFIXES = ('.part', '.ytdl', '.partial', '.tmp', '.!qb', '.aria2')


def _still_arriving(movie_dir: Path, active: set) -> bool:
    """A download writing into this folder now (its record isn't done, or a
    partial file sits in it): its video may simply not be there yet."""
    prefix = str(movie_dir) + os.sep
    if str(movie_dir) in active or any(p.startswith(prefix) for p in active):
        return True
    try:
        return any(e.name.endswith(PARTIAL_SUFFIXES) for e in movie_dir.iterdir())
    except OSError:
        return True


@_folder_locked
def remove_orphan_themes(folder, active=None) -> dict:
    """Movie folders in `folder` whose movie is gone: their theme.mp3 is
    deleted, and the folder too once nothing else is left in it.
    -> {themes_removed: [dir], folders_removed: [dir]}."""
    folder = Path(normalize(folder))
    out = {'themes_removed': [], 'folders_removed': []}
    if not folder.is_dir():
        return out
    active = _active_paths() if active is None else active
    for entry in sorted(folder.iterdir()):
        theme = entry / THEME_NAME
        if (entry.name.startswith('.') or not entry.is_dir() or not theme.is_file()
                or _holds_video(entry) or _still_arriving(entry, active)):
            continue
        try:
            theme.unlink()
        except OSError as e:
            logger.warning(f"[theme-sync] could not delete {theme}: {e}")
            continue
        out['themes_removed'].append(str(entry))
        try:
            entry.rmdir()                  # only if nothing else is left
            out['folders_removed'].append(str(entry))
        except OSError:
            pass
    return out


def resync_all() -> dict:
    """The daily theme sync (Jobs page), over every folder with movie
    folders on: theme.mp3 of a deleted movie goes (its folder too, when
    empty), then missing themes are queued - and with "the files already
    there" on, loose movies are organised first, as on a download event.
    -> {folders, themes_removed, folders_removed, moved, themes_queued}."""
    stats = {'folders': 0, 'themes_removed': 0, 'folders_removed': 0, 'moved': 0, 'themes_queued': 0}
    active = _active_paths()
    for path, opts in all_options().items():
        if not opts.get('movie_folders') or not os.path.isdir(path):
            continue
        stats['folders'] += 1
        cleaned = remove_orphan_themes(path, active)
        stats['themes_removed'] += len(cleaned['themes_removed'])
        stats['folders_removed'] += len(cleaned['folders_removed'])
        if opts.get('include_existing'):
            report = organize_folder(path)
            stats['moved'] += len(report['moved'])
            stats['themes_queued'] += len(report['themes']) if opts.get('theme_song') else 0
        elif opts.get('theme_song'):
            stats['themes_queued'] += sync_themes(path)['started']
    return stats


def stop() -> dict:
    """The Stop button: drop the waiting theme/organise jobs and kill the
    running yt-dlp. -> {cancelled, stopped}."""
    return _worker.cancel()


@_folder_locked
def organize_folder(folder, dry_run: bool = False, themes: bool = None) -> dict:
    """Put every movie lying loose in `folder` into a folder of its own, and
    (with the theme option, or `themes=True`) queue a theme for every movie
    folder in it that has none.

    -> {moved: [{from, to}], skipped: [{path, reason}], themes: [dir]}."""
    from backend.database import get_db
    from backend.web_app.helpers import candidate_file_paths
    folder = Path(normalize(folder))
    opts = options_for(folder)
    want_themes = opts['theme_song'] if themes is None else themes
    report = {'moved': [], 'skipped': [], 'themes': []}
    if not folder.is_dir():
        return report

    active = _active_paths()
    now = time.time()
    moved_names = {}
    for entry in sorted(folder.iterdir()):
        if not entry.is_file() or entry.name.startswith('.') or not is_video_name(entry.name):
            continue
        if is_episode(entry.name):
            continue
        reason = None
        if str(entry) in active:
            reason = 'download in progress'
        else:
            try:
                if now - entry.stat().st_mtime < SETTLE_SECONDS:
                    reason = 'modified in the last minute'
            except OSError:
                reason = 'unreadable'
        sub = movie_subfolder(folder, entry.name) if opts['movie_folders'] else None
        if not reason and not sub:
            from backend.rename import sanitize_filename
            sub = sanitize_filename(_stem(entry.name)) or None
        target_dir = folder / sub if sub else None
        if not reason and (target_dir is None or (target_dir.exists() and not target_dir.is_dir())):
            reason = 'a file is in the way'
        elif not reason and (target_dir / entry.name).exists():
            reason = 'already in its folder'
        if reason:
            report['skipped'].append({'path': str(entry), 'reason': reason})
            continue
        stem = _stem(entry.name)
        report['moved'].append({'from': str(entry), 'to': str(target_dir / entry.name)})
        if dry_run:
            continue
        try:
            target_dir.mkdir(exist_ok=True)
            for extra in _sidecars(folder, stem, entry):
                if not (target_dir / extra.name).exists():
                    shutil.move(str(extra), str(target_dir / extra.name))
            shutil.move(str(entry), str(target_dir / entry.name))
            moved_names[str(entry)] = sub
        except OSError as e:
            report['moved'].pop()
            report['skipped'].append({'path': str(entry), 'reason': str(e)})

    if moved_names:
        media_servers.path_changed(folder)
        # Records of the moved files learn where they went, so the downloads
        # list still finds, plays and thumbnails them.
        db = get_db()
        for d in db.get_all_downloads():
            if d.get('subfolder') or not d.get('file') or d.get('status') != 'done':
                continue
            for p in candidate_file_paths(d, d['file']):
                sub = moved_names.get(str(p))
                if sub:
                    db.update_download_by_id(d['id'], subfolder=sub)
                    break

    if want_themes:
        report['themes'].extend(missing_themes(folder, active))
        if dry_run:
            # Folders this run would create get a theme too.
            for m in report['moved']:
                parent = str(Path(m['to']).parent)
                if parent not in report['themes'] and not (Path(parent) / THEME_NAME).exists():
                    report['themes'].append(parent)
        else:
            for path in report['themes']:
                request_theme(path)
    return report


# --------------------------------------------------------------------------
# Background worker
# --------------------------------------------------------------------------

# Finished jobs the activity view lists, newest first.
RECENT_JOBS = 50


class _Worker:
    """WORKERS threads, so up to that many jobs at once: yt-dlp searches
    are slow and mostly waiting on the network, but twenty at once would be
    rude to YouTube and the disk. Duplicate jobs already waiting are
    dropped, and two jobs with one key (one movie folder) never run side by
    side - the second waits for the first.

    It also keeps what the activity view shows - the jobs running, the ones
    waiting and the last RECENT_JOBS outcomes. In memory: a restart drops
    the history along with the queue it described. Download events (the
    "a download started" bookkeeping that queues the real work) are run but
    not listed."""

    def __init__(self, workers=None):
        self._q = queue.Queue()
        self._pending = {}             # key -> entry, in submission order
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        self._workers = workers or WORKERS
        self._threads = []
        self._running = {}             # entry id -> (key, entry)
        self._recent = []
        self._seq = 0
        self._holds = []               # path lists being renamed (see hold())
        self._started_at = None        # when a job last started / ended, for health()
        self._ended_at = None
        self._failures = 0             # jobs in a row that raised
        self._last_error = None

    def submit(self, key, fn, *args, **info):
        with self._lock:
            if key in self._pending:
                return False
            self._seq += 1
            entry = {'id': self._seq, 'kind': key[0], 'target': key[1] if len(key) > 1 else None,
                     'queued_at': time.time(), **info}
            self._pending[key] = entry
            self._threads = [t for t in self._threads if t.is_alive()]
            while len(self._threads) < self._workers:
                t = threading.Thread(target=self._loop, name=f'movie-folders-{len(self._threads) + 1}', daemon=True)
                t.start()
                self._threads.append(t)
        self._q.put((key, fn, args, entry['id']))
        return True

    def cancel(self) -> dict:
        """Drop every listed job still waiting (download events stay - they
        are bookkeeping) and kill the yt-dlp runs of the running ones."""
        with self._lock:
            dropped = [k for k, e in self._pending.items() if e['kind'] != 'event']
            for k in dropped:
                del self._pending[k]
            running = any(e['kind'] != 'event' for _k, e in self._running.values())
        return {'cancelled': len(dropped), 'stopped': bool(running and _kill_running())}

    @staticmethod
    def _touches(key, paths) -> bool:
        """Would this job work in one of `paths`? A download event may lead
        anywhere, so it always counts (it is over in milliseconds)."""
        if key[0] == 'theme':
            return any(_within(key[1], p) for p in paths)
        if key[0] == 'organize':
            return any(_within(key[1], p) or _within(p, key[1]) for p in paths)
        return True

    @contextmanager
    def hold(self, paths):
        """Start no job touching `paths` until the block ends, after waiting
        for the ones already running."""
        with self._lock:
            self._holds.append(paths)
            free = self._idle.wait_for(
                lambda: not any(self._touches(k, paths) for k, _e in self._running.values()),
                timeout=HOLD_WAIT)
            if not free:
                self._release(paths)
                raise FolderBusy('Its movie folder is being worked on (a theme song or organising) '
                                 '- try again in a moment')
        try:
            yield
        finally:
            with self._lock:
                self._release(paths)

    def _release(self, paths):
        self._holds = [h for h in self._holds if h is not paths]
        self._idle.notify_all()

    def take_themes(self, folder) -> list:
        """Remove and return the waiting theme jobs at or below `folder`."""
        with self._lock:
            keys = [k for k in self._pending if k[0] == 'theme' and _within(k[1], folder)]
            return [self._pending.pop(k) for k in keys]

    def _loop(self):
        while True:
            key, fn, args, entry_id = self._q.get()
            with self._lock:
                entry = self._pending.get(key)
                if entry is None or entry['id'] != entry_id:
                    continue                    # cancelled while waiting
                # The same folder already being worked on: wait for it
                # - and so is one being renamed
                while (any(k == key for k, _e in self._running.values())
                       or any(self._touches(key, h) for h in self._holds)):
                    self._idle.wait()
                if self._pending.get(key) is not entry:
                    continue                    # cancelled while it waited
                del self._pending[key]
                entry['started_at'] = self._started_at = time.time()
                self._running[entry_id] = (key, entry)
            try:
                outcome = fn(*args)
                status, extra = _describe(outcome)
            except Cancelled:
                status, extra = 'cancelled', {}
            except Exception as e:  # noqa: BLE001 - one bad job must not kill the worker
                logger.error(f"[movie-folders] {key}: {e}")
                status, extra = 'error', {'error': str(e)}
            with self._lock:
                self._running.pop(entry_id, None)
                self._idle.notify_all()
                self._ended_at = time.time()
                if status == 'error':
                    self._failures += 1
                    self._last_error = {'at': self._ended_at, 'message': describe(extra.get('error') or 'Error')}
                else:
                    self._failures = 0
                if entry['kind'] != 'event':
                    entry.update(extra, status=status, finished_at=time.time())
                    self._recent.insert(0, entry)
                    del self._recent[RECENT_JOBS:]

    def health(self) -> dict:
        """For the Status page: how the pool is doing, naming no folder."""
        with self._lock:
            return {
                'threads': len(self._threads),
                'alive': sum(t.is_alive() for t in self._threads),
                'running': len(self._running),
                'running_since': min((e['started_at'] for _k, e in self._running.values()), default=None),
                'waiting': len(self._pending),
                'waiting_since': min((e['queued_at'] for e in self._pending.values()), default=None),
                'started_at': self._started_at,
                'ended_at': self._ended_at,
                'failures': self._failures,
                'last_error': self._last_error,
            }

    def snapshot(self):
        """{running: [...], current: the first of them or None, queued, recent}."""
        with self._lock:
            listed = [e for e in self._pending.values() if e['kind'] != 'event']
            running = sorted((dict(e) for _k, e in self._running.values() if e['kind'] != 'event'),
                             key=lambda e: e['started_at'])
            return {'current': running[0] if running else None, 'running': running,
                    'queued': [dict(e) for e in listed],
                    'recent': [dict(e) for e in self._recent]}


def _describe(outcome):
    """A job's return value -> (status, fields for the activity entry)."""
    if isinstance(outcome, dict) and 'status' in outcome:
        return outcome['status'], {k: v for k, v in outcome.items() if k != 'status'}
    if isinstance(outcome, dict) and 'moved' in outcome:        # organize_folder's report
        return 'done', {'moved': len(outcome['moved']), 'skipped': len(outcome['skipped']),
                        'themes': len(outcome['themes'])}
    return 'done', {}


_worker = _Worker()


def download_for_dir(movie_dir):
    """The id of the download a movie folder belongs to, or None: one written
    into it as its own folder, or a folder pull that is it."""
    from backend.database import get_db
    movie_dir = Path(normalize(movie_dir))
    for d in get_db().find_download_for_dir(movie_dir):
        own = d.get('subfolder') or d.get('file')
        try:
            if own and destination_base(d) / own == movie_dir:
                return d['id']
        except Exception:  # noqa: BLE001 - a stale mapping must not stop a fetch
            continue
    return None


def _emit_theme(download_id, row):
    """Tell the downloads list a movie's theme changed (badge, live)."""
    if not download_id or not row:
        return
    try:
        from backend.database import get_db
        from backend.web_app import get_socketio
        socketio = get_socketio()
        download = get_db().get_download_by_id(download_id)
        if socketio and download:
            socketio.emit('download:theme', {'message_id': download['message_id'], 'theme': row})
    except Exception as e:  # noqa: BLE001 - a badge is not worth failing a fetch
        logger.debug(f"[theme] could not emit: {e}")


def _theme_job(movie_dir, name=None, force=False, download_id=None, url=None):
    """Fetch one theme and log it in `theme_downloads` - the row is written
    as `running` first, so the activity view lists it while yt-dlp works.
    A fetch with nothing to do (a theme already there, a recent miss) is
    reported but not logged: the table is what got fetched when."""
    from backend.database import get_db
    from datetime import datetime
    db = get_db()
    movie_dir = str(movie_dir)
    force = force or bool(url)
    if not force and (Path(movie_dir) / THEME_NAME).exists():
        return {'status': 'exists'}
    with _failed_lock:
        failed_at = None if force else _failed.get(movie_dir)
    if failed_at and time.time() - failed_at < THEME_RETRY_SECONDS:
        return {'status': 'recent_failure', 'retry_at': failed_at + THEME_RETRY_SECONDS}

    if download_id is None:
        download_id = download_for_dir(movie_dir)
    row = db.add_theme_download(movie_dir, download_id=download_id, status='running', forced=bool(force),
                                query=url or theme_query(name or Path(movie_dir).name))
    _emit_theme(download_id, row)
    detail = {}
    try:
        status = fetch_theme(movie_dir, name, force=force, detail=detail, url=url,
                             skip_ids=db.get_theme_video_ids(movie_dir) if force and not url else None)
    except Cancelled:
        _emit_theme(download_id, db.update_theme_download(
            row['id'], status='cancelled', error='Stopped by hand', finished_at=datetime.utcnow()))
        raise
    except Exception as e:  # noqa: BLE001 - the row must not stay "running"
        _emit_theme(download_id, db.update_theme_download(
            row['id'], status='error', error=str(e), finished_at=datetime.utcnow()))
        raise
    video = detail.get('video') or {}
    row = db.update_theme_download(
        row['id'], status=status, query=detail.get('query'), replaced=bool(detail.get('replaced')),
        video_id=video.get('id'), video_title=(video.get('title') or None) and video['title'][:500],
        video_url=video.get('url'), video_channel=video.get('channel'), duration=video.get('duration'),
        size=detail.get('size'), clip_start=detail.get('clip_start'), clip_from=detail.get('clip_from'),
        error=detail.get('error'), finished_at=datetime.utcnow())
    _emit_theme(download_id, row)
    if status == 'done':
        media_servers.path_changed(movie_dir)
    return {'status': status, 'theme_id': row['id'], 'download_id': download_id, **detail}


def request_theme(movie_dir, name=None, force=False, download_id=None, url=None):
    """Queue a theme fetch. With `force` an existing theme is replaced and a
    recent "nothing found" is ignored - the "fetch again" button; with `url`
    that exact video is taken - the picker."""
    if not force and not url and (Path(movie_dir) / THEME_NAME).exists():
        return False
    args = (str(movie_dir), name, force, download_id) + ((url,) if url else ())
    return _worker.submit(('theme', str(movie_dir)), _theme_job, *args,
                          name=name or Path(movie_dir).name, force=bool(force or url), url=url)


def theme_target(download: dict):
    """(movie folder, name) a download's theme belongs in, or (None, None) -
    for the downloads list's "pick a theme"."""
    if not download:
        return None, None
    movie_dir = movie_dir_for(download, 'done')
    if movie_dir is None:
        return None, None
    return movie_dir, download.get('file') if download.get('subfolder') else movie_dir.name


def request_organize(folder):
    return _worker.submit(('organize', normalize(folder)), organize_folder, normalize(folder))


def health() -> dict:
    return _worker.health()


def activity() -> dict:
    """What the worker is doing: {current, queued, recent}, each entry
    {id, kind: theme|organize, target, queued_at, started_at?, finished_at?,
    status?, ...}. A theme entry adds query, video {title, url, duration,
    channel}, error, replaced; an organize entry moved/skipped/themes counts."""
    return _worker.snapshot()


def handle_event(download: dict, phase: str):
    """Do this download's part: its theme, and with `include_existing` the
    rest of its folder. Called on the worker thread."""
    if not download or download.get('deleted_at') or download.get('audio'):
        return  # a song is never a movie, wherever it is saved
    base = destination_base(download)
    opts = options_for(base)
    if not opts['movie_folders']:
        return
    if opts['theme_song']:
        movie_dir = movie_dir_for(download, phase)
        if movie_dir is not None:
            name = download.get('file') if download.get('subfolder') else movie_dir.name
            request_theme(movie_dir, name, download_id=download.get('id'))
    if opts['include_existing']:
        request_organize(base)


def download_event(message_id, phase: str):
    """A download started or ended. Never raises and never blocks: the
    handlers call this from their event loops and transfer threads.

    A finished one is also announced to Jellyfin/Plex, whatever the folder's
    options (backend/media_servers.py)."""
    if phase == 'done':
        media_servers.download_finished(message_id)

    def run():
        from backend.database import get_db
        handle_event(get_db().get_download_by_message_id(message_id), phase)
    try:
        _worker.submit(('event', str(message_id), phase), run)
    except Exception as e:  # noqa: BLE001
        logger.error(f"[movie-folders] could not queue {phase} of {message_id}: {e}")
