"""Renaming a download on disk, with everything that points at it following.

Two entrances, one engine:

- `rename_download()` - the Rename action of the downloads list. Renames the
  file (or a folder pull's top folder), its sidecars, and the movie folder it
  has to itself.
- `rename_path()` - the file explorer's rename. Renames exactly the path it
  was given, then does the same bookkeeping for every download it affects.

A record doesn't store a path. It is *located* - `candidate_file_paths()` puts
`file` (and `subfolder`) under `dest_base`, the source's folder and the
defaults, and the first one that exists is the download's file. So "make the
record follow" means: find the records whose located path is the renamed one
(or below it), work out the fields that locate the new path, and check that
they really do. When the new place can't be derived from the settings any
more - a renamed destination folder, a same-named file in a folder that is
looked in first - `dest_base` pins it; the settings themselves are never
rewritten.

Order: every refusal comes before the first rename, then the disk, then one
database transaction. A failure at either step puts back what was renamed.
"""
import logging
import os
import re
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from backend import files as fs
from backend import movie_folders as mf
from backend.files import FsError
from backend.rename import MAX_NAME_BYTES, RenameError, file_extension, sanitize_filename

logger = logging.getLogger(__name__)

# One rename at a time: each plans against the disk and the records it saw.
_lock = threading.Lock()

# Above this many records (a renamed library folder) the clients are told to
# refetch instead of being sent one event per row.
BULK_EVENTS = 50

# Files that go with a video lying loose in a shared folder. In a folder of
# its own everything named after the movie goes with it.
SIDECAR_EXTS = {
    '.srt', '.vtt', '.ass', '.ssa', '.sub', '.idx', '.sup', '.smi', '.nfo',
    '.jpg', '.jpeg', '.png', '.webp', '.tbn', '.mka', '.ac3', '.eac3', '.dts',
    '.json', '.xml', '.description', '.lrc', '.edl',
}
SUBTITLE_EXTS = {'.srt', '.vtt', '.ass', '.ssa'}

_LONG_EXT = re.compile(r'\.[A-Za-z0-9]{1,10}$')
_CONTROL = re.compile(r'[\x00-\x1f\x7f]')

_REFUSALS = {
    'downloading': 'It is still downloading - rename it once it has finished',
    'waiting': 'It is waiting in the queue - rename it once it has finished',
    'paused': 'It is paused - its partial file is found by name, so finish it first',
    'stopped': 'It was stopped - its partial file is found by name, so finish it first',
    'failed': 'It failed - its partial file is found by name, so finish it first',
}


# --------------------------------------------------------------------------
# Locating records
# --------------------------------------------------------------------------

@dataclass
class Place:
    """Where a record's file is: `path` = `base`[/subfolder]/file."""
    path: Path
    base: Path
    in_subfolder: bool


class _Specs:
    """resolve_spec()'s folder for every record out of one read of the
    settings: locating thousands of records can't be two queries each."""

    def __init__(self, db):
        self.maps = {m['downloaded_from']: m.get('folder') for m in db.get_all_download_type_maps()}
        self.watched = [((w.get('path') or '').rstrip('/'), w.get('folder'))
                        for w in db.get_vps_watch_folders()]
        self._real = {}

    def spec(self, row):
        source = row.get('downloaded_from') or 'telegram'
        folder = self.maps.get(source)
        if source == 'vps':
            url = row.get('url') or ''
            best = max((w for w in self.watched if w[0] and (url == w[0] or url.startswith(w[0] + '/'))),
                       key=lambda w: len(w[0]), default=None)
            if best:
                folder = best[1] or folder
        return {'folder': folder}

    def places(self, row):
        """Every place the record's file can be, in the order it is looked for."""
        from backend.web_app.helpers import candidate_file_paths
        name = row.get('file')
        if not name:
            return []
        paths = candidate_file_paths(row, name, spec=self.spec(row))
        wrapped = len(paths) // 2 if row.get('subfolder') else 0
        return [Place(p, p.parent.parent if i < wrapped else p.parent, i < wrapped)
                for i, p in enumerate(paths)]

    def locate(self, row):
        return next((p for p in self.places(row) if p.path.exists()), None)

    def real(self, path: Path) -> Path:
        """The path with its folder's symlinks resolved, the last component
        left as it is (a rename acts on a link, not on what it points at)."""
        parent = str(path.parent)
        if parent not in self._real:
            self._real[parent] = os.path.realpath(parent)
        return Path(self._real[parent]) / path.name

    def same(self, a: Path, b: Path) -> bool:
        return a == b or self.real(a) == self.real(b)


