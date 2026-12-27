"""Download queue: how many local downloads run at once, and who goes next.

A home line split twenty ways finishes nothing quickly, so local downloads
(Telegram, yt-dlp and VPS->home SFTP pulls - not torrents, which run on the
VPS) are capped. A download that arrives while every slot is taken is created
with status ``waiting`` and a ``queue_position``; when a slot frees, the first
waiting download that fits starts.

There is no queue table. The queue *is* the waiting rows of ``downloads``,
ordered by ``queue_position``, so it cannot drift from the downloads it
describes: anything that moves a row out of ``waiting`` (start, stop, delete)
also clears its position (``_apply_download_update`` in the database layer).

- **Limits** are one global cap plus an optional cap per source
  (``download_limits`` setting). A slot is free when both have room, so a
  per-source cap that is full skips that source's waiting items rather than
  blocking the ones behind them.
- **Starting a waiting download is a resume.** ``backend/resume.py`` already
  knows how to start each handler's download from its record (Telegram
  re-fetches the message), so a queued download goes through the same code
  path as the retry button and the network watchdog.
- **Admission happens under one lock** together with creating the record, so
  two downloads arriving at once can't both see the last free slot.
- The ``QueueRunner`` thread starts waiting downloads as slots free. It ticks
  every few seconds (a download can finish in any of a dozen places in three
  handlers, and polling the database is simpler than hooking all of them), and
  ``kick()`` wakes it at once after anything that obviously frees a slot.
- Lowering a limit never stops a running download; it only holds back the
  next ones.
- **A download also needs room on its disk** (``backend/disk_guard.py``). One
  that doesn't fit is skipped like one whose source is full, and running ones
  go back to waiting when their disk drops below its minimum. The disks are
  looked at before the lock is taken (``_look``); under it is only arithmetic.
- **"Download later"** is a waiting row with a ``start_at`` (UTC) still ahead.
  It is out of the line until then: nothing starts it, no newcomer waits behind
  it, no reorder moves it. When its time comes - or came while the server was
  down - the runner clears ``start_at`` and puts it at the back of the line, as
  if it had been added at that moment, and it takes its turn like any other.
"""
import json
import logging
import threading
from datetime import datetime, timedelta, timezone

from backend import disk_guard, heartbeat
from backend.database import get_db

logger = logging.getLogger(__name__)

SETTINGS_KEY = 'download_limits'
SOURCES = ('telegram', 'ytdlp', 'vps')
DEFAULT_LIMITS = {'global': 3, 'telegram': None, 'ytdlp': None, 'vps': None}
MAX_LIMIT = 20
TICK_SECONDS = 3
# A time this far gone is "now" (the minute picked ran out while the dialog was
# open); further back is a mistake worth saying.
PAST_GRACE = timedelta(minutes=2)
MAX_AHEAD = timedelta(days=366)

_lock = threading.RLock()
_wake = threading.Event()
_returning = set()  # message_ids on their way back to waiting for a low disk


# --- limits ------------------------------------------------------------------

def get_limits():
    """{global: int, telegram/ytdlp/vps: int or None (no cap of its own)}."""
    limits = dict(DEFAULT_LIMITS)
    try:
        stored = json.loads(get_db().get_setting(SETTINGS_KEY) or '{}')
    except (TypeError, ValueError):
        stored = {}
    for key in limits:
        if key in stored:
            limits[key] = stored[key]
    return limits


def _clean_limit(value, allow_none):
    if value in (None, '') and allow_none:
        return None
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise ValueError('Limits must be whole numbers')
    if not 1 <= value <= MAX_LIMIT:
        raise ValueError(f'Limits must be between 1 and {MAX_LIMIT}')
    return value


def set_limits(changes):
    """Update some limits (a per-source None removes that cap). Raises
    ValueError on a bad value; returns the full limits."""
    limits = get_limits()
    for key, value in (changes or {}).items():
        if key not in limits:
            raise ValueError(f'Unknown limit: {key}')
        limits[key] = _clean_limit(value, allow_none=key != 'global')
    get_db().set_setting(SETTINGS_KEY, json.dumps(limits))
    kick()  # a raised limit frees slots right now
    _notify()
    return limits


# --- download later ----------------------------------------------------------

