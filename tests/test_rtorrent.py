"""rTorrent backend. A fake rTorrent answers the XML-RPC methods from an
in-memory table of invented torrents; only the transport tests (auth header,
HTTP errors) run a throwaway XML-RPC server on 127.0.0.1. No seedbox is
reached."""
import base64
import threading
import xmlrpc.client
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from backend.web_app import rtorrent as rt
from backend.web_app import torrent as tor

CFG = {'client': 'rtorrent', 'url': 'https://box/RPC2', 'username': 'u', 'password': 'p',
       'download_dir': '/dl', 'incomplete_dir': '/tmp-ignored'}


def row(hash_='ABCDEF', name='Movie', size=1000, done=1000, state=1, active=1,
        complete=1, hashing=0, multi=0, directory='/dl', message='',
        finished=1_700_000_100, started=1_700_000_000, addtime=''):
    return {'d.hash=': hash_, 'd.name=': name, 'd.size_bytes=': size,
            'd.completed_bytes=': done, 'd.down.rate=': 0 if complete else 100,
            'd.up.rate=': 5, 'd.state=': state, 'd.is_active=': active,
            'd.complete=': complete, 'd.hashing=': hashing, 'd.is_multi_file=': multi,
            'd.directory=': directory, 'd.message=': message,
            'd.peers_connected=': 4, 'd.peers_complete=': 1, 'd.peers_accounted=': 3,
            'd.timestamp.finished=': finished, 'd.timestamp.started=': started,
            'd.custom=addtime': addtime}


class FakeRTorrent:
    """Answers by method name; records every call."""

    def __init__(self):
        self.rows = []
        self.calls = []
        self.files = {}
        self.trackers = {}
        self.old_build = False      # no d.timestamp.* / custom fields
        self.faults = {}            # method -> faultString

    def __getattr__(self, method):
        if method.startswith('__'):
            raise AttributeError(method)
        return lambda *args: self.dispatch(method, args)

    def dispatch(self, method, args):
        self.calls.append((method, args))
        if method in self.faults:
            raise xmlrpc.client.Fault(-501, self.faults[method])
        if method == 'd.multicall2':
            fields = args[2:]
            if self.old_build and any(f in fields for f in rt.EXTRA_FIELDS):
                raise xmlrpc.client.Fault(-506, 'Method d.timestamp.finished not defined')
            return [[r[f] for f in fields] for r in self.rows]
        if method == 'system.client_version':
            return '0.9.8'
        if method == 'directory.default':
            return '/home/u/rtorrent/downloads/'
        if method == 'd.name':
            if not any(r['d.hash='] == args[0] for r in self.rows):
                raise xmlrpc.client.Fault(-501, 'Could not find info-hash.')
            return 'x'
        if method == 'f.multicall':
            return self.files.get(args[0], [])
        if method == 't.multicall':
            return self.trackers.get(args[0], [])
        if method == 'system.multicall':
            out = []
            for c in args[0]:
                self.calls.append((c['methodName'], tuple(c['params'])))
                if c['methodName'] in self.faults:
                    out.append({'faultCode': -501, 'faultString': self.faults[c['methodName']]})
                else:
                    out.append([0])
            return out
        return {'d.up.total': 300, 'd.down.total': 1000, 'd.ratio': 300,
                'd.is_private': 1, 'd.chunk_size': 262144, 'd.size_chunks': 4,
                'throttle.global_down.total': 2000, 'throttle.global_up.total': 500,
                }.get(method, 0)


@pytest.fixture
def fake(monkeypatch):
    f = FakeRTorrent()
    monkeypatch.setattr(rt, '_proxy', lambda cfg: f)
    rt._core_only.clear()
    return f


# --- URL --------------------------------------------------------------------

@pytest.mark.parametrize('given,expected', [
    ('https://box/u/rutorrent', 'https://box/u/rutorrent/plugins/rpc/rpc.php'),
    ('https://box/u/rutorrent/', 'https://box/u/rutorrent/plugins/rpc/rpc.php'),
    ('https://box/u/RPC2', 'https://box/u/RPC2'),
    ('https://box/u/rutorrent/plugins/rpc/rpc.php', 'https://box/u/rutorrent/plugins/rpc/rpc.php'),
])
def test_a_rutorrent_url_points_at_its_rpc_plugin(given, expected):
    assert tor.normalize_client_url('rtorrent', given) == expected


