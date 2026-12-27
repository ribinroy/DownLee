"""Low-disk protection: keep a minimum of free space on every disk DownLee
writes to.

A disk that fills up takes every transfer on it down at once - and, when it is
the system disk, PostgreSQL with them. So before a download starts, the disk
its destination is on is checked; one that would eat into the minimum stays
`waiting` with a reason, and starts by itself once there is room. While
downloads run, a disk that drops below the minimum has its downloads sent back
to waiting with their bytes kept. Nothing is ever deleted here.

This module knows about disks; `download_queue` decides with it. The split
that matters is *when* things run:

- `survey(rows)` does all the disk work - which disk each download lands on,
  its free space, how much of a partial is already there. It runs **before**
  the queue lock is taken, each folder on its own thread with a deadline, so a
  dead network mount can neither hang the queue nor be asked twice.
- `Ledger` is arithmetic over a survey, and is what runs under the lock: the
  running downloads' remaining bytes are booked against their disk, and each
  candidate is checked against what is left.

Rules:

- A disk that can't be read is not guarded. Failing open means a broken mount
  costs one failed download instead of the whole queue.
- `low` has hysteresis: a disk goes low below its minimum and only recovers at
  minimum + `resume_margin()`, so a disk hovering on the line doesn't stop and
  start the same downloads every few seconds.
- An unknown size counts as `UNKNOWN_BYTES`. Refusing it would strand every
  yt-dlp format with no size; the running check catches one that turns out big.
- A minimum of 0 leaves a disk unguarded.
"""
import json
import logging
import os
import shutil
import threading
from pathlib import Path

from backend.database import get_db

logger = logging.getLogger(__name__)

SETTINGS_KEY = 'disk_guard'
GB = 1024 ** 3
# Room for PostgreSQL, logs, thumbnails and one yt-dlp merge (which writes the
# joined file next to its parts) without mattering on a media disk.
DEFAULT_MIN_FREE = 10 * GB
MAX_MIN_FREE = 1024 ** 5
UNKNOWN_BYTES = GB
PROBE_TIMEOUT = 2.0

_state_lock = threading.Lock()
_low = set()          # disks below their minimum, until they recover past the margin
_reasons = {}         # message_id -> why that waiting download is held
_holding = set()      # disks announced as holding downloads
_placements = {}      # message_id -> (disk, bytes to come) from its own admission
_stuck = {}           # folder -> probe thread that never came back


def reset():
    """Forget everything learned (tests, and a changed setting)."""
    with _state_lock:
        for store in (_low, _reasons, _holding, _placements, _stuck):
            store.clear()


# --- settings ----------------------------------------------------------------

def get_settings():
    """{enabled, min_free, disks: {mount point: bytes}}. On by default: the
    failure it prevents is much worse than a download that waits."""
    out = {'enabled': True, 'min_free': DEFAULT_MIN_FREE, 'disks': {}}
    try:
        stored = json.loads(get_db().get_setting(SETTINGS_KEY) or '{}')
    except (TypeError, ValueError):
        stored = {}
    if isinstance(stored, dict):
        out.update({k: stored[k] for k in out if k in stored})
    return out


