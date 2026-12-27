"""The Status page (Settings -> Status): does everything work?

One list of items - what DownLee talks to, what it runs on, and its background
workers - each `ok`, `problem`, `not_set_up`, `off` or `unknown`, in plain
words, with the settings tab that fixes it.

- **Nothing here makes the page wait.** Whatever needs the network or a
  subprocess (Telegram, the VPS, the torrent clients, yt-dlp) runs on its own
  thread (`_Checks`). A request waits WAIT_SECONDS for them and then answers
  with what it has, `checking` set on the rest; the page asks again. A check
  past its deadline is a problem ("didn't answer"), and isn't started twice.
- **Nothing runs unless somebody looks**: no thread of its own, no polling.
- **Few logins.** Results are kept for a minute; the VPS goes over the
  explorer's pooled SSH session; a torrent client the torrent watcher polls
  anyway isn't asked again. After a rejected login the automatic checks leave
  it alone for AUTH_HOLD_SECONDS - qBittorrent and most SSH servers ban an
  address that keeps trying. Check again always asks.
- **A result belongs to its settings** (`tag`): saving new ones drops it.
- **Workers** report through heartbeat.py; a thread that is alive but stuck, or
  failing every time, is a problem.
- **No secrets, nothing secured**: every text goes through `safe_text`; a
  hidden torrent client and secured watched folders are left out unless asked
  for.
"""
import asyncio
import concurrent.futures
import json
import logging
import os
import socket
import subprocess
import threading
import time
from datetime import datetime

from sqlalchemy import text as sql
from sqlalchemy.exc import SQLAlchemyError

from backend import heartbeat
from backend.database import get_db
from backend.heartbeat import safe_text
from backend.ytdlp_gate import Updating, gate

logger = logging.getLogger(__name__)

OK, PROBLEM, NOT_SET_UP, OFF, UNKNOWN = 'ok', 'problem', 'not_set_up', 'off', 'unknown'

# How long a request waits for checks still running before it answers
WAIT_SECONDS = 1.0
FRESH_SECONDS = 60
YTDLP_FRESH_SECONDS = 900
AUTH_HOLD_SECONDS = 600
# Check again pressed twice is one check
FORCE_GAP_SECONDS = 3
# A check that never came back stops blocking the next one after this
ABANDON_SECONDS = 300
# Boot takes a moment: a worker not there yet isn't missing yet
STARTUP_SECONDS = 60

RESTART = 'Restart DownLee to bring it back.'
TORRENT_LABELS = {'transmission': 'Transmission', 'qbittorrent': 'qBittorrent', 'rtorrent': 'rTorrent'}


class Trouble(Exception):
    """A check that found a problem, in words for the page. `hold`: seconds the
    automatic checks leave it alone."""

    def __init__(self, message, hold=None):
        super().__init__(message)
        self.hold = hold


# --------------------------------------------------------------------------
# Running checks
# --------------------------------------------------------------------------

class _Slot:
    def __init__(self, tag):
        self.tag = tag
        self.result = None          # {state, message, detail, at}
        self.done = None            # monotonic
        self.hold = None
        self.started = None         # monotonic, while one runs
        self.started_at = None      # the same, wall clock
        self.deadline = 0
        self.run = 0
        self.last_error = None


