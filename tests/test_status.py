"""The Status page: states and wording per item, how checks are run and kept,
and what must never be in the answer."""
import asyncio
import json
import socket
import threading
import time
from types import SimpleNamespace

import paramiko
import pytest
from sqlalchemy.exc import OperationalError

from backend import config, heartbeat, media_servers, movie_folders, status
from backend.utils import encrypt_secret
from backend.web_app import torrent
from backend.web_app import vps as web_vps


@pytest.fixture(autouse=True)
def quick(monkeypatch, tmp_path):
    """No real yt-dlp, and answers that wait for the (instant) fakes."""
    from backend.ytdlp_handler import YtdlpDownloader
    fake = tmp_path / 'yt-dlp'
    fake.write_text('#!/bin/sh\necho 2026.11.02\n')
    fake.chmod(0o755)
    monkeypatch.setattr(YtdlpDownloader, 'YTDLP_PATH', str(fake))
    monkeypatch.setattr(status, 'WAIT_SECONDS', 5)
    return fake


@pytest.fixture
def page(app):
    """The items by id."""
    def _page(include_hidden=False, force=False):
        return {i['id']: i for i in status.snapshot(app, include_hidden, force)['items']}
    return _page


def set_vps(db, password='hunter2'):
    db.set_setting('vps_config', json.dumps({'host': 'seed', 'port': 22, 'username': 'u',
                                             'password_enc': encrypt_secret(password)}))


def set_torrent(client='qbittorrent', **over):
    settings = torrent.read_torrent_settings()
    settings[client] = {'url': 'http://seed:8080', 'username': 'u', 'password_enc': encrypt_secret('hunter2'), **over}
    torrent.write_torrent_settings(settings)


def raising(error):
    def fn(*_a, **_k):
        raise error
    return fn


# --- the page ----------------------------------------------------------------

def test_a_fresh_install_has_nothing_set_up_and_that_is_no_problem(page):
    items = page()
    for id in ('vps', 'torrent:transmission', 'torrent:qbittorrent', 'torrent:rtorrent', 'media:plex'):
        assert items[id]['state'] == 'not_set_up', id
    assert items['database']['state'] == 'ok'
    assert (items['ytdlp']['state'], items['ytdlp']['detail']) == ('ok', 'Version 2026.11.02')
    assert items['vps_autosync']['state'] == items['media_refresh']['state'] == 'off'
    assert items['movie_folders']['state'] == 'ok'
    # Not wired up in a test, as in the first seconds after a start
    assert items['telegram']['state'] == items['ytdlp_loop']['state'] == 'unknown'


def test_the_route_needs_a_login_and_answers_both_ways(client, auth):
    assert client.get('/api/status').status_code == 401
    assert client.post('/api/status/check').status_code == 401
    for res in (client.get('/api/status', headers=auth), client.post('/api/status/check', headers=auth)):
        body = res.get_json()
        assert res.status_code == 200 and body['now'] > 0
        assert set(body['items'][0]) == {'id', 'group', 'label', 'state', 'message', 'detail',
                                         'last_error', 'checked_at', 'tab', 'checking'}


def test_with_the_database_down_the_page_says_so(client, auth, db, monkeypatch):
    monkeypatch.setattr(db, 'get_auth_state', raising(OperationalError('x', {}, Exception('hunter2'))))
    res = client.get('/api/status', headers=auth)
    assert res.status_code == 503 and res.get_json()['code'] == 'database_down'
    assert 'PostgreSQL' in res.get_json()['error'] and 'hunter2' not in res.get_data(as_text=True)
    assert client.get('/api/status').status_code == 401


def test_one_broken_item_leaves_the_rest(page, db, monkeypatch):
    monkeypatch.setattr(db, 'get_vps_watch_folders', raising(RuntimeError('hunter2')))
    monkeypatch.setattr(movie_folders, 'health', raising(OperationalError('x', {}, Exception())))
    items = page()
    assert items['vps_autosync']['state'] == items['movie_folders']['state'] == 'unknown'
    assert 'RuntimeError' in items['vps_autosync']['message'] and 'hunter2' not in str(items)
    assert 'database' in items['movie_folders']['message']
    assert items['database']['state'] == 'ok'