class _Moves:
    """[(old, new)], most specific first -> where a path ends up."""

    def __init__(self, pairs, specs):
        self.pairs = [(Path(a), Path(b)) for a, b in pairs]
        self.specs = specs

    def _one(self, path):
        for old, new in self.pairs:
            if path == old:
                return new
            if old in path.parents:
                return new / path.relative_to(old)
        return None

    def target(self, path: Path):
        """The path after the rename, or None when it isn't affected."""
        return self._one(path) or self._one(self.specs.real(path))


def _unfinished_paths(row, specs):
    """Where an unfinished download has bytes: the file itself, or yt-dlp's
    `<stem>.f137.mp4.part` beside it. One that is running or queued also
    counts the places it is about to write to."""
    from backend.config import DOWNLOAD_DIR
    places = [p.path for p in specs.places(row)]
    if not places:
        return []
    if (row.get('downloaded_from') or 'telegram') == 'telegram':
        places += [DOWNLOAD_DIR / kind / row['file'] for kind in ('Images', 'Documents')]
    if row.get('audio'):
        # Its bytes are in a work folder; a file of its name is another song
        from backend.audio import work_dir
        folder = work_dir(row)
        places = [folder] if folder else []
    out = [p for p in places if os.path.lexists(p)]
    stem = _split(row['file'])[0] + '.'
    for parent in {p.parent for p in places}:
        try:
            out += [parent / n for n in os.listdir(parent)
                    if n.startswith(stem) and n.lower().endswith(mf.PARTIAL_SUFFIXES)]
        except OSError:
            continue
    if row.get('status') not in ('failed', 'stopped'):
        base = mf.destination_base(row)
        out.append(base / row['subfolder'] / row['file'] if row.get('subfolder') else base / row['file'])
    return out


def _scan(pairs, specs):
    """What a rename affects -> (followers, blockers, clashes).

    followers: [(row, Place, new path)] - finished downloads located at or
    below a renamed path. blockers: [(row, reason)] - unfinished ones with
    bytes there (they are found by name, so a resume would start over beside
    the renamed partial). clashes: unfinished ones that would write to, or
    resume onto, one of the new names."""
    from backend.database import get_db
    moves = _Moves(pairs, specs)
    olds = [old for old, _new in moves.pairs]
    old_names = {p.name for p in olds}
    new_paths = {str(new) for _old, new in moves.pairs}
    new_names = {new.name for _old, new in moves.pairs}
    dirs = [old for old in olds if old.is_dir()]
    base_hit = {}

    def base_affected(row):
        """Is one of the folders this record is looked for in at or below a
        renamed folder? Cached per folder set, so it is a dict lookup for
        most of the library."""
        if not dirs:
            return False
        spec = specs.spec(row)
        key = (row.get('downloaded_from') == 'vps', row.get('dest_base'), spec['folder'])
        if key not in base_hit:
            from backend.web_app.helpers import candidate_file_paths
            probe = {**row, 'subfolder': None}
            base_hit[key] = any(moves.target(p) is not None
                                for p in candidate_file_paths(probe, 'x', spec=spec))
        return base_hit[key]

    followers, blockers, clashes, shared = [], [], [], set()
    unfinished = []
    for row in get_db().get_download_locations():
        name = row.get('file')
        if not name:
            continue
        if row.get('status') != 'done':
            stem = _split(name)[0] + '.'
            if (name in old_names or name in new_names or row.get('subfolder') in old_names
                    or any(n.startswith(stem) for n in old_names) or base_affected(row)):
                unfinished.append(row)
            continue
        if not (name in old_names or row.get('subfolder') in old_names or base_affected(row)):
            continue
        place = specs.locate(row)
        new = moves.target(place.path) if place else None
        if new is not None:
            followers.append((row, place, new))
            shared.add(str(specs.real(place.path)))

    for row in unfinished:
        idle = row.get('status') in ('failed', 'stopped')
        hits = [p for p in _unfinished_paths(row, specs) if moves.target(p) is not None]
        if idle:
            # A failed attempt at a file that was fetched again since: the
            # bytes are the finished download's.
            hits = [p for p in hits if str(specs.real(p)) not in shared]
        if hits:
            blockers.append((row, f'"{row["file"]}" is {row.get("status")} and its file is in the way - '
                                  + ('finish it or remove it from the list first' if idle
                                     else 'try again once it has finished')))
        elif any(str(p.path) in new_paths or str(specs.real(p.path)) in new_paths
                 for p in specs.places(row)):
            clashes.append((row, f'"{row["file"]}" is the name of another download ({row.get("status")})'))
    return followers, blockers, clashes