class _Checks:
    def __init__(self):
        self._cond = threading.Condition()
        self._slots = {}

    def look(self, key, tag, fn, deadline, fresh=FRESH_SECONDS, force=False):
        """Start `fn` for `key` unless a recent enough result is there or it is
        already running. `fn` -> {state, message, detail?}, or raises Trouble."""
        now = time.monotonic()
        with self._cond:
            slot = self._slots.get(key)
            if slot is None or slot.tag != tag:
                slot = self._slots[key] = _Slot(tag)
            if slot.started is not None and now - slot.started < ABANDON_SECONDS:
                return slot
            keep = FORCE_GAP_SECONDS if force else (slot.hold or fresh)
            if slot.result is not None and now - slot.done < keep:
                return slot
            slot.run += 1
            slot.started, slot.started_at, slot.deadline = now, time.time(), deadline
            threading.Thread(target=self._work, args=(slot, slot.run, fn),
                             name=f'status-{key}', daemon=True).start()
        return slot

    def _work(self, slot, run, fn):
        hold = None
        try:
            result = fn()
        except Trouble as e:
            result, hold = {'state': PROBLEM, 'message': str(e)}, e.hold
        except SQLAlchemyError:
            result = {'state': UNKNOWN, 'message': "Its settings can't be read from the database."}
        except Exception as e:  # noqa: BLE001 - its text could quote a login
            logger.warning("status check failed: %s", type(e).__name__)
            result = {'state': PROBLEM, 'message': f'The check failed unexpectedly ({type(e).__name__}).'}
        with self._cond:
            if slot.run != run:
                return                              # abandoned; a newer one answers
            slot.result = {**result, 'at': time.time()}
            slot.done, slot.hold, slot.started = time.monotonic(), hold, None
            if result['state'] == PROBLEM:
                slot.last_error = {'at': slot.result['at'], 'message': result['message']}
            self._cond.notify_all()

    def wait(self, slots, seconds):
        """Until none of `slots` is running, or `seconds` are up."""
        def settled():
            return all(s.started is None or self._late(s) for s in slots)
        with self._cond:
            self._cond.wait_for(settled, timeout=seconds)

    @staticmethod
    def _late(slot):
        return time.monotonic() - slot.started >= slot.deadline

    def read(self, slot) -> dict:
        """{state, message, detail, checked_at, last_error, checking}"""
        with self._cond:
            if slot.started is not None and self._late(slot):
                message = f"It didn't answer within {slot.deadline} seconds."
                at = slot.started_at + slot.deadline
                slot.last_error = {'at': at, 'message': message}
                return {'state': PROBLEM, 'message': message, 'checked_at': at, 'last_error': slot.last_error}
            result = slot.result or {'state': UNKNOWN, 'message': 'Checking…', 'at': None}
            return {
                'state': result['state'], 'message': result['message'], 'detail': result.get('detail'),
                'checked_at': result['at'], 'last_error': slot.last_error,
                'checking': slot.started is not None,
            }


_checks = _Checks()


def reset():
    """Forget every result (tests)."""
    global _checks
    _checks = _Checks()


# --------------------------------------------------------------------------
# The checks themselves
# --------------------------------------------------------------------------

def _reason(error) -> str:
    """Why a connection failed, in our own words where we have them."""
    # paramiko wraps the reasons, one per address it tried
    error = next(iter((getattr(error, 'errors', None) or {}).values()), error)
    if isinstance(error, TimeoutError):
        return "It didn't answer in time."
    if isinstance(error, ConnectionRefusedError):
        return 'It refused the connection. Is it running, and is the port right?'
    if isinstance(error, socket.gaierror):
        return "Its host name can't be found."
    return "It can't be reached."


async def _ask_telegram(client):
    if not client.is_connected():
        return 'disconnected'
    if not await client.is_user_authorized():
        return 'logged_out'
    # The login state is remembered by the client; this asks Telegram itself
    return 'ok' if await client.get_me() else 'logged_out'


def _check_telegram(downloader):
    future = asyncio.run_coroutine_threadsafe(_ask_telegram(downloader.client), downloader.loop)
    try:
        answer = future.result(timeout=10)
    except concurrent.futures.TimeoutError:
        future.cancel()
        raise Trouble("Telegram didn't answer in time.") from None
    if answer == 'disconnected':
        raise Trouble('Not connected to Telegram. DownLee keeps trying.')
    if answer == 'logged_out':
        raise Trouble('Not logged in, so nothing is picked up from Telegram.')
    chats = len(downloader.channels or [])
    if not chats:
        return {'state': OK, 'message': 'Logged in, but no chat is being watched.'}
    return {'state': OK, 'message': f"Logged in, watching {chats} {'chat' if chats == 1 else 'chats'}."}