def test_the_database_item_reports_a_failing_query(page, db, monkeypatch):
    engine = SimpleNamespace(connect=raising(OperationalError('SELECT', {}, Exception('server closed'))))
    monkeypatch.setattr(db, 'engine', engine)
    item = page()['database']
    assert item['state'] == 'problem' and item['last_error']['message'] == 'server closed'


# --- running checks ----------------------------------------------------------

def test_a_slow_check_never_holds_the_page_and_is_not_started_twice(monkeypatch):
    checks, go, runs = status._Checks(), threading.Event(), []

    def slow():
        runs.append(1)
        go.wait(5)
        return {'state': 'ok', 'message': 'Fine.'}
    began = time.monotonic()
    slot = checks.look('k', 't', slow, deadline=10)
    checks.wait([slot], 0.05)
    assert time.monotonic() - began < 2
    assert checks.read(slot)['checking'] and checks.read(slot)['state'] == 'unknown'
    assert checks.look('k', 't', slow, deadline=10, force=True) is slot
    go.set()
    checks.wait([slot], 5)
    result = checks.read(slot)
    assert (result['state'], result['checking'], len(runs)) == ('ok', False, 1) and result['checked_at']


def test_past_its_deadline_it_is_a_problem_until_it_answers(monkeypatch):
    checks, go = status._Checks(), threading.Event()

    def slow():
        go.wait(5)
        return {'state': 'ok', 'message': 'Fine.'}
    slot = checks.look('k', 't', slow, deadline=0.05)
    checks.wait([slot], 0.2)
    time.sleep(0.06)
    late = checks.read(slot)
    assert late['state'] == 'problem' and "didn't answer" in late['message'] and not late.get('checking')
    began = time.monotonic()
    checks.wait([slot], 5)                      # nobody waits for a late one
    assert time.monotonic() - began < 1
    go.set()
    for _ in range(100):
        if checks.read(slot)['state'] == 'ok':
            break
        time.sleep(0.02)
    assert checks.read(slot)['state'] == 'ok' and checks.read(slot)['last_error']


def test_an_abandoned_check_is_replaced_and_its_answer_dropped(monkeypatch):
    checks, go, first_done = status._Checks(), threading.Event(), threading.Event()

    def stuck():
        go.wait(5)
        first_done.set()
        return {'state': 'problem', 'message': 'old'}
    checks.look('k', 't', stuck, deadline=1)
    monkeypatch.setattr(status, 'ABANDON_SECONDS', 0)
    slot = checks.look('k', 't', lambda: {'state': 'ok', 'message': 'new'}, deadline=5)
    checks.wait([slot], 5)
    go.set()
    first_done.wait(5)
    time.sleep(0.05)
    assert checks.read(slot)['message'] == 'new'


def test_results_are_kept_until_they_age_are_forced_or_the_settings_change(monkeypatch):
    checks, runs, clock = status._Checks(), [], [1000.0]
    monkeypatch.setattr(status.time, 'monotonic', lambda: clock[0])

    def look(tag='a', force=False, hold=None):
        def fn():
            runs.append(tag)
            if hold:
                raise status.Trouble('Refused', hold)
            return {'state': 'ok', 'message': ''}
        slot = checks.look('k', tag, fn, deadline=1e9, force=force)
        for _ in range(500):
            if slot.started is None:
                return checks.read(slot)
            threading.Event().wait(0.01)
    look()
    clock[0] += 59
    look()
    assert len(runs) == 1
    look(force=True), look(force=True)          # pressed twice at once
    assert len(runs) == 2
    clock[0] += 60
    look()
    assert len(runs) == 3
    look(tag='b')
    assert runs[-1] == 'b' and len(runs) == 4
    # A refused login is left alone for longer, but not when asked for
    clock[0] += 60
    look(tag='b', hold=600)
    clock[0] += 300
    assert look(tag='b')['message'] == 'Refused' and len(runs) == 5
    assert look(tag='b', force=True)['last_error']['message'] == 'Refused' and len(runs) == 6


