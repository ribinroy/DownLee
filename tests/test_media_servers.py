"""Jellyfin / Plex refresh (backend/media_servers.py). Both servers are faked
at `_request`; the transport's own tests talk to a loopback HTTP server."""
import json
import logging
import socket
import ssl
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from backend import media_servers as ms

REAL_REQUEST = ms._request            # before the autouse fixture blocks it
KEY = 'sekret-key-123'
BASE = '/api/settings/media-servers'


class FakeServer:
    """Answers like Jellyfin or Plex and records what it was sent."""

    def __init__(self, kind, roots, status=200):
        self.kind, self.roots, self.status = kind, roots, status
        self.calls, self.fail, self.statuses = [], None, {}

    def __call__(self, method, url, headers, body=None):
        path = url.split('://', 1)[1].partition('/')[2]
        self.calls.append((method, '/' + path, body))
        self.headers = headers
        if self.fail:
            raise self.fail
        status = self.statuses.get((method, '/' + path.split('?')[0]), self.status)
        if status >= 300:
            return status, b''
        return status, json.dumps(self.answer('/' + path)).encode()

    def answer(self, path):
        if path == '/System/Info':
            return {'ServerName': 'den', 'Version': '10.11.0'}
        if path == '/Library/VirtualFolders':
            return [{'Name': n, 'Locations': [p], 'ItemId': n} for n, p in self.roots.items()]
        if path == '/identity':
            return {'MediaContainer': {'version': '1.40.2'}}
        return {'MediaContainer': {'Directory': [
            {'key': str(i), 'title': n, 'Location': [{'id': i, 'path': p}]}
            for i, (n, p) in enumerate(self.roots.items(), 1)]}}

    def sent(self):
        """The refreshes, without the reads before them."""
        return [c for c in self.calls if c[0] == 'POST' or 'refresh' in c[1]]


@pytest.fixture
def serve(monkeypatch):
    def _serve(kind, roots, **kw):
        fake = FakeServer(kind, roots, **kw)
        monkeypatch.setattr(ms, '_request', fake)
        return fake
    return _serve


def setup(kind='jellyfin', **changes):
    return ms.save_config(kind, {'url': 'http://box:8096', 'token': KEY, **changes})


def last(kind='jellyfin'):
    return ms.public_state(kind)['last']


# --- config -----------------------------------------------------------------

@pytest.mark.parametrize('given,expected', [
    ('http://box:8096/', 'http://box:8096'),
    ('box:8096', 'http://box:8096'),
    ('HTTPS://Box/jellyfin/', 'https://box/jellyfin'),
    ('http://box:8096/web/#/home.html', 'http://box:8096'),
    ('http://box:32400/web/index.html#!/server', 'http://box:32400'),
    ('http://box:32400/?X-Plex-Token=abc', 'http://box:32400'),
    ('http://[::1]:8096', 'http://[::1]:8096'),
])
def test_normalize_url(given, expected):
    assert ms.normalize_url(given) == expected


@pytest.mark.parametrize('bad', ['', None, 'ftp://box', 'file:///etc/passwd', 'http://', 'http://a b',
                                 'http://me:pw@box', 'http://box:notaport', 'http://box\r\nX: y'])
def test_normalize_url_refuses(bad):
    with pytest.raises(ValueError) as e:
        ms.normalize_url(bad)
    assert 'pw' not in str(e.value)


def test_key_is_encrypted_at_rest_and_never_returned(db):
    state = setup()
    assert state['configured'] and state['has_token'] and state['enabled']
    assert KEY not in json.dumps(state)
    assert KEY not in db.get_setting(ms.CONFIG_KEY)
    assert ms.load_config('jellyfin')['token'] == KEY


def test_partial_save_keeps_the_rest(db):
    setup(path_mappings=[{'from': '/mnt/m', 'to': '/data'}])
    state = ms.save_config('jellyfin', {'enabled': False})
    assert not state['enabled'] and state['has_token']
    assert state['path_mappings'] == [{'from': '/mnt/m', 'to': '/data'}]
    # Editing the form of a switched-off server doesn't switch it on
    assert not ms.save_config('jellyfin', {'url': 'http://box:8096', 'token': ''})['enabled']