def _check_vps():
    import paramiko
    from backend.web_app import vps
    # The session is shared with the explorer, which may hold it for a while
    if not vps._POOL_LOCK.acquire(timeout=3):
        return {'state': UNKNOWN, 'message': 'The connection is busy with something else right now.'}
    try:
        for last_try in (False, True):
            reused = vps._POOL['client'] is not None
            try:
                with vps.vps_session(timeout=6) as (_client, sftp):
                    channel = sftp.get_channel()
                    before = channel.gettimeout()
                    channel.settimeout(5)
                    try:
                        sftp.normalize('.')
                    finally:
                        channel.settimeout(before)
                return {'state': OK, 'message': 'Connected.'}
            except (paramiko.SSHException, OSError, EOFError):
                # The warm session may just have died; log in once afresh
                if last_try or not reused:
                    raise
    except paramiko.AuthenticationException:
        raise Trouble('It rejected the username or password.', AUTH_HOLD_SECONDS) from None
    except ValueError as e:
        raise Trouble(safe_text(e)) from None
    except paramiko.SSHException:
        raise Trouble("It didn't answer as an SSH server should.") from None
    except (OSError, EOFError) as e:
        raise Trouble(_reason(e)) from None
    finally:
        vps._POOL_LOCK.release()


def _is_login_refused(message) -> bool:
    message = message.lower()
    return 'authentication failed' in message or 'rejected the username' in message


def _check_torrent(client):
    from backend.web_app.torrent import load_torrent_config, torrent_test
    cfg = load_torrent_config(client)
    try:
        answer = torrent_test(client, config=cfg)
    except ValueError as e:
        message = safe_text(e, [cfg['password']] if cfg else ())
        raise Trouble(message, AUTH_HOLD_SECONDS if _is_login_refused(message) else None) from None
    except OSError as e:
        raise Trouble(_reason(e)) from None
    return {'state': OK, 'message': 'Connected.', 'detail': safe_text(answer).replace('Connected to ', '', 1)}


def _check_ytdlp(path):
    try:
        with gate.use(20):
            run = subprocess.run([path, '--version'], capture_output=True, text=True, timeout=25)
    except Updating:
        raise Trouble('It is being updated.') from None
    except subprocess.TimeoutExpired:
        raise Trouble("It didn't start in time.") from None
    except OSError:
        raise Trouble("It can't be started. Upgrading it under Jobs may repair it.") from None
    if run.returncode != 0:
        raise Trouble("It doesn't start. Upgrading it under Jobs may repair it.")
    return {'state': OK, 'message': 'Installed.', 'detail': f'Version {safe_text(run.stdout)}'}


def _check_loop(loop):
    """The loop that runs every yt-dlp download: does it still turn?"""
    if not loop.is_running():
        raise Trouble(f'It has stopped. {RESTART}')
    turned = threading.Event()
    loop.call_soon_threadsafe(turned.set)
    if not turned.wait(5):
        raise Trouble(f"It is stuck: links added now won't start. {RESTART}")
    return {'state': OK, 'message': 'Running.'}


# --------------------------------------------------------------------------
# Items
# --------------------------------------------------------------------------

def _item(id, group, label, state, message, detail=None, last_error=None, checked_at=None,
          tab=None, checking=False) -> dict:
    return {'id': id, 'group': group, 'label': label, 'state': state, 'message': message,
            'detail': detail or None, 'last_error': last_error, 'checked_at': checked_at,
            'tab': tab, 'checking': checking}


def _newer(a, b):
    """The later of two {at, message}, either of which may be None."""
    return max((e for e in (a, b) if e), key=lambda e: e['at'], default=None)