def _follow(row, place: Place, new: Path, moves: _Moves, specs: _Specs):
    """The record fields that locate the file at its new path."""
    fields = {'file': new.name}
    if place.in_subfolder:
        fields['subfolder'], base = new.parent.name, new.parent.parent
    else:
        fields['subfolder'], base = None, new.parent
    trial = {**row, **fields}

    def resolves():
        for p in specs.places(trial):
            if specs.same(p.path, new):
                return True
            # Something else is found first (what is being renamed away won't be)
            if p.path.exists() and moves.target(p.path) is None:
                return False
        return False

    if not resolves():
        fields['dest_base'] = trial['dest_base'] = str(base)
        if not resolves():
            raise FsError(f'"{row["file"]}" in the downloads list could not follow this rename', 409)
    if row.get('file_deleted'):
        fields['file_deleted'] = False
    return fields


def _keep_projection(row, fields):
    """A VR layout guessed from the filename must survive losing its tags:
    pin what the old name said when the new one says nothing. -> a note for
    the user when a lens profile can't be kept."""
    from backend.database import get_db
    from backend.vr import detect_projection, projection_for
    old, new = row['file'], fields['file']
    if old == new or not mf.is_video_name(new):
        return None
    if detect_projection(old)[0] == 'flat' or detect_projection(new)[0] != 'flat':
        return None
    full = get_db().get_download_by_id(row['id'])
    projection, lens, _fov = projection_for(full)
    if projection == 'flat':
        return None
    if not full.get('vr_projection'):
        fields['vr_projection'] = projection
    if projection.startswith('fisheye-') and lens and lens != 'FISHEYE':
        return f'The new name no longer says {lens}, so the video is drawn as a plain 180° fisheye'
    return None


# --------------------------------------------------------------------------
# Doing it
# --------------------------------------------------------------------------

def _taken(src: Path, dst: Path) -> bool:
    """Whether `dst` is somebody else. On a case-insensitive disk `abc.mkv`
    *is* `ABC.mkv`, so there an existing `dst` may be `src` itself; the
    folder's own listing tells the two apart (hard links included)."""
    if not os.path.lexists(dst):
        return False
    try:
        if dst.name in os.listdir(dst.parent):
            return True
        return not os.path.samefile(src, dst)
    except OSError:
        return True


def _move(src: Path, dst: Path):
    """Rename, never over anything."""
    if _taken(src, dst):
        raise FsError(f'"{dst.name}" already exists here', 409)
    if not os.path.lexists(dst):
        os.rename(src, dst)
        return
    # Same file, other case: some filesystems ignore a rename onto itself
    tmp = src.with_name(f'.downlee-{uuid.uuid4().hex}')
    os.rename(src, tmp)
    try:
        os.rename(tmp, dst)
    except OSError:
        os.rename(tmp, src)
        raise


def _reason(e):
    if isinstance(e, FsError):
        return e.message
    return getattr(e, 'strerror', None) or str(e)


def _undo(done, reason, status):
    """Put back what was renamed and raise."""
    stuck = []
    for src, dst in reversed(done):
        try:
            _move(dst, src)
        except (OSError, FsError) as e:
            logger.error("rename: could not put %s back to %s: %s", dst, src, e)
            stuck.append(str(dst))
    if stuck:
        raise FsError(f'{reason}. Undoing it failed too - left as: {", ".join(stuck)}', 500)
    raise FsError(reason, status)


