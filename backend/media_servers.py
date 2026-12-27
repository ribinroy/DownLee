"""Jellyfin / Plex refresh: tell the media server a title has landed.

When a download finishes (and when a theme song or the movie-folder organiser
changes files), every enabled server is asked to look at that path, so the
title shows up without waiting for the server's own scheduled scan.

- **Targeted first.** The server lists its libraries' folders; a path inside
  one gets a refresh of just that path. A path outside all of them (usually a
  missing path mapping) falls back to a full library scan, unless the server's
  `full_scan_fallback` is off.
- **Path mappings.** A server in a container sees the files elsewhere:
  `/mnt/media` here may be `/data` there. The longest matching prefix wins.
- **Never in the way.** A handler only drops a note in memory
  (`download_finished` / `path_changed`); one daemon thread does the rest.
  Notes are debounced (DEBOUNCE_SECONDS after the last one, at most
  MAX_WAIT_SECONDS after the first), so a burst makes one refresh.
- **Bounded retries.** An unreachable server is tried again after each of
  RETRY_DELAYS, then left alone; the paths it missed are kept (in memory) and
  go out with the next finished download. A rejected key isn't retried.
- **The key stays here.** Encrypted at rest, sent only as a header, never put
  in a URL, a log line, an error or an API answer. Redirects aren't followed
  (they would carry the header to another host), and a stored key is never
  sent to an address it wasn't entered for (see `effective_config`).

Endpoints, from Jellyfin's server source (LibraryController,
LibraryStructureController, AuthorizationContext; same in 10.8 - 10.11) and
Plex's own reference (developer.plex.tv/pms):

  Jellyfin  Authorization: MediaBrowser Token="<key>"
            GET  /System/Info, GET /Library/VirtualFolders
            POST /Library/Media/Updated {"Updates": [{Path, UpdateType}]}
            POST /Library/Refresh
  Plex      X-Plex-Token: <token>
            GET  /identity, GET /library/sections/all
            POST /library/sections/<id>/refresh[?path=<folder>]
"""
import http.client
import json
import logging
import os
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from backend import heartbeat

logger = logging.getLogger(__name__)

KINDS = ('jellyfin', 'plex')
LABELS = {'jellyfin': 'Jellyfin', 'plex': 'Plex'}
KEY_NAMES = {'jellyfin': 'API key', 'plex': 'token'}

CONFIG_KEY = 'media_servers'
STATUS_KEY = 'media_server_status'

DEBOUNCE_SECONDS = 30
# A steady stream of finishes must not push the refresh back forever.
MAX_WAIT_SECONDS = 120
RETRY_DELAYS = (60, 300, 900)
# Past this many folders a scan of everything is the cheaper request.
MAX_PATHS = 50
MAX_MAPPINGS = 20
REQUEST_TIMEOUT = 15
MAX_RESPONSE = 8 * 1024 * 1024


class MediaServerError(Exception):
    """A refresh that didn't work, with a reason that is safe to show.
    `retry`: whether trying again later could help."""

    def __init__(self, message, retry=False):
        super().__init__(message)
        self.retry = retry


# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------

_store_lock = threading.Lock()       # both settings are read-modify-write


def _read_setting(key) -> dict:
    from backend.database import get_db
    raw = get_db().get_setting(key)
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _write_setting(key, data):
    from backend.database import get_db
    get_db().set_setting(key, json.dumps(data, sort_keys=True))


def _check_kind(kind):
    if kind not in KINDS:
        raise ValueError('Unknown media server')


def normalize_url(url) -> str:
    """The server's base address. A copied browser address works too: the web
    client's own `/web/...` part, the query and the fragment are cut off."""
    text = str(url or '').strip()
    if not text:
        raise ValueError('Enter the server address')
    if re.search(r'[\s\x00-\x1f\x7f]', text):
        raise ValueError('The address has a space in it')
    if '://' not in text:
        text = 'http://' + text
    try:
        parts = urllib.parse.urlsplit(text)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise ValueError('That is not a valid address') from None
    if parts.scheme.lower() not in ('http', 'https') or not host:
        raise ValueError('The address must start with http:// or https://')
    if parts.username is not None or parts.password is not None:
        raise ValueError('Leave the login out of the address')
    if ':' in host:
        host = f'[{host}]'
    path = re.sub(r'/web(/.*)?$', '', parts.path).rstrip('/')
    return f"{parts.scheme.lower()}://{host}{f':{port}' if port else ''}{path}"