class _Snapshot:
    """One answer: `start` what needs starting, wait once, then `build`."""

    def __init__(self, web, include_hidden, force):
        self.web = web
        self.include_hidden = include_hidden
        self.force = force
        self.slots = []

    def look(self, *args, **kwargs):
        slot = _checks.look(*args, force=self.force, **kwargs)
        self.slots.append(slot)
        return slot

    def items(self) -> list:
        # Each entry is prepared first (which starts its check, and gives a
        # function that reads it) and read after the one shared wait, so all
        # checks run side by side.
        parts = [(id, group, label, self._try(prepare)) for id, group, label, prepare in self._parts()]
        _checks.wait(self.slots, WAIT_SECONDS)
        read = [(id, group, label, self._try(got) if callable(got) else got) for id, group, label, got in parts]
        return [_item(id, group, label, **fields) for id, group, label, fields in read if fields is not None]

    @staticmethod
    def _try(fn):
        """One item that can't be worked out must not take the page with it."""
        try:
            return fn()
        except SQLAlchemyError:
            message = "Its settings can't be read from the database."
        except Exception as e:  # noqa: BLE001
            logger.warning("status item failed: %s", type(e).__name__)
            message = f"It couldn't be checked ({type(e).__name__})."
        return {'state': UNKNOWN, 'message': message}

    def _parts(self):
        from backend.web_app.torrent import CLIENTS
        from backend import media_servers
        yield 'internet', 'connections', 'Internet', self.internet
        yield 'telegram', 'connections', 'Telegram', self.telegram
        yield 'vps', 'connections', 'VPS', self.vps
        for client in CLIENTS:
            yield f'torrent:{client}', 'connections', TORRENT_LABELS.get(client, client), self.torrent(client)
        for kind in media_servers.KINDS:
            yield f'media:{kind}', 'connections', media_servers.LABELS[kind], self.media_server(kind)
        yield 'database', 'system', 'Database', self.database
        yield 'ytdlp', 'system', 'yt-dlp', self.ytdlp
        yield 'ffmpeg', 'system', 'ffmpeg', self.ffmpeg
        yield 'download_queue', 'workers', 'Download queue', self.worker(
            'download_queue', 'Starts waiting downloads as slots free up.')
        yield 'ytdlp_loop', 'workers', 'yt-dlp downloads', self.ytdlp_loop
        yield 'net_watchdog', 'workers', 'Network watchdog', self.net_watchdog
        yield 'torrent_watcher', 'workers', 'Torrent watcher', self.torrent_watcher
        yield 'job_scheduler', 'workers', 'Job scheduler', self.job_scheduler
        yield 'vps_autosync', 'workers', 'VPS auto-sync', self.vps_autosync
        yield 'movie_folders', 'workers', 'Movie folders & themes', self.movie_folders
        yield 'media_refresh', 'workers', 'Media server refresh', self.media_refresh

    # --- connections -------------------------------------------------------

    def internet(self):
        from backend import config
        if not config.NET_WATCHDOG:
            return None                     # nothing else knows
        seen = heartbeat.observed('internet')
        if not seen:
            return {'state': UNKNOWN, 'message': 'Not checked yet.'}
        fields = {'checked_at': seen['at'], 'last_error': seen['last_error']}
        if time.time() - seen['at'] > 3 * config.NET_PROBE_INTERVAL + 60:
            return {'state': UNKNOWN, 'message': "It hasn't been checked for a while.", **fields}
        if not seen['ok']:
            return {'state': PROBLEM, 'message': 'No connection. Interrupted downloads go on once it is back.', **fields}
        return {'state': OK, 'message': 'Connected.', **fields}

    def telegram(self):
        downloader = getattr(self.web, 'telegram_downloader', None)
        if downloader is None or (downloader.client and getattr(downloader, 'loop', None) is None):
            return {'state': UNKNOWN, 'message': 'It is still starting.', 'tab': 'telegram'}
        if not downloader.client:
            return {'state': NOT_SET_UP, 'message': 'No Telegram account is set up.', 'tab': 'telegram'}
        slot = self.look('telegram', (id(downloader.client), bool(downloader.authorized)),
                         lambda: _check_telegram(downloader), deadline=12)

        def draw():
            fields = _checks.read(slot)
            seen = heartbeat.observed('telegram')
            fields['last_error'] = _newer(fields['last_error'], seen and seen['last_error'])
            return {**fields, 'tab': 'telegram'}
        return draw

    def vps(self):
        raw = get_db().get_setting('vps_config')
        try:
            configured = bool(raw and json.loads(raw).get('host'))
        except (ValueError, AttributeError):
            configured = False
        if not configured:
            return {'state': NOT_SET_UP, 'message': 'No VPS is set up.', 'tab': 'vps'}
        slot = self.look('vps', heartbeat.config_tag(raw), _check_vps, deadline=15)

        def draw():
            return {**_checks.read(slot), 'tab': 'vps'}
        return draw

    def torrent(self, client):
        def prepare():
            from backend.config import TORRENT_WATCH_INTERVAL
            from backend.web_app.torrent import read_torrent_settings, torrent_config_tag
            sub = read_torrent_settings().get(client) or {}
            if sub.get('hidden') and not self.include_hidden:
                return None
            if not sub.get('url'):
                return {'state': NOT_SET_UP, 'message': "It isn't set up.", 'tab': 'vps'}
            tag, key = torrent_config_tag(sub), f'torrent:{client}'
            seen = heartbeat.observed(key)
            if seen and (seen['tag'] != tag or time.time() - seen['at'] > max(FRESH_SECONDS, 2 * TORRENT_WATCH_INTERVAL)):
                seen = None
            slot = None
            if self.force or not seen:
                slot = self.look(key, tag, lambda: _check_torrent(client), deadline=15)

            def draw():
                fields = _checks.read(slot) if slot else None
                if fields and (not seen or (fields['checked_at'] or 0) >= seen['at']):
                    return {**fields, 'tab': 'vps'}
                # What the torrent watcher just saw is as good as asking
                return {'state': OK if seen['ok'] else PROBLEM,
                        'message': 'Connected.' if seen['ok'] else seen['last_error']['message'],
                        'checked_at': seen['at'], 'last_error': seen['last_error'], 'tab': 'vps',
                        'checking': bool(fields and fields.get('checking'))}
            return draw
        return prepare

    def media_server(self, kind):
        """How its last refresh went: known already, so nothing is asked."""
        def prepare():
            from backend import media_servers
            state = media_servers.public_state(kind)
            tab = {'tab': 'media-servers'}
            if not state['configured']:
                return {'state': NOT_SET_UP, 'message': "It isn't set up.", **tab}
            if not state['enabled']:
                return {'state': OFF, 'message': "It isn't told about new downloads.", **tab}
            last = state['last']
            if not last:
                return {'state': UNKNOWN, 'message': 'Not tried yet: it is told when the next download finishes.', **tab}
            at = _iso_time(last['at'])
            if last['status'] in ('error', 'retrying'):
                message = safe_text(last['message'])
                again = ' It will be tried again.' if last['status'] == 'retrying' else ''
                return {'state': PROBLEM, 'message': f'The last refresh failed: {message}.{again}', 'checked_at': at,
                        'last_error': {'at': at, 'message': message}, **tab}
            return {'state': OK, 'message': 'The last refresh worked.', 'checked_at': at, **tab}
        return prepare

    # --- system ------------------------------------------------------------

    def database(self):
        started = time.monotonic()
        try:
            with get_db().engine.connect() as conn:
                conn.execute(sql('SELECT 1'))
        except SQLAlchemyError as e:
            heartbeat.observe('database', getattr(e, 'orig', None) or e)
        else:
            heartbeat.observe('database')
        seen = heartbeat.observed('database')
        fields = {'checked_at': seen['at'], 'last_error': seen['last_error']}
        if not seen['ok']:
            return {'state': PROBLEM, 'message': "It doesn't answer. Is PostgreSQL running?", **fields}
        return {'state': OK, 'message': f'Answers in {max(1, round((time.monotonic() - started) * 1000))} ms.', **fields}

    def ytdlp(self):
        from backend.ytdlp_handler import YtdlpDownloader
        path = YtdlpDownloader.YTDLP_PATH
        if gate.closed:  # its files are being swapped: missing now means nothing
            return {'state': OK, 'message': 'Being updated.', 'checked_at': time.time(), 'tab': 'jobs'}
        try:
            tag = (path, os.stat(path).st_mtime_ns)
        except OSError:
            return {'state': PROBLEM, 'message': "It isn't installed, so links can't be downloaded.",
                    'checked_at': time.time(), 'tab': 'jobs'}
        slot = self.look('ytdlp', tag, lambda: _check_ytdlp(path), deadline=30, fresh=YTDLP_FRESH_SECONDS)

        def draw():
            return {**_checks.read(slot), 'tab': 'jobs'}
        return draw

    def ffmpeg(self):
        from backend.utils import find_tool
        if find_tool('ffmpeg'):
            return {'state': OK, 'message': 'Installed.', 'checked_at': time.time()}
        return {'state': PROBLEM, 'message': "It isn't installed: no previews, and video and sound "
                                             "downloaded separately can't be joined.", 'checked_at': time.time()}

    # --- workers -----------------------------------------------------------

    def worker(self, name, about, tab=None, fail_after=3):
        def prepare():
            return {**judge(heartbeat.snapshot(name), about, fail_after), 'tab': tab}
        return prepare

    def ytdlp_loop(self):
        loop = getattr(self.web, 'event_loop', None)
        if loop is None:
            return {'state': UNKNOWN, 'message': 'It is still starting.'}
        slot = self.look('ytdlp_loop', id(loop), lambda: _check_loop(loop), deadline=8, fresh=10)

        def draw():
            return _checks.read(slot)
        return draw

    def net_watchdog(self):
        from backend import config
        if not config.NET_WATCHDOG:
            return {'state': OFF, 'message': 'Switched off with NET_WATCHDOG in .env.'}
        return self.worker('net_watchdog', 'Resumes downloads that a lost connection interrupted.')()

    def torrent_watcher(self):
        from backend import config
        if not config.TORRENT_WATCH:
            return {'state': OFF, 'message': 'Switched off with TORRENT_WATCH in .env.'}
        return self.worker('torrent_watcher', 'Watches for finished torrents.', tab='vps')()

    def job_scheduler(self):
        from backend.jobs import JOBS, read_schedules
        fields = self.worker('job_scheduler', 'Starts the scheduled jobs.', tab='jobs')()
        if fields['state'] != OK:
            return fields
        failed = [(job, s) for job, s in read_schedules().items() if s['enabled'] and s['last_status'] == 'error']
        if not failed:
            return fields
        errors = [{'at': _iso_time(s['last_run']) or 0,
                   'message': safe_text(s['last_summary'] or 'No reason given', paths=True)} for _job, s in failed]
        names = ' and '.join(f"“{JOBS[job]['label']}”" for job, _s in failed)
        return {**fields, 'state': PROBLEM, 'message': f'{names} failed the last time it ran.' if len(failed) == 1
                else f'{names} failed the last time they ran.', 'last_error': _newer(fields['last_error'], max(errors, key=lambda e: e['at']))}

    def vps_autosync(self):
        from backend.web_app.vps import load_vps_credentials
        creds = load_vps_credentials()
        folders = [f for f in get_db().get_vps_watch_folders()
                   if f.get('auto_sync') and creds and f.get('host') == creds['host']
                   and f.get('username') == creds['username'] and (f.get('port') or 22) == creds['port']
                   and (self.include_hidden or not f.get('is_secured'))]
        if not folders:
            return {'state': OFF, 'message': 'No watched folder syncs on its own.', 'tab': 'vps'}
        # Hourly, so waiting for three failures would take the afternoon
        return self.worker('vps_autosync', 'Looks for new files in the watched folders every hour.',
                           tab='vps', fail_after=1)()

    def movie_folders(self):
        from backend import movie_folders
        return {**judge_pool(movie_folders.health()), 'tab': 'folders'}

    def media_refresh(self):
        from backend import media_servers
        if not any(media_servers.load_config(kind)['enabled'] for kind in media_servers.KINDS):
            return {'state': OFF, 'message': 'No media server is switched on.', 'tab': 'media-servers'}
        beat = heartbeat.snapshot('media_refresh')
        if beat is None:
            return {'state': OK, 'message': 'Idle. It starts when a download finishes.', 'tab': 'media-servers'}
        return {**judge(beat, 'Tells the media servers about new files.'), 'tab': 'media-servers'}


