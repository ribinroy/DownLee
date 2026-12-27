"""Download speed limits: one ceiling shared by every running local download.

Telegram, yt-dlp and VPS->home SFTP transfers all pay for the bytes they
receive out of one token bucket, so the *total* holds however many run at once.
Torrents run on the VPS and never touch this line, so they are not counted.

- **Settings** are one JSON blob (``speed_limits``): a base ``limit`` (bytes/s,
  None = unlimited) and an ordered list of schedule ``rules``, each a time
  window on some weekdays with a limit of its own (None = full speed).
- **Precedence: the first enabled rule in the list whose window covers now
  wins, outright.** Overlapping rules are never combined (no "lowest wins"), so
  what is in force can be read off the list top to bottom; with no rule
  matching, the base limit applies.
- **A window belongs to the day it starts on.** Monday 22:00-06:00 runs into
  Tuesday morning; the end is exclusive; start == end is a full 24 hours.
  Times are the server's local wall clock, weekdays Monday = 0.

**The bucket is post-paid.** A handler writes the bytes it got, then pays for
them, waiting while the bucket is overdrawn - it stops reading meanwhile, so
the sender backs off, and nothing received is ever thrown away. Payments are
split into ``SLICE`` pieces served first come first served, so downloads with
different chunk sizes (512 KB Telegram, 128 KB SFTP) still get equal shares.
Over any stretch of T seconds the total is at most rate x T plus
``BURST_SECONDS`` worth, plus what each download had in flight.

Every wait is at most ``MAX_WAIT`` long and re-reads the limit, so a changed
limit, a schedule boundary, a stop or a pause all take effect at once. With no
limit in force ``acquire`` is a clock read and a comparison.
"""
import asyncio
import json
import logging
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timedelta

from backend.database import get_db

logger = logging.getLogger(__name__)

SETTINGS_KEY = 'speed_limits'
MIN_LIMIT = 50 * 1024             # below this a chunk takes so long it looks dead
MAX_LIMIT = 10 * 1024 ** 3
MAX_RULES = 20

SLICE = 128 * 1024
BURST_SECONDS = 0.5
MAX_WAIT = 0.25                   # longest single sleep: how fast a stop is noticed
REFRESH_SECONDS = 0.5             # how often the schedule is looked at again
LOAD_RETRY_SECONDS = 30           # after the settings could not be read


# --- settings ----------------------------------------------------------------