def _clean_token(kind, token) -> str:
    token = str(token or '').strip()
    # http.client quotes a header it rejects in the exception it raises, so
    # nothing it could reject gets that far.
    if token and not re.fullmatch(r'[\x21-\x7e]+', token):
        raise ValueError(f'That {KEY_NAMES[kind]} has characters it cannot have')
    return token


def clean_mappings(value) -> list:
    """[{from, to}] checked; rows left completely empty are dropped."""
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_MAPPINGS:
        raise ValueError(f'path_mappings must be a list of at most {MAX_MAPPINGS}')
    out = []
    for row in value:
        if not isinstance(row, dict):
            raise ValueError('Each path mapping needs a from and a to')
        src, dst = str(row.get('from') or '').strip(), str(row.get('to') or '').strip()
        if not src and not dst:
            continue
        if not src or not dst:
            raise ValueError('Each path mapping needs both folders')
        if not os.path.isabs(src):
            raise ValueError('The DownLee side of a path mapping must be an absolute path')
        if not (dst.startswith(('/', '\\')) or _is_windows(dst)):
            raise ValueError('The server side of a path mapping must be an absolute path')
        src = os.path.normpath(src)
        if any(m['from'] == src for m in out):
            raise ValueError(f'{src} is mapped twice')
        out.append({'from': src, 'to': dst.rstrip('/\\') or '/'})
    return out


def load_config(kind) -> dict:
    """One server's config with the key decrypted - for internal use only."""
    from backend.utils import decrypt_secret
    _check_kind(kind)
    sub = _read_setting(CONFIG_KEY).get(kind) or {}
    return {
        'url': sub.get('url') or '',
        'token': decrypt_secret(sub.get('token_enc') or ''),
        'enabled': bool(sub.get('enabled')),
        'full_scan_fallback': sub.get('full_scan_fallback', True) is not False,
        'path_mappings': sub.get('path_mappings') or [],
    }


def effective_config(kind, url=None, token=None) -> dict:
    """The saved config with a form's url/token over it. A saved key only goes
    to the address it was entered for: with a new address it has to be typed
    again, or pointing the form at another host would hand the key over."""
    cfg = load_config(kind)
    new_url = normalize_url(url) if url is not None else cfg['url']
    new_token = _clean_token(kind, token)
    if not new_url:
        raise ValueError('Enter the server address')
    if not new_token:
        if not cfg['token']:
            raise ValueError(f'Enter the {KEY_NAMES[kind]}')
        if new_url != cfg['url']:
            raise ValueError(f'Enter the {KEY_NAMES[kind]} again for a new address')
        new_token = cfg['token']
    return {**cfg, 'url': new_url, 'token': new_token}


def save_config(kind, changes: dict) -> dict:
    """Change the given fields only; -> the public state."""
    from backend.utils import encrypt_secret
    _check_kind(kind)
    for flag in ('enabled', 'full_scan_fallback'):
        if flag in changes and not isinstance(changes[flag], bool):
            raise ValueError(f'{flag} must be true or false')
    with _store_lock:
        cfg = effective_config(kind, changes.get('url'), changes.get('token'))
        data = _read_setting(CONFIG_KEY)
        known = kind in data
        data[kind] = {
            'url': cfg['url'],
            'token_enc': encrypt_secret(cfg['token']),
            # Setting a server up means wanting it used
            'enabled': changes.get('enabled', cfg['enabled'] if known else True),
            'full_scan_fallback': changes.get('full_scan_fallback', cfg['full_scan_fallback']),
            'path_mappings': (clean_mappings(changes['path_mappings'])
                              if 'path_mappings' in changes else cfg['path_mappings']),
        }
        _write_setting(CONFIG_KEY, data)
    return public_state(kind)


def delete_config(kind):
    _check_kind(kind)
    with _store_lock:
        for key in (CONFIG_KEY, STATUS_KEY):
            data = _read_setting(key)
            if data.pop(kind, None) is not None:
                _write_setting(key, data)


