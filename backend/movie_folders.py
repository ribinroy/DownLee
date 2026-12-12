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
from pathlib import Path

logger = logging.getLogger(__name__)

SETTING_KEY = 'folder_options'
OPTION_KEYS = ('movie_folders', 'theme_song', 'include_existing')
THEME_NAME = 'theme.mp3'
# A theme is a song, not a two-hour soundtrack compilation or a 5-second clip.
THEME_MIN_SECONDS = 30
THEME_MAX_SECONDS = 600
THEME_TIMEOUT = 300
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


def _run(cmd, timeout):
    """subprocess.run, separate so the tests can fake yt-dlp."""
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def fetch_theme(movie_dir, name: str = None) -> str:
    """Download the theme of the movie in `movie_dir` as `theme.mp3`.

    -> 'exists' | 'done' | 'not_found' | 'failed' | 'recent_failure' | 'no_title'.
    The first YouTube result of the right length wins. Fetched into a hidden
    temp folder and moved into place at the end, so a half-converted file is
    never left under the name a media server picks up."""
    movie_dir = Path(movie_dir)
    target = movie_dir / THEME_NAME
    if target.exists():
        return 'exists'
    key = str(movie_dir)
    with _failed_lock:
        failed_at = _failed.get(key)
    if failed_at and time.time() - failed_at < THEME_RETRY_SECONDS:
        return 'recent_failure'
    query = theme_query(name or movie_dir.name)
    if not query:
        return 'no_title'

    movie_dir.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix='.theme-', dir=movie_dir))
    try:
        cmd = [
            _ytdlp_path(), f'ytsearch5:{query}',
            '--match-filter', f'duration >= {THEME_MIN_SECONDS} & duration <= {THEME_MAX_SECONDS}',
            '--max-downloads', '1', '--no-playlist', '--no-mtime',
            '-x', '--audio-format', 'mp3', '--audio-quality', '0',
            '--js-runtimes', 'node', '--socket-timeout', '30',
            '-o', str(tmp / 'theme.%(ext)s'),
        ]
        try:
            result = _run(cmd, THEME_TIMEOUT)
        except (OSError, subprocess.SubprocessError) as e:
            logger.warning(f"[theme] yt-dlp could not run for {movie_dir}: {e}")
            result = None
        got = tmp / THEME_NAME
        if got.exists() and got.stat().st_size > 0:
            os.replace(got, target)
            logger.info(f"[theme] {query!r} -> {target}")
            return 'done'
        with _failed_lock:
            _failed[key] = time.time()
        if result is not None:
            logger.info(f"[theme] nothing usable for {query!r} (exit {result.returncode})")
            return 'not_found'
        return 'failed'
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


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
        for entry in sorted(folder.iterdir()):
            if (entry.is_dir() and not entry.name.startswith('.') and not is_episode(entry.name)
                    and not (entry / THEME_NAME).exists() and str(entry) not in active
                    and _holds_video(entry)):
                report['themes'].append(str(entry))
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

class _Worker:
    """One thread, one job at a time: yt-dlp searches and file moves are
    cheap to serialise and expensive to run twenty at once. Duplicate jobs
    already waiting are dropped."""

    def __init__(self):
        self._q = queue.Queue()
        self._pending = set()
        self._lock = threading.Lock()
        self._thread = None

    def submit(self, key, fn, *args):
        with self._lock:
            if key in self._pending:
                return False
            self._pending.add(key)
            if not self._thread or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, name='movie-folders', daemon=True)
                self._thread.start()
        self._q.put((key, fn, args))
        return True

    def _loop(self):
        while True:
            key, fn, args = self._q.get()
            with self._lock:
                self._pending.discard(key)
            try:
                fn(*args)
            except Exception as e:  # noqa: BLE001 - one bad job must not kill the worker
                logger.error(f"[movie-folders] {key}: {e}")


_worker = _Worker()


def request_theme(movie_dir, name=None):
    if (Path(movie_dir) / THEME_NAME).exists():
        return False
    return _worker.submit(('theme', str(movie_dir)), fetch_theme, str(movie_dir), name)


def request_organize(folder):
    return _worker.submit(('organize', normalize(folder)), organize_folder, normalize(folder))


def handle_event(download: dict, phase: str):
    """Do this download's part: its theme, and with `include_existing` the
    rest of its folder. Called on the worker thread."""
    if not download or download.get('deleted_at'):
        return
    base = destination_base(download)
    opts = options_for(base)
    if not opts['movie_folders']:
        return
    if opts['theme_song']:
        movie_dir = movie_dir_for(download, phase)
        if movie_dir is not None:
            name = download.get('file') if download.get('subfolder') else movie_dir.name
            request_theme(movie_dir, name)
    if opts['include_existing']:
        request_organize(base)


def download_event(message_id, phase: str):
    """A download started or ended. Never raises and never blocks: the
    handlers call this from their event loops and transfer threads."""
    def run():
        from backend.database import get_db
        handle_event(get_db().get_download_by_message_id(message_id), phase)
    try:
        _worker.submit(('event', str(message_id), phase), run)
    except Exception as e:  # noqa: BLE001
        logger.error(f"[movie-folders] could not queue {phase} of {message_id}: {e}")