def _clean_limit(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError('The limit must be a number of bytes per second, or null for unlimited')
    if not MIN_LIMIT <= value <= MAX_LIMIT:  # NaN fails this too
        raise ValueError('The limit must be between 0.05 MB/s and 10240 MB/s')
    return int(value)


def _clean_time(value):
    from backend.jobs import parse_time
    return '%02d:%02d' % parse_time(value)


def _clean_rule(raw):
    if not isinstance(raw, dict):
        raise ValueError('A rule must be an object')
    if 'limit' not in raw:
        raise ValueError('A rule needs a limit (null for unlimited)')
    days = raw.get('days')
    if (not isinstance(days, list) or not days
            or any(isinstance(d, bool) or not isinstance(d, int) or not 0 <= d <= 6 for d in days)):
        raise ValueError('Pick at least one day (0 = Monday to 6 = Sunday)')
    enabled = raw.get('enabled', True)
    if not isinstance(enabled, bool):
        raise ValueError('enabled must be true or false')
    rule_id = raw.get('id')
    return {
        'id': rule_id[:64] if isinstance(rule_id, str) and rule_id else uuid.uuid4().hex[:12],
        'enabled': enabled,
        'start': _clean_time(raw.get('start')),
        'end': _clean_time(raw.get('end')),
        'days': sorted(set(days)),
        'limit': _clean_limit(raw['limit']),
    }


def clean_config(raw):
    """A validated {limit, rules}. Raises ValueError with a usable reason."""
    if not isinstance(raw, dict):
        raise ValueError('Expected an object')
    rules = raw.get('rules') or []
    if not isinstance(rules, list):
        raise ValueError('rules must be a list')
    if len(rules) > MAX_RULES:
        raise ValueError(f'At most {MAX_RULES} rules')
    rules = [_clean_rule(r) for r in rules]
    if len({r['id'] for r in rules}) != len(rules):
        raise ValueError('Two rules share an id')
    return {'limit': _clean_limit(raw.get('limit')), 'rules': rules}


def load_config():
    stored = get_db().get_setting(SETTINGS_KEY)
    try:
        return clean_config(json.loads(stored)) if stored else {'limit': None, 'rules': []}
    except (TypeError, ValueError) as e:
        logger.warning("ignoring unreadable speed limits: %s", e)
        return {'limit': None, 'rules': []}


_save_lock = threading.Lock()


def update_config(changes):
    """Change `limit` and/or replace `rules`; running downloads follow at once."""
    if not isinstance(changes, dict):
        raise ValueError('Expected an object')
    unknown = set(changes) - {'limit', 'rules'}
    if unknown:
        raise ValueError(f"Unknown setting: {', '.join(sorted(unknown))}")
    with _save_lock:
        config = clean_config({**load_config(), **changes})
        get_db().set_setting(SETTINGS_KEY, json.dumps(config))
        limiter.set_config(config)
    return config


# --- schedule ----------------------------------------------------------------

def _minutes(hhmm):
    return int(hhmm[:2]) * 60 + int(hhmm[3:])


def _covers(rule, now):
    start, end = _minutes(rule['start']), _minutes(rule['end'])
    minute, day = now.hour * 60 + now.minute, now.weekday()
    if start < end:
        return day in rule['days'] and start <= minute < end
    # Crosses midnight: tonight's window, or the tail of yesterday's
    return ((day in rule['days'] and minute >= start)
            or ((day - 1) % 7 in rule['days'] and minute < end))


def rule_at(config, now):
    """The rule in force at `now` (naive local time), or None for the base."""
    return next((r for r in config['rules'] if r['enabled'] and _covers(r, now)), None)


def limit_at(config, now):
    rule = rule_at(config, now)
    return rule['limit'] if rule else config['limit']


def next_change(config, now):
    """(when, rule or None) of the next moment the *limit* differs from the one
    in force now, or None if it never does. A hand-over between two rules with
    the same limit is not a change."""
    current = limit_at(config, now)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    moments = set()
    for rule in config['rules']:
        if not rule['enabled']:
            continue
        for offset in range(9):  # a week round, from today
            day = midnight + timedelta(days=offset)
            moments.add(day + timedelta(minutes=_minutes(rule['start'])))
            moments.add(day + timedelta(minutes=_minutes(rule['end'])))
    for at in sorted(moments):
        if at > now and limit_at(config, at) != current:
            return at, rule_at(config, at)
    return None


def describe(config=None, now=None):
    """The settings plus what is in force, why, and until when."""
    config = config or load_config()
    now = now or datetime.now()
    rule = rule_at(config, now)
    upcoming = next_change(config, now)
    return {
        **config,
        'min_limit': MIN_LIMIT,
        'max_limit': MAX_LIMIT,
        'now': now.astimezone().isoformat(timespec='seconds'),
        'tz': now.astimezone().tzname(),
        'current': {
            'limit': rule['limit'] if rule else config['limit'],
            'rule_id': rule['id'] if rule else None,
        },
        'next': upcoming and {
            'at': upcoming[0].astimezone().isoformat(timespec='seconds'),
            'limit': limit_at(config, upcoming[0]),
            'rule_id': upcoming[1]['id'] if upcoming[1] else None,
        },
    }


# --- the bucket --------------------------------------------------------------

class TokenBucket:
    """Thread-safe, post-paid, first come first served. It never sleeps: a
    caller asks, and is told either "paid" (0) or how long to wait first."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._rate = None
        self._tokens = 0.0
        self._at = clock()
        self._line = OrderedDict()  # ticket -> bytes it is waiting to pay for

    def _refill(self):
        now = self._clock()
        if self._rate:
            self._tokens = min(self._tokens + (now - self._at) * self._rate,
                               self._rate * BURST_SECONDS)
        self._at = now

    def set_rate(self, rate):
        with self._lock:
            if rate == self._rate:
                return
            self._refill()
            # A limit that just came on starts from zero, not from a burst
            self._tokens = 0.0 if not self._rate or not rate else min(
                self._tokens, rate * BURST_SECONDS)
            self._rate = rate

    def request(self, ticket, size):
        """Try to pay `size` bytes. Returns 0 when paid, else seconds until it
        is worth asking again; the ticket keeps its place in line meanwhile."""
        with self._lock:
            if not self._rate:
                self._line.pop(ticket, None)
                return 0
            self._refill()
            self._line.setdefault(ticket, size)
            ahead = 0
            for other, waiting in self._line.items():
                if other is ticket:
                    break
                ahead += waiting
            # First in line pays as soon as the bucket isn't overdrawn. Anyone
            # else may only overtake when that leaves enough for those ahead.
            if self._tokens >= (ahead + size if ahead else 0):
                self._tokens -= size
                del self._line[ticket]
                return 0
            return min(max((ahead - self._tokens) / self._rate, 0.001), MAX_WAIT)

    def leave(self, ticket):
        with self._lock:
            self._line.pop(ticket, None)


# --- the limiter -------------------------------------------------------------

class SpeedLimiter:
    """The shared limit as the handlers see it: `acquire(n)` after receiving n
    bytes, from a thread, or `await acquire_async(n)` on an event loop."""

    def __init__(self, clock=time.monotonic, now=datetime.now, load=load_config,
                 sleep=time.sleep, async_sleep=asyncio.sleep):
        self._clock, self._now, self._load = clock, now, load
        self._sleep, self._async_sleep = sleep, async_sleep
        self._lock = threading.Lock()
        self._activity_lock = threading.Lock()
        self.reset()

    def reset(self):
        """Forget everything; the settings are read again on next use."""
        with self._lock:
            self._bucket = TokenBucket(self._clock)
            self._config = None
            self._rate = None
            self._fresh_until = float('-inf')
        with self._activity_lock:
            self._activity = {}  # download -> [payments in progress, last sign of life]

    def set_config(self, config):
        with self._lock:
            self._config = config
            self._fresh_until = float('-inf')

    def current(self):
        """Bytes/s in force right now, or None for unlimited."""
        if self._clock() < self._fresh_until:
            return self._rate
        with self._lock:
            fresh_for = REFRESH_SECONDS
            try:
                if self._config is None:
                    self._config = self._load()
                rate = limit_at(self._config, self._now())
            except Exception as e:  # noqa: BLE001 - never fail a download over this
                logger.warning("speed limits unavailable, running unlimited: %s", e)
                rate, fresh_for = None, LOAD_RETRY_SECONDS
            self._bucket.set_rate(rate)
            self._rate = rate
            self._fresh_until = self._clock() + fresh_for
            return rate

    # Paying
    def _pay(self, size, key):
        """Yields how long to sleep, until `size` bytes are paid for."""
        ticket = object()
        self._enter(key)
        try:
            while size > 0:
                piece = min(size, SLICE)
                while True:
                    self.current()  # the limit may have changed while asleep
                    wait = self._bucket.request(ticket, piece)
                    if not wait:
                        break
                    yield wait
                size -= piece
        finally:
            self._bucket.leave(ticket)
            self._exit(key)

    def acquire(self, size, key=None, check=None):
        """Pay for `size` received bytes, sleeping as long as the limit asks.
        `check` runs before each sleep and may raise to give up (a stop)."""
        if self.current() is None:
            return
        payment = self._pay(size, key)
        try:
            for wait in payment:
                if check:
                    check()
                self._sleep(wait)
        finally:
            payment.close()

    async def acquire_async(self, size, key=None):
        """The same on an event loop; cancelling the task gives up the wait."""
        if self.current() is None:
            return
        payment = self._pay(size, key)
        try:
            for wait in payment:
                await self._async_sleep(wait)
        finally:
            payment.close()

    # Signs of life, for the network watchdog
    def _enter(self, key):
        if key is None:
            return
        now = self._clock()
        with self._activity_lock:
            if len(self._activity) > 200:
                self._activity = {k: v for k, v in self._activity.items()
                                  if v[0] or now - v[1] < 86400}
            entry = self._activity.setdefault(str(key), [0, now])
            entry[0] += 1
            entry[1] = now

    def _exit(self, key):
        if key is None:
            return
        with self._activity_lock:
            entry = self._activity.get(str(key))
            if entry:
                entry[0] = max(0, entry[0] - 1)
                entry[1] = self._clock()

    def quiet_for(self, key):
        """Seconds since this download last received bytes under a limit: 0
        while it is being held back, None if no limit ever applied to it.

        The watchdog needs this because a slow download's *recorded* progress
        can stand still while it is perfectly healthy - yt-dlp reports tenths
        of a percent, which on 50 GB at 50 KB/s is a step every 17 minutes."""
        with self._activity_lock:
            entry = self._activity.get(str(key))
            if not entry:
                return None
            return 0 if entry[0] else self._clock() - entry[1]


limiter = SpeedLimiter()