def test_a_stored_key_is_not_sent_to_a_new_address(db, serve):
    setup()
    fake = serve('jellyfin', {})
    for call in (lambda: ms.save_config('jellyfin', {'url': 'http://evil'}),
                 lambda: ms.test_connection('jellyfin', 'http://evil')):
        with pytest.raises(ValueError, match='again for a new address'):
            call()
    assert fake.calls == []
    assert ms.save_config('jellyfin', {'url': 'http://new', 'token': 'other'})['url'] == 'http://new'


def test_a_key_a_header_cannot_carry_is_refused_without_quoting_it(db):
    with pytest.raises(ValueError) as e:
        setup(token='abc\r\nX-Evil: 1')
    assert 'abc' not in str(e.value)


@pytest.mark.parametrize('bad', [
    'x', [1], [{'from': '/a'}], [{'from': 'rel', 'to': '/b'}], [{'from': '/a', 'to': 'rel'}],
    [{'from': '/a', 'to': '/b'}, {'from': '/a/', 'to': '/c'}], [{'from': '/a', 'to': '/b'}] * 21])
def test_bad_mappings(bad):
    with pytest.raises(ValueError):
        ms.clean_mappings(bad)


def test_empty_mapping_rows_are_dropped():
    assert ms.clean_mappings(None) == []
    assert ms.clean_mappings([{'from': '', 'to': ' '}, {'from': '/a/', 'to': 'D:\\M\\'}]) == [
        {'from': '/a', 'to': 'D:\\M'}]


def test_broken_settings_read_as_unconfigured(db):
    for raw in ('not json', '[]'):
        db.set_setting(ms.CONFIG_KEY, raw)
        assert not ms.public_state('plex')['configured']


def test_unknown_kind(db):
    with pytest.raises(ValueError):
        ms.load_config('emby')


# --- paths ------------------------------------------------------------------

def test_map_path_longest_prefix_wins():
    maps = [{'from': '/mnt', 'to': '/all'}, {'from': '/mnt/movies', 'to': '/films'},
            {'from': '/win', 'to': 'D:\\Media'}]
    assert ms.map_path('/mnt/movies/A/a.mkv', maps) == '/films/A/a.mkv'
    assert ms.map_path('/mnt/movies', maps) == '/films'
    assert ms.map_path('/mnt/movies2/x', maps) == '/all/movies2/x'
    assert ms.map_path('/win/A/a.mkv', maps) == 'D:\\Media\\A\\a.mkv'
    assert ms.map_path('/else/x', maps) == '/else/x'
    assert ms.map_path('/mnt/x', [{'from': '/', 'to': '/host'}]) == '/host/mnt/x'
    assert ms.map_path('/mnt/x', [{'from': '/mnt', 'to': '/'}]) == '/x'


def test_is_inside():
    assert ms.is_inside('/m/a', '/m/') and ms.is_inside('/m', '/m') and ms.is_inside('/m', '/')
    assert not ms.is_inside('/movies', '/m') and not ms.is_inside('/M/a', '/m')
    assert ms.is_inside('d:\\media\\A', 'D:/Media')


# --- refresh ----------------------------------------------------------------

def test_jellyfin_targeted(db, serve):
    setup(path_mappings=[{'from': '/mnt/movies', 'to': '/media/movies'}])
    fake = serve('jellyfin', {'Movies': '/media/movies'})
    out = ms.refresh('jellyfin', ms.load_config('jellyfin'), ['/mnt/movies/A', '/mnt/movies/A/a.mkv', '/mnt/movies/b.mkv'])
    assert out == ('ok', '2 paths refreshed', 'paths')
    assert fake.sent() == [('POST', '/Library/Media/Updated', {'Updates': [
        {'Path': '/media/movies/A', 'UpdateType': 'Created'},
        {'Path': '/media/movies/b.mkv', 'UpdateType': 'Created'}]})]
    assert fake.headers['Authorization'] == f'MediaBrowser Token="{KEY}"'


