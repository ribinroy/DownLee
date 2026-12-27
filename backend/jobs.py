"""Maintenance jobs and the scheduler that can run them unattended.

The job bodies live here rather than in the route so that the same code backs
both the "Run now" button and a scheduled run - a scheduled job that drifted
away from its manual counterpart would be the worst kind of bug to chase.

Schedules are one JSON blob in the settings table (`job_schedules`), keyed by
job id: a time of day, the weekdays it applies to, and the outcome of the last
run. The scheduler is a daemon thread that wakes every 30s; wall-clock time is
the server's local time.
"""
import json
import logging
import shutil
import threading
import time
from datetime import datetime, timedelta

from backend import heartbeat, ytdlp_update
from backend.database import get_db

logger = logging.getLogger(__name__)

SETTINGS_KEY = 'job_schedules'
TICK_SECONDS = 30
# A thumbnail sync over a big library runs for hours; past this it is stuck.
JOB_LIMIT_SECONDS = 12 * 3600
# Monday=0 .. Sunday=6, matching datetime.weekday().
ALL_DAYS = [0, 1, 2, 3, 4, 5, 6]


# --------------------------------------------------------------------------
# Job bodies
# --------------------------------------------------------------------------

def run_sync_thumbnails():
    """Generate missing download thumbnails, clear orphans, fix DB counts, and
    prune the file explorer's thumbnail cache, and empty the player's seek
    previews (made again the next time a video is opened)."""
    import asyncio as _asyncio
    from backend.config import SCREENSHOTS_DIR
    from backend.file_meta import (
        find_file, is_video_file, generate_thumbnails as gen_thumbs,
        probe_video, extract_meta,
    )
    from backend.files import prune_thumb_cache
    from backend import seek_previews

    db = get_db()
    downloads = db.get_all_downloads()
    completed = [d for d in downloads if d['status'] == 'done' and not d.get('deleted_at')]

    stats = {
        'generated': 0,
        'skipped': 0,
        'orphan_deleted': 0,
        'db_count_fixed': 0,
        'meta_extracted': 0,
        'no_duration': 0,
        'not_video': 0,
        'failed': 0,
        # File-explorer thumbnail cache (filled in at the end)
        'explorer_pruned': 0,
        'explorer_kept': 0,
        'explorer_freed': 0,
        'explorer_migrated': 0,
        # The player's seek-bar previews, all deleted (filled in at the end)
        'seek_previews_deleted': 0,
        'seek_previews_freed': 0,
    }

    loop = _asyncio.new_event_loop()
    try:
        for dl in completed:
            file_name = dl.get('file')
            if not file_name or not is_video_file(file_name):
                stats['not_video'] += 1
                continue

            dl_id = dl['id']
            thumb_dir = SCREENSHOTS_DIR / str(dl_id)
            has_thumbs = thumb_dir.exists() and any(thumb_dir.glob('*.jpg'))
            file_path = find_file(file_name, dl.get('downloaded_from'), dl.get('url'),
                                  dl.get('subfolder'), dl.get('dest_base'))

            # File missing, thumbnails exist -> delete orphans
            if not file_path and has_thumbs:
                shutil.rmtree(thumb_dir, ignore_errors=True)
                db.update_download_by_id(dl_id, thumb_count=0)
                stats['orphan_deleted'] += 1
                continue

            # File missing, no thumbnails -> skip
            if not file_path:
                continue

            # File exists, thumbnails exist -> sync DB count
            if has_thumbs:
                actual_count = len([f for f in thumb_dir.iterdir() if f.suffix == '.jpg'])
                if dl.get('thumb_count') != actual_count:
                    db.update_download_by_id(dl_id, thumb_count=actual_count)
                    stats['db_count_fixed'] += 1
                stats['skipped'] += 1
                continue

            # File exists, thumbnails missing -> generate
            duration = None
            file_meta = dl.get('file_meta')
            if file_meta:
                duration = file_meta.get('duration') if isinstance(file_meta, dict) else None

            if not duration:
                probe_data = loop.run_until_complete(probe_video(str(file_path)))
                if probe_data:
                    meta = extract_meta(probe_data)
                    if meta.get('video'):
                        db.update_download_by_id(dl_id, file_meta=json.dumps(meta))
                        duration = meta.get('duration')
                        stats['meta_extracted'] += 1

            if not duration or duration <= 0:
                stats['no_duration'] += 1
                continue

            count = loop.run_until_complete(gen_thumbs(dl_id, str(file_path), duration))
            if count:
                stats['generated'] += 1
            else:
                stats['failed'] += 1
    finally:
        loop.close()

    # The explorer's own thumbnail cache is keyed by path, not by download id,
    # so it needs its own sweep: drop anything whose source file has since been
    # deleted or replaced (a moved one is kept for a grace period - see
    # prune_thumb_cache).
    explorer = prune_thumb_cache()
    stats['explorer_pruned'] = explorer['deleted']
    stats['explorer_kept'] = explorer['kept']
    stats['explorer_freed'] = explorer['freed']
    stats['explorer_migrated'] = explorer.get('migrated', 0)

    seek = seek_previews.clear()
    stats['seek_previews_deleted'] = seek['deleted']
    stats['seek_previews_freed'] = seek['freed']
    return stats