@contextmanager
def _held(paths):
    """Keep the movie-folder worker off these paths."""
    try:
        with mf.hold(paths):
            yield
    except mf.FolderBusy as e:
        raise FsError(str(e), 409)


def _apply(steps, pairs, specs, followers):
    """Disk, then the records and theme rows in one transaction, then tell
    everyone. -> (updated rows, note)"""
    from backend.database import get_db
    db = get_db()
    moves = _Moves(pairs, specs)
    updates, note = {}, None
    dirs = [(old, new) for old, new in moves.pairs if old.is_dir()]
    theme_dirs = dict((str(old), str(new)) for old, new in dirs)
    for row, place, new in followers:
        fields = _follow(row, place, new, moves, specs)
        note = _keep_projection(row, fields) or note
        updates[row['id']] = fields
        if dirs:
            # The theme log names folders the way the record does, which may
            # be through a symlink the renamed path doesn't show
            old_dir = place.path.parent if place.in_subfolder else place.path
            new_dir = new.parent if place.in_subfolder else new
            if old_dir != new_dir:
                theme_dirs.setdefault(str(old_dir), str(new_dir))

    done = []
    try:
        for src, dst in steps:
            _move(src, dst)
            done.append((src, dst))
    except FsError as e:
        _undo(done, e.message, e.status)
    except OSError as e:
        denied = isinstance(e, PermissionError)
        _undo(done, _reason(e), 403 if denied else 404 if isinstance(e, FileNotFoundError) else 500)
    try:
        rows = db.apply_rename(updates, list(theme_dirs.items()))
    except Exception as e:  # noqa: BLE001 - whatever it was, the disk must not stay ahead
        logger.exception("rename: the records could not be updated")
        _undo(done, f'The downloads list could not be updated ({e.__class__.__name__}), '
                    'so nothing was renamed', 500)
    for old, new in dirs:
        mf.folder_renamed(old, new)
    _emit(rows)
    if rows:
        # The folder around it: a media server has to notice the old name is
        # gone as well as the new one
        from backend import media_servers
        media_servers.path_changed(pairs[-1][1].parent)
    for src, dst in steps:
        logger.info("Renamed %s -> %s", src, dst)
    return rows, note


def _emit(rows):
    """`download:renamed` per record, or one `{bulk: true}` for a whole
    library folder. Never raises: the rename has happened."""
    try:
        from backend.database import get_db
        from backend.web_app import get_socketio
        socketio = get_socketio()
        if not socketio or not rows:
            return
        if len(rows) > BULK_EVENTS:
            socketio.emit('download:renamed', {'bulk': True, 'count': len(rows)})
            return
        themes = get_db().get_latest_themes([r['id'] for r in rows])
        for r in rows:
            socketio.emit('download:renamed', {
                'id': r['id'], 'message_id': str(r['message_id']) if r['message_id'] else None,
                'file': r['file'], 'subfolder': r['subfolder'], 'file_deleted': r['file_deleted'],
                'theme': themes.get(r['id']),
            })
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not announce a rename: %s", e)


# --------------------------------------------------------------------------
# Destinations
# --------------------------------------------------------------------------

def destinations_in(folder: Path):
    """Folders DownLee is set up to write to that are `folder` or inside it:
    [(path, who)]. A secured source is counted, not named."""
    from backend.config import DOWNLOAD_DIR
    from backend.web_app.routes.folder_options import configured_destinations
    named = {d['path']: ', '.join(d['sources']) for d in configured_destinations(False)}
    found = {d['path']: named.get(d['path'], 'a hidden source') for d in configured_destinations(True)}
    for path in mf.all_options():
        found.setdefault(path, 'the movie folder options')
    found.setdefault(str(DOWNLOAD_DIR), 'DownLee')
    real = Path(os.path.realpath(folder))
    out = []
    for path, who in found.items():
        p = Path(os.path.realpath(path))
        if p == real or real in p.parents:
            out.append((path, who))
    return sorted(out)


# --------------------------------------------------------------------------
# From the downloads list
# --------------------------------------------------------------------------