def public_state(kind) -> dict:
    """What the API returns: everything but the key."""
    cfg = load_config(kind)
    return {
        'kind': kind,
        'configured': bool(cfg['url'] and cfg['token']),
        'url': cfg['url'],
        'has_token': bool(cfg['token']),
        'enabled': cfg['enabled'],
        'full_scan_fallback': cfg['full_scan_fallback'],
        'path_mappings': cfg['path_mappings'],
        'last': _read_setting(STATUS_KEY).get(kind),
        'pending': _worker.pending(kind) if cfg['enabled'] else 0,
    }


def _record(kind, status, message, scope=None):
    """The last outcome: status ok | skipped | retrying | error."""
    entry = {'at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
             'status': status, 'message': message, 'scope': scope}
    with _store_lock:
        if kind not in _read_setting(CONFIG_KEY):
            return entry                    # removed while the request ran
        data = _read_setting(STATUS_KEY)
        data[kind] = entry
        _write_setting(STATUS_KEY, data)
    return entry


# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------

def _is_windows(path) -> bool:
    return bool(re.match(r'^[A-Za-z]:([\\/]|$)', path)) or path.startswith('\\\\')


def map_path(path, mappings) -> str:
    """`path` as the server sees it (longest matching prefix)."""
    path = os.path.normpath(str(path))
    best = None
    for m in mappings:
        src = m['from']
        if (path == src or path.startswith(src.rstrip('/') + '/')) and (best is None or len(src) > len(best['from'])):
            best = m
    if best is None:
        return path
    rest = path[len(best['from'].rstrip('/')):].strip('/')
    if not rest:
        return best['to']
    sep = '\\' if _is_windows(best['to']) else '/'
    return best['to'].rstrip('/\\') + sep + rest.replace('/', sep)


def is_inside(path, folder) -> bool:
    def norm(p):
        text = p.replace('\\', '/').rstrip('/') if _is_windows(p) else p.rstrip('/')
        return text.lower() if _is_windows(p) else text
    path, folder = norm(path), norm(folder)
    return path == folder or path.startswith(folder + '/')


def _collapse(paths) -> list:
    """Drop what lies inside another path of the list."""
    out = []
    for p in sorted(set(paths), key=lambda p: (len(p), p)):
        if not any(is_inside(p, kept) for kept in out):
            out.append(p)
    return out


def download_path(message_id):
    """Where a finished download is on disk: its folder when it has one of
    its own (a movie folder, a folder pull), else the file. None once deleted."""
    from backend.config import DOWNLOAD_DIR
    from backend.database import get_db
    from backend.movie_folders import destination_base
    from backend.web_app.helpers import candidate_file_paths
    d = get_db().get_download_by_message_id(message_id)
    if not d or d.get('deleted_at') or not d.get('file'):
        return None
    candidates = list(candidate_file_paths(d, d['file']))
    if (d.get('downloaded_from') or 'telegram') == 'telegram':
        candidates += [DOWNLOAD_DIR / kind / d['file'] for kind in ('Images', 'Documents')]
    for p in candidates:
        if p.exists():
            own = d.get('subfolder')
            return str(p.parent if own and p.parent.name == own else p)
    # Written under a name the record doesn't have: the folder it went into
    base = Path(destination_base(d))
    return str(base) if base.is_dir() else None


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None                          # -> HTTPError with the 3xx


# No proxy either: these are machines on the home network, and http_proxy
# would see the header.
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def _request(method, url, headers, body=None):
    """-> (status, bytes), any status. Raises MediaServerError when there is no
    answer. Separate so the tests can fake a server."""
    data = json.dumps(body).encode() if body is not None else None
    headers = {'Accept': 'application/json', 'User-Agent': 'DownLee', **headers}
    if data is not None:
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _opener.open(req, timeout=REQUEST_TIMEOUT) as resp:
            return resp.status, resp.read(MAX_RESPONSE)
    except urllib.error.HTTPError as e:
        e.close()
        return e.code, b''
    except (OSError, http.client.HTTPException, ValueError) as e:
        # Only words of our own: an exception's text can quote the request.
        raise MediaServerError(_reason(e), retry=True) from None


