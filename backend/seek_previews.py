"""Seek-bar previews for the web player: a few still frames per video.

Made only while somebody has the video open. The player polls `status()`; that
poll is both the request ("make these") and the presence signal ("still
watching"), so there is no job, no hook after a download and nothing to cancel:
when the polls stop, so does the work, after the frame in hand.

One daemon thread makes every frame, one ffmpeg at a time - an 8K HEVC keyframe
costs ~2s of CPU on this box, and the video being watched needs that CPU more.
It uses the explorer thumbnails' technique (backend/files.py): decode exactly
one keyframe, on one thread, at the lowest CPU and IO priority. The missing
frame nearest the playback position goes first.

Frames live in SCREENSHOTS_DIR/.seek/<content key>/<n>.jpg, named after the
file's content like the explorer thumbnails, so they survive a rename or move.
The *whole* picture is stored, both eyes of a stereo file included; the player
crops to one eye, so changing the view needs no second run. The sync-thumbnails
job empties the cache (`clear()`); the next open fills it again.
"""
import json
import logging
import math
import os
import shutil
import threading
import time
from pathlib import Path

from backend import files as fs
from backend.config import SCREENSHOTS_DIR

logger = logging.getLogger(__name__)

# --- spacing: the only place it is defined; the API tells the player ---------
SEEK_PREVIEW_INTERVAL = 300      # seconds between pictures, normally
SEEK_PREVIEW_MIN_COUNT = 10      # a shorter video is spaced tighter to get this many...
SEEK_PREVIEW_MIN_INTERVAL = 10   # ...but never tighter than this

CACHE_DIR = Path(SCREENSHOTS_DIR) / '.seek'
FRAME_MAX = 640                  # long edge; a stereo file spends half of it per eye
PRESENCE_SECONDS = 10            # the player counts as open this long after a poll
FAIL_RETRY_AFTER = 600
MAX_FAILURES_IN_A_ROW = 3        # then the file is taken to be unreadable

# Guards the bookkeeping below and every change to the cache folders, so a
# cleanup never sees (or removes) half of a frame being stored.
_lock = threading.Lock()
_sessions = {}                   # key -> {path, at, seen, worked, streak}
_failed = {}                     # (key, n or None for the whole file) -> when
_active = set()                  # temp files an ffmpeg is writing right now
_worker = None


def preview_interval(duration):
    """Seconds between pictures for a video this long; None if unknown."""
    if not duration or not math.isfinite(duration) or duration <= 0:
        return None
    return max(SEEK_PREVIEW_MIN_INTERVAL,
               min(SEEK_PREVIEW_INTERVAL, duration / SEEK_PREVIEW_MIN_COUNT))


def frame_times(duration):
    """Where each picture is taken: the middle of each interval.

    The middle rather than the start, so no point of the video is further than
    half an interval from its picture, and the first isn't the black frame most
    films open on.
    """
    interval = preview_interval(duration)
    if interval is None:
        return []
    # A leftover of half a second or less (a 3900.008 s "65 minutes") gets no picture of
    # its own; the last one covers it.
    count = max(1, math.ceil((duration - 0.5) / interval))
    return [(n * interval + min((n + 1) * interval, duration)) / 2 for n in range(count)]


# --- cache -------------------------------------------------------------------

def _key(path):
    """Cache folder name: the content fingerprint plus the spacing rules, since
    a frame's number only means something under the rules it was made with."""
    name = fs._thumb_key(str(path), path.stat())
    rules = f'{SEEK_PREVIEW_INTERVAL}-{SEEK_PREVIEW_MIN_COUNT}-{SEEK_PREVIEW_MIN_INTERVAL}'
    return f'{Path(name).stem}-{rules}'


def _read_duration(key):
    try:
        duration = json.loads((CACHE_DIR / key / 'meta.json').read_text())['duration']
        return duration if preview_interval(duration) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _ready(key):
    try:
        return {int(p.stem) for p in (CACHE_DIR / key).glob('*.jpg') if p.stem.isdigit()}
    except OSError:
        return set()


def frame_file(path, n):
    """The stored frame `n` of a video, or None if it isn't there (yet)."""
    try:
        frame = CACHE_DIR / _key(path) / f'{int(n)}.jpg'
    except (OSError, ValueError, TypeError):
        return None
    return frame if frame.is_file() else None


def clear():
    """Delete every seek preview. -> {'deleted': frames, 'freed': bytes}

    A frame being written at this moment is left alone: ffmpeg writes to a temp
    file, and storing it recreates the folder if this just removed it.
    """
    stats = {'deleted': 0, 'freed': 0}
    with _lock:
        if not CACHE_DIR.is_dir():
            return stats
        for entry in list(CACHE_DIR.iterdir()):
            if entry in _active:
                continue
            if not entry.is_dir():
                try:
                    entry.unlink()       # a temp file a killed ffmpeg left behind
                except OSError:
                    pass
                continue
            for frame in list(entry.glob('*.jpg')):
                try:
                    size = frame.stat().st_size
                    frame.unlink()
                except OSError:
                    continue
                stats['deleted'] += 1
                stats['freed'] += size
            shutil.rmtree(entry, ignore_errors=True)
    return stats


