"""heartbeat.py: what the worker loops report, and that nothing secret is kept."""
import threading

import pytest

from backend import heartbeat as hb


# --- text -------------------------------------------------------------------

@pytest.mark.parametrize('raw, kept', [
    ('Cannot reach http://bob:p/w@seed.example:8080/rpc?token=abc now', 'Cannot reach http://seed.example:8080 now'),
    ("nonnumeric port: 'hunter2@seed.example'", None),
    ('bob:hunter2@seed.example refused', 'seed.example refused'),
    ('header was Basic Ym9iOmh1bnRlcjI=', 'header was Basic [redacted]'),
    ('GET /x?password=hunter2', 'GET /x?password=[redacted]'),
    ('login hunter2 or h%40x rejected', 'login [redacted] or [redacted] rejected'),
    ('(x.OperationalError) locked [SQL: UPDATE d SET file=?] [parameters: hunter2]', 'locked'),
    ('Cannot reach it: [Errno 111] Connection refused', 'Cannot reach it: Connection refused'),
    ('\n  first\nTraceback hunter2', 'first'),
])
def test_no_login_survives(raw, kept):
    text = hb.safe_text(raw, secrets=['hunter2', 'h@x', '', None])
    for secret in ('hunter2', 'p/w', 'Ym9i', 'h%40x', 'abc'):
        assert secret not in text
    if kept:
        assert text == kept


def test_paths_go_only_when_asked_and_text_is_bounded():
    assert hb.safe_text("denied: '/mnt/Secret Stuff/a.mkv'", paths=True) == 'denied: a file or folder'
    assert hb.safe_text('cannot open /mnt/Secret Stuff/a.mkv: busy', paths=True) == 'cannot open a file or folder: busy'
    assert hb.safe_text('try the /RPC2 address') == 'try the /RPC2 address'
    assert len(hb.safe_text('x' * 5000)) == hb.MAX_TEXT


def test_describe_never_raises_and_never_comes_back_empty():
    class Awkward(Exception):
        def __str__(self):
            raise RuntimeError('no')
    assert hb.describe(Awkward()) == 'Awkward'
    assert hb.describe(TimeoutError()) == 'TimeoutError'
    assert hb.describe(KeyError('mode')) == "KeyError 'mode'"


# --- beats ------------------------------------------------------------------

def test_a_worker_that_never_registered_is_ignored():
    hb.begin('w'), hb.fail('w', 'x'), hb.end('w')
    with hb.doing('w', 'job', 5):
        pass
    assert hb.snapshot('w') is None


def test_turns_count_failures_in_a_row_and_keep_the_last_error():
    hb.register('w', every=3)
    assert hb.snapshot('w')['ran_at'] is None
    for _ in range(2):
        hb.begin('w')
        hb.fail('w', RuntimeError('one'))
        hb.fail('w', RuntimeError('two'))       # the same turn: one failure
        assert hb.snapshot('w')['busy_for'] is not None
        hb.end('w')
    beat = hb.snapshot('w')
    assert (beat['failures'], beat['last_error']['message'], beat['busy_for']) == (2, 'two', None)
    hb.begin('w'), hb.end('w')
    beat = hb.snapshot('w')
    assert beat['failures'] == 0 and beat['last_error']['message'] == 'two'


def test_a_job_has_its_own_limit_and_ends_even_when_it_raises():
    hb.register('w', every=3)
    hb.begin('w')
    with pytest.raises(ValueError):
        with hb.doing('w', 'Sync', 9999):
            beat = hb.snapshot('w')
            assert (beat['job'], beat['stuck_after']) == ('Sync', 9999)
            raise ValueError
    beat = hb.snapshot('w')
    assert (beat['job'], beat['stuck_after']) == (None, hb.STUCK_AFTER)


def test_a_finished_thread_is_not_alive_even_with_a_shadowed_stop():
    """An Event kept in Thread._stop breaks is_alive()."""
    class Odd(threading.Thread):
        def __init__(self):
            super().__init__()
            self._stop = threading.Event()

        def run(self):
            hb.register('w')
            seen.append(hb.snapshot('w')['alive'])
            done.set()
    seen, done = [], threading.Event()
    Odd().start()
    assert done.wait(5)
    for _ in range(100):
        if not hb.snapshot('w')['alive']:
            break
        threading.Event().wait(0.02)
    assert seen == [True] and hb.snapshot('w')['alive'] is False