def _iso_time(value):
    """Unix time of an ISO timestamp (a naive one is server time), or None."""
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).timestamp()
    except ValueError:
        return None


def span(seconds) -> str:
    seconds = int(seconds)
    if seconds < 90:
        return f'{seconds} seconds'
    if seconds < 90 * 60:
        return f'{round(seconds / 60)} minutes'
    return f'{round(seconds / 3600)} hours'


def judge(beat, about, fail_after=3) -> dict:
    """A worker's heartbeat -> its state."""
    if beat is None:
        if heartbeat.uptime() < STARTUP_SECONDS:
            return {'state': UNKNOWN, 'message': 'It is still starting.'}
        return {'state': PROBLEM, 'message': f"It isn't running. {RESTART}"}
    fields = {'checked_at': beat['ran_at'], 'last_error': beat['last_error']}

    def problem(message):
        return {'state': PROBLEM, 'message': message, **fields}

    if not beat['alive']:
        return problem(f'It has stopped. {RESTART}')
    if beat['busy_for'] is not None:
        if beat['busy_for'] > beat['stuck_after']:
            on = f" on “{beat['job']}”" if beat['job'] else ''
            return problem(f"It has been stuck{on} for {span(beat['busy_for'])}. {RESTART}")
    elif beat['every'] and beat['idle_for'] > beat['every'] + max(60, beat['every']):
        return problem(f"It hasn't run for {span(beat['idle_for'])}. {RESTART}")
    if beat['failures'] >= fail_after:
        return problem('Its last run failed.' if beat['failures'] == 1
                       else f"It has failed {beat['failures']} times in a row.")
    if beat['job']:
        return {'state': OK, 'message': f"Running “{beat['job']}” for {span(beat['busy_for'] or 0)}.", **fields}
    if beat['failures']:
        return {'state': OK, 'message': 'Its last run failed; it is trying again.', **fields}
    return {'state': OK, 'message': about, **fields}


