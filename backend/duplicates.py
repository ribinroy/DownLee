"""Duplicate finder: files with identical content on the local disks.

One background scan at a time, kept in memory (like the explorer's copy jobs),
so a reload or another device sees the same progress and the same results; a
service restart drops them.

A scan narrows down in stages - same size, then the same first and last 64 KB,
then the same hash of the **whole** content - and only the last stage makes a
group. Nothing weaker is ever reported, so nothing weaker can be deleted.

Deleting is the dangerous half. `delete()` only takes paths the scan reported,
always leaves a copy of each group, and right before each file goes compares it
*and* a surviving copy with what was hashed. The delete itself is
`files.delete()`, so the explorer's guards, read-only mode and trash apply.
"""
import ctypes
import hashlib
import os
import platform
import stat as stat_module
import threading
import time
import uuid

from backend import files as fs
from backend.config import BASE_DIR, SCREENSHOTS_DIR

DEFAULT_MIN_SIZE = 50 * 1024 * 1024
EDGE = 64 * 1024
CHUNK = 4 * 1024 * 1024
# Changed this recently = possibly still being written; left out of the scan.
SETTLE_SECONDS = 120
# Rest this fraction of each read's own duration. A read that took long means
# the disk is busy, so the scan backs off most exactly when it is in the way.
REST_RATIO = 0.25
MAX_REST = 0.5

RUNNING = ('walking', 'comparing', 'hashing')

PARTIAL_SUFFIXES = ('.part', '.ytdl', '.partial', '.tmp', '.!qb', '.aria2', '.crdownload', '.filepart')
# Every dot-folder is skipped while walking; these are never scanned even when
# picked by hand, because what is in them is already deleted.
TRASH_NAMES = {'.downlee-trash', '.trash', '.trashes', '$recycle.bin', '#recycle', '@recycle', 'recycler'}
SYSTEM_DIRS = {'system volume information', 'lost+found', '@eadir'}

# Not a local disk, or a second view of files that live on another one
# (mergerfs, bindfs, overlay): there the same file shows up under two inodes,
# looks like a duplicate of itself, and deleting "one" would delete both.
NETWORK_FS = {'nfs', 'nfs4', 'cifs', 'smb3', 'smbfs', 'ncpfs', 'afs', 'ceph', '9p', 'glusterfs', 'davfs'}
STACKED_FS = {'overlay', 'aufs', 'unionfs', 'ecryptfs'}
# Inode numbers here are made up on the fly and change when the cache is
# dropped, so they can't identify a file. No hard links exist on these either.
UNSTABLE_INODE_FS = {'vfat', 'exfat', 'msdos'}


class Busy(fs.FsError):
    def __init__(self, message):
        super().__init__(message, 409)


class _Cancelled(Exception):
    pass


class _Changed(Exception):
    """The file is no longer the one that was listed."""


# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------

def _within(path, folders):
    """Whether `path` is one of `folders` or lies below one (a set of paths)."""
    while True:
        if path in folders:
            return True
        parent = os.path.dirname(path)
        if parent == path:
            return False
        path = parent


def _is_trash_name(name):
    low = name.lower()
    return low in TRASH_NAMES or low.startswith('.trash-')


def in_trash(path):
    if any(_is_trash_name(part) for part in path.split('/')):
        return True
    return '/.local/share/Trash/' in path + '/'


def _skipped_mount(mountpoint, fstype):
    if fstype in NETWORK_FS or fstype.startswith('fuse.'):
        return True
    if fstype in STACKED_FS:
        return mountpoint != '/'      # a container's own root is an overlay
    return fstype in fs.PSEUDO_FS and fstype not in ('tmpfs', 'ramfs')


class _Mounts:
    """Which mount points the walk stays out of, and which filesystems have no
    stable inode numbers."""

    def __init__(self):
        self.skip = set()
        self.unstable = set()         # st_dev
        table = {}
        for device, mountpoint, fstype in fs._read_mounts():
            table[mountpoint] = (device, fstype)      # the last mount on top wins
        seen_fat = set()
        for mountpoint, (device, fstype) in table.items():
            if _skipped_mount(mountpoint, fstype):
                self.skip.add(mountpoint)
            elif fstype in UNSTABLE_INODE_FS:
                # A second mount of the same FAT disk can't be told apart by
                # inode, so only the first one is looked at.
                if device in seen_fat:
                    self.skip.add(mountpoint)
                    continue
                seen_fat.add(device)
                try:
                    self.unstable.add(os.stat(mountpoint).st_dev)
                except OSError:
                    self.skip.add(mountpoint)