def test_an_unexpected_error_gives_its_type_only():
    checks = status._Checks()
    slot = checks.look('k', 't', raising(RuntimeError('hunter2')), deadline=5)
    checks.wait([slot], 5)
    assert checks.read(slot)['message'] == 'The check failed unexpectedly (RuntimeError).'
    slot = checks.look('q', 't', raising(OperationalError('x', {}, Exception())), deadline=5)
    checks.wait([slot], 5)
    assert checks.read(slot)['state'] == 'unknown'


# --- VPS -----------------------------------------------------------------------

class FakeChannel:
    timeout = None

    def gettimeout(self):
        return self.timeout

    def settimeout(self, value):
        self.timeout = value


class FakeSession:
    """A paramiko client + sftp; `fail` raises from the round trip."""

    def __init__(self, fail=None):
        self.fail, self.channel, self.closed = fail, FakeChannel(), False

    def get_transport(self):
        return SimpleNamespace(is_active=lambda: True)

    def get_channel(self):
        return self.channel

    def normalize(self, _path):
        if self.fail:
            raise self.fail

    def close(self):
        self.closed = True


@pytest.fixture
def ssh(db, monkeypatch):
    web_vps.close_pooled_session()
    set_vps(db)
    logins = []

    def install(*sessions):
        queue = list(sessions)

        def login(timeout=None):
            logins.append(timeout)
            got = queue.pop(0)
            if isinstance(got, Exception):
                raise got
            return got, got
        monkeypatch.setattr(web_vps, 'open_vps_sftp', login)
        return logins
    yield install
    web_vps.close_pooled_session()


def test_the_vps_check_uses_the_shared_session(page, ssh):
    session = FakeSession()
    logins = ssh(session)
    assert page()['vps']['state'] == 'ok'
    status.reset()
    assert page()['vps']['state'] == 'ok'
    assert len(logins) == 1 and session.channel.timeout is None


def test_a_warm_session_that_died_is_replaced_once(page, ssh):
    dying, fresh = FakeSession(), FakeSession()
    logins = ssh(dying, fresh)
    page()
    dying.fail = socket.timeout()
    status.reset()
    assert page()['vps']['state'] == 'ok' and dying.closed and len(logins) == 2


@pytest.mark.parametrize('error, words', [
    (paramiko.AuthenticationException('u hunter2'), 'rejected the username or password'),
    (paramiko.SSHException('banner'), 'as an SSH server'),
    (socket.timeout(), 'in time'),
    (ConnectionRefusedError(), 'refused the connection'),
    (paramiko.ssh_exception.NoValidConnectionsError({('1.2.3.4', 22): ConnectionRefusedError()}), 'refused the connection'),
    (socket.gaierror(), "name can't be found"),
    (OSError('hunter2'), "can't be reached"),
    (ValueError('No saved password for the VPS connection'), 'No saved password'),
])
def test_why_the_vps_fails_in_plain_words(page, ssh, error, words):
    logins = ssh(error)
    item = page()['vps']
    assert item['state'] == 'problem' and words in item['message'] and item['tab'] == 'vps'
    assert item['last_error']['message'] == item['message']
    assert 'hunter2' not in str(item) and len(logins) == 1


def test_a_busy_vps_connection_is_unknown_not_broken(page, ssh, monkeypatch):
    ssh()
    with monkeypatch.context() as m:
        m.setattr(web_vps, '_POOL_LOCK', SimpleNamespace(acquire=lambda timeout: False))
        assert page()['vps']['state'] == 'unknown'


def test_new_vps_settings_are_checked_at_once(page, ssh, db):
    ssh(paramiko.AuthenticationException(), FakeSession())
    assert page()['vps']['state'] == page()['vps']['state'] == 'problem'
    set_vps(db, 'right one')
    item = page()['vps']
    assert item['state'] == 'ok' and item['last_error'] is None


# --- torrent clients --------------------------------------------------------------

def test_a_torrent_client_is_asked_when_nobody_else_did(page, db, monkeypatch):
    set_torrent()
    asked = []
    monkeypatch.setattr(torrent, 'torrent_test', lambda c, config: asked.append(c) or 'Connected to qBittorrent v5.1')
    item = page()['torrent:qbittorrent']
    assert (item['state'], item['detail']) == ('ok', 'qBittorrent v5.1')
    page()
    assert asked == ['qbittorrent']


