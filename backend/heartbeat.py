"""What the Status page knows about the background workers.

A thread being alive says nothing: one that hangs in its first call, or fails
on every turn, is just as alive. So each worker's loop marks where its turn
starts and ends (`begin` / `end`) and what went wrong in it (`fail`), and
status.py reads that. `observe` is the same idea for things a worker talks to
anyway (the uplink, a torrent client): their last outcome, for free.

Everything is a few attribute writes in memory. A worker must never fail or
slow down because of it, so no function here raises, and all of them do
nothing for a worker that never registered (a test driving `tick()` by hand).

Error texts are cleaned on the way in (`safe_text`): what isn't stored can't
be shown.
"""
import hashlib
import re
import threading
import time
import urllib.parse
from contextlib import contextmanager

from backend.logsafe import redact

MAX_TEXT = 300
# How long a turn may take before the worker counts as stuck
STUCK_AFTER = 300

_lock = threading.Lock()
_beats = {}
_observed = {}
_started = time.monotonic()


def reset():
    """Forget everything (tests)."""
    with _lock:
        _beats.clear()
        _observed.clear()


def uptime() -> float:
    return time.monotonic() - _started


# --- text that is safe to keep ----------------------------------------------

_URL_LOGIN = re.compile(r'://\S*@')
_BARE_LOGIN = re.compile(r'[^\s:@/]+:[^\s@]+@(?=[\w.\[-])')
_URL_REST = re.compile(r'(\b[a-zA-Z][\w+.-]*://[^\s/?#\'"<>]+)[^\s\'"<>]*')
# '[Errno 111] ', '(psycopg2.OperationalError) ': noise to a reader
_CODES = re.compile(r'\[Errno -?\d+\] |^\([\w.]+(?:Error|Exception)\) ')
_AUTH_HEADER = re.compile(r'(?i)\b(basic|bearer)\s+[\w+/=.~-]{6,}')
_QUOTED_PATH = re.compile(r'([\'"])/.*?\1')
_PATH = re.compile(r'(?<![\w/:.])/[^\'":]*')


def safe_text(text, secrets=(), paths=False) -> str:
    """One short line with nothing in it that shouldn't be on a page: no login,
    no address past its host, none of `secrets`. `paths` also takes out file
    paths, which may lead into a secured folder."""
    try:
        line = next((ln.strip() for ln in str(text).splitlines() if ln.strip()), '')
    except Exception:  # noqa: BLE001 - an exception whose __str__ raises
        return ''
    # SQLAlchemy appends the statement and its values: filenames, settings
    line = line.split('[SQL:')[0].strip()
    for secret in secrets:
        if secret:
            for form in (str(secret), urllib.parse.quote(str(secret), safe='')):
                line = line.replace(form, '[redacted]')
    line = _URL_LOGIN.sub('://', line)
    line = _BARE_LOGIN.sub('', line)
    line = _URL_REST.sub(r'\1', line)
    line = _AUTH_HEADER.sub(r'\1 [redacted]', redact(line))
    line = _CODES.sub('', line)
    if paths:
        line = _QUOTED_PATH.sub('a file or folder', line)
        line = _PATH.sub('a file or folder', line)
    return line if len(line) <= MAX_TEXT else line[:MAX_TEXT - 1] + '…'


def describe(error, secrets=()) -> str:
    """An exception (or our own words) as a line for the page."""
    text = safe_text(error, secrets, paths=True)
    if isinstance(error, BaseException) and (not text or isinstance(error, KeyError)):
        return f'{type(error).__name__} {text}'.strip()
    return text


def config_tag(*parts) -> str:
    """Tells one configuration from another without keeping it: an outcome
    belongs to the settings it was reached with."""
    return hashlib.sha256('\0'.join(str(p or '') for p in parts).encode()).hexdigest()


# --- workers -----------------------------------------------------------------

class _Beat:
    def __init__(self, every, stuck_after, thread):
        self.every = every                  # seconds between turns; None: only when needed
        self.stuck_after = stuck_after
        self.thread = thread
        self.registered = time.monotonic()
        self.begun = None                   # monotonic start of the running turn
        self.ended = None                   # monotonic end of the last one
        self.ran_at = None                  # the same, wall clock
        self.failed = False
        self.failures = 0                   # turns in a row that failed
        self.last_error = None              # {at, message}, kept after it recovers
        self.job = None                     # (label, monotonic start, limit)


def register(worker, every=None, stuck_after=STUCK_AFTER):
    """Called by the worker's own thread, before its loop."""
    with _lock:
        _beats[worker] = _Beat(every, stuck_after, threading.current_thread())


def begin(worker):
    with _lock:
        beat = _beats.get(worker)
        if beat:
            beat.begun, beat.failed = time.monotonic(), False


def fail(worker, error):
    """Something in this turn didn't work. Several in one turn are one failure."""
    message = describe(error)
    with _lock:
        beat = _beats.get(worker)
        if beat:
            beat.failed = True
            beat.last_error = {'at': time.time(), 'message': message}


def end(worker):
    with _lock:
        beat = _beats.get(worker)
        if beat:
            beat.begun, beat.ended, beat.ran_at = None, time.monotonic(), time.time()
            beat.failures = beat.failures + 1 if beat.failed else 0


@contextmanager
def doing(worker, label, limit):
    """A long piece of work inside a turn, which may take up to `limit` seconds."""
    with _lock:
        beat = _beats.get(worker)
        if beat:
            beat.job = (label, time.monotonic(), limit)
    try:
        yield
    finally:
        with _lock:
            if beat:
                beat.job = None


def snapshot(worker):
    """Where a worker is, ages in seconds; None if it never registered."""
    now = time.monotonic()
    with _lock:
        beat = _beats.get(worker)
        if beat is None:
            return None
        job = beat.job
        return {
            # Not is_alive(), which breaks on a thread class that shadows Thread._stop
            'alive': beat.thread in threading.enumerate(),
            'every': beat.every,
            'stuck_after': job[2] if job else beat.stuck_after,
            'busy_for': None if beat.begun is None else now - (job[1] if job else beat.begun),
            'idle_for': now - (beat.ended or beat.registered),
            'job': job[0] if job else None,
            'ran_at': beat.ran_at,
            'failures': beat.failures,
            'last_error': beat.last_error,
        }


# --- things a worker talks to ------------------------------------------------

def observe(what, error=None, tag=None, secrets=()):
    """The outcome of talking to `what` just now: fine, or `error`."""
    message = describe(error, secrets) if error is not None else None
    with _lock:
        before = _observed.get(what)
        last = before['last_error'] if before and before['tag'] == tag else None
        now = time.time()
        _observed[what] = {
            'at': now, 'ok': error is None, 'tag': tag,
            'last_error': last if error is None else {'at': now, 'message': message},
        }


def observed(what):
    with _lock:
        seen = _observed.get(what)
        return dict(seen) if seen else None