class Visibility:
    """The hidden rule. `folders` maps a configured destination to whether only
    secured sources point at it - the nearest one above a file decides - and
    `paths` are the files/folders of hidden downloads that landed elsewhere."""

    def __init__(self, folders=None, paths=()):
        self.folders = {os.path.realpath(p): bool(s) for p, s in (folders or {}).items()}
        self.paths = {os.path.realpath(p) for p in paths}
        self._ids = set()
        for path, secured in self.folders.items():
            if secured:
                try:
                    st = os.stat(path)
                    self._ids.add((st.st_dev, st.st_ino))
                except OSError:
                    pass

    def hidden(self, path):
        if self.paths and _within(path, self.paths):
            return True
        if not self.folders:
            return False
        probe = path
        while True:
            if probe in self.folders:
                return self.folders[probe]
            parent = os.path.dirname(probe)
            if parent == probe:
                return False
            probe = parent

    def is_alias(self, folder, st):
        """A secured folder reached under another name (a bind mount), which
        `hidden()` can't tell from the path."""
        return (st.st_dev, st.st_ino) in self._ids and folder not in self.folders


def check_folders(raw_folders):
    """Resolve and vet the chosen folders. Raises FsError."""
    if not isinstance(raw_folders, list) or not raw_folders:
        raise fs.FsError('Pick at least one folder to scan')
    mounts = _Mounts()
    out = []
    for raw in raw_folders:
        if not isinstance(raw, str):
            raise fs.FsError('folders must be a list of paths')
        if raw.startswith('vps:'):
            raise fs.FsError('Only local disks can be scanned, not the VPS')
        path = fs.resolve_path(raw)
        text = str(path)
        if not path.is_dir():
            raise fs.FsError(f'{text} is not a folder')
        if in_trash(text):
            raise fs.FsError(f'{text} is a trash folder')
        if _within(text, set(fs.PROTECTED_ROOTS)):
            raise fs.FsError(f'{text} belongs to the operating system')
        if _within(text, mounts.skip):
            raise fs.FsError(f'{text} is a network or combined mount - scan the disk itself')
        if text not in out:
            out.append(text)
    return sorted(out)


# --------------------------------------------------------------------------
# What must be left alone
# --------------------------------------------------------------------------

def _transfer_sources():
    """Items an explorer copy/move is working on. A move deletes its source at
    the end, so while it runs that source is no copy to rely on: removing the
    finished target as "the duplicate" would lose both."""
    from backend import file_transfers
    out = set()
    for job in file_transfers.list_jobs():
        if job['status'] in file_transfers.ACTIVE:
            out.update(os.path.join(os.path.realpath(os.path.dirname(p)), os.path.basename(p.rstrip('/')))
                       for p in job['paths'])
    return out


def _download_paths():
    """Files and folders of downloads that aren't finished."""
    from backend.movie_folders import _active_paths
    return {os.path.realpath(p) for p in _active_paths()}


def busy_paths():
    return _download_paths() | _transfer_sources()


# --------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------

def _lower_priority():
    """Idle I/O class and nice 19 for the calling thread only (both are per
    thread on Linux). Best effort: the pauses between reads are what is left
    where the disk's scheduler ignores I/O classes."""
    tid = threading.get_native_id()
    try:
        os.setpriority(os.PRIO_PROCESS, tid, 19)
    except (OSError, AttributeError):
        pass
    number = {'x86_64': 251, 'aarch64': 30, 'armv7l': 314, 'riscv64': 30}.get(platform.machine())
    if number is None:
        return
    try:
        who_process, idle_class = 1, 3 << 13
        ctypes.CDLL(None, use_errno=True).syscall(number, who_process, 0, idle_class)
    except (OSError, AttributeError):
        pass


class Copy:
    """One file on disk, as it was when listed. `paths` holds every hard link
    the scan came across - they share the space, so they are one copy.
    `secured`: found through another name of a secured folder."""
    __slots__ = ('paths', 'size', 'mtime_ns', 'dev', 'ino', 'nlink', 'stable', 'secured', 'gone')

    def __init__(self, path, st, stable=True, secured=False):
        self.paths = [path]
        self.size = st.st_size
        self.mtime_ns = st.st_mtime_ns
        self.dev = st.st_dev
        self.ino = st.st_ino
        self.nlink = st.st_nlink
        self.stable = stable
        self.secured = secured
        self.gone = False

    @property
    def path(self):
        return self.paths[0]

    def matches(self, st):
        return (stat_module.S_ISREG(st.st_mode) and st.st_size == self.size
                and st.st_mtime_ns == self.mtime_ns and st.st_dev == self.dev
                and (not self.stable or st.st_ino == self.ino))