def run_check_files():
    """Look on disk for every finished download's file (or folder) and set
    `file_deleted` to match. The flag otherwise only moves when something
    happens to look - opening the viewer, the "On disk" filter - so a file
    deleted over SMB or in the explorer stays "present" until then.

    Only finished downloads are checked: an unfinished one has nothing to be
    deleted yet. -> {checked, present, missing, marked_missing, restored}"""
    from backend.web_app.helpers import local_copy_exists
    db = get_db()
    stats = {'checked': 0, 'present': 0, 'missing': 0, 'marked_missing': 0, 'restored': 0}
    for d in db.get_all_downloads():
        if d.get('status') != 'done':
            continue
        stats['checked'] += 1
        exists = local_copy_exists(d)
        stats['present' if exists else 'missing'] += 1
        was_deleted = bool(d.get('file_deleted'))
        if was_deleted == exists:
            db.update_download_by_id(d['id'], file_deleted=not exists)
            stats['restored' if exists else 'marked_missing'] += 1
        # Folder pulls finished before file counts were recorded: count them
        # now, so the downloads list offers their per-file view.
        if exists and d.get('downloaded_from') == 'vps' and d.get('file_count') is None:
            count = _local_file_count(d)
            if count:
                db.update_download_by_id(d['id'], file_count=count)
    return stats


def _local_file_count(download):
    """Files under a download's local folder; None when it is a single file."""
    import os
    from backend.web_app.helpers import candidate_file_paths
    for p in candidate_file_paths(download, download.get('file') or ''):
        if p.is_dir():
            return sum(len(names) for _root, _dirs, names in os.walk(p))
        if p.exists():
            return None
    return None


def _summarize_check_files(stats):
    changes = []
    if stats.get('marked_missing'):
        changes.append(f"{stats['marked_missing']} marked missing")
    if stats.get('restored'):
        changes.append(f"{stats['restored']} found again")
    head = f"{stats.get('present', 0)} of {stats.get('checked', 0)} on disk"
    return f"{head}; {', '.join(changes)}" if changes else f"{head}; no changes"


def run_theme_sync():
    from backend import movie_folders
    return movie_folders.resync_all()


def _summarize_theme_sync(stats):
    parts = [f"{stats.get('folders', 0)} folder{'' if stats.get('folders') == 1 else 's'}"]
    for key, label in (('themes_removed', 'themes of deleted movies removed'),
                       ('folders_removed', 'empty folders removed'),
                       ('moved', 'movies moved into folders'), ('themes_queued', 'themes queued')):
        if stats.get(key):
            parts.append(f"{stats[key]} {label}")
    return ', '.join(parts) if len(parts) > 1 else f"{parts[0]}; nothing to do"