def test_plex_targeted_scans_folders_of_the_right_section(db, serve, tmp_path):
    movies, shows = tmp_path / 'My Movies & more', tmp_path / 'tv'
    (movies / 'A').mkdir(parents=True)
    (movies / 'A' / 'a.mkv').touch()
    shows.mkdir()
    setup('plex', url='http://box:32400')
    fake = serve('plex', {'Movies': str(movies), 'TV': str(shows)})
    status, message, _ = ms.refresh('plex', ms.load_config('plex'), [str(movies / 'A' / 'a.mkv'), str(movies / 'A')])
    assert (status, message) == ('ok', '1 path refreshed')
    (method, url, _body), = fake.sent()
    assert method == 'POST' and url.startswith('/library/sections/1/refresh?path=')
    assert url.endswith('%2FMy%20Movies%20%26%20more%2FA')
    assert fake.headers['X-Plex-Token'] == KEY
    assert all(KEY not in c[1] for c in fake.calls)


def test_plex_older_server_fallbacks(db, serve):
    setup('plex')
    fake = serve('plex', {'Movies': '/m'})
    fake.statuses = {('GET', '/library/sections/all'): 404, ('POST', '/library/sections/1/refresh'): 405}
    assert ms.refresh('plex', ms.load_config('plex'))[2] == 'full'
    assert [c[:2] for c in fake.calls] == [
        ('GET', '/library/sections/all'), ('GET', '/library/sections'),
        ('POST', '/library/sections/1/refresh'), ('GET', '/library/sections/1/refresh')]


@pytest.mark.parametrize('kind,expected', [
    ('jellyfin', ['/Library/Refresh']),
    ('plex', ['/library/sections/1/refresh', '/library/sections/2/refresh'])])
def test_outside_the_libraries_falls_back_to_a_full_scan(db, serve, kind, expected):
    setup(kind)
    fake = serve(kind, {'A': '/a', 'B': '/b'})
    status, message, scope = ms.refresh(kind, ms.load_config(kind), ['/elsewhere/x'])
    assert (status, scope) == ('ok', 'full') and '1 path outside' in message
    assert '/elsewhere' not in message             # secured folders stay unnamed
    assert [c[1] for c in fake.sent()] == expected


def test_fallback_switched_off(db, serve):
    setup(full_scan_fallback=False)
    fake = serve('jellyfin', {'A': '/a'})
    cfg = ms.load_config('jellyfin')
    assert ms.refresh('jellyfin', cfg, ['/x/y'])[0] == 'skipped'
    assert fake.sent() == []
    assert ms.refresh('jellyfin', cfg, ['/x/y', '/a/b'])[1] == '1 path refreshed'


def test_many_paths_become_a_full_scan(db, serve):
    setup()
    fake = serve('jellyfin', {'A': '/a'})
    ms.refresh('jellyfin', ms.load_config('jellyfin'), [f'/a/{i}' for i in range(ms.MAX_PATHS + 1)])
    assert [c[1] for c in fake.sent()] == ['/Library/Refresh']


@pytest.mark.parametrize('status,words,retry', [
    (401, 'rejected the API key', False), (403, "isn't allowed", False), (302, 'redirects', False),
    (404, 'No Jellyfin', False), (400, 'HTTP 400', False), (500, 'HTTP 500', True), (429, 'HTTP 429', True)])
def test_http_errors(db, serve, status, words, retry):
    setup()
    serve('jellyfin', {}, status=status)
    with pytest.raises(ms.MediaServerError, match=words) as e:
        ms.refresh('jellyfin', ms.load_config('jellyfin'))
    assert e.value.retry is retry and KEY not in str(e.value)


def test_not_a_media_server(db, monkeypatch):
    setup('plex')
    for body in (b'<html>', b'{}', b'[]'):
        monkeypatch.setattr(ms, '_request', lambda *a, **k: (200, body))
        with pytest.raises(ms.MediaServerError, match='Something else'):
            ms.refresh('plex', ms.load_config('plex'))