def _utcnow():
    """Naive UTC like the columns; separate so the tests can move the clock."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def parse_start_at(value):
    """A start time from a request -> naive UTC, or None for "no set time" (also
    when it has only just passed). It must say its offset: the browser's local
    time and the server's need not be the same. Raises ValueError."""
    if value in (None, ''):
        return None
    try:
        when = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if when.tzinfo is None:
            raise ValueError
        when = when.astimezone(timezone.utc).replace(tzinfo=None, microsecond=0)
    except (AttributeError, TypeError, ValueError, OverflowError):
        raise ValueError('start_at must be an ISO time with its UTC offset') from None
    now = _utcnow()
    if when <= now - PAST_GRACE:
        raise ValueError('That start time has already passed')
    if when > now + MAX_AHEAD:
        raise ValueError('The start time can be at most a year ahead')
    return when if when > now else None


def is_scheduled(download, now=None):
    """Whether its start time is still ahead (whatever its status)."""
    start_at = download.get('start_at')
    if not start_at:
        return False
    return datetime.fromisoformat(start_at.rstrip('Z')) > (now or _utcnow())


def _in_line():
    """The waiting downloads whose time has come, in start order."""
    now = _utcnow()
    return [d for d in get_db().get_waiting_downloads() if not is_scheduled(d, now)]


def _joined(download):
    """A scheduled download is starting or joining the line: do what a new
    download does on arrival (its theme song), held back until now."""
    if download.get('start_at'):
        from backend.movie_folders import download_event
        download_event(download['message_id'], 'start')


def _release_due():
    """Put the scheduled downloads whose time has come at the back of the line,
    earliest first. Called under the lock; returns them."""
    db = get_db()
    now = _utcnow()
    due = sorted((d for d in db.get_waiting_downloads()
                  if d.get('start_at') and not is_scheduled(d, now)), key=lambda d: d['start_at'])
    for download in due:
        db.update_download_by_message_id(
            download['message_id'], start_at=None, queue_position=db.next_queue_position())
    return due


def set_start_at(message_id, when):
    """Set or change when a waiting download starts; None takes the time off,
    and it joins the back of the line. Returns (ok, error)."""
    db = get_db()
    with _lock:
        download = db.get_download_by_message_id(message_id)
        if not download or download.get('deleted_at'):
            return False, 'Download not found'
        if download.get('status') != 'waiting':
            return False, f"It is {download.get('status')}, not waiting"
        if when:
            db.update_download_by_message_id(message_id, start_at=when)
            disk_guard.set_reason(message_id, None)  # looked at again when it's due
        elif download.get('start_at'):
            db.update_download_by_message_id(
                message_id, start_at=None, queue_position=db.next_queue_position())
    if not when:
        _joined(download)
    kick()
    _emit_stats()
    _notify()
    return True, None


# --- state -------------------------------------------------------------------

def source_of(download):
    from backend.resume import source_of as _source_of
    return _source_of(download)


def active_counts():
    """{total, telegram, ytdlp, vps}: downloads currently holding a slot."""
    counts = {s: 0 for s in SOURCES}
    for d in get_db().get_downloads_by_status('downloading'):
        counts[source_of(d)] += 1
    counts['total'] = sum(counts[s] for s in SOURCES)
    return counts


def _look(*extra):
    """Survey the disks of everything queued, plus `extra` downloads about to
    join. Touches disks - always before taking the lock."""
    if not disk_guard.get_settings()['enabled']:
        return disk_guard.Survey()
    return disk_guard.survey([*get_db().get_queue_order(), *extra])


def _ledger(view, without=None):
    """The space left once the running downloads (minus one) have finished."""
    running = get_db().get_downloads_by_status('downloading') if view.enabled else []
    return disk_guard.Ledger(view, [d for d in running if d['message_id'] != without])


def _has_room(source, counts, limits):
    if counts['total'] >= limits['global']:
        return False
    cap = limits.get(source)
    return cap is None or counts[source] < cap


def _source_ready(source):
    """Whether that handler can start a download right now. A waiting
    Telegram download can't start before Telethon is connected; trying would
    only fail it, so the queue waits instead."""
    from backend.web_app import get_web_app
    web = get_web_app()
    if not web:
        return False
    if source == 'vps':
        return bool(web.vps_downloader)
    if source == 'ytdlp':
        return bool(web.ytdlp_downloader and web.event_loop)
    tg = web.telegram_downloader
    try:
        return bool(tg and tg.loop and tg.client and tg.client.is_connected())
    except Exception:  # noqa: BLE001 - a half-built client is just "not ready"
        return False