def _reason(e) -> str:
    cause = getattr(e, 'reason', e)
    if isinstance(cause, ssl.SSLCertVerificationError):
        return "Its HTTPS certificate isn't trusted - use its http:// address, or a name the certificate covers"
    if isinstance(cause, ssl.SSLError):
        return 'No HTTPS at that address - try http://'
    if isinstance(cause, (socket.timeout, TimeoutError)):
        return "It didn't answer in time"
    if isinstance(cause, ConnectionRefusedError):
        return 'Connection refused - is it running, and is the port right?'
    if isinstance(cause, socket.gaierror):
        return "That host name can't be found"
    return "Can't reach it"


def _json(body):
    try:
        return json.loads(body)
    except ValueError:
        raise MediaServerError("Something else answers at that address") from None


class _Client:
    def __init__(self, cfg):
        self.base = cfg['url']
        self.token = cfg['token']

    def headers(self):
        raise NotImplementedError

    def call(self, method, path, body=None, accept=()):
        """-> the body of a 2xx (or None for a status in `accept`)."""
        status, data = _request(method, self.base + path, self.headers(), body)
        if 200 <= status < 300:
            return data
        if status in accept:
            return None
        key = KEY_NAMES[self.kind]
        if status == 401:
            raise MediaServerError(f'It rejected the {key}')
        if status == 403:
            raise MediaServerError(f"That {key} isn't allowed to refresh libraries")
        if 300 <= status < 400:
            raise MediaServerError('That address redirects elsewhere - enter the final one')
        if status == 404:
            raise MediaServerError(f'No {LABELS[self.kind]} at that address')
        raise MediaServerError(f'It answered with an error (HTTP {status})', retry=status >= 500 or status == 429)


class JellyfinClient(_Client):
    kind = 'jellyfin'

    def headers(self):
        # The value is URL-decoded by the server
        return {'Authorization': f'MediaBrowser Token="{urllib.parse.quote(self.token, safe="")}"'}

    def info(self):
        data = _json(self.call('GET', '/System/Info'))
        if not isinstance(data, dict):
            data = {}
        return {'name': data.get('ServerName'), 'version': data.get('Version')}

    def libraries(self):
        data = _json(self.call('GET', '/Library/VirtualFolders'))
        return [{'id': f.get('ItemId'), 'name': f.get('Name') or '',
                 'paths': [p for p in f.get('Locations') or [] if p]}
                for f in data if isinstance(f, dict)] if isinstance(data, list) else []

    def refresh_paths(self, paths, libraries):
        self.call('POST', '/Library/Media/Updated',
                  {'Updates': [{'Path': p, 'UpdateType': 'Created'} for p in paths]})

    def refresh_all(self, libraries):
        self.call('POST', '/Library/Refresh')


class PlexClient(_Client):
    kind = 'plex'

    def headers(self):
        return {'X-Plex-Token': self.token, 'X-Plex-Client-Identifier': 'downlee', 'X-Plex-Product': 'DownLee'}

    def info(self):
        box = self._container(self.call('GET', '/identity'))
        return {'name': None, 'version': box.get('version')}

    @staticmethod
    def _container(body):
        data = _json(body)
        box = data.get('MediaContainer') if isinstance(data, dict) else None
        if not isinstance(box, dict):
            raise MediaServerError("Something else answers at that address")
        return box

    def libraries(self):
        body = self.call('GET', '/library/sections/all', accept=(404,))
        if body is None:                     # older servers
            body = self.call('GET', '/library/sections')
        return [{'id': str(d.get('key')), 'name': d.get('title') or '',
                 'paths': [loc['path'] for loc in d.get('Location') or [] if loc.get('path')]}
                for d in self._container(body).get('Directory') or [] if d.get('key')]

    def _scan(self, section, path=None):
        url = f"/library/sections/{urllib.parse.quote(section, safe='')}/refresh"
        if path:
            url += '?' + urllib.parse.urlencode({'path': path}, quote_via=urllib.parse.quote)
        # Documented as POST; servers from before that reference take a GET
        if self.call('POST', url, accept=(404, 405)) is None:
            self.call('GET', url)

    def refresh_paths(self, paths, libraries):
        for lib in libraries:
            for p in paths:
                if any(is_inside(p, root) for root in lib['paths']):
                    self._scan(lib['id'], p)

    def refresh_all(self, libraries):
        for lib in libraries:
            self._scan(lib['id'])