def _clean_bytes(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        raise ValueError('The minimum free space must be a number of bytes')
    if not 0 <= value <= MAX_MIN_FREE:
        raise ValueError('The minimum free space is out of range')
    return int(value)


def save_settings(changes):
    """Any of {enabled, min_free, disks: {mount: bytes|None}}; a disk's None
    drops its override. Raises ValueError; returns the settings after."""
    settings = get_settings()
    if 'enabled' in changes:
        if not isinstance(changes['enabled'], bool):
            raise ValueError('enabled must be true or false')
        settings['enabled'] = changes['enabled']
    if 'min_free' in changes:
        settings['min_free'] = _clean_bytes(changes['min_free'])
    overrides = changes.get('disks', {})
    if not isinstance(overrides, dict):
        raise ValueError('disks must be an object')
    disks = dict(settings['disks'])
    for disk, value in overrides.items():
        if not os.path.isabs(disk):
            raise ValueError('A disk is named by its mount point')
        if value is None:
            disks.pop(disk, None)
        else:
            disks[disk] = _clean_bytes(value)
    settings['disks'] = disks
    get_db().set_setting(SETTINGS_KEY, json.dumps(settings, sort_keys=True))
    # Judge every disk afresh: with a lowered minimum, "recover past the old
    # margin" would keep holding a disk that is fine now
    with _state_lock:
        _low.clear()
    return settings


def min_free_for(disk, settings):
    return settings['disks'].get(disk, settings['min_free'])


def resume_margin(minimum):
    return max(GB, minimum // 10)


# --- reading disks -----------------------------------------------------------

def _read_space(path):
    """(total, free) of the filesystem holding `path`. Raises OSError."""
    usage = shutil.disk_usage(str(path))
    return usage.total, usage.free


def _disk_of(path):
    """The mount point a path is on. A filesystem mounted in several places
    (bind mounts, btrfs subvolumes) is one disk, named by its first mount -
    otherwise its free space would be promised once per mount point."""
    from backend.files import _read_mounts
    path = str(path)
    mounts = _read_mounts()
    best, device = '/', None
    for dev, mount, _fstype in mounts:
        base = mount.rstrip('/')
        if (path == mount or path.startswith(base + '/')) and len(base) >= len(best.rstrip('/')):
            best, device = mount, dev
    if device and device.startswith('/dev/') and device != '/dev/fuse':
        return next(mount for dev, mount, _fstype in mounts if dev == device)
    return best


def _existing(path):
    """The nearest folder that exists - a destination is only created when the
    first download into it starts."""
    path = Path(path)
    while not path.exists() and path != path.parent:
        path = path.parent
    return path.resolve()


def _bytes_there(folder, row):
    """Bytes of a download that isn't running which are already on disk (every
    handler resumes from them). A folder pull is taken at its recorded count -
    walking it on every tick isn't worth being exact."""
    name = row.get('file')
    if not name:
        return 0
    if row.get('audio'):
        from backend.audio import bytes_there
        return bytes_there(row)
    folder = folder / (row.get('subfolder') or '')
    for candidate in (folder / name, folder / f'{name}.part'):
        if candidate.is_dir():
            return row.get('downloaded_bytes') or 0
        if candidate.is_file():
            return candidate.stat().st_size
    return 0


def _probe(folder, fallback=None, rows=()):
    """-> {disk, total, free, have: {message_id: bytes}} (raises OSError)."""
    folder = Path(folder)
    there = _existing(folder)
    if fallback and not folder.exists() and not os.access(there, os.W_OK):
        # What spec_folder() does with a folder it can't create
        folder, there = Path(fallback), _existing(fallback)
    total, free = _read_space(there)
    return {'disk': _disk_of(there), 'total': total, 'free': free,
            'have': {_id(r): _bytes_there(folder, r) for r in rows}}


def _bounded(key, fn):
    """fn() on its own thread, or None when it fails or takes too long: a dead
    network mount blocks a stat() for minutes. One that never came back isn't
    asked again until it does."""
    with _state_lock:
        stuck = _stuck.get(key)
        if stuck and stuck.is_alive():
            return None
        _stuck.pop(key, None)
    box = []

    def run():
        try:
            box.append(fn())
        except Exception as e:  # noqa: BLE001 - an unreadable disk is just unguarded
            logger.debug("can't read the disk of %s: %s", key, e)

    thread = threading.Thread(target=run, daemon=True, name='disk-probe')
    thread.start()
    thread.join(PROBE_TIMEOUT)
    if thread.is_alive():
        logger.warning("no answer from the disk of %s - not guarding it", key)
        with _state_lock:
            _stuck[key] = thread
        return None
    return box[0] if box else None


def _is_low(disk, free, minimum):
    with _state_lock:
        if minimum <= 0 or free >= minimum + resume_margin(minimum):
            _low.discard(disk)
        elif free < minimum:
            _low.add(disk)
        return disk in _low


# --- downloads -> disks ------------------------------------------------------

def _id(row):
    return str(row.get('message_id'))


def _destinations(rows):
    """{(folder, fallback): [row]} - where each download is written. A movie's
    own subfolder is left to _bytes_there(): one probe per destination, not one
    per movie."""
    from backend.config import DOWNLOAD_DIR
    from backend.movie_folders import destination_base
    bases, out = {}, {}
    for row in rows:
        vps = row.get('downloaded_from') == 'vps'
        key = (row.get('dest_base'), row.get('downloaded_from'), row.get('url') if vps else None)
        if key not in bases:
            bases[key] = destination_base(row)
        fallback = None if row.get('dest_base') else DOWNLOAD_DIR / ('VPS' if vps else 'Videos')
        out.setdefault((bases[key], fallback), []).append(row)
    return out


def _to_come(row, have):
    total = row.get('total_bytes') or 0
    return max(0, total - have) if total > 0 else UNKNOWN_BYTES


class Survey:
    """What the disks looked like just now. `disks`: {mount: {total, free,
    min, low}}; `rows`: {message_id: (mount or None, bytes to come)}."""

    def __init__(self, enabled=False):
        self.enabled = enabled
        self.disks = {}
        self.rows = {}

    def place(self, row):
        """(disk, bytes to come), or None for a download this survey never saw
        and whose own admission left no trace."""
        return self.rows.get(_id(row)) or _placements.get(_id(row))

    def low(self, row):
        place = self.place(row)
        return bool(place and self.disks.get(place[0], {}).get('low'))


def survey(rows, always=False):
    """Look at the disks `rows` are written to. Touches disks: never call it
    with the queue lock held. `always`: also with the protection off (to report
    the figures, not to decide with them)."""
    settings = get_settings()
    view = Survey(enabled=always or bool(settings['enabled']))
    if not view.enabled:
        return view
    for (folder, fallback), group in _destinations(rows).items():
        found = _bounded(str(folder), lambda f=folder, b=fallback, g=group: _probe(f, b, g))
        for row in group:
            if not found:
                view.rows[_id(row)] = (None, 0)
                continue
            # A running download's own count is live; its file may be buffered
            have = (row.get('downloaded_bytes') or 0) if row.get('status') == 'downloading' \
                else found['have'].get(_id(row), 0)
            view.rows[_id(row)] = (found['disk'], _to_come(row, have))
        if found:
            disk = found['disk']
            known = view.disks.setdefault(disk, {'total': found['total'], 'free': found['free'],
                                                 'min': min_free_for(disk, settings)})
            known['free'] = min(known['free'], found['free'])
    for disk, d in view.disks.items():
        d['low'] = _is_low(disk, d['free'], d['min'])
    return view


class Ledger:
    """Free space being handed out, for one decision under the queue lock."""

    def __init__(self, view, running=()):
        self.view = view
        self.booked = {}
        for row in running:
            self.take(row)

    def take(self, row):
        place = self.view.place(row) if self.view.enabled else None
        if place and place[0]:
            self.booked[place[0]] = self.booked.get(place[0], 0) + place[1]

    def refusal(self, row):
        """Why this download can't start now, or None. {kind: low|size|unseen,
        disk, free, min_free, resume_at, need, booked, message}"""
        if not self.view.enabled:
            return None
        place = self.view.place(row)
        if place and place[0] is None:
            return None  # its disk can't be read
        d = self.view.disks.get(place[0]) if place else None
        if d is None:
            # Joined the line after the survey; the next tick has it
            return {'kind': 'unseen', 'message': 'Still checking its disk - try again in a moment'}
        disk, need = place
        if d['min'] <= 0:
            return None
        booked = self.booked.get(disk, 0)
        hold = {'disk': disk, 'free': d['free'], 'min_free': d['min'], 'need': need, 'booked': booked,
                'resume_at': d['min'] + resume_margin(d['min'])}
        if d['low']:
            return {**hold, 'kind': 'low', 'message': (
                f"Low disk space on {disk}: {_size(d['free'])} free, "
                f"starts again at {_size(hold['resume_at'])}")}
        if need and d['free'] - booked - need < d['min']:
            size = 'size unknown' if not (row.get('total_bytes') or 0) else f'needs {_size(need)}'
            taken = f", {_size(booked)} of it for running downloads" if booked else ''
            return {**hold, 'kind': 'size', 'message': (
                f"Not enough room on {disk}: {size}, {_size(d['free'])} free{taken}, "
                f"keeping {_size(d['min'])}")}
        return None


def _size(value):
    return f'{value / GB:.1f} GB' if value >= GB else f'{value / 1024 ** 2:.0f} MB'


# --- what is held, and telling people ----------------------------------------

def remember(view, row):
    """Keep where an admitted download lands, for decisions made on a survey
    taken before it existed. Called under the queue lock."""
    place = view.place(row) if view.enabled else None
    if place:
        _placements[_id(row)] = place


def reason_for(message_id):
    return _reasons.get(str(message_id))


def set_reason(message_id, hold):
    if hold and hold['kind'] != 'unseen':
        _reasons[str(message_id)] = hold


def set_reasons(reasons, queued_ids):
    """Replace every held download's reason. True when a page has something new
    to show (figures drifting don't count - they'd refetch it every tick)."""
    def outline(items):
        return {m: (h['kind'], h['disk']) for m, h in items.items()}
    with _state_lock:
        changed = outline(_reasons) != outline(reasons)
        _reasons.clear()
        _reasons.update(reasons)
        for message_id in [m for m in _placements if m not in queued_ids]:
            _placements.pop(message_id, None)
    return changed


def transitions(view):
    """Disks that went into or out of hold since the last call - one event per
    disk, however many downloads it holds. A disk still low stays on hold when
    its last held download is taken away; one no download points at any more is
    dropped without a word, since nothing was released."""
    if not view.enabled:
        with _state_lock:
            _holding.clear()
        return []
    counts = holding_counts()
    events = []
    with _state_lock:
        for disk in list(_holding):
            d = view.disks.get(disk)
            if d is None:
                _holding.discard(disk)
            elif not counts.get(disk) and not d['low']:
                _holding.discard(disk)
                events.append({'disk': disk, 'held': False, 'low': False, 'count': 0,
                               'free': d['free'], 'min_free': d['min']})
        for disk, count in counts.items():
            d = view.disks.get(disk)
            if d and disk not in _holding:
                _holding.add(disk)
                events.append({'disk': disk, 'held': True, 'low': d['low'], 'count': count,
                               'free': d['free'], 'min_free': d['min']})
    return events


def holding_counts():
    """{disk: downloads held for its sake}"""
    counts = {}
    for hold in list(_reasons.values()):
        counts[hold['disk']] = counts.get(hold['disk'], 0) + 1
    return counts


def status(destinations, queued, everything=None):
    """The Storage tab: every destination disk with its space, minimum and what
    it is holding. `destinations`: [{path, sources}]; `queued`: running and
    waiting downloads. `queue_bytes`/`queue_unsized` say what the whole queue
    still brings each listed disk; they count `everything` - secured downloads
    fill a disk too, and the header's total includes them."""
    settings = get_settings()
    everything = queued if everything is None else everything
    view = survey(everything, always=True)
    held = holding_counts()
    disks = {}

    def entry(disk, **values):
        return disks.setdefault(disk, {
            'path': disk, 'readable': True, 'total': None, 'free': None, 'sources': [],
            'override': settings['disks'].get(disk), 'min_free': min_free_for(disk, settings),
            'resume_at': None, 'low': False, 'running': 0, 'to_come': 0, 'holding': 0,
            'queue_bytes': 0, 'queue_unsized': 0, **values})

    places = [(d['path'], d['sources']) for d in destinations]
    places += [(folder, []) for folder, _fallback in _destinations(queued)]
    for folder, sources in dict((str(p), s) for p, s in reversed(places)).items():
        found = _bounded(folder, lambda f=folder: _probe(f))
        row = entry(found['disk'], total=found['total'], free=found['free']) if found \
            else entry(folder, readable=False)
        row['sources'] = sorted({*row['sources'], *sources})
    for disk in settings['disks']:
        if disk not in disks:  # an override for a disk nothing uses (or isn't mounted)
            entry(disk, readable=False)
    for d in disks.values():
        minimum = d['min_free']
        if not d['readable']:
            continue
        d['resume_at'] = minimum + resume_margin(minimum) if minimum else 0
        d['low'] = settings['enabled'] and _is_low(d['path'], d['free'], minimum)
        d['holding'] = held.get(d['path'], 0) if settings['enabled'] else 0
    for row in queued:
        place = view.place(row)
        if place and place[0] in disks and row.get('status') == 'downloading':
            disks[place[0]]['running'] += 1
            disks[place[0]]['to_come'] += place[1]
    for row in everything:
        place = view.place(row)
        if place and place[0] in disks:
            if (row.get('total_bytes') or 0) > 0:
                disks[place[0]]['queue_bytes'] += place[1]
            else:
                disks[place[0]]['queue_unsized'] += 1
    return {'enabled': settings['enabled'], 'min_free': settings['min_free'],
            'default_min_free': DEFAULT_MIN_FREE,
            'disks': sorted(disks.values(), key=lambda d: d['path'])}