@dataclass
class Target:
    download: dict
    path: Path
    is_dir: bool
    stem: str
    ext: str
    folder: Path = None              # the movie folder that is renamed along
    sidecars: list = field(default_factory=list)


def _split(name):
    """(stem, extension) - the extension is what a rename keeps."""
    ext = file_extension(name)
    if not ext:
        m = _LONG_EXT.search(name)      # .torrent, .webmanifest
        ext = m.group(0) if m else ''
    return (name[:-len(ext)], ext) if ext and len(ext) < len(name) else (name, '')


def _sidecars(video: Path, own_folder: bool):
    """Files named after this video: `ABC.en.srt`, `ABC.nfo`,
    `ABC-poster.jpg`. Not those of a longer-named neighbour (`ABC-2.srt`
    beside `ABC-2.mkv`), and none at all when a second video has the very
    same stem - they are as much its own."""
    if not mf.is_video_name(video.name):
        return []
    stem = _split(video.name)[0]
    try:
        entries = [e for e in video.parent.iterdir() if e != video and e.is_file()]
    except OSError:
        return []
    others = [_split(e.name)[0] for e in entries if mf.is_video_name(e.name)]
    if stem in others:
        return []

    def belongs(name, to):
        return name.startswith(to) and name[len(to):len(to) + 1] in ('.', '-')

    out = []
    for e in entries:
        ext = e.suffix.lower()
        if mf.is_video_name(e.name) or e.name.lower().endswith(mf.PARTIAL_SUFFIXES):
            continue
        # The player also takes "ABC en.srt" and "ABC_en.srt" for a track
        loose = ext in SUBTITLE_EXTS and e.name.startswith(stem) and e.name[len(stem):len(stem) + 1] in ' _('
        if not (belongs(e.name, stem) or loose) or not (own_folder or ext in SIDECAR_EXTS):
            continue
        if any(len(o) > len(stem) and e.name.startswith(o) and e.name[len(o)] in '.-_ (' for o in others):
            continue
        out.append(e)
    return sorted(out)


def _holds_only(folder: Path, video: Path, specs) -> bool:
    """Nothing in the movie folder but this movie: no other video at any
    depth, no other download's file (finished or not)."""
    for root, _dirs, names in os.walk(folder):
        if any(mf.is_video_name(n) and Path(root) / n != video for n in names):
            return False
    followers, blockers, _clashes = _scan([(folder, folder)], specs)
    return not blockers and all(specs.same(place.path, video) for _row, place, _new in followers)


def inspect(download_id) -> Target:
    """What renaming this download would touch, or the reason it can't be
    (FsError). The path comes from the record alone."""
    from backend.database import get_db
    db = get_db()
    d = db.get_download_by_id(download_id)
    if not d or d.get('deleted_at'):
        raise FsError('Download not found', 404)
    if d.get('status') != 'done':
        raise FsError(_REFUSALS.get(d.get('status'), 'Only a finished download can be renamed'), 409)
    specs = _Specs(db)
    place = specs.locate(d)
    if place is None:
        raise FsError('Its file is no longer on disk', 404)
    fs.guard_target(specs.real(place.path))
    is_dir = place.path.is_dir()
    stem, ext = (place.path.name, '') if is_dir else _split(place.path.name)
    target = Target(d, place.path, is_dir, stem, ext)
    if is_dir:
        used = destinations_in(place.path)
        if used:
            raise FsError(f'{used[0][0]} is a download folder ({used[0][1]}) - change it in Settings first', 409)
        return target
    if place.in_subfolder and place.path.parent.name in (stem, stem.strip()):
        folder = place.path.parent
        if (not os.path.ismount(folder) and not folder.is_symlink() and not destinations_in(folder)
                and _holds_only(folder, place.path, specs)):
            target.folder = folder
    target.sidecars = _sidecars(place.path, own_folder=target.folder is not None)
    return target


def describe(download_id) -> dict:
    """For the rename dialog: the editable part, the fixed extension, and
    what goes along."""
    t = inspect(download_id)
    return {
        'name': t.stem, 'ext': t.ext, 'is_dir': t.is_dir, 'path': str(t.path),
        'folder': t.folder.name if t.folder else None,
        'sidecars': [s.name for s in t.sidecars],
    }