def test_no_libraries_and_lost_key(db, serve):
    setup()
    serve('jellyfin', {})
    with pytest.raises(ms.MediaServerError, match='no libraries'):
        ms.refresh('jellyfin', ms.load_config('jellyfin'))
    with pytest.raises(ms.MediaServerError, match='again'):
        ms.refresh('jellyfin', {**ms.load_config('jellyfin'), 'token': ''})


# --- transport --------------------------------------------------------------

@pytest.fixture
def loopback():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
            seen.append((self.command, self.path, dict(self.headers), body))
            code = 302 if self.path == '/moved' else 500 if self.path == '/broken' else 200
            self.send_response(code)
            if code == 302:
                self.send_header('Location', '/stolen')
            self.end_headers()
            if code == 200:
                self.wfile.write(b'{"ok": 1}')
        do_GET = do_POST

        def log_message(self, *args):
            pass
    server = HTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{server.server_port}', seen
    server.shutdown()
    server.server_close()


def test_request_sends_headers_and_json(loopback, monkeypatch):
    base, seen = loopback
    monkeypatch.setenv('http_proxy', 'http://127.0.0.1:1')
    assert REAL_REQUEST('POST', base + '/x', {'X-Plex-Token': KEY}, {'a': 1}) == (200, b'{"ok": 1}')
    method, path, headers, body = seen[0]
    assert (method, path, json.loads(body)) == ('POST', '/x', {'a': 1})
    assert {k.lower(): v for k, v in headers.items()}['x-plex-token'] == KEY


def test_request_does_not_follow_a_redirect(loopback):
    base, seen = loopback
    assert REAL_REQUEST('GET', base + '/moved', {'X-Plex-Token': KEY})[0] == 302
    assert [s[1] for s in seen] == ['/moved']
    assert REAL_REQUEST('GET', base + '/broken', {})[0] == 500


def test_request_failures_never_quote_the_key(loopback):
    server = socket.socket()
    server.bind(('127.0.0.1', 0))
    port = server.getsockname()[1]
    server.close()
    with pytest.raises(ms.MediaServerError, match='refused') as e:
        REAL_REQUEST('GET', f'http://127.0.0.1:{port}/', {'X-Plex-Token': KEY})
    assert e.value.retry
    # http.client quotes a header it won't send; that text must not get out
    with pytest.raises(ms.MediaServerError) as e:
        REAL_REQUEST('GET', loopback[0], {'X-Plex-Token': KEY + '\n1'})
    assert KEY not in str(e.value) and e.value.__cause__ is None


@pytest.mark.parametrize('error,words', [
    (urllib.error.URLError(ssl.SSLCertVerificationError('x')), 'certificate'),
    (urllib.error.URLError(ssl.SSLError('x')), 'No HTTPS'),
    (TimeoutError(), 'in time'),
    (urllib.error.URLError(socket.gaierror(-2, 'x')), "can't be found"),
    (OSError('secret detail'), "Can't reach it")])
def test_reasons(error, words):
    assert words in ms._reason(error)


# --- worker -----------------------------------------------------------------

def test_a_burst_makes_one_refresh(db, serve, media_worker):
    setup()
    fake = serve('jellyfin', {'M': '/m'})
    for t in (0, 10, 25):
        media_worker.note(('path', f'/m/{t}'), now=t)
    assert ms.public_state('jellyfin')['pending'] == 3
    assert media_worker.tick(now=54) == 55
    assert fake.calls == []
    assert media_worker.tick(now=55) is None
    (_, _, body), = fake.sent()
    assert [u['Path'] for u in body['Updates']] == ['/m/0', '/m/10', '/m/25']
    assert last()['status'] == 'ok' and last()['scope'] == 'paths' and last()['at'].endswith('Z')
    assert ms.public_state('jellyfin')['pending'] == 0


def test_a_steady_stream_is_not_put_off_forever(db, serve, media_worker):
    setup()
    fake = serve('jellyfin', {'M': '/m'})
    for t in range(0, 121, 20):
        media_worker.note(('path', f'/m/{t}'), now=t)
    media_worker.tick(now=120)
    assert len(fake.sent()) == 1