def test_proxy_refuses_a_non_http_url():
    with pytest.raises(ValueError):
        rt._proxy({'url': 'box:5000'})


# --- list / normalize ---------------------------------------------------------

def test_list_normalizes_a_single_file_torrent(fake):
    fake.rows = [row()]
    [t] = tor.torrent_list('rtorrent', config=CFG)
    assert t['hash'] == 'abcdef'                       # lower-cased like the others
    assert t['status'] == 'seeding' and t['percent_done'] == 100.0
    assert t['download_dir'] == '/dl' and t['content_path'] == '/dl/Movie'
    assert t['done_date'] == 1_700_000_100 and t['added_date'] == 1_700_000_000
    assert t['force_start'] is None and t['seeds_connected'] == 1 and t['leeches_connected'] == 2


def test_a_multi_file_torrents_directory_is_its_own_folder(fake):
    fake.rows = [row(multi=1, directory='/dl/Show S01', name='Show S01')]
    [t] = tor.torrent_list('rtorrent', config=CFG)
    assert t['download_dir'] == '/dl' and t['content_path'] == '/dl/Show S01'


@pytest.mark.parametrize('flags,label', [
    (dict(hashing=1), 'checking'),
    (dict(state=0, complete=1), 'completed'),
    (dict(state=0, complete=0, done=500), 'stopped'),
    (dict(active=0, complete=0, done=500), 'stopped'),     # paused
    (dict(active=0, complete=1), 'completed'),
    (dict(complete=0, done=500), 'downloading'),
    (dict(), 'seeding'),
])
def test_status_flags_fold_into_shared_labels(fake, flags, label):
    fake.rows = [row(**flags)]
    assert tor.torrent_list('rtorrent', config=CFG)[0]['status'] == label


def test_eta_and_unfinished_done_date(fake):
    fake.rows = [row(complete=0, done=500, finished=0)]
    t = tor.torrent_list('rtorrent', config=CFG)[0]
    assert t['eta'] == 5 and t['done_date'] == 0


def test_rutorrent_addtime_wins_over_started(fake):
    fake.rows = [row(addtime='1690000000')]
    assert tor.torrent_list('rtorrent', config=CFG)[0]['added_date'] == 1_690_000_000


def test_tracker_chatter_is_not_an_error_while_running(fake):
    fake.rows = [row(message='Tracker: [Timeout was reached]'),
                 row('B', state=0, complete=0, done=1, message='Bad file')]
    seeding, stopped = tor.torrent_list('rtorrent', config=CFG)
    assert seeding['error'] is None and stopped['error'] == 'Bad file'


def test_an_old_build_falls_back_to_core_fields_and_remembers(fake):
    fake.old_build = True
    fake.rows = [row()]
    [t] = tor.torrent_list('rtorrent', config=CFG)
    assert t['done_date'] == 0 and t['percent_done'] == 100.0
    tor.torrent_list('rtorrent', config=CFG)
    multicalls = [c for c in fake.calls if c[0] == 'd.multicall2']
    assert len(multicalls) == 3        # full (fault), core, then core straight away


def test_get_finds_by_hash_in_any_case(fake):
    fake.rows = [row()]
    assert tor.torrent_get('rtorrent', 'abcdef', config=CFG)['name'] == 'Movie'
    assert tor.torrent_get('rtorrent', 'nope', config=CFG) is None


# --- add ----------------------------------------------------------------------

MAGNET = 'magnet:?xt=urn:btih:' + 'ab' * 20 + '&dn=x'


def test_add_magnet_starts_it_in_the_download_dir(fake):
    res = tor.torrent_add_magnet('rtorrent', MAGNET, config=CFG)
    method, args = fake.calls[-1]
    assert method == 'load.start'
    assert args == ('', MAGNET, 'd.directory.set="/dl"')
    assert res == {'name': None, 'hash': 'ab' * 20, 'duplicate': False}


def test_add_magnet_paused_and_quoted_folder(fake):
    tor.torrent_add_magnet('rtorrent', MAGNET, download_dir='/dl/My "Films"', paused=True, config=CFG)
    method, args = fake.calls[-1]
    assert method == 'load.normal' and args[2] == 'd.directory.set="/dl/My \\"Films\\""'


def test_add_magnet_spots_a_duplicate(fake):
    fake.rows = [row(hash_=('AB' * 20))]
    assert tor.torrent_add_magnet('rtorrent', MAGNET, config=CFG)['duplicate'] is True