def _summarize_sync(stats):
    parts = []
    for key, label in (('generated', 'generated'), ('orphan_deleted', 'orphans removed'),
                       ('db_count_fixed', 'counts fixed'), ('explorer_pruned', 'explorer thumbs pruned'),
                       ('explorer_migrated', 'explorer thumbs renamed to content keys'),
                       ('seek_previews_deleted', 'seek previews cleared')):
        if stats.get(key):
            parts.append(f"{stats[key]} {label}")
    return ', '.join(parts) or 'nothing to do'


JOBS = {
    'sync_thumbnails': {
        'label': 'Sync thumbnails',
        'run': run_sync_thumbnails,
        'summarize': _summarize_sync,
        # Screenshots of each video as it finishes. Off, the downloads have
        # none until this job runs and fills them in - for a box that would
        # rather not run four ffmpegs over a 50 GB file the moment it lands.
        'options': {'after_download': True},
    },
    'ytdlp_upgrade': {
        'label': 'Upgrade yt-dlp',
        'run': ytdlp_update.run,
        'summarize': lambda outcome: outcome['message'],
        'failed': lambda outcome: outcome['status'] in ytdlp_update.FAILURES,
        # It can wait hours for a download to end, so not on the scheduler's
        # own thread: the other jobs still have to run
        'start': lambda: ytdlp_update.start(),
        'running': ytdlp_update.running,
        # On out of the box: sites change, and an old yt-dlp stops working.
        # Sunday, an hour after the theme sync (which uses yt-dlp itself)
        'default': {'enabled': True, 'time': '05:00', 'days': [6]},
    },
    'check_files': {
        'label': 'Check files on disk',
        'run': run_check_files,
        'summarize': _summarize_check_files,
    },
    # On out of the box: daily, like a media server's own library scan
    'theme_sync': {
        'label': 'Sync movie themes',
        'run': run_theme_sync,
        'summarize': _summarize_theme_sync,
        'default': {'enabled': True, 'time': '04:00'},
    },
}


# --------------------------------------------------------------------------
# Schedules
# --------------------------------------------------------------------------

# Held from reading the schedules to writing them back: they are one blob, and
# jobs finish on several threads
_write_lock = threading.RLock()

# What every job was saved as before some were on by default. Saving one job
# writes them all, so this in the store means nobody chose it.
_NEVER_CHOSEN = {'enabled': False, 'time': '03:00', 'days': ALL_DAYS, 'armed_at': None}


def read_schedules():
    """Every known job's schedule, defaults filled in for unconfigured ones."""
    raw = get_db().get_setting(SETTINGS_KEY)
    stored = {}
    if raw:
        try:
            stored = json.loads(raw) or {}
        except (ValueError, TypeError):
            logger.warning("job_schedules setting is not valid JSON; ignoring it")

    schedules = {}
    for job_id in JOBS:
        entry = stored.get(job_id) or {}
        default = JOBS[job_id].get('default') or {}
        if not entry.get('chosen') and all(entry.get(k) == v for k, v in _NEVER_CHOSEN.items()):
            entry = {k: v for k, v in entry.items() if k not in _NEVER_CHOSEN}
        schedules[job_id] = {
            'enabled': bool(entry.get('enabled', default.get('enabled', False))),
            'time': entry.get('time') or default.get('time') or '03:00',
            'days': entry.get('days') if isinstance(entry.get('days'), list) else default.get('days') or ALL_DAYS,
            'last_run': entry.get('last_run'),
            'last_status': entry.get('last_status'),
            'last_summary': entry.get('last_summary'),
            # Slots at or before this are treated as already handled - see
            # save_schedule(). Kept apart from last_run so the UI never shows a
            # run that did not happen.
            'armed_at': entry.get('armed_at'),
            # A run that couldn't do its work yet asks for another one then
            'retry_at': entry.get('retry_at'),
            # Whether somebody set this schedule, rather than it being a default
            'chosen': bool(entry.get('chosen')),
            'options': _options(job_id, entry.get('options')),
        }
    return schedules