def test_unreachable_is_retried_a_bounded_number_of_times(db, serve, media_worker, caplog):
    setup()
    fake = serve('jellyfin', {'M': '/m'})
    fake.fail = ms.MediaServerError('Connection refused', retry=True)
    media_worker.note(('path', '/m/a'), now=0)
    due, tries = 30, 0
    with caplog.at_level(logging.INFO):
        while due is not None:
            due, tries = media_worker.tick(now=due), tries + 1
            assert last()['status'] == ('retrying' if due else 'error')
    assert tries == 1 + len(ms.RETRY_DELAYS) == len(fake.calls)
    assert 'Connection refused' in caplog.text and KEY not in caplog.text
    # What it missed goes along with the next change
    fake.fail = None
    media_worker.note(('path', '/m/b'), now=5000)
    media_worker.tick(now=5030)
    assert [u['Path'] for u in fake.sent()[0][2]['Updates']] == ['/m/a', '/m/b']
    assert last()['status'] == 'ok'


def test_a_change_during_the_backoff_joins_the_retry(db, serve, media_worker):
    setup()
    fake = serve('jellyfin', {'M': '/m'})
    fake.fail = ms.MediaServerError('down', retry=True)
    media_worker.note(('path', '/m/a'), now=0)
    assert media_worker.tick(now=30) == 90
    media_worker.note(('path', '/m/b'), now=31)
    fake.fail = None
    assert media_worker.tick(now=61) == 90 and len(fake.calls) == 1
    media_worker.tick(now=90)
    assert len(fake.sent()[0][2]['Updates']) == 2


def test_a_rejected_key_is_not_retried(db, serve, media_worker):
    setup()
    serve('jellyfin', {}, status=401)
    media_worker.note(('path', '/m/a'), now=0)
    assert media_worker.tick(now=30) is None
    assert last()['status'] == 'error' and 'rejected' in last()['message']


def test_an_unexpected_error_is_recorded_without_its_text(db, serve, media_worker, caplog):
    setup()
    fake = serve('jellyfin', {'M': '/m'})
    fake.fail = RuntimeError(f'header {KEY}')
    media_worker.note(('path', '/m/a'), now=0)
    media_worker.tick(now=30)
    assert last()['message'] == 'Unexpected error (RuntimeError)' and KEY not in caplog.text


def test_one_server_down_does_not_stop_the_other(db, monkeypatch, media_worker):
    setup('jellyfin')
    setup('plex', url='http://plex:32400')
    plex = FakeServer('plex', {'M': '/m'})

    def route(method, url, headers, body=None):
        if 'plex' not in url:
            raise ms.MediaServerError('down', retry=True)
        return plex(method, url, headers, body)
    monkeypatch.setattr(ms, '_request', route)
    media_worker.note(('path', '/m/a'), now=0)
    media_worker.tick(now=30)
    assert last('jellyfin')['status'] == 'retrying' and last('plex')['status'] == 'ok'


def test_nothing_enabled_nothing_sent(db, media_worker):
    media_worker.note(('path', '/m/a'), now=0)
    assert media_worker.tick(now=30) is None
    setup(enabled=False)
    media_worker.note(('path', '/m/a'), now=0)
    assert media_worker.tick(now=30) is None          # _request would raise
    assert last() is None


def test_switched_off_or_removed_while_waiting_to_retry(db, serve, media_worker):
    setup()
    fake = serve('jellyfin', {'M': '/m'})
    fake.fail = ms.MediaServerError('down', retry=True)
    media_worker.note(('path', '/m/a'), now=0)
    media_worker.tick(now=30)
    ms.delete_config('jellyfin')
    assert media_worker.tick(now=90) is None and len(fake.calls) == 1
    assert ms.public_state('jellyfin')['last'] is None
    assert ms._record('jellyfin', 'ok', 'late') and last() is None