def test_what_the_watcher_just_saw_saves_a_login(page, db, monkeypatch):
    set_torrent()
    asked = []
    monkeypatch.setattr(torrent, 'torrent_test', lambda c, config: asked.append(c) or 'Connected to x')
    tag = torrent.torrent_config_tag(torrent.read_torrent_settings()['qbittorrent'])
    heartbeat.observe('torrent:qbittorrent', ValueError('Cannot reach it'), tag)
    item = page()['torrent:qbittorrent']
    assert (item['state'], item['message'], asked) == ('problem', 'Cannot reach it', [])
    heartbeat.observe('torrent:qbittorrent', None, tag)
    item = page()['torrent:qbittorrent']
    assert (item['state'], item['last_error']['message'], asked) == ('ok', 'Cannot reach it', [])
    # Check again really asks, and settings saved since make it stale
    assert page(force=True)['torrent:qbittorrent']['detail'] == 'x' and len(asked) == 1
    set_torrent(username='other')
    page()
    assert len(asked) == 2


def test_a_refused_torrent_login_is_not_repeated(page, db, monkeypatch):
    set_torrent()
    monkeypatch.setattr(torrent, 'torrent_test', raising(ValueError(
        'qBittorrent authentication failed — check username/password hunter2 http://u:hunter2@seed/x')))
    item = page()['torrent:qbittorrent']
    assert item['state'] == 'problem' and 'hunter2' not in str(item)
    assert status._checks._slots['torrent:qbittorrent'].hold == status.AUTH_HOLD_SECONDS
    monkeypatch.setattr(torrent, 'torrent_test', raising(TimeoutError()))
    set_torrent('rtorrent')
    assert "in time" in page()['torrent:rtorrent']['message']


def test_a_hidden_client_only_shows_unlocked(page, db, monkeypatch):
    set_torrent(hidden=True)
    asked = []
    monkeypatch.setattr(torrent, 'torrent_test', lambda c, config: asked.append(c) or 'Connected to x')
    assert 'torrent:qbittorrent' not in page() and not asked
    assert page(include_hidden=True)['torrent:qbittorrent']['state'] == 'ok'


# --- Telegram ------------------------------------------------------------------------

@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    thread.join(5)
    loop.close()


def telegram(loop, connected=True, authorized=True, me=object(), channels=(1, 2)):
    async def is_user_authorized():
        return authorized

    async def get_me():
        return me
    client = SimpleNamespace(is_connected=lambda: connected, is_user_authorized=is_user_authorized, get_me=get_me)
    return SimpleNamespace(client=client, loop=loop, authorized=authorized, channels=list(channels))


@pytest.mark.parametrize('over, state, words', [
    ({}, 'ok', 'watching 2 chats'),
    ({'channels': [1]}, 'ok', 'watching 1 chat.'),
    ({'channels': []}, 'ok', 'no chat is being watched'),
    ({'connected': False}, 'problem', 'Not connected'),
    ({'authorized': False}, 'problem', 'Not logged in'),
    ({'me': None}, 'problem', 'Not logged in'),
])
def test_telegram_states(app, page, loop, over, state, words):
    app.telegram_downloader = telegram(loop, **over)
    item = page()['telegram']
    assert item['state'] == state and words in item['message'] and item['tab'] == 'telegram'


def test_telegram_not_set_up_starting_silent_and_its_own_last_error(app, page, loop, monkeypatch):
    app.telegram_downloader = SimpleNamespace(client=None, authorized=False)
    assert page()['telegram']['state'] == 'not_set_up'
    app.telegram_downloader = SimpleNamespace(client=object(), authorized=False)
    assert page()['telegram']['state'] == 'unknown'
    app.telegram_downloader = telegram(loop)
    heartbeat.observe('telegram', RuntimeError('connection reset'))
    assert page()['telegram']['last_error']['message'] == 'connection reset'

    async def never():
        await asyncio.sleep(60)
    downloader = telegram(loop)
    downloader.client.get_me = never
    real = asyncio.run_coroutine_threadsafe

    def impatient(coro, on):
        future = real(coro, on)
        return SimpleNamespace(result=lambda timeout: future.result(0.05), cancel=future.cancel)
    monkeypatch.setattr(status.asyncio, 'run_coroutine_threadsafe', impatient)
    with pytest.raises(status.Trouble, match='in time'):
        status._check_telegram(downloader)