def _open(copy, path=None):
    fd = os.open(path or copy.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    if not copy.matches(os.fstat(fd)):
        os.close(fd)
        raise _Changed()
    return fd


def _read_exact(fd, length, offset):
    out = b''
    while len(out) < length:
        block = os.pread(fd, length - len(out), offset + len(out))
        if not block:
            raise _Changed()
        out += block
    return out


def quick_digest(copy, path=None):
    """Hash of the first and last 64 KB. Rules files out, never in."""
    fd = _open(copy, path)
    try:
        h = hashlib.blake2b(digest_size=32)
        h.update(_read_exact(fd, min(EDGE, copy.size), 0))
        if copy.size > EDGE:
            h.update(_read_exact(fd, min(EDGE, copy.size - EDGE), max(EDGE, copy.size - EDGE)))
        return h.digest()
    finally:
        os.close(fd)


def full_digest(copy, on_chunk=None):
    """Hash of every byte. `on_chunk(bytes, seconds)` runs after each read."""
    fd = _open(copy)
    try:
        h = hashlib.blake2b(digest_size=32)
        offset = 0
        while offset < copy.size:
            t0 = time.monotonic()
            block = os.pread(fd, min(CHUNK, copy.size - offset), offset)
            if not block:
                raise _Changed()
            h.update(block)
            try:
                # Read once, never again: don't push other files out of the cache
                os.posix_fadvise(fd, offset, len(block), os.POSIX_FADV_DONTNEED)
            except (OSError, AttributeError):
                pass
            offset += len(block)
            if on_chunk:
                on_chunk(len(block), time.monotonic() - t0)
        if not copy.matches(os.fstat(fd)):
            raise _Changed()          # written to while it was being read
        return h.digest()
    finally:
        os.close(fd)


# --------------------------------------------------------------------------
# The scan
# --------------------------------------------------------------------------

class Group:
    """Copies with the same content, confirmed by a full hash of each."""

    def __init__(self, digest, quick, copies):
        self.id = digest.hex()[:20]
        self.quick = quick
        self.size = copies[0].size
        self.copies = copies


def reclaimable(size, copies):
    """What deleting all but one frees. A copy with other hard links frees
    nothing, so it can only be the one that stays."""
    return size * min(sum(1 for c in copies if c.nlink == 1), len(copies) - 1)


class Scan:
    def __init__(self, folders, min_size, include_hidden=False, visibility=None, busy=busy_paths):
        self.id = uuid.uuid4().hex[:12]
        self.folders = folders
        self.min_size = max(1, int(min_size))
        self.include_hidden = include_hidden
        self.visibility = visibility or Visibility()
        self._busy = busy
        self.phase = 'walking'
        self.error = None
        self.current = None
        self.seen_files = 0
        self.seen_dirs = 0
        self.done_files = 0
        self.total_files = 0
        self.done_bytes = 0
        self.total_bytes = 0
        self.skipped = {'unreadable': 0, 'changed': 0, 'recent': 0, 'busy': 0}
        self.groups = []
        self.started_at = time.time()
        self.finished_at = None
        self._hash_started = None
        self._cancel = threading.Event()

    @property
    def running(self):
        return self.finished_at is None

    def cancel(self):
        self._cancel.set()

    def run(self):
        phase = 'done'
        try:
            self._scan()
        except _Cancelled:
            phase = 'cancelled'       # groups already confirmed are kept
        except Exception as e:  # noqa: BLE001 - reported, never a dead "running" scan
            phase, self.error = 'failed', str(e) or type(e).__name__
        self.groups.sort(key=lambda g: (-reclaimable(g.size, g.copies), -g.size, g.copies[0].path))
        self.current = None
        self.phase = phase
        self.finished_at = time.time()

    def _check(self):
        if self._cancel.is_set():
            raise _Cancelled()

    def _rest(self, seconds):
        self._cancel.wait(min(MAX_REST, seconds * REST_RATIO))
        self._check()

    def _scan(self):
        by_size = self._walk()
        candidates = [group for group in by_size.values() if len(group) > 1]

        self.phase = 'comparing'
        self.total_files = sum(len(group) for group in candidates)
        matches = []
        for group in candidates:
            for quick, copies in self._split(group, self._quick).items():
                if len(copies) > 1:
                    matches.append((quick, copies))

        self.phase = 'hashing'
        # The biggest first: a cancelled scan has then found what matters most
        matches.sort(key=lambda m: -m[1][0].size)
        self.done_files = 0
        self.total_files = sum(len(copies) for _q, copies in matches)
        self.total_bytes = sum(c.size for _q, copies in matches for c in copies)
        self._hash_started = time.monotonic()
        for quick, copies in matches:
            for digest, same in self._split(copies, self._full).items():
                if len(same) > 1:
                    self.groups.append(Group(digest, quick, same))

    def _split(self, copies, digest_of):
        out = {}
        for copy in copies:
            self._check()
            self.current = copy.path
            before = self.done_bytes
            try:
                out.setdefault(digest_of(copy), []).append(copy)
            except (_Changed, FileNotFoundError):
                self.skipped['changed'] += 1
            except OSError:
                self.skipped['unreadable'] += 1
            self.done_files += 1
            if self.phase == 'hashing':
                self.done_bytes = before + copy.size     # a failed read included
        return out

    def _quick(self, copy):
        t0 = time.monotonic()
        try:
            return quick_digest(copy)
        finally:
            self._rest(time.monotonic() - t0)

    def _full(self, copy):
        def on_chunk(count, seconds):
            self.done_bytes += count
            self._rest(seconds)
        return full_digest(copy, on_chunk)

    def _walk(self):
        """{size: [Copy]} of everything worth comparing."""
        mounts = _Mounts()
        busy = self._busy()
        own_dirs = {os.path.realpath(SCREENSHOTS_DIR), os.path.realpath(os.path.join(BASE_DIR, '.trash'))}
        never = mounts.skip | set(fs.PROTECTED_ROOTS) | own_dirs
        seen_dirs = set()             # overlapping folders and bind mounts
        by_id = {}
        by_size = {}
        stack = [(folder, False) for folder in reversed(self.folders)]
        while stack:
            self._check()
            folder, secured = stack.pop()
            if folder in never:
                continue
            try:
                st = os.lstat(folder)
                if not stat_module.S_ISDIR(st.st_mode):
                    continue
                key = folder if st.st_dev in mounts.unstable else (st.st_dev, st.st_ino)
                if key in seen_dirs:
                    continue
                seen_dirs.add(key)
                with os.scandir(folder) as it:
                    entries = sorted(it, key=lambda e: e.name)
            except FileNotFoundError:
                continue
            except OSError:
                self.skipped['unreadable'] += 1
                continue
            self.seen_dirs += 1
            self.current = folder
            secured = secured or self.visibility.is_alias(folder, st)
            children = []
            for entry in entries:
                try:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        low = entry.name.lower()
                        if not (low.startswith('.') or _is_trash_name(low) or low in SYSTEM_DIRS):
                            children.append((entry.path, secured))
                        continue
                    if entry.name.startswith('.') or not entry.is_file(follow_symlinks=False):
                        continue
                    # DirEntry.stat() may be stale or lack the inode's details
                    info = os.lstat(entry.path)
                except FileNotFoundError:
                    continue
                except OSError:
                    self.skipped['unreadable'] += 1
                    continue
                self._consider(entry.path, info, secured, busy, mounts, by_id, by_size)
            stack.extend(reversed(children))
        return by_size

    def _consider(self, path, st, secured, busy, mounts, by_id, by_size):
        if not stat_module.S_ISREG(st.st_mode):
            return
        self.seen_files += 1
        if st.st_size < self.min_size:
            return
        if not self.include_hidden and (secured or self.visibility.hidden(path)):
            return
        stable = st.st_dev not in mounts.unstable
        if stable and (st.st_dev, st.st_ino) in by_id:
            known = by_id[(st.st_dev, st.st_ino)]
            if st.st_nlink > 1:       # else the same name through a bind mount
                known.paths.append(path)
            return
        if path.lower().endswith(PARTIAL_SUFFIXES) or _within(path, busy) or os.path.lexists(path + '.aria2'):
            self.skipped['busy'] += 1
            return
        now = time.time()
        if any(abs(now - t) < SETTLE_SECONDS for t in (st.st_mtime, st.st_ctime)):
            self.skipped['recent'] += 1
            return
        copy = Copy(path, st, stable, secured)
        if stable:
            by_id[(st.st_dev, st.st_ino)] = copy
        by_size.setdefault(st.st_size, []).append(copy)

    # --- what a page sees ----------------------------------------------------

    def status(self, include_hidden=False, visibility=None):
        vis = visibility or Visibility()
        # Someone unlocked started it: its names and totals stay with them
        open_view = include_hidden or not self.include_hidden
        speed = eta = None
        if self.phase == 'hashing' and self._hash_started:
            elapsed = time.monotonic() - self._hash_started
            if elapsed > 1 and self.done_bytes:
                speed = self.done_bytes / elapsed
                eta = max(0, self.total_bytes - self.done_bytes) / speed
        return {
            'id': self.id, 'phase': self.phase, 'running': self.running,
            'folders': [f for f in self.folders if include_hidden or not vis.hidden(f)],
            'min_size': self.min_size,
            'current': self.current if open_view else None,
            'seen_files': self.seen_files, 'seen_dirs': self.seen_dirs,
            'done_files': self.done_files, 'total_files': self.total_files,
            'done_bytes': self.done_bytes, 'total_bytes': self.total_bytes,
            'speed': speed, 'eta': eta,
            'found': len(self.groups) if open_view else None,
            'skipped': dict(self.skipped), 'error': self.error,
            'started_at': self.started_at, 'finished_at': self.finished_at,
        }

    def visible_groups(self, include_hidden=False, visibility=None):
        """[(group, [(copy, visible paths)])] with at least two copies left to
        show. A hidden copy is left out altogether: even "there is another copy
        somewhere" would give it away."""
        vis = visibility or Visibility()
        out = []
        for group in list(self.groups):
            shown = []
            for copy in group.copies:
                if copy.gone or (copy.secured and not include_hidden):
                    continue
                paths = copy.paths if include_hidden else [p for p in copy.paths if not vis.hidden(p)]
                if paths:
                    shown.append((copy, paths))
            if len(shown) > 1:
                out.append((group, shown))
        return out

    def names(self):
        """Every path component in the results (see the route's hidden rule)."""
        return {part for g in list(self.groups) for c in g.copies for p in c.paths for part in p.split('/')}

    def results(self, include_hidden=False, visibility=None, search='', offset=0, limit=50):
        rows = []
        words = search.lower().split()
        for group, shown in self.visible_groups(include_hidden, visibility):
            if words and not any(all(w in p.lower() for w in words) for _c, paths in shown for p in paths):
                continue
            rows.append({
                'id': group.id, 'size': group.size,
                'reclaimable': reclaimable(group.size, [c for c, _p in shown]),
                'copies': [{
                    'path': paths[0], 'name': os.path.basename(paths[0]),
                    'folder': os.path.dirname(paths[0]),
                    'modified': fs._iso(copy.mtime_ns / 1e9),
                    'links': paths[1:], 'link_count': copy.nlink,
                    'deletable': copy.nlink == 1,
                } for copy, paths in shown],
            })
        rows.sort(key=lambda r: (-r['reclaimable'], -r['size'], r['copies'][0]['path']))
        return {
            'scan_id': self.id, 'groups': rows[offset:offset + limit], 'total': len(rows),
            'files': sum(len(r['copies']) for r in rows),
            'reclaimable': sum(r['reclaimable'] for r in rows),
        }


# --------------------------------------------------------------------------
# One scan at a time
# --------------------------------------------------------------------------

_lock = threading.Lock()
_scan = None
_deleting = False


def current():
    return _scan


def start(folders, min_size, include_hidden=False, visibility=None):
    global _scan
    folders = check_folders(folders)
    with _lock:
        if _scan and _scan.running:
            raise Busy('A scan is already running')
        if _deleting:
            raise Busy('Wait for the delete to finish')
        scan = Scan(folders, min_size, include_hidden, visibility)

        def body():
            _lower_priority()
            scan.run()
        thread = threading.Thread(target=body, name='duplicate-scan', daemon=True)
        thread.start()
        _scan = scan
        return scan


def cancel():
    if not _scan or not _scan.running:
        return False
    _scan.cancel()
    return True


# --------------------------------------------------------------------------
# Deleting
# --------------------------------------------------------------------------

class _Refused(Exception):
    """`stale`: the file is not what the scan reported any more."""

    def __init__(self, reason, stale=False):
        super().__init__(reason)
        self.stale = stale


def _verify(copy, group, path):
    """Stat `path` and compare it with what was hashed. Raises _Refused."""
    changed = _Refused('it has changed since the scan', stale=True)
    try:
        # files.delete() resolves the path again; make sure it ends up here
        # (a parent swapped for a symlink, a name with a trailing space)
        if str(fs.resolve_path(path, follow=False)) != path:
            raise _Refused('its path leads somewhere else now')
        st = os.lstat(path)
    except (fs.FsError, FileNotFoundError):
        raise _Refused('it is no longer there', stale=True)
    except OSError as e:
        raise _Refused(e.strerror or str(e))
    if not copy.matches(st):
        raise changed
    if not copy.stable and st.st_ino != copy.ino:
        # FAT/exFAT hand out new inode numbers; look at the content instead
        try:
            same = quick_digest(copy, path) == group.quick
        except (_Changed, OSError):
            same = False
        if not same:
            raise changed
    return st


def _surviving(group, survivors, busy):
    """The first copy that stays and is still what was hashed, or None."""
    for copy in survivors:
        for path in copy.paths:
            if _within(path, busy) or in_trash(path):
                continue
            try:
                return _verify(copy, group, path)
            except _Refused:
                continue
    return None


def delete(scan_id, paths, permanent=False, include_hidden=False, visibility=None):
    """Delete some of the copies a scan found.

    -> {results: [{path, trashed}], errors: [{path, error}], bytes, freed}.
    Raises FsError when the request as a whole can't be taken."""
    global _deleting
    if fs.EXPLORER_READONLY:
        raise fs.FsError('The file explorer is in read-only mode', 403)
    if not isinstance(paths, list) or not paths or not all(isinstance(p, str) for p in paths):
        raise fs.FsError('paths is required')
    with _lock:
        scan = _scan
        if not scan or scan.id != scan_id:
            raise Busy('These results are out of date - scan again')
        if scan.running:
            raise Busy('Wait for the scan to finish')
        if _deleting:
            raise Busy('Another delete is running')
        _deleting = True
    try:
        return _delete(scan, list(dict.fromkeys(paths)), permanent, include_hidden, visibility)
    finally:
        _deleting = False


def _delete(scan, paths, permanent, include_hidden, visibility):
    results, errors = [], []
    size_done = 0
    wanted = set(paths)
    downloads = _download_paths()
    for group, shown in scan.visible_groups(include_hidden, visibility):
        targets = [(c, p) for c, visible in shown for p in visible if p in wanted]
        if not targets:
            continue
        wanted.difference_update(p for _c, p in targets)
        chosen = {id(c) for c, _p in targets}
        survivors = [c for c, _v in shown if id(c) not in chosen]
        if not survivors:
            errors += [{'path': p, 'error': 'At least one copy has to stay'} for _c, p in targets]
            continue
        for copy, path in targets:
            error = _delete_one(group, copy, path, survivors, downloads, permanent)
            if error:
                errors.append({'path': path, 'error': error})
            else:
                size_done += copy.size
                results.append({'path': path, 'trashed': not permanent})
    errors += [{'path': p, 'error': 'Not in the scan results'} for p in paths if p in wanted]
    return {'results': results, 'errors': errors, 'bytes': size_done,
            'freed': size_done if permanent else 0}


def _delete_one(group, copy, path, survivors, downloads, permanent):
    """Check and delete one file. Returns why it was refused, or None."""
    busy = downloads | _transfer_sources()
    if _within(path, busy):
        return 'It is in use by a download or a copy'
    kept = _surviving(group, survivors, busy)
    if kept is None:
        return 'None of the copies to keep is still as it was scanned - scan again'
    # The file itself last, so as little as possible can happen in between
    try:
        st = _verify(copy, group, path)
    except _Refused as e:
        copy.gone = e.stale           # out of the results, never a survivor
        return f'Not deleted: {e}'
    if os.path.samestat(st, kept):
        return 'It is the same file as the copy to keep'
    if st.st_nlink > 1:
        copy.nlink = st.st_nlink
        return 'It has other hard links, so deleting it frees no space'
    try:
        outcome = fs.delete([path], permanent=permanent)[0]
    except fs.FsError as e:
        return e.message
    if outcome.get('error'):
        return outcome['error']
    copy.gone = True
    return None