def test_the_thread_runs_and_survives_an_error(db, serve, monkeypatch):
    setup()
    fake = serve('jellyfin', {'M': '/m'})
    done = threading.Event()
    monkeypatch.setattr(ms, 'DEBOUNCE_SECONDS', 0.01)
    worker = ms.RefreshWorker()
    real, calls = worker.tick, []

    def tick():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError('once')
        out = real()
        if fake.sent():
            done.set()
        return out
    monkeypatch.setattr(worker, 'tick', tick)
    worker.note(('path', '/m/a'))
    assert done.wait(5)
    assert worker._thread.daemon


def test_noting_never_raises(monkeypatch, media_worker):
    def boom(change):
        raise RuntimeError('x')
    monkeypatch.setattr(media_worker, 'note', boom)
    ms.download_finished('1')
    ms.path_changed('/x')


# --- where a download is ------------------------------------------------------

def add(db, **kw):
    fields = {'message_id': 'm1', 'file': 'a.mkv', 'status': 'done', 'downloaded_from': 'vps', **kw}
    return db.add_download(**fields)


def test_download_path(db, tmp_path):
    (tmp_path / 'Dune').mkdir()
    (tmp_path / 'Dune' / 'Dune.mkv').touch()
    (tmp_path / 'Show S01').mkdir()
    (tmp_path / 'loose.mkv').touch()
    base = str(tmp_path)
    add(db, message_id='own', file='Dune.mkv', subfolder='Dune', dest_base=base)
    add(db, message_id='pull', file='Show S01', dest_base=base)
    add(db, message_id='loose', file='loose.mkv', dest_base=base)
    add(db, message_id='renamed', file='other.mkv', dest_base=base)
    assert ms.download_path('own') == str(tmp_path / 'Dune')
    assert ms.download_path('pull') == str(tmp_path / 'Show S01')
    assert ms.download_path('loose') == str(tmp_path / 'loose.mkv')
    assert ms.download_path('renamed') == base
    assert ms.download_path('nope') is None


def test_telegram_images_are_found(db, tmp_path, monkeypatch):
    import backend.config as config
    monkeypatch.setattr(config, 'DOWNLOAD_DIR', tmp_path)
    (tmp_path / 'Images').mkdir()
    (tmp_path / 'Images' / 'p.jpg').touch()
    add(db, file='p.jpg', downloaded_from='telegram')
    assert ms.download_path('m1') == str(tmp_path / 'Images' / 'p.jpg')


def test_an_odd_record_does_not_lose_the_others(db, serve, media_worker, monkeypatch):
    setup()
    fake = serve('jellyfin', {'M': '/m'})

    def broken(message_id):
        raise RuntimeError('x')
    monkeypatch.setattr(ms, 'download_path', broken)
    media_worker.note(('download', '1'), now=0)
    media_worker.note(('path', '/m/a'), now=0)
    media_worker.tick(now=30)
    assert len(fake.sent()) == 1


# --- what triggers it ---------------------------------------------------------

def test_every_handler_announces_a_finish_and_nothing_else(db, media_worker):
    from backend.telegram_handler import TelegramDownloader
    from backend.vps_handler import VpsDownloader
    from backend.ytdlp_handler import YtdlpDownloader
    for i, cls in enumerate((TelegramDownloader, YtdlpDownloader, VpsDownloader)):
        handler = cls.__new__(cls)
        handler.emit_status(i, 'failed')
        handler.emit_status(i, 'done')
    assert list(media_worker._changes) == [('download', '0'), ('download', '1'), ('download', '2')]


def test_organising_and_a_theme_refresh_too(db, media_worker, tmp_path, monkeypatch):
    import os
    from backend import movie_folders as mf
    film = tmp_path / 'Dune 2021.mkv'
    film.touch()
    os.utime(film, (1, 1))
    mf.organize_folder(tmp_path, dry_run=True)
    assert not media_worker._changes
    mf.organize_folder(tmp_path)
    monkeypatch.setattr(mf, 'fetch_theme', lambda *a, **k: 'not_found')
    mf._theme_job(tmp_path / 'Dune 2021')
    assert list(media_worker._changes) == [('path', str(tmp_path))]
    monkeypatch.setattr(mf, 'fetch_theme', lambda *a, **k: 'done')
    mf._theme_job(tmp_path / 'Dune 2021')
    assert ('path', str(tmp_path / 'Dune 2021')) in media_worker._changes