# yt-dlp gets five minutes per theme; moving a library's movies can take longer
POOL_STUCK_SECONDS = 3600


def judge_pool(health, now=None) -> dict:
    """The movie-folder workers, which start with the first job and then stay."""
    now = now or time.time()
    fields = {'checked_at': health['ended_at'], 'last_error': health['last_error']}
    if health['alive'] < health['threads'] and health['waiting']:
        return {'state': PROBLEM, 'message': f'It has stopped. {RESTART}', **fields}
    if health['running'] and now - health['running_since'] > POOL_STUCK_SECONDS:
        return {'state': PROBLEM, 'message': f"One of its jobs has been stuck for {span(now - health['running_since'])}. "
                                             "Stop it under Movies & themes, Activity.", **fields}
    # Jobs in line with nobody taking them
    if health['waiting'] and not health['running']:
        quiet = now - max(health['waiting_since'], health['ended_at'] or 0)
        if quiet > STARTUP_SECONDS * 5:
            return {'state': PROBLEM, 'message': f'Jobs have been waiting for {span(quiet)} and none starts. {RESTART}', **fields}
    if health['failures'] >= 3:
        return {'state': PROBLEM, 'message': f"Its last {health['failures']} jobs failed.", **fields}
    if health['running']:
        waiting = f", {health['waiting']} waiting" if health['waiting'] else ''
        return {'state': OK, 'message': f"Working on {health['running']}{waiting}.", **fields}
    return {'state': OK, 'message': 'Idle. It starts when there is something to do.', **fields}


def snapshot(web, include_hidden=False, force=False) -> dict:
    """The whole page. Never raises for one item, and waits WAIT_SECONDS at most
    for what is still being checked."""
    items = _Snapshot(web, include_hidden, force).items()
    return {'now': time.time(), 'items': items}