# --- what the player asks -----------------------------------------------------

def _has_failed(key, n):
    at = _failed.get((key, n))
    return at is not None and time.time() - at < FAIL_RETRY_AFTER


def _mark_failed(key, *numbers):
    now = time.time()
    for old in [k for k, at in _failed.items() if now - at >= FAIL_RETRY_AFTER]:
        del _failed[old]
    for n in numbers:
        _failed[(key, n)] = now


def _missing(key, times):
    ready = _ready(key)
    return [n for n in range(len(times)) if n not in ready and not _has_failed(key, n)]


def status(path, at=0.0):
    """Which frames exist, and - while some don't - a request to make them.

    -> {state, version, duration, interval, frames: [{n, at}]}. `state`:
    'working' (poll again), 'waiting' (the file is still being written; poll
    again later), 'done', or 'none' (no previews for this file).
    """
    answer = {'state': 'none', 'version': None, 'duration': None, 'interval': None, 'frames': []}
    try:
        st = path.stat()
        if fs._still_arriving(st):
            return {**answer, 'state': 'waiting'}
        key = _key(path)
    except OSError:
        return answer                    # gone or unreadable
    with _lock:
        if _has_failed(key, None):
            return answer
        duration = _read_duration(key)
        if duration is None:
            missing = True
        else:
            times = frame_times(duration)
            missing = bool(_missing(key, times))
            answer.update(
                version=key[:12], duration=duration, interval=preview_interval(duration),
                frames=[{'n': n, 'at': round(times[n], 3)}
                        for n in sorted(_ready(key)) if n < len(times)])
        if missing:
            session = _sessions.setdefault(key, {'worked': 0.0, 'streak': 0})
            session.update(path=path, at=at, seen=time.monotonic())
            _ensure_worker()
        answer['state'] = 'working' if missing else 'done'
    return answer


# --- making them ----------------------------------------------------------------

def _ensure_worker():
    """Start the thread unless it is running. Call with the lock held."""
    global _worker
    if _worker is None:
        _worker = threading.Thread(target=_run, daemon=True, name='seek-previews')
        _worker.start()


def _run():
    global _worker
    while True:
        with _lock:
            job = _next_session()
            if job is None:
                _worker = None           # under the lock: the next poll starts a new one
                return
        try:
            _step(*job)
        except Exception:  # noqa: BLE001 - one odd file must not end the thread
            logger.exception('Seek previews failed for %s', job[1].get('path'))
            with _lock:
                _mark_failed(job[0], None)
                _sessions.pop(job[0], None)


def _next_session():
    """(key, session) to work on: open players only, taking turns."""
    now = time.monotonic()
    for key in [k for k, s in _sessions.items() if now - s['seen'] > PRESENCE_SECONDS]:
        del _sessions[key]
    if not _sessions:
        return None
    key = min(_sessions, key=lambda k: _sessions[k]['worked'])
    _sessions[key]['worked'] = now
    return key, _sessions[key]


def _step(key, session):
    """One piece of work for one video: its duration, or one frame."""
    path = session['path']
    duration = _read_duration(key)
    if duration is None:
        duration = fs._video_duration(path)
        with _lock:
            if preview_interval(duration) is None:
                _mark_failed(key, None)
                _sessions.pop(key, None)
                return
            folder = CACHE_DIR / key
            folder.mkdir(parents=True, exist_ok=True)
            tmp = folder / 'meta.tmp'
            tmp.write_text(json.dumps({'duration': duration}))
            os.replace(tmp, folder / 'meta.json')
        return

    times = frame_times(duration)
    with _lock:
        missing = _missing(key, times)
        if not missing:
            _sessions.pop(key, None)
            return
        n = min(missing, key=lambda i: abs(times[i] - session['at']))
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = CACHE_DIR / f'{key}.{n}.tmp'
        _active.add(tmp)
    try:
        made = _grab(path, times[n], tmp)
        with _lock:
            if made:
                session['streak'] = 0
                folder = CACHE_DIR / key
                folder.mkdir(parents=True, exist_ok=True)
                os.replace(tmp, folder / f'{n}.jpg')
            else:
                session['streak'] += 1
                hopeless = session['streak'] >= MAX_FAILURES_IN_A_ROW
                _mark_failed(key, *(missing if hopeless else [n]))
    finally:
        with _lock:
            _active.discard(tmp)
            tmp.unlink(missing_ok=True)


def _grab(path, at, out):
    # -copyts: the keyframe a seek lands on sits before the mark, and ffmpeg
    # shifts timestamps so the mark is 0 and then drops frames with a negative
    # one. Without it the grab decodes on to the *next* keyframe - twice the
    # work - and gets nothing at all after the last.
    from backend.file_meta import FFMPEG_PATH
    return fs._run_ffmpeg([
        FFMPEG_PATH, '-y', '-loglevel', 'error', *fs._ONE_KEYFRAME,
        '-ss', f'{at:.3f}', '-copyts', '-i', str(path), '-frames:v', '1',
        '-vf', f'scale={FRAME_MAX}:{FRAME_MAX}:force_original_aspect_ratio=decrease:force_divisible_by=2',
        '-q:v', '5', '-f', 'image2', str(out)], out)