def _options(job_id, stored):
    """A job's options: its defaults, overridden by what was saved."""
    options = dict(JOBS[job_id].get('options') or {})
    if isinstance(stored, dict):
        options.update({k: bool(v) for k, v in stored.items() if k in options})
    return options


def job_option(job_id, key):
    """One option of a job (see JOBS[...]['options']). Never raises: an
    unreadable store falls back to the default."""
    try:
        return bool(read_schedules()[job_id]['options'].get(key))
    except Exception:
        logger.warning("Could not read job option %s.%s", job_id, key, exc_info=True)
        return bool((JOBS.get(job_id, {}).get('options') or {}).get(key))


def _persist(schedules):
    with _write_lock:
        get_db().set_setting(SETTINGS_KEY, json.dumps(schedules))


def parse_time(value):
    """'HH:MM' -> (hour, minute). Raises ValueError on anything else."""
    if value is not None and not isinstance(value, str):
        raise ValueError('Time must look like HH:MM')
    hour, _, minute = (value or '').partition(':')
    try:
        hour, minute = int(hour), int(minute)
    except ValueError:
        raise ValueError('Time must look like HH:MM')
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError('Time must be between 00:00 and 23:59')
    return hour, minute


def save_schedule(job_id, enabled=None, at=None, days=None, options=None):
    """Update one job's schedule. Returns the stored entry.

    Any save re-arms the schedule: a slot that already passed today belonged to
    the schedule the user just replaced, so it is marked handled. Without this,
    enabling a job at 22:00 with a 03:00 time - or moving the time earlier -
    would fire it on the spot instead of tomorrow, which is never what the
    person clicking meant.
    """
    if job_id not in JOBS:
        raise KeyError(job_id)

    with _write_lock:
        return _save_schedule(job_id, enabled, at, days, options)


def _save_schedule(job_id, enabled, at, days, options):
    schedules = read_schedules()
    entry = schedules[job_id]

    if at is not None:
        hour, minute = parse_time(at)
        entry['time'] = f'{hour:02d}:{minute:02d}'
    if days is not None:
        cleaned = sorted({int(d) for d in days if 0 <= int(d) <= 6})
        if not cleaned:
            raise ValueError('Pick at least one day')
        entry['days'] = cleaned
    if enabled is not None:
        entry['enabled'] = bool(enabled)
    if options is not None:
        if not isinstance(options, dict):
            raise ValueError('Options must be an object')
        unknown = set(options) - set(entry['options'])
        if unknown:
            raise ValueError(f"Unknown option: {', '.join(sorted(unknown))}")
        entry['options'] = _options(job_id, {**entry['options'], **options})
    # An options-only save leaves the schedule as it was, so it doesn't re-arm
    # (which would swallow a catch-up run for no reason).
    rescheduled = at is not None or days is not None or enabled is not None
    if rescheduled:
        entry['chosen'] = True
        entry['retry_at'] = None
    if rescheduled and entry['enabled']:
        now = datetime.now()
        slot = _slot_today(entry, now)
        if slot and slot <= now:
            entry['armed_at'] = slot.isoformat()

    schedules[job_id] = entry
    _persist(schedules)
    return entry


def _slot_today(entry, now):
    try:
        hour, minute = parse_time(entry.get('time'))
    except (ValueError, TypeError):
        return None
    return now.replace(hour=hour, minute=minute, second=0, microsecond=0)


def next_run(entry, now=None):
    """When this schedule fires next, or None if it is off/invalid."""
    if not entry.get('enabled'):
        return None
    days = entry.get('days') or ALL_DAYS
    now = now or datetime.now()
    slot = _slot_today(entry, now)
    if not slot:
        return None
    retry = _retry_at(entry)
    for offset in range(0, 8):
        candidate = slot + timedelta(days=offset)
        if candidate.weekday() in days and candidate > now:
            return min(candidate, retry) if retry and retry > now else candidate
    return None