def snapshot():
    """The queue as the UI shows it: limits, what is running, who waits.

    Waiting downloads carry the computed `hidden` flag like the downloads
    list does, so the page can keep a secured source's filenames out of the
    queue panel unless secured items are being shown."""
    from backend.web_app import get_web_app
    db = get_db()
    order = db.get_queue_order()
    running = [d for d in order if d['status'] == 'downloading']
    waiting = [d for d in order if d['status'] == 'waiting']
    web = get_web_app()
    if web:
        waiting = web._annotate_downloads(waiting) if waiting else waiting
        running = web._annotate_downloads(running) if running else running
    now = _utcnow()
    scheduled = sorted((d for d in waiting if is_scheduled(d, now)), key=lambda d: d['start_at'])
    waiting = [d for d in waiting if not is_scheduled(d, now)]
    for d in waiting:
        d['hold'] = disk_guard.reason_for(d['message_id'])
    return {
        'limits': get_limits(),
        'max_limit': MAX_LIMIT,
        'active': active_counts(),
        'running': running,
        'waiting': waiting,
        # "Download later", next to start first - not in the line yet
        'scheduled': scheduled,
        # What "resume all" would bring back
        'resumable': len(_resumable()),
    }


# --- admission ---------------------------------------------------------------

def admit(source, create, target=None, start_at=None):
    """Create a new download either running or queued.

    `create(status, queue_position)` makes the record and returns it; it runs
    under the queue lock, so the slot it was given can't be handed out twice.
    `target` describes the download before it exists - message_id, file,
    downloaded_from, url, dest_base, subfolder, total_bytes - so its disk can
    be checked too.
    With `start_at` (which `create` stores) it only waits: no slot, and no look
    at its disk until its time comes.
    Returns (download, started): when `started` is False the caller must not
    start the transfer - the runner will, through resume, when it's this
    download's turn."""
    if start_at:
        with _lock:
            download = create('waiting', get_db().next_queue_position())
        _notify()
        return download, False
    view = _look(*([target] if target else []))
    with _lock:
        limits = get_limits()
        counts = active_counts()
        ledger = _ledger(view)
        hold = ledger.refusal(target) if target else None
        # A newcomer doesn't jump a waiting download that could take this slot
        waiting_fits = any(
            _has_room(source_of(w), counts, limits) and _source_ready(source_of(w))
            and not ledger.refusal(w)
            for w in _in_line())
        if target:
            disk_guard.remember(view, target)
        if _has_room(source, counts, limits) and not waiting_fits and not hold:
            # Running downloads hold a rank too, so a later reorder can put
            # a waiting one ahead of this one
            return create('downloading', get_db().next_queue_position()), True
        download = create('waiting', get_db().next_queue_position())
        disk_guard.set_reason(download['message_id'], hold)
    if hold:
        kick()  # the runner announces a disk going on hold
    _notify()
    return download, False


def admit_existing(download, keep_schedule=False):
    """For a retry/resume of an existing record: 'start' if it may run now
    (its row is already marked downloading, so the slot is held), otherwise
    'queued' (the row is now waiting at the back of the line).

    Asking for one download means now, so a start time it still had is dropped -
    unless `keep_schedule`, for a change that isn't about when it runs."""
    db = get_db()
    message_id = download.get('message_id')
    if keep_schedule and is_scheduled(download):
        db.update_download_by_message_id(
            message_id, status='waiting', speed=0, error=None,
            queue_position=db.next_queue_position())
        _emit_status(message_id, 'waiting')
        _notify()
        return 'queued'
    _joined(download)
    view = _look(download)
    with _lock:
        source = source_of(download)
        hold = _ledger(view, without=message_id).refusal(download)
        disk_guard.remember(view, download)
        if _has_room(source, active_counts(), get_limits()) and not hold:
            db.update_download_by_message_id(
                message_id, status='downloading', speed=0, error=None,
                queue_position=db.next_queue_position())
            return 'start'
        db.update_download_by_message_id(
            message_id, status='waiting', speed=0, error=None, start_at=None,
            queue_position=db.next_queue_position())
        disk_guard.set_reason(message_id, hold)
    _emit_status(message_id, 'waiting')
    if hold:
        kick()
    _notify()
    return 'queued'