def test_add_file_sends_the_bytes(fake, monkeypatch):
    from backend.web_app import qbittorrent as qb
    monkeypatch.setattr(qb, 'torrent_file_info', lambda data: ('cd' * 20, 'Film'))
    res = tor.torrent_add_file('rtorrent', b'd4:infod4:name4:Filmee', config=CFG)
    method, args = fake.calls[-1]
    assert method == 'load.raw_start' and isinstance(args[1], xmlrpc.client.Binary)
    assert res == {'name': 'Film', 'hash': 'cd' * 20, 'duplicate': False}


def test_session_apply_is_a_no_op(fake):
    tor.apply_torrent_session(CFG)
    assert fake.calls == []


# --- control ------------------------------------------------------------------

@pytest.mark.parametrize('action,methods', [
    ('start', ['d.open', 'd.start', 'd.resume']),
    ('force-start', ['d.open', 'd.start', 'd.resume']),     # no queue to jump
    ('stop', ['d.stop', 'd.close']),
    ('verify', ['d.check_hash', 'd.start']),
    ('remove', ['d.stop', 'd.close', 'd.erase']),
])
def test_control_runs_the_right_commands(fake, action, methods):
    tor.torrent_control('rtorrent', action, ['abcdef'], config=CFG)
    sent = [c for c in fake.calls if c[0] != 'system.multicall']
    assert [m for m, _ in sent] == methods
    assert all(args[0] == 'ABCDEF' for _, args in sent)   # upper-cased for rTorrent


def test_a_failed_command_is_reported_after_the_rest_ran(fake):
    fake.faults['d.resume'] = 'Torrent not paused'
    with pytest.raises(ValueError, match='not paused'):
        tor.torrent_control('rtorrent', 'start', ['abcdef'], config=CFG)
    assert ('d.start', ('ABCDEF',)) in fake.calls


def test_remove_with_data_deletes_over_sftp(fake, monkeypatch):
    from backend.web_app import base as web_base
    deleted = []

    class Web:
        class vps_downloader:
            @staticmethod
            def delete_remote(path):
                deleted.append(path)

    monkeypatch.setattr(web_base, '_web_app', Web())
    fake.rows = [row(multi=1, directory='/dl/Show', name='Show')]
    tor.torrent_control('rtorrent', 'remove', ['abcdef'], delete_data=True, config=CFG)
    assert deleted == ['/dl/Show']
    assert ('d.erase', ('ABCDEF',)) in fake.calls


def test_remove_with_data_needs_the_vps_connection(fake, monkeypatch):
    from backend.web_app import base as web_base
    monkeypatch.setattr(web_base, '_web_app', None)
    fake.rows = [row()]
    with pytest.raises(ValueError, match='VPS connection'):
        tor.torrent_control('rtorrent', 'remove', ['abcdef'], delete_data=True, config=CFG)


def test_unknown_action(fake):
    with pytest.raises(ValueError):
        rt.rtorrent_control(CFG, 'explode', ['a'])


def test_set_location_moves_nothing(fake):
    tor.torrent_set_location('rtorrent', ['abcdef'], '/elsewhere', config=CFG)
    assert fake.calls == []


def test_rename_is_refused(fake):
    with pytest.raises(ValueError, match="can't rename"):
        tor.torrent_rename('rtorrent', 'abcdef', 'new', config=CFG)


# --- files, details, stats ------------------------------------------------------

def test_file_priorities_are_the_three_rtorrent_has(fake):
    tor.torrent_set_file_priority('rtorrent', 'abcdef', [0, 2], 'skip', config=CFG)
    sent = [c for c in fake.calls if c[0] != 'system.multicall']
    assert sent == [('f.priority.set', ('ABCDEF:f0', 0)), ('f.priority.set', ('ABCDEF:f2', 0)),
                    ('d.update_priorities', ('ABCDEF',))]
    with pytest.raises(ValueError):
        tor.torrent_set_file_priority('rtorrent', 'abcdef', [0], 'max', config=CFG)