def test_an_observation_keeps_the_last_error_for_the_same_settings_only():
    hb.observe('vps', RuntimeError('pw hunter2'), tag='a', secrets=['hunter2'])
    hb.observe('vps', tag='a')
    seen = hb.observed('vps')
    assert seen['ok'] and seen['last_error']['message'] == 'pw [redacted]'
    hb.observe('vps', tag='b')
    assert hb.observed('vps')['last_error'] is None
    assert hb.observed('nothing') is None


# --- the loops themselves ---------------------------------------------------

def one_failing_turn(monkeypatch, worker, module, thread, sleep_target, after=1):
    """Run `thread.run()` here with a tick that raises, until its sleep has
    been called `after` times more than its startup."""
    calls = []

    def stop(*_a):
        calls.append(1)
        if len(calls) >= after:
            raise SystemExit
    monkeypatch.setattr(thread, 'tick', lambda *a: (_ for _ in ()).throw(RuntimeError('boom')), raising=False)
    monkeypatch.setattr(*sleep_target, stop)
    with pytest.raises(SystemExit):
        thread.run()
    beat = hb.snapshot(worker)
    assert beat['failures'] == 1 and beat['last_error']['message'] == 'boom'


def test_the_torrent_watcher_reports(monkeypatch):
    from backend import torrent_watch
    one_failing_turn(monkeypatch, 'torrent_watcher', torrent_watch, torrent_watch.TorrentWatcher(),
                     (torrent_watch.time, 'sleep'))


def test_the_download_queue_reports(monkeypatch):
    from backend import download_queue as dq

    class Wake:
        def wait(self, _t):
            raise SystemExit
    monkeypatch.setattr(dq, '_wake', Wake())
    monkeypatch.setattr(dq, 'tick', lambda: (_ for _ in ()).throw(RuntimeError('boom')))
    with pytest.raises(SystemExit):
        dq.QueueRunner().run()
    assert hb.snapshot('download_queue')['failures'] == 1


@pytest.mark.parametrize('worker', ['net_watchdog', 'job_scheduler'])
def test_the_stoppable_loops_report(monkeypatch, worker):
    from backend import jobs, netwatch
    module, thread = ((netwatch, netwatch.NetworkWatchdog(interval=0.01)) if worker == 'net_watchdog'
                      else (jobs, jobs.JobScheduler(interval=0.01)))
    monkeypatch.setattr(module.time, 'sleep', lambda _s: None)

    ticks = []

    def tick():
        ticks.append(1)
        if len(ticks) > 5:
            raise SystemExit('it was told to stop and went on')
        thread._stopping.set()
        raise RuntimeError('boom')
    monkeypatch.setattr(thread, 'tick', tick)
    thread.run()
    assert ticks == [1]
    assert hb.snapshot(worker)['last_error']['message'] == 'boom'


def test_the_scheduler_names_the_job_it_runs(db, monkeypatch):
    from backend import jobs
    hb.register('job_scheduler', every=30)
    seen = []
    monkeypatch.setattr(jobs, '_is_due', lambda entry, now: not seen)
    monkeypatch.setattr(jobs, 'run_job', lambda job_id: seen.append(hb.snapshot('job_scheduler')['job']))
    jobs.JobScheduler().tick()
    assert seen == [next(iter(jobs.JOBS.values()))['label']]