def hold_for_space(download, force=False):
    """For the network watchdog, which restarts downloads without going through
    admission: True when this one's disk has no room, so it must not be
    restarted - it is waiting instead. `force` (a transfer that is registered
    but wedged) only looks at a disk already below its minimum: the runner is
    sending that download back itself."""
    db = get_db()
    message_id = download.get('message_id')
    view = _look(download)
    if force:
        return view.low(download)
    with _lock:
        hold = _ledger(view, without=message_id).refusal(download)
        if not hold or hold['kind'] == 'unseen':
            return False
        position = download.get('queue_position')
        db.update_download_by_message_id(
            message_id, status='waiting', speed=0, error=None,
            queue_position=db.next_queue_position() if position is None else position)
        disk_guard.set_reason(message_id, hold)
    _emit_status(message_id, 'waiting')
    kick()
    _notify()
    return True


def _run_set(rows, limits, view):
    """Which of `rows` (in queue order) the limits and the disks let run: walk
    the order and take each one that still fits, as pump() does. Running
    downloads count as ready; a waiting one only if its handler can start it."""
    counts = {s: 0 for s in SOURCES}
    counts['total'] = 0
    chosen = set()
    ledger = disk_guard.Ledger(view)
    now = _utcnow()
    for row in rows:
        if row['status'] == 'waiting' and is_scheduled(row, now):
            continue  # not in the line yet: it can't take anyone's slot
        source = source_of(row)
        running = row['status'] == 'downloading'
        hold = ledger.refusal(row)
        if hold and running and hold['kind'] == 'unseen':
            hold = None  # started since the survey: no reason to bump it
        if (running or _source_ready(source)) and _has_room(source, counts, limits) and not hold:
            chosen.add(row['message_id'])
            ledger.take(row)
            counts[source] += 1
            counts['total'] += 1
    return chosen


def reorder(ordered_message_ids, requeue_one=None):
    """Set the order of the whole line - running downloads included - first
    to run first.

    Dragging a waiting download above a running one means "this one before
    that one": the running one goes back to waiting (bytes kept - every
    handler resumes) and the waiting one takes its slot. Only as many are
    bumped as waiting ones were promoted, lowest-ranked first, so a download
    started past the limit with "start now" isn't knocked out by an unrelated
    reorder. `requeue_one(message_id)` is the route's stop-and-requeue
    (returns an error or None)."""
    from concurrent.futures import ThreadPoolExecutor
    db = get_db()
    view = _look()
    with _lock:
        rows = db.set_queue_positions(ordered_message_ids)
        run = _run_set(rows, get_limits(), view)
        promoted = [r for r in rows if r['status'] == 'waiting' and r['message_id'] in run]
        outranked = [r for r in rows if r['status'] == 'downloading' and r['message_id'] not in run]
        bump = list(reversed(outranked))[:len(promoted)] if requeue_one else []
    errors = []
    if bump:
        with ThreadPoolExecutor(max_workers=min(8, len(bump))) as pool:
            results = list(pool.map(lambda r: (r, requeue_one(r['message_id'])), bump))
        errors = [{'message_id': r['message_id'], 'file': r['file'], 'error': e} for r, e in results if e]
    pump()  # fills the freed slots, in the new order
    _notify()
    return {**snapshot(), 'requeued': len(bump) - len(errors), 'errors': errors}


def start_now(message_id):
    """Start one waiting download immediately, past the limits and ahead of a
    set start time - but not past
    the disk guard: with its disk below the minimum it would be sent straight
    back, so it is refused with the reason. Returns (ok, error)."""
    db = get_db()
    view = _look()
    with _lock:
        download = db.get_download_by_message_id(message_id)
        if not download or download.get('deleted_at'):
            return False, 'Download not found'
        if download.get('status') != 'waiting':
            return False, f"It is {download.get('status')}, not waiting"
        if not _source_ready(source_of(download)):
            return False, 'That downloader is not ready yet'
        hold = _ledger(view).refusal(download)
        if hold:
            return False, hold['message']
        _claim(download)
    _joined(download)
    _start(download)
    return True, None