def clean_name(raw, ext='') -> str:
    """The new stem, or FsError. Unsafe input is refused; characters that are
    merely illegal on a Windows share are dropped, as for every download."""
    if not isinstance(raw, str):
        raise FsError('A name is required')
    name = raw.strip()
    if _CONTROL.search(raw.strip(' ')) or '/' in name or '\\' in name:
        raise FsError('A name cannot contain slashes or control characters')
    if ext and name.lower().endswith(ext.lower()):
        name = name[:-len(ext)].strip()         # typed with its extension
    if not name.strip('. '):
        raise FsError('A name is required')
    if len((name + ext).encode('utf-8')) > MAX_NAME_BYTES:
        raise FsError('That name is too long')
    try:
        return sanitize_filename(name)
    except RenameError:
        raise FsError('That name has no usable characters')


def rename_download(download_id, raw_name) -> dict:
    """Rename a finished download from the list.
    -> {renamed, download, path, folder, sidecars, note}"""
    from backend.database import get_db
    with _lock:
        first = inspect(download_id)
        clean_name(raw_name, first.ext)
        with _held([first.folder or first.path, first.path]):
            # Looked at again now that nothing else moves files here
            t = inspect(download_id)
            stem = clean_name(raw_name, t.ext)
            name = stem + t.ext
            if name == t.path.name:
                return {'renamed': False, 'download': t.download, 'path': str(t.path),
                        'folder': None, 'sidecars': 0, 'note': None}
            steps = [(t.path, t.path.with_name(name))]
            steps += [(s, s.with_name(stem + s.name[len(t.stem):])) for s in t.sidecars]
            pairs = list(steps)
            if t.folder:
                new_folder = t.folder.with_name(stem)
                pairs = [(a, new_folder / b.name) for a, b in steps] + [(t.folder, new_folder)]
                steps.append((t.folder, new_folder))
            for src, dst in steps:
                if len(dst.name.encode('utf-8')) > MAX_NAME_BYTES:
                    raise FsError(f'That name is too long for "{src.name}"')
                if _taken(src, dst):
                    raise FsError(f'"{dst.name}" already exists here', 409)
            specs = _Specs(get_db())
            followers, blockers, clashes = _scan(pairs, specs)
            if blockers or clashes:
                raise FsError((blockers + clashes)[0][1], 409)
            rows, note = _apply(steps, pairs, specs, followers)
        mine = next((r for r in rows if r['id'] == t.download['id']), None)
        return {'renamed': True, 'download': mine, 'path': str(pairs[0][1]),
                'folder': stem if t.folder else None, 'sidecars': len(t.sidecars), 'note': note}


# --------------------------------------------------------------------------
# From the file explorer
# --------------------------------------------------------------------------

def rename_path(raw_path, new_name) -> dict:
    """The explorer's rename: this path and nothing else, plus the records
    that point at it or below it. -> {entry, downloads, warnings}

    A folder something is set up to download into may be renamed, as before:
    finished downloads follow, the setting keeps the old path (and the next
    download creates it again) - `warnings` says so."""
    from backend.database import get_db
    path = fs.resolve_path(raw_path, follow=False)
    fs.guard_target(path)
    target = path.parent / fs._safe_name(new_name)
    with _lock:
        if target == path:
            return {'entry': fs.stat_entry(path), 'downloads': 0, 'warnings': []}
        is_dir = path.is_dir()
        with _held([path]):
            specs = _Specs(get_db())
            pairs = [(path, target)]
            followers, blockers, clashes = _scan(pairs, specs)
            if blockers or (followers and clashes):
                raise FsError((blockers + clashes)[0][1], 409)
            if not followers and not is_dir:
                return {'entry': fs.rename(raw_path, new_name), 'downloads': 0, 'warnings': []}
            warnings = [f'{old} is still where {who} saves - change it in Settings'
                        for old, who in (destinations_in(path) if is_dir else [])]
            rows, note = _apply(pairs, pairs, specs, followers)
        return {'entry': fs.stat_entry(target), 'downloads': len(rows),
                'warnings': warnings + ([note] if note else [])}