def test_logsafe_redacts_a_quoted_token():
    from backend.logsafe import redact
    assert KEY not in redact(f'Authorization: MediaBrowser Token="{KEY}"')
    assert KEY not in redact(f'GET /library?X-Plex-Token={KEY}')


# --- routes -------------------------------------------------------------------

def test_routes_need_a_login(client):
    assert client.get(BASE).status_code == 401
    for method, path in (('put', '/plex'), ('delete', '/plex'), ('post', '/plex/test'), ('post', '/plex/refresh')):
        assert getattr(client, method)(BASE + path).status_code == 401


def test_route_roundtrip(client, auth, serve):
    res = client.get(BASE, headers=auth).get_json()
    assert [(s['kind'], s['configured']) for s in res['servers']] == [('jellyfin', False), ('plex', False)]
    assert client.post(f'{BASE}/jellyfin/refresh', headers=auth).status_code == 400
    res = client.put(f'{BASE}/jellyfin', headers=auth, json={'url': 'box:8096'})
    assert res.status_code == 400 and res.get_json()['error'] == 'Enter the API key'
    assert client.put(f'{BASE}/jellyfin', headers=auth, json=[1]).status_code == 400
    assert client.put(f'{BASE}/jellyfin', headers=auth,
                      json={'url': 'box', 'token': KEY, 'enabled': 'yes'}).status_code == 400

    fake = serve('jellyfin', {'Movies': '/media/movies'})
    res = client.put(f'{BASE}/jellyfin', headers=auth, json={'url': 'box:8096', 'token': KEY})
    assert res.status_code == 200 and KEY not in res.get_data(as_text=True)

    res = client.post(f'{BASE}/jellyfin/test', headers=auth, json={}).get_json()
    assert res == {'success': True, 'name': 'den', 'version': '10.11.0',
                   'libraries': [{'name': 'Movies', 'paths': ['/media/movies']}]}
    assert fake.sent() == []                       # a test changes nothing

    res = client.post(f'{BASE}/jellyfin/refresh', headers=auth)
    assert res.get_json()['last']['scope'] == 'full'
    assert [c[1] for c in fake.sent()] == ['/Library/Refresh']

    fake.status = 401
    res = client.post(f'{BASE}/jellyfin/test', headers=auth, json={})
    assert res.status_code == 200 and res.get_json() == {'success': False, 'error': 'It rejected the API key'}
    assert client.post(f'{BASE}/jellyfin/refresh', headers=auth).get_json()['last']['status'] == 'error'
    assert KEY not in client.get(BASE, headers=auth).get_data(as_text=True)

    assert not client.delete(f'{BASE}/jellyfin', headers=auth).get_json()['configured']


def test_plex_test_route(client, auth, serve):
    serve('plex', {'Movies': '/m'})
    res = client.post(f'{BASE}/plex/test', headers=auth, json={'url': 'box:32400', 'token': KEY}).get_json()
    assert res['success'] and res['version'] == '1.40.2' and res['libraries'][0]['paths'] == ['/m']
    # Testing a form saves nothing
    assert not ms.public_state('plex')['configured']


def test_unknown_server_is_a_404(client, auth):
    assert client.put(f'{BASE}/emby', headers=auth, json={}).status_code == 404
    assert client.post(f'{BASE}/emby/test', headers=auth).status_code == 404
    assert client.post(f'{BASE}/emby/refresh', headers=auth).status_code == 404


def test_refresh_now_covers_what_was_waiting(db, serve, media_worker):
    setup()
    fake = serve('jellyfin', {'M': '/m'})
    fake.fail = ms.MediaServerError('down', retry=True)
    media_worker.note(('path', '/m/a'), now=0)
    media_worker.tick(now=30)
    fake.fail = None
    ms.refresh_now('jellyfin')
    assert ms.public_state('jellyfin')['pending'] == 0
    assert media_worker.tick(now=90) is None