def _resumable():
    """Stopped and paused downloads - decisions the user can undo in bulk.
    Failed ones are left out: a failure has a reason, and its own retry."""
    db = get_db()
    rows = db.get_downloads_by_status('stopped') + db.get_downloads_by_status('paused')
    return sorted(rows, key=lambda d: d.get('created_at') or '')


def stop_all(stop_one):
    """Stop every waiting and running download. `stop_one(message_id)` is the
    route's single-download stop (returns an error or None).

    The waiting line is emptied first, under the lock, so the runner can't
    start one of them in the gap left by the first running download stopping.
    Running ones are then stopped in parallel - a VPS stop waits for its
    transfer thread, and doing ten of those in a row would take minutes."""
    from concurrent.futures import ThreadPoolExecutor
    db = get_db()
    errors = []
    with _lock:
        waiting = db.get_waiting_downloads()
        for download in waiting:
            error = stop_one(download['message_id'])
            if error:
                errors.append({'message_id': download['message_id'], 'file': download['file'], 'error': error})
    running = db.get_downloads_by_status('downloading')
    if running:
        with ThreadPoolExecutor(max_workers=min(8, len(running))) as pool:
            results = list(pool.map(lambda d: (d, stop_one(d['message_id'])), running))
        errors += [{'message_id': d['message_id'], 'file': d['file'], 'error': e}
                   for d, e in results if e]
    _notify()
    return {'stopped': len(waiting) + len(running) - len(errors), 'errors': errors}


def resume_all():
    """Queue every stopped/paused download, oldest first; the runner then
    starts as many as the limits allow. Going through the queue rather than
    resuming them directly is the point - "resume all" on twenty downloads
    must not start twenty at once. One that was scheduled when it was stopped is
    scheduled again if that time is still ahead. Returns how many were queued."""
    db = get_db()
    with _lock:
        rows = _resumable()
        position = db.next_queue_position()
        for offset, download in enumerate(rows):
            # A paused VPS folder pull is paused because all its files are -
            # resuming everything means them too, or it would start and
            # stop again at once.
            extra = {} if is_scheduled(download) else {'start_at': None}
            if download.get('downloaded_from') == 'vps' and download.get('status') == 'paused':
                # Skipped files stay skipped - only the pauses are undone
                kept = {p: v for p, v in (download.get('file_status') or {}).items() if v != 'paused'}
                extra['file_status'] = json.dumps(kept, sort_keys=True) if kept else None
            db.update_download_by_message_id(
                download['message_id'], status='waiting', speed=0, error=None,
                queue_position=position + offset, **extra)
    for download in rows:
        _emit_status(download['message_id'], 'waiting')
    kick()
    _notify()
    return len(rows)


# --- running -----------------------------------------------------------------

def _claim(download):
    """Mark a waiting download as running (holding a slot) before its
    transfer starts, so the next admission already counts it."""
    get_db().update_download_by_message_id(
        download['message_id'], status='downloading', speed=0, error=None)
    _emit_status(download['message_id'], 'downloading')


def _start(download):
    """Start a claimed download on a worker thread (a Telegram start waits on
    a message fetch). If the handler refuses, fail it honestly rather than
    leaving a 'downloading' row with nothing behind it."""
    def run():
        from backend.resume import resume_download, restart_failure
        try:
            ok = resume_download(download, count_retry=False)
        except Exception as e:  # noqa: BLE001 - logged and recorded below
            logger.warning("queued download %s failed to start: %s", download.get('message_id'), e)
            ok = False
        if not ok:
            error = "Couldn't start this download from the queue"
            why = restart_failure(download)
            if why:
                error = f"{error}: {why}"
            get_db().update_download_by_message_id(
                download['message_id'], status='failed', speed=0,
                error=error)
            _emit_status(download['message_id'], 'failed', error, download.get('downloaded_from'))
        _notify()

    _run_in_background(run)


def _run_in_background(fn):
    threading.Thread(target=fn, daemon=True, name='queue-start').start()