def _retry_at(entry):
    try:
        return datetime.fromisoformat(entry.get('retry_at') or '')
    except (ValueError, TypeError):
        return None


def _is_due(entry, now):
    if not entry.get('enabled'):
        return False
    retry = _retry_at(entry)
    if retry and now >= retry:
        return True
    if now.weekday() not in (entry.get('days') or ALL_DAYS):
        return False
    slot = _slot_today(entry, now)
    if not slot or now < slot:
        return False
    for stamp in (entry.get('last_run'), entry.get('armed_at')):
        if not stamp:
            continue
        try:
            if datetime.fromisoformat(stamp) >= slot:
                return False
        except ValueError:
            continue
    return True


def run_job(job_id, record=True, **kwargs):
    """Run a job by id and, by default, record the outcome on its schedule.

    Used by both the API's "Run now" and the scheduler, so the two can never
    drift apart. Raises whatever the job raises; the caller decides how loud to
    be about it. A result can ask for another run with `retry_after` (seconds),
    which happens only while the job is scheduled.
    """
    job = JOBS[job_id]
    started = datetime.now()
    try:
        result = job['run'](**kwargs)
    except Exception as e:
        if record:
            _record(job_id, started, 'error', str(e)[:300])
        raise
    if record:
        failed = job['failed'](result) if 'failed' in job else False
        again = result.get('retry_after') if isinstance(result, dict) else None
        _record(job_id, started, 'error' if failed else 'ok', job['summarize'](result)[:300],
                retry_at=datetime.now() + timedelta(seconds=again) if again else None)
    return result


def _record(job_id, when, status, summary, retry_at=None):
    with _write_lock:
        schedules = read_schedules()
        schedules[job_id].update({
            'last_run': when.isoformat(),
            'last_status': status,
            'last_summary': summary,
            'retry_at': retry_at.isoformat() if retry_at else None,
        })
        _persist(schedules)


class JobScheduler(threading.Thread):
    """Daemon thread that fires due jobs.

    A slot that passed while the service was down still runs on the next tick
    after startup: on a home server "the 3 AM sweep never happened because you
    rebooted at 2:55" is worse than it running a few minutes late.
    """

    def __init__(self, interval=TICK_SECONDS):
        super().__init__(daemon=True, name='job-scheduler')
        self.interval = interval
        self._stopping = threading.Event()

    def stop(self):
        self._stopping.set()

    def run(self):
        heartbeat.register('job_scheduler', every=self.interval)
        # A moment's grace so the first tick doesn't race database init.
        time.sleep(5)
        while not self._stopping.is_set():
            heartbeat.begin('job_scheduler')
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001 - the thread must survive
                logger.warning("job scheduler tick failed: %s", e)
                heartbeat.fail('job_scheduler', e)
            heartbeat.end('job_scheduler')
            self._stopping.wait(self.interval)

    def tick(self, now=None):
        now = now or datetime.now()
        for job_id, entry in read_schedules().items():
            if not _is_due(entry, now):
                continue
            job = JOBS[job_id]
            if 'start' in job:
                # Recorded when it ends, so it stays due while it runs
                if not job['running']():
                    logger.info("starting scheduled job %s", job_id)
                    job['start']()
                continue
            logger.info("running scheduled job %s", job_id)
            print(f"⏰ Running scheduled job: {JOBS[job_id]['label']}")
            try:
                with heartbeat.doing('job_scheduler', JOBS[job_id]['label'], JOB_LIMIT_SECONDS):
                    run_job(job_id)
            except Exception as e:  # noqa: BLE001 - one bad job must not stop the rest
                logger.warning("scheduled job %s failed: %s", job_id, e)
                print(f"⚠️  Scheduled job {job_id} failed: {e}")