CLIENTS = {'jellyfin': JellyfinClient, 'plex': PlexClient}


def _count(n, noun):
    return f"{n} {noun}{'' if n == 1 else 's'}"


def test_connection(kind, url=None, token=None) -> dict:
    """{name, version, libraries: [{name, paths}]}; raises ValueError (the
    form) or MediaServerError (the server)."""
    _check_kind(kind)
    client = CLIENTS[kind](effective_config(kind, url, token))
    info = client.info()
    libraries = client.libraries()
    return {**info, 'libraries': [{'name': lib['name'], 'paths': lib['paths']} for lib in libraries]}


def refresh(kind, cfg, paths=None):
    """Ask one server to look at `paths` (local ones), or at everything when
    None. -> (status, message, scope); raises MediaServerError."""
    if not cfg['url'] or not cfg['token']:
        raise MediaServerError(f'Enter the {KEY_NAMES[kind]} again')
    client = CLIENTS[kind](cfg)
    libraries = client.libraries()
    if not libraries:
        raise MediaServerError('It has no libraries yet')
    if paths is None:
        client.refresh_all(libraries)
        return 'ok', 'Full library scan started', 'full'

    # Plex scans folders, so a loose file means the folder it is in
    if kind == 'plex':
        paths = [p if os.path.isdir(p) else os.path.dirname(p) for p in paths]
    targets = _collapse(map_path(p, cfg['path_mappings']) for p in paths)
    roots = [root for lib in libraries for root in lib['paths']]
    inside = [t for t in targets if any(is_inside(t, root) for root in roots)]
    outside = len(targets) - len(inside)
    if len(targets) > MAX_PATHS:
        client.refresh_all(libraries)
        return 'ok', f'{len(targets)} changes - full library scan started', 'full'
    if outside and cfg['full_scan_fallback']:
        client.refresh_all(libraries)
        return 'ok', f"{_count(outside, 'path')} outside its libraries - full library scan started", 'full'
    if not inside:
        return 'skipped', 'The download is outside its libraries - nothing to refresh', None
    client.refresh_paths(inside, libraries)
    return 'ok', f"{_count(len(inside), 'path')} refreshed", 'paths'


def refresh_now(kind) -> dict:
    """The Refresh now button: scan everything, now. -> the recorded outcome."""
    cfg = load_config(kind)
    covered = _worker.waiting_paths(kind)
    try:
        status, message, scope = refresh(kind, cfg)
        _worker.discard(kind, covered)
    except MediaServerError as e:
        status, message, scope = 'error', str(e), None
        logger.warning(f"[media-servers] {LABELS[kind]}: {message}")
    return _record(kind, status, message, scope)


# --------------------------------------------------------------------------
# Background worker
# --------------------------------------------------------------------------

class _Job:
    """What one server still has to be told."""

    def __init__(self):
        self.paths = set()
        self.attempt = 0
        self.due = None                      # None: nothing scheduled