def pump(view=None):
    """Start waiting downloads, in order, while slots are free and their disks
    have room. Returns how many were started."""
    view = view or _look()
    started, reasons = [], {}
    with _lock:
        due = _release_due()
        limits = get_limits()
        counts = active_counts()
        ledger = _ledger(view)
        for download in _in_line():
            hold = ledger.refusal(download)
            if hold:
                if hold['kind'] != 'unseen':
                    reasons[download['message_id']] = hold
                continue  # its disk is full; one behind it may go elsewhere
            source = source_of(download)
            if not _has_room(source, counts, limits) or not _source_ready(source):
                continue  # skip it; something behind it may fit
            _claim(download)
            ledger.take(download)
            counts[source] += 1
            counts['total'] += 1
            started.append(download)
        queued = {d['message_id'] for d in get_db().get_queue_order()}
        changed = disk_guard.set_reasons(reasons, queued)
        events = disk_guard.transitions(view)
    for download in due:
        _joined(download)
    for download in started:
        _start(download)
    for event in events:
        _emit('disk:hold', event)
    if due:
        _emit_stats()  # from scheduled to waiting
    if started or changed or due:
        _notify()
    return len(started)


def send_back_low(view):
    """Send the running downloads of every disk below its minimum back to
    waiting, bytes kept - the same stop-and-requeue a reorder uses, off this
    thread because a stop can take seconds and other disks must carry on.
    Returns how many are on their way."""
    from backend.web_app import get_web_app
    web = get_web_app()
    if not web or not view.enabled:
        return 0
    with _lock:
        rows = [d for d in get_db().get_downloads_by_status('downloading')
                if view.low(d) and d['message_id'] not in _returning and not _merging(d)]
        _returning.update(d['message_id'] for d in rows)
    if not rows:
        return 0

    def run():
        from concurrent.futures import ThreadPoolExecutor

        def one(download):
            message_id = download['message_id']
            try:
                error = web.stop_one_download(message_id, requeue=True)
            except Exception as e:  # noqa: BLE001 - the others still have to stop
                error = str(e)
            finally:
                _returning.discard(message_id)
            if error:  # still running: the next tick tries again
                logger.warning("low disk: %s was not sent back to waiting: %s", message_id, error)
        with ThreadPoolExecutor(max_workers=min(8, len(rows))) as pool:
            list(pool.map(one, rows))
        kick()
        _notify()

    logger.info("low disk: sending %d download(s) back to waiting", len(rows))
    _run_in_background(run)
    return len(rows)


def _merging(download):
    """A yt-dlp download at the end is joining its streams: stopping it throws
    that work away, and finishing is what frees the parts."""
    return source_of(download) == 'ytdlp' and (download.get('progress') or 0) >= 99


def tick():
    """One turn of the runner: protect the disks, then fill the slots."""
    view = _look()
    send_back_low(view)
    return pump(view)


def kick():
    """Wake the runner now instead of on its next tick."""
    _wake.set()


class QueueRunner(threading.Thread):
    """Starts waiting downloads as slots free up, and clears low disks."""

    def __init__(self, interval: int = TICK_SECONDS):
        super().__init__(daemon=True, name='download-queue')
        self.interval = interval

    def run(self):
        heartbeat.register('download_queue', every=self.interval)
        while True:
            heartbeat.begin('download_queue')
            try:
                tick()
            except Exception as e:  # a runner that dies silently strands the queue
                logger.error("download queue tick failed: %s", e)
                heartbeat.fail('download_queue', e)
            heartbeat.end('download_queue')
            _wake.wait(self.interval)
            _wake.clear()


# --- notifications -----------------------------------------------------------

def _emit_status(message_id, status, error=None, source=None):
    from backend.web_app import get_web_app
    web = get_web_app()
    if web:
        try:
            web.emit_status(message_id, status, error, source)
        except Exception:  # noqa: BLE001 - a dropped event is resynced on reconnect
            pass


def _emit_stats():
    from backend.web_app import get_web_app
    web = get_web_app()
    if web:
        try:
            web.emit_stats()
        except Exception:  # noqa: BLE001 - the next event carries fresh ones
            pass


def _notify():
    """Tell open pages the queue changed; they refetch /api/queue."""
    _emit('queue:changed', {})


def _emit(event, data):
    from backend.web_app import get_socketio
    try:
        sio = get_socketio()
        if sio:
            sio.emit(event, data)
    except Exception:  # noqa: BLE001
        pass