# --- the rest of the connections and tools ------------------------------------------------

def test_internet_is_what_the_watchdog_saw(page, monkeypatch):
    assert page()['internet']['state'] == 'unknown'
    heartbeat.observe('internet', 'No connection to the internet')
    assert page()['internet']['state'] == 'problem'
    heartbeat.observe('internet')
    assert page()['internet']['state'] == 'ok'
    real = time.time
    monkeypatch.setattr(status.time, 'time', lambda: real() + 3600)
    assert page()['internet']['state'] == 'unknown'
    monkeypatch.setattr(config, 'NET_WATCHDOG', False)
    items = page()
    assert 'internet' not in items and items['net_watchdog']['state'] == 'off'


def test_a_media_server_shows_its_last_refresh_without_asking_it(page, db):
    media_servers.save_config('plex', {'url': 'http://plex:32400', 'token': 'hunter2'})
    assert page()['media:plex']['state'] == 'unknown'
    assert 'Idle' in page()['media_refresh']['message']
    media_servers._record('plex', 'retrying', "It didn't answer in time")
    item = page()['media:plex']
    assert item['state'] == 'problem' and 'tried again' in item['message'] and item['checked_at']
    media_servers._record('plex', 'ok', '1 path refreshed')
    assert page()['media:plex']['state'] == 'ok'
    heartbeat.register('media_refresh')
    assert page()['media_refresh']['message'].startswith('Tells')
    media_servers.save_config('plex', {'enabled': False})
    items = page()
    assert items['media:plex']['state'] == items['media_refresh']['state'] == 'off'
    assert 'hunter2' not in str(items)


def test_ytdlp_missing_broken_or_not_starting(page, quick, monkeypatch):
    quick.write_text('#!/bin/sh\nexit 1\n')
    assert "doesn't start" in page()['ytdlp']['message']
    with pytest.raises(status.Trouble, match="can't be started"):
        status._check_ytdlp('/nowhere/yt-dlp')
    monkeypatch.setattr(status.subprocess, 'run', raising(status.subprocess.TimeoutExpired('x', 1)))
    with pytest.raises(status.Trouble, match='in time'):
        status._check_ytdlp('x')
    quick.unlink()
    item = page()['ytdlp']
    assert item['state'] == 'problem' and item['tab'] == 'jobs' and "isn't installed" in item['message']


def test_ffmpeg(page, monkeypatch):
    from backend import utils
    monkeypatch.setattr(utils, 'find_tool', lambda name: None)
    assert page()['ffmpeg']['state'] == 'problem'
    monkeypatch.setattr(utils, 'find_tool', lambda name: '/usr/bin/ffmpeg')
    assert page()['ffmpeg']['state'] == 'ok'


# --- workers -------------------------------------------------------------------------------

def beat(**over):
    return {'alive': True, 'every': 3, 'stuck_after': 300, 'busy_for': None, 'idle_for': 1, 'job': None,
            'ran_at': 5.0, 'failures': 0, 'last_error': None, **over}


@pytest.mark.parametrize('over, state, words', [
    ({}, 'ok', 'About.'),
    ({'alive': False}, 'problem', 'has stopped'),
    ({'busy_for': 299}, 'ok', 'About.'),
    ({'busy_for': 660}, 'problem', 'stuck for 11 minutes'),
    ({'busy_for': 7000, 'job': 'Sync', 'stuck_after': 9999}, 'ok', 'Running “Sync” for 2 hours'),
    ({'busy_for': 99999, 'job': 'Sync', 'stuck_after': 9999}, 'problem', 'stuck on “Sync”'),
    ({'idle_for': 64}, 'problem', "hasn't run for 64 seconds"),
    ({'idle_for': 9e9, 'every': None}, 'ok', 'About.'),
    ({'idle_for': 7000, 'every': 3600}, 'ok', 'About.'),
    ({'failures': 2}, 'ok', 'trying again'),
    ({'failures': 3}, 'problem', '3 times in a row'),
])
def test_judging_a_worker(over, state, words):
    got = status.judge(beat(**over), 'About.')
    assert got['state'] == state and words in got['message']