def test_autosync_reports_what_it_used_to_only_log(db, monkeypatch):
    from backend import vps_handler
    from backend.web_app import vps as web_vps
    import backend.web_app as web_app
    creds = {'host': 'seed', 'port': 22, 'username': 'u', 'password': 'p'}
    monkeypatch.setattr(web_app, 'load_vps_credentials', lambda: creds)
    monkeypatch.setattr(web_vps, 'load_vps_credentials', lambda: creds)
    monkeypatch.setattr(db, 'get_vps_watch_folders', lambda: [
        {'path': '/home/x/Secret', 'auto_sync': True, 'host': 'seed', 'port': 22, 'username': 'u'}])
    handler = vps_handler.VpsDownloader({}, None)
    turns = []

    def sleep(_s):
        turns.append(hb.snapshot('vps_autosync'))
        if len(turns) == 3:
            raise SystemExit
    monkeypatch.setattr(vps_handler.time, 'sleep', sleep)

    class Client:
        def close(self):
            pass

    def open_sftp():
        if len(turns) == 1:
            raise OSError('no route')
        return Client(), None
    monkeypatch.setattr(handler, '_open_sftp', open_sftp)
    monkeypatch.setattr(handler, '_list_files', lambda *_a: (_ for _ in ()).throw(OSError('/home/x/Secret')))
    with pytest.raises(SystemExit):
        handler._sync_loop()
    assert turns[1]['last_error']['message'] == 'no route'
    assert turns[2]['failures'] == 2 and 'Secret' not in turns[2]['last_error']['message']


def test_the_media_refresher_reports_the_type_only(monkeypatch):
    from backend import media_servers
    worker = media_servers.RefreshWorker(autostart=False)
    monkeypatch.setattr(worker, 'tick', lambda: (_ for _ in ()).throw(RuntimeError('X-Plex-Token abc')))
    monkeypatch.setattr(worker, '_next_due', lambda: (_ for _ in ()).throw(SystemExit()))
    with pytest.raises(SystemExit):
        worker._loop()
    beat = hb.snapshot('media_refresh')
    assert beat['last_error']['message'] == 'Unexpected error (RuntimeError)' and beat['every'] is None


def test_the_movie_folder_pool_reports_its_health():
    from backend import movie_folders
    worker = movie_folders._Worker(workers=1)
    assert worker.health()['threads'] == 0
    entered, go = threading.Event(), threading.Event()

    def job():
        entered.set()
        go.wait(5)
        raise RuntimeError("no: '/mnt/Secret/x'")
    worker.submit(('theme', '/a'), job)
    assert entered.wait(5)
    worker.submit(('theme', '/b'), lambda: {'status': 'done'})
    busy = worker.health()
    assert (busy['alive'], busy['running'], busy['waiting']) == (1, 1, 1) and busy['running_since']
    go.set()
    for _ in range(200):
        if worker.health()['started_at'] and not worker.health()['waiting'] and not worker.health()['running']:
            break
        threading.Event().wait(0.02)
    health = worker.health()
    assert health['failures'] == 0 and health['ended_at']
    assert health['last_error']['message'] == 'no: a file or folder'


def test_the_torrent_watcher_passes_on_what_it_saw(db, monkeypatch):
    from backend import torrent_watch
    from backend.web_app.torrent import torrent_config_tag, write_torrent_settings
    sub = {'url': 'http://seed/transmission/rpc', 'username': 'u'}
    write_torrent_settings({'transmission': sub})
    monkeypatch.setattr(torrent_watch, 'load_torrent_config', lambda c: {**sub, 'password': 'hunter2'})
    monkeypatch.setattr(torrent_watch, 'torrent_list', lambda c, config: (_ for _ in ()).throw(ValueError('bad hunter2')))
    watcher = torrent_watch.TorrentWatcher()
    watcher.tick()
    seen = hb.observed('torrent:transmission')
    assert not seen['ok'] and seen['last_error']['message'] == 'bad [redacted]'
    assert seen['tag'] == torrent_config_tag(sub) != torrent_config_tag({**sub, 'username': 'v'})
    monkeypatch.setattr(torrent_watch, 'torrent_list', lambda c, config: [])
    watcher.tick()
    assert hb.observed('torrent:transmission')['ok']


def test_the_watchdog_passes_on_the_connection(db, monkeypatch):
    from backend.netwatch import NetworkWatchdog
    up = []
    dog = NetworkWatchdog(probe=lambda: bool(up))
    dog.tick()
    assert hb.observed('internet')['ok'] is False
    up.append(1)
    dog.tick()
    assert hb.observed('internet')['ok'] is True