def test_details_in_the_shared_shape(fake):
    fake.rows = [row(multi=1, directory='/dl/Show', name='Show', size=300)]
    fake.files['ABCDEF'] = [['ep1.mkv', 200, 4, 4, 1], ['sample.mkv', 100, 1, 4, 0]]
    fake.trackers['ABCDEF'] = [['udp://tr.example.org:80/announce', 12, -1],
                               ['dht://ABCDEF', 0, 0]]
    d = tor.torrent_details('rtorrent', 'abcdef', config=CFG)
    assert [f['path'] for f in d['files']] == ['Show/ep1.mkv', 'Show/sample.mkv']
    assert d['files'][0]['percent_done'] == 100.0 and d['files'][0]['priority'] == 'normal'
    assert d['files'][1]['downloaded'] == 25 and d['files'][1]['priority'] == 'skip'
    assert d['files'][1]['wanted'] is False
    assert d['info']['trackers'] == [
        {'host': 'tr.example.org', 'seeds': 12, 'leeches': None, 'message': None}]
    assert d['info']['ratio'] == 0.3 and d['info']['private'] is True
    assert d['info']['piece_count'] == 4
    assert d['priorities'] == ['skip', 'normal', 'high'] and d['rename_renames_folder'] is False


def test_details_of_a_single_file_keep_its_name_as_path(fake):
    fake.rows = [row()]
    fake.files['ABCDEF'] = [['Movie', 1000, 4, 4, 2]]
    d = tor.torrent_details('rtorrent', 'abcdef', config=CFG)
    assert d['files'][0]['path'] == 'Movie' and d['files'][0]['priority'] == 'high'


def test_details_of_an_unknown_torrent(fake):
    assert tor.torrent_details('rtorrent', 'abcdef', config=CFG) is None


def test_details_survive_a_missing_counter(fake):
    fake.rows = [row()]
    fake.faults['d.ratio'] = 'not defined'
    assert tor.torrent_details('rtorrent', 'abcdef', config=CFG)['info']['ratio'] is None


def test_stats_are_since_rtorrent_started(fake):
    s = tor.torrent_stats('rtorrent', config=CFG)
    assert s == {'downloaded': 2000, 'uploaded': 500, 'session_downloaded': 2000,
                 'session_uploaded': 500, 'ratio': 0.25, 'free_space': None}


def test_connection_test_and_telegram_dirs(fake):
    assert tor.torrent_test('rtorrent', config=CFG) == 'Connected to rTorrent 0.9.8'
    no_default = {**CFG, 'download_dir': ''}
    assert tor.torrent_telegram_dirs('rtorrent', config=no_default)[0] == \
        '/home/u/rtorrent/telegram/downloads'


# --- transport (a local XML-RPC endpoint, nothing beyond 127.0.0.1) -------------

class _Handler(BaseHTTPRequestHandler):
    status = 200
    seen_auth = []

    def do_POST(self):
        type(self).seen_auth.append(self.headers.get('Authorization'))
        self.rfile.read(int(self.headers.get('Content-Length') or 0))
        if self.status != 200:
            self.send_response(self.status)
            self.end_headers()
            return
        body = xmlrpc.client.dumps(('0.9.8',), methodresponse=True).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'text/xml')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def endpoint():
    _Handler.seen_auth = []
    server = HTTPServer(('127.0.0.1', 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{server.server_port}/RPC2'
    server.shutdown()
    _Handler.status = 200


def test_basic_auth_rides_in_a_header_not_the_url(endpoint):
    cfg = {'url': endpoint, 'username': 'user', 'password': 'p@ss:word'}
    assert rt.rtorrent_test(cfg) == 'Connected to rTorrent 0.9.8'
    assert _Handler.seen_auth == ['Basic ' + base64.b64encode(b'user:p@ss:word').decode()]


def test_no_credentials_sends_no_auth_header(endpoint):
    rt.rtorrent_test({'url': endpoint})
    assert _Handler.seen_auth == [None]


@pytest.mark.parametrize('status,message', [
    (401, 'username or password'), (404, 'No rTorrent RPC endpoint'), (502, 'HTTP error 502'),
])
def test_http_errors_become_reasons(endpoint, status, message):
    _Handler.status = status
    with pytest.raises(ValueError, match=message):
        rt.rtorrent_test({'url': endpoint})


def test_an_unreachable_box_is_a_reason():
    with pytest.raises(ValueError, match='Could not reach rTorrent'):
        rt.rtorrent_test({'url': 'http://127.0.0.1:9/RPC2'})


def test_a_fault_is_a_reason(fake):
    fake.faults['system.client_version'] = 'Permission denied'
    with pytest.raises(ValueError, match='rTorrent: Permission denied'):
        rt.rtorrent_test(CFG)