def test_a_missing_worker_is_only_a_problem_after_startup(monkeypatch):
    monkeypatch.setattr(heartbeat, 'uptime', lambda: 5)
    assert status.judge(None, '')['state'] == 'unknown'
    monkeypatch.setattr(heartbeat, 'uptime', lambda: 500)
    assert "isn't running" in status.judge(None, '')['message']


@pytest.mark.parametrize('over, state, words', [
    ({}, 'ok', 'Idle'),
    ({'running': 2, 'running_since': 9990, 'waiting': 4, 'waiting_since': 9000}, 'ok', 'Working on 2, 4 waiting'),
    ({'running': 1, 'running_since': 1000}, 'problem', 'stuck'),
    ({'waiting': 1, 'waiting_since': 9000}, 'problem', 'none starts'),
    ({'waiting': 1, 'waiting_since': 9000, 'ended_at': 9999}, 'ok', 'Idle'),
    ({'threads': 3, 'alive': 0, 'waiting': 1, 'waiting_since': 9999}, 'problem', 'has stopped'),
    ({'failures': 3}, 'problem', 'last 3 jobs failed'),
])
def test_judging_the_movie_folder_pool(movie_worker, over, state, words):
    got = status.judge_pool({**movie_worker.health(), **over}, now=10000)
    assert got['state'] == state and words in got['message']


def test_a_failed_scheduled_job_is_the_schedulers_problem(page, db):
    from backend import jobs
    heartbeat.register('job_scheduler', every=30)
    assert page()['job_scheduler']['state'] == 'ok'
    jobs._record('check_files', jobs.datetime.now(), 'error', "denied: '/mnt/Secret/x'")
    assert page()['job_scheduler']['state'] == 'ok'            # not scheduled: only run by hand
    jobs.save_schedule('check_files', enabled=True)
    item = page()['job_scheduler']
    assert item['state'] == 'problem' and 'Check files on disk' in item['message'] and item['tab'] == 'jobs'
    assert item['last_error']['message'] == 'denied: a file or folder'
    jobs._record('theme_sync', jobs.datetime.now(), 'error', 'x')
    assert 'the last time they ran' in page()['job_scheduler']['message']
    heartbeat.reset()                                           # its own trouble comes first
    assert 'failed' not in page()['job_scheduler']['message']


def test_autosync_counts_only_folders_that_may_be_seen(page, ssh, db, monkeypatch):
    ssh(FakeSession())
    folder = {'path': '/x', 'auto_sync': True, 'host': 'seed', 'port': 22, 'username': 'u', 'is_secured': True}
    monkeypatch.setattr(db, 'get_vps_watch_folders', lambda: [folder])
    heartbeat.register('vps_autosync', every=3600)
    heartbeat.begin('vps_autosync'), heartbeat.fail('vps_autosync', 'nope'), heartbeat.end('vps_autosync')
    assert page()['vps_autosync']['state'] == 'off' and not page()['vps_autosync']['last_error']
    item = page(include_hidden=True)['vps_autosync']
    assert (item['state'], item['message']) == ('problem', 'Its last run failed.')


def test_the_ytdlp_loop_has_to_turn(app, page, loop):
    app.event_loop = loop
    assert page()['ytdlp_loop']['state'] == 'ok'
    app.event_loop = SimpleNamespace(is_running=lambda: False)
    assert 'has stopped' in page()['ytdlp_loop']['message']


def test_a_blocked_ytdlp_loop_is_stuck(monkeypatch):
    class Never:
        def set(self):
            pass

        def wait(self, _t):
            return False
    monkeypatch.setattr(status.threading, 'Event', Never)
    blocked = SimpleNamespace(is_running=lambda: True, call_soon_threadsafe=lambda fn: None)
    with pytest.raises(status.Trouble, match='stuck'):
        status._check_loop(blocked)


def test_the_torrent_watcher_can_be_switched_off(page, monkeypatch):
    monkeypatch.setattr(config, 'TORRENT_WATCH', False)
    assert page()['torrent_watcher']['state'] == 'off'