class RefreshWorker:
    """One lazy daemon thread. `tick()` does all the work and takes the time,
    so the tests drive it without a thread (`autostart=False`)."""

    def __init__(self, autostart=True):
        self._cond = threading.Condition()
        self._autostart = autostart
        self._thread = None
        self._changes = {}                   # ('download'|'path', value) -> None, in order
        self._first = self._last = 0.0
        self._jobs = {kind: _Job() for kind in KINDS}

    def note(self, change, now=None):
        now = time.monotonic() if now is None else now
        with self._cond:
            if not self._changes:
                self._first = now
            self._last = now
            self._changes[change] = None
            if self._autostart and (self._thread is None or not self._thread.is_alive()):
                self._thread = threading.Thread(target=self._loop, name='media-servers', daemon=True)
                self._thread.start()
            self._cond.notify()

    def pending(self, kind) -> int:
        with self._cond:
            job = self._jobs[kind]
            return len(self._changes) + (len(job.paths) if job.due is not None else 0)

    def waiting_paths(self, kind) -> set:
        with self._cond:
            return set(self._jobs[kind].paths)

    def discard(self, kind, paths):
        with self._cond:
            job = self._jobs[kind]
            job.paths -= set(paths)
            job.attempt = 0
            job.due = job.due if job.paths else None

    def _loop(self):
        # No `every`: it sleeps until something finishes
        heartbeat.register('media_refresh', stuck_after=900)
        while True:
            heartbeat.begin('media_refresh')
            try:
                due = self.tick()
            except Exception as e:  # noqa: BLE001 - the thread must survive
                logger.error(f"[media-servers] {type(e).__name__} while refreshing")
                # Its type only: a foreign exception's text can quote the request
                heartbeat.fail('media_refresh', f'Unexpected error ({type(e).__name__})')
                due = time.monotonic() + DEBOUNCE_SECONDS
            heartbeat.end('media_refresh')
            with self._cond:
                # A note may have come in since tick() looked
                nxt = self._next_due()
                due = nxt if due is None or (nxt is not None and nxt < due) else due
                self._cond.wait(None if due is None else max(0.05, due - time.monotonic()))

    def _changes_due(self):
        if not self._changes:
            return None
        return min(self._last + DEBOUNCE_SECONDS, self._first + MAX_WAIT_SECONDS)

    def _next_due(self):
        times = [self._changes_due(), *(job.due for job in self._jobs.values())]
        return min((t for t in times if t is not None), default=None)

    def tick(self, now=None):
        """Do what is due; -> when to look again (None: when noted)."""
        now = time.monotonic() if now is None else now
        with self._cond:
            due = self._changes_due()
            changes = list(self._changes) if due is not None and now >= due else []
            if changes:
                self._changes.clear()
        if changes:
            self._hand_out(changes, now)
        for kind in KINDS:
            with self._cond:
                job = self._jobs[kind]
                ready = job.due is not None and now >= job.due
                paths = set(job.paths)
            if ready:
                self._run(kind, job, paths, now)
        with self._cond:
            return self._next_due()

    def _hand_out(self, changes, now):
        enabled = [kind for kind in KINDS if load_config(kind)['enabled']]
        if not enabled:
            return
        paths = set()
        for what, value in changes:
            try:
                path = download_path(value) if what == 'download' else value
            except Exception as e:  # noqa: BLE001 - one odd record must not lose the rest
                logger.error(f"[media-servers] can't locate {what} {value}: {type(e).__name__}")
                continue
            if path:
                paths.add(path)
        if not paths:
            return
        with self._cond:
            for kind in enabled:
                job = self._jobs[kind]
                job.paths |= paths
                if job.due is None:          # else it is waiting to retry: join that
                    job.due, job.attempt = now, 0

    def _run(self, kind, job, paths, now):
        cfg = load_config(kind)
        if not cfg['enabled'] or not paths:
            with self._cond:
                self._jobs[kind] = _Job()
            return
        try:
            status, message, scope = refresh(kind, cfg, sorted(paths))
        except Exception as e:  # noqa: BLE001 - recorded, never raised
            known = isinstance(e, MediaServerError)
            # A foreign exception's text could quote the request
            message = str(e) if known else f'Unexpected error ({type(e).__name__})'
            again = known and e.retry and job.attempt < len(RETRY_DELAYS)
            with self._cond:
                if again:
                    job.due = now + RETRY_DELAYS[job.attempt]
                    job.attempt += 1
                else:
                    # Kept for the next finished download to take along
                    job.due, job.attempt = None, 0
            logger.warning(f"[media-servers] {LABELS[kind]}: {message}"
                           f"{' - will try again' if again else ''}")
            _record(kind, 'retrying' if again else 'error', message)
            return
        self.discard(kind, paths)
        logger.info(f"[media-servers] {LABELS[kind]}: {message}")
        _record(kind, status, message, scope)


_worker = RefreshWorker()


def download_finished(message_id):
    """A download is done. Never raises, never blocks."""
    _note(('download', str(message_id)))


def path_changed(path):
    """DownLee changed files under `path` (a theme saved, movies organised)."""
    _note(('path', os.path.normpath(str(path))))


def _note(change):
    try:
        _worker.note(change)
    except Exception as e:  # noqa: BLE001
        logger.error(f"[media-servers] could not queue a refresh: {type(e).__name__}")
