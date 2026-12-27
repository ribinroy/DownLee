"""Low-disk protection: what is held, what starts again, and what goes back to
waiting. Disk usage is always faked - two temp folders stand in for two disks
and `disks.free` says how full each is."""
import json
import threading
import time

import pytest

from backend import disk_guard as dg
from backend import download_queue as dq
from backend import files
from backend.netwatch import NetworkWatchdog

GB = 1024 ** 3


class Disks:
    def __init__(self, root):
        self.free = {}
        for name in ('a', 'b'):
            (root / name).mkdir()
            self.free[str(root / name)] = 100 * GB
        self.a, self.b = self.free
        self.broken = set()

    def of(self, path):
        return next((d for d in self.free if str(path) == d or str(path).startswith(d + '/')), '/')

    def read(self, path):
        disk = self.of(path)
        if disk in self.broken:
            raise OSError('Input/output error')
        return 1000 * GB, self.free.get(disk, 500 * GB)


@pytest.fixture
def disks(tmp_path, monkeypatch, db):
    d = Disks(tmp_path)
    monkeypatch.setattr(dg, '_disk_of', d.of)
    monkeypatch.setattr(dg, '_read_space', d.read)
    return d


@pytest.fixture
def events(monkeypatch):
    out = []
    monkeypatch.setattr(dq, '_emit', lambda event, data: out.append((event, data)))
    return out


@pytest.fixture
def started(monkeypatch):
    """Every handler ready; what the queue starts is recorded, inline."""
    calls = []
    monkeypatch.setattr(dq, '_source_ready', lambda source: True)
    monkeypatch.setattr(dq, '_emit_status', lambda *a: None)
    monkeypatch.setattr(dq, '_run_in_background', lambda fn: fn())
    monkeypatch.setattr('backend.resume.resume_download',
                        lambda d, force=False, count_retry=True: calls.append(d['message_id']) or True)
    return calls


def add(db, name, disk, size=10 * GB, **extra):
    """A VPS pull admitted the way the handler does it."""
    row = {'message_id': f'id-{name}', 'file': name, 'downloaded_from': 'vps', 'url': f'/r/{name}',
           'dest_base': disk, 'total_bytes': size, **extra}
    return dq.admit('vps', lambda status, position: db.add_download(
        status=status, queue_position=position, **row), target=row)


def get(db, name):
    return db.get_download_by_message_id(f'id-{name}')


def holds(db):
    return {d['file']: d['hold'] for d in dq.snapshot()['waiting']}


# --- before a download starts ------------------------------------------------

def test_one_that_would_eat_into_the_minimum_waits_with_a_reason(db, disks, started):
    disks.free[disks.a] = 15 * GB
    _row, ran = add(db, 'big', disks.a, 10 * GB)
    assert not ran and get(db, 'big')['status'] == 'waiting'
    hold = holds(db)['big']
    assert (hold['kind'], hold['disk']) == ('size', disks.a)
    assert hold['message'] == (f'Not enough room on {disks.a}: needs 10.0 GB, 15.0 GB free, keeping 10.0 GB')


def test_exactly_the_minimum_left_is_enough(db, disks, started):
    disks.free[disks.a] = 20 * GB
    assert add(db, 'fits', disks.a, 10 * GB)[1]


def test_running_downloads_have_their_remaining_bytes_booked(db, disks, started):
    disks.free[disks.a] = 45 * GB
    assert add(db, 'one', disks.a, 30 * GB)[1]
    _row, ran = add(db, 'two', disks.a, 10 * GB)
    assert not ran
    assert '30.0 GB of it for running downloads' in holds(db)['two']['message']
    # Most of the first is on disk now, and off the free space
    db.update_download_by_message_id('id-one', downloaded_bytes=28 * GB)
    disks.free[disks.a] = 22 * GB + 1
    dq.tick()
    assert started == ['id-two']


def test_bytes_already_on_disk_are_not_needed_again(db, disks, started, monkeypatch):
    disks.free[disks.a] = 12 * GB
    monkeypatch.setattr(dg, '_bytes_there', lambda folder, row: 9 * GB)
    assert add(db, 'partial', disks.a, 10 * GB)[1]


def test_a_partial_is_found_where_the_handler_writes_it(tmp_path):
    (tmp_path / 'ABC').mkdir()
    (tmp_path / 'ABC' / 'ABC.mp4').write_bytes(b'x' * 7)
    (tmp_path / 'clip.f137.mp4.part').write_bytes(b'x' * 5)
    (tmp_path / 'Show').mkdir()
    there = dg._bytes_there
    assert there(tmp_path, {'file': 'ABC.mp4', 'subfolder': 'ABC'}) == 7
    assert there(tmp_path, {'file': 'clip.f137.mp4', 'downloaded_bytes': 99}) == 5
    assert there(tmp_path, {'file': 'Show', 'downloaded_bytes': 42}) == 42      # a folder pull
    assert there(tmp_path, {'file': 'gone.mp4', 'downloaded_bytes': 42}) == 0   # partial deleted since
    assert there(tmp_path, {'file': None}) == 0


def test_a_full_disk_skips_it_does_not_block_the_line(db, disks, started):
    disks.free[disks.a] = 5 * GB
    assert not add(db, 'stuck', disks.a)[1]
    assert add(db, 'other', disks.b)[1]     # a newcomer for another disk isn't behind it
    dq.set_limits({'global': 1})
    add(db, 'next', disks.b)
    db.update_download_by_message_id('id-other', status='done')
    dq.tick()
    assert started == ['id-next'] and get(db, 'stuck')['status'] == 'waiting'


def test_it_starts_by_itself_once_there_is_room(db, disks, started):
    disks.free[disks.a] = 15 * GB
    add(db, 'big', disks.a, 10 * GB)
    dq.tick()
    assert started == []
    disks.free[disks.a] = 21 * GB
    dq.tick()
    assert started == ['id-big'] and dg.reason_for('id-big') is None


def test_an_unknown_size_needs_a_gigabyte_of_leeway(db, disks, started):
    disks.free[disks.a] = 10 * GB + GB // 2
    assert not add(db, 'tight', disks.a, 0)[1]
    assert 'size unknown' in holds(db)['tight']['message']
    disks.free[disks.a] = 12 * GB
    dq.tick()
    assert started == ['id-tight']


def test_two_arriving_at_once_cannot_both_take_the_last_room(db, disks, started):
    disks.free[disks.a] = 25 * GB
    threads = [threading.Thread(target=add, args=(db, f't{i}', disks.a)) for i in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(db.get_downloads_by_status('downloading')) == 1


def test_disks_are_never_read_under_the_queue_lock(db, disks, started, monkeypatch):
    held = []
    read = disks.read

    def watched(path):
        # From another thread, so an RLock held by the caller shows
        free = dq._lock.acquire(blocking=False)
        held.append(not free)
        if free:
            dq._lock.release()
        return read(path)
    monkeypatch.setattr(dg, '_read_space', watched)
    row, _ = add(db, 'x', disks.a)
    dq.tick()
    dq.reorder(['id-x'])
    db.update_download_by_message_id('id-x', status='stopped')
    dq.admit_existing(get(db, 'x'))
    dq.start_now('id-x')
    dq.hold_for_space(get(db, 'x'))
    assert held and not any(held)


# --- while running -----------------------------------------------------------

@pytest.fixture
def web(app, db):
    return app


def test_a_disk_below_the_minimum_sends_its_downloads_back_with_their_bytes(web, db, disks, started):
    add(db, 'a1', disks.a)
    add(db, 'b1', disks.b)
    db.update_download_by_message_id('id-a1', downloaded_bytes=3 * GB, progress=30)
    rank = get(db, 'a1')['queue_position']
    disks.free[disks.a] = 9 * GB
    dq.tick()
    row = get(db, 'a1')
    assert (row['status'], row['downloaded_bytes'], row['error']) == ('waiting', 3 * GB, None)
    assert row['queue_position'] == rank
    assert get(db, 'b1')['status'] == 'downloading' and started == []
    dq.tick()
    assert holds(db)['a1']['kind'] == 'low'
    assert 'starts again at 11.0 GB' in holds(db)['a1']['message']


def test_hysteresis_keeps_a_disk_on_the_line_from_flapping(web, db, disks, started):
    add(db, 'a1', disks.a, 10)
    disks.free[disks.a] = 9 * GB
    dq.tick()
    for free in (10 * GB, 10 * GB + GB // 2, 11 * GB - 1):
        disks.free[disks.a] = free
        dq.tick()
        assert get(db, 'a1')['status'] == 'waiting' and started == []
    disks.free[disks.a] = 11 * GB
    dq.tick()
    assert started == ['id-a1']


def test_a_ytdlp_download_joining_its_streams_is_left_to_finish(web, db, disks, started):
    db.add_download_type_map('example', folder=disks.a)
    for name, progress in (('merging', 100), ('halfway', 50)):
        db.add_download(file=name, status='downloading', message_id=f'id-{name}', progress=progress,
                        downloaded_from='example', url='https://x/1', queue_position=0)
    disks.free[disks.a] = GB
    dq.tick()
    assert get(db, 'merging')['status'] == 'downloading'
    assert get(db, 'halfway')['status'] == 'waiting'


def test_a_transfer_that_will_not_stop_is_tried_again(web, db, disks, started, monkeypatch):
    add(db, 'a1', disks.a)
    disks.free[disks.a] = GB
    asked = []

    def refuse(message_id, requeue):
        asked.append(message_id)
        if len(asked) == 1:
            raise RuntimeError('boom')
        return 'Download did not stop in time'
    monkeypatch.setattr(web, 'stop_one_download', refuse)
    dq.tick()
    dq.tick()
    assert asked == ['id-a1', 'id-a1'] and get(db, 'a1')['status'] == 'downloading'


@pytest.mark.parametrize('ends_as', ['done', 'paused'])
def test_a_requeue_never_overwrites_how_the_download_ended(web, db, ends_as):
    """It can finish (or be paused) while it is being stopped."""
    db.add_download(file='x', status='downloading', message_id='id-x', downloaded_from='example',
                    url='https://x/1', queue_position=0)

    class Task:
        def cancel(self):
            db.update_download_by_message_id('id-x', status=ends_as)
            web.download_tasks.pop('id-x', None)
    web.download_tasks['id-x'] = Task()
    assert web.stop_one_download('id-x', requeue=True) is None
    assert db.get_download_by_message_id('id-x')['status'] == ends_as
    # ... and one that already ended isn't dragged back into the line
    assert web.stop_one_download('id-x', requeue=True) is None
    assert db.get_download_by_message_id('id-x')['status'] == ends_as


# --- nothing fights it -------------------------------------------------------

def test_retry_waits_instead_of_starting_on_a_full_disk(client, auth, db, disks, started):
    row = db.add_download(file='old', status='failed', message_id='id-old', downloaded_from='vps',
                          url='/r/old', dest_base=disks.a, total_bytes=10 * GB)
    disks.free[disks.a] = 5 * GB
    res = client.post('/api/retry', headers=auth, json={'id': row['id']})
    assert res.get_json() == {'status': 'waiting'} and started == []
    assert holds(db)['old']['kind'] == 'low'


def test_the_watchdog_puts_a_dead_download_in_line_on_a_full_disk(db, disks, started, monkeypatch):
    monkeypatch.setattr('backend.netwatch.resume_download', lambda d, force: started.append(d['message_id']) or True)
    disks.free[disks.a] = 5 * GB
    for name, disk, status in (('orphan', disks.a, 'downloading'), ('failed', disks.a, 'failed'),
                               ('fine', disks.b, 'downloading')):
        db.add_download(file=name, status=status, message_id=f'id-{name}', downloaded_from='vps',
                        url=f'/r/{name}', dest_base=disk, total_bytes=GB)
    dog = NetworkWatchdog(probe=lambda: True)
    for name in ('orphan', 'failed', 'fine'):
        assert dog._resume(get(db, name), force=False, reason='test')
    assert started == ['id-fine']
    assert get(db, 'orphan')['status'] == get(db, 'failed')['status'] == 'waiting'
    assert get(db, 'failed')['queue_position'] is not None


def test_a_stalled_transfer_on_a_low_disk_is_left_to_the_queue(db, disks, started):
    add(db, 'a1', disks.a, 90 * GB)
    assert not dq.hold_for_space(get(db, 'a1'), force=True)
    disks.free[disks.a] = 50 * GB    # no longer fits, but not low: a normal restart
    assert not dq.hold_for_space(get(db, 'a1'), force=True)
    disks.free[disks.a] = GB
    assert dq.hold_for_space(get(db, 'a1'), force=True)
    assert get(db, 'a1')['status'] == 'downloading'     # the runner stops and requeues it


def test_start_now_passes_the_limits_but_not_the_disk(client, auth, db, disks, started):
    dq.set_limits({'global': 1})
    add(db, 'run', disks.b)
    add(db, 'over', disks.b)
    disks.free[disks.a] = 5 * GB
    add(db, 'full', disks.a)
    assert client.post('/api/queue/start-now', headers=auth, json={'message_id': 'id-over'}).status_code == 200
    res = client.post('/api/queue/start-now', headers=auth, json={'message_id': 'id-full'})
    assert res.status_code == 400 and 'Low disk space' in res.get_json()['error']
    assert started == ['id-over'] and get(db, 'full')['status'] == 'waiting'


def test_dragging_a_held_download_up_bumps_nobody(client, auth, db, disks, started):
    dq.set_limits({'global': 1})
    add(db, 'run', disks.b)
    disks.free[disks.a] = 5 * GB
    add(db, 'full', disks.a)
    body = client.post('/api/queue/reorder', headers=auth,
                       json={'message_ids': ['id-full', 'id-run']}).get_json()
    assert body['requeued'] == 0 and [d['file'] for d in body['running']] == ['run']


def test_a_reorder_can_swap_two_that_only_fit_one_at_a_time(client, auth, db, disks, started):
    disks.free[disks.a] = 45 * GB
    add(db, 'first', disks.a, 30 * GB)
    add(db, 'second', disks.a, 30 * GB)
    body = client.post('/api/queue/reorder', headers=auth,
                       json={'message_ids': ['id-second', 'id-first']}).get_json()
    assert body['requeued'] == 1 and started == ['id-second']
    assert [d['file'] for d in body['waiting']] == ['first']


# --- disks that can't be read ------------------------------------------------

def test_an_unreadable_disk_is_not_guarded(db, disks, started):
    disks.broken.add(disks.a)
    assert add(db, 'x', disks.a, 900 * GB)[1]
    assert add(db, 'y', disks.b)[1]


def test_a_mount_that_never_answers_is_asked_once(db, disks, started, monkeypatch):
    release = threading.Event()
    asked = []

    def hang(path):
        if disks.of(path) == disks.a:
            asked.append(path)
            release.wait(10)
        return disks.read(path)
    monkeypatch.setattr(dg, '_read_space', hang)
    monkeypatch.setattr(dg, 'PROBE_TIMEOUT', 0.1)
    began = time.time()
    assert add(db, 'dead', disks.a)[1]
    assert add(db, 'fine', disks.b)[1]
    dq.tick()
    assert time.time() - began < 3 and len(asked) == 1
    release.set()


# --- which disk --------------------------------------------------------------

def test_the_destination_is_resolved_like_the_handlers_do(db, disks, tmp_path):
    from backend.config import DOWNLOAD_DIR
    db.add_download_type_map('telegram', folder=disks.a)
    folder = db.add_vps_watch_folder('/r/films')
    db.update_vps_watch_folder(folder['id'], folder=disks.b)
    rows = [
        {'message_id': 1, 'downloaded_from': 'telegram', 'file': 'a'},
        {'message_id': 2, 'downloaded_from': 'telegram', 'file': 'b', 'subfolder': 'b'},
        {'message_id': 3, 'downloaded_from': 'vps', 'url': '/r/films/c', 'file': 'c'},
        {'message_id': 4, 'downloaded_from': 'vps', 'url': '/r/films/d', 'dest_base': disks.a, 'file': 'd'},
        {'message_id': 5, 'downloaded_from': 'vps', 'url': '/other/e', 'file': 'e'},
        {'message_id': 6, 'downloaded_from': 'youtube', 'url': 'https://y/1', 'file': 'f'},
    ]
    placed = {}
    for (base, _fallback), group in dg._destinations(rows).items():
        for r in group:
            placed[r['message_id']] = str(base)
    assert placed == {1: disks.a, 2: disks.a, 3: disks.b, 4: disks.a,
                      5: str(DOWNLOAD_DIR / 'VPS'), 6: str(DOWNLOAD_DIR / 'Videos')}


def test_a_folder_that_cannot_be_created_falls_back_like_spec_folder(disks, monkeypatch):
    monkeypatch.setattr(dg.os, 'access', lambda *a: False)
    assert dg._probe(f'{disks.a}/new', disks.b)['disk'] == disks.b
    assert dg._probe(f'{disks.a}/new')['disk'] == disks.a       # an explicit destination has no fallback


def test_one_filesystem_mounted_twice_is_one_disk(monkeypatch):
    monkeypatch.setattr(files, '_read_mounts', lambda: [
        ('/dev/sda1', '/', 'ext4'), ('/dev/sdb1', '/mnt/media', 'ext4'), ('/dev/sdb1', '/srv/films', 'none'),
        ('/dev/fuse', '/mnt/x', 'fuse'), ('/dev/fuse', '/mnt/y', 'fuse'), ('nas:/v', '/mnt/nas', 'nfs')])
    assert dg._disk_of('/mnt/media/a') == dg._disk_of('/srv/films/b') == '/mnt/media'
    assert dg._disk_of('/mnt/mediafoo') == '/'
    assert dg._disk_of('/mnt/y/z') == '/mnt/y'
    assert dg._disk_of('/mnt/nas') == '/mnt/nas'


# --- settings ----------------------------------------------------------------

def test_on_by_default_and_a_disk_can_have_its_own_minimum(db, disks, started):
    assert dg.get_settings() == {'enabled': True, 'min_free': 10 * GB, 'disks': {}}
    disks.free[disks.a] = disks.free[disks.b] = 30 * GB
    dg.save_settings({'disks': {disks.a: 25 * GB}})
    assert not add(db, 'a', disks.a)[1]
    assert add(db, 'b', disks.b)[1]
    dg.save_settings({'disks': {disks.a: 0}})       # 0 = not guarded
    disks.free[disks.a] = 1
    dq.tick()
    assert started == ['id-a']
    assert dg.save_settings({'disks': {disks.a: None}})['disks'] == {}


def test_lowering_the_minimum_releases_a_disk_at_once(web, db, disks, started):
    add(db, 'a', disks.a, 10)
    disks.free[disks.a] = 9 * GB
    dq.tick()
    dg.save_settings({'min_free': int(8.5 * GB)})   # 9 GB is inside the new margin
    dq.tick()
    assert started == ['id-a']


def test_switched_off_nothing_is_read_or_held(db, disks, started, monkeypatch):
    disks.free[disks.a] = 1
    add(db, 'a', disks.a)
    dg.save_settings({'enabled': False})
    monkeypatch.setattr(dg, '_read_space', lambda p: pytest.fail('read a disk'))
    dq.tick()
    assert started == ['id-a']
    assert add(db, 'b', disks.a)[1]


@pytest.mark.parametrize('body', [
    [], {'enabled': 'yes'}, {'min_free': -1}, {'min_free': True}, {'min_free': '10'}, {'min_free': 2 ** 60},
    {'disks': []}, {'disks': {'relative': 1}}, {'disks': {'/x': 'big'}}])
def test_bad_settings_are_refused(client, auth, body):
    assert client.put('/api/settings/disk-guard', headers=auth, json=body).status_code == 400
    assert dg.get_settings()['disks'] == {}


def test_a_broken_setting_falls_back_to_the_defaults(db):
    for stored in ('not json', '[]'):
        db.set_setting(dg.SETTINGS_KEY, stored)
        assert dg.get_settings()['min_free'] == dg.DEFAULT_MIN_FREE


def test_the_storage_route_shows_each_disk(client, auth, db, disks, started):
    assert client.get('/api/settings/disk-guard').status_code == 401
    db.add_download_type_map('telegram', folder=disks.a)
    db.add_download_type_map('secret', folder=disks.b, is_secured=True)
    add(db, 'run', disks.a, 20 * GB)
    disks.free[disks.a] = 9 * GB
    add(db, 'held', disks.a)
    body = client.put('/api/settings/disk-guard', headers=auth,
                      json={'disks': {'/mnt/unplugged': 5 * GB}}).get_json()
    by_path = {d['path']: d for d in body['disks']}
    a = by_path[disks.a]
    assert (a['free'], a['total'], a['min_free'], a['resume_at']) == (9 * GB, 1000 * GB, 10 * GB, 11 * GB)
    assert (a['low'], a['running'], a['to_come'], a['holding']) == (True, 1, 20 * GB, 1)
    assert a['sources'] == ['telegram'] and a['override'] is None
    assert by_path['/']['sources'] == ['Downloads']
    assert not by_path['/mnt/unplugged']['readable'] and by_path['/mnt/unplugged']['override'] == 5 * GB
    assert disks.b not in by_path
    body = client.get('/api/settings/disk-guard?include_hidden=1', headers=auth).get_json()
    assert disks.b in {d['path'] for d in body['disks']}


def test_the_whole_queue_is_forecast_per_disk(client, auth, db, disks, started):
    db.add_download_type_map('telegram', folder=disks.a)
    db.add_download_type_map('secret', folder=disks.a, is_secured=True)
    add(db, 'run', disks.a, 20 * GB)
    db.update_download_by_message_id('id-run', downloaded_bytes=5 * GB)
    add(db, 'wait', disks.a, 30 * GB)
    add(db, 'unsized', disks.a, 0)
    db.update_download_by_message_id('id-wait', status='waiting')
    db.update_download_by_message_id('id-unsized', status='waiting')
    for enabled in (True, False):       # the figures don't need the protection
        dg.save_settings({'enabled': enabled})
        body = client.get('/api/settings/disk-guard', headers=auth).get_json()
        a = next(d for d in body['disks'] if d['path'] == disks.a)
        assert (a['queue_bytes'], a['queue_unsized']) == (45 * GB, 1)
        assert (a['running'], a['to_come']) == (1, 15 * GB)


# --- telling people ----------------------------------------------------------

def hold_events(events):
    return [d for e, d in events if e == 'disk:hold']


def test_one_event_per_disk_going_into_and_out_of_hold(web, db, disks, started, events):
    for name in ('a1', 'a2', 'a3'):
        add(db, name, disks.a, 10)
    disks.free[disks.a] = 9 * GB
    dq.tick()
    dq.tick()
    dq.tick()
    assert [(e['disk'], e['held'], e['low'], e['count']) for e in hold_events(events)] == [(disks.a, True, True, 3)]
    disks.free[disks.a] = 50 * GB
    dq.tick()
    dq.tick()
    assert [e['held'] for e in hold_events(events)] == [True, False]


def test_taking_the_held_download_away_is_not_a_release(db, disks, started, events):
    disks.free[disks.a] = 9 * GB
    add(db, 'x', disks.a)
    dq.tick()
    db.update_download_by_message_id('id-x', status='stopped')
    dq.tick()
    assert [e['held'] for e in hold_events(events)] == [True]


def test_drifting_figures_do_not_make_every_page_refetch(db, disks, started, events):
    disks.free[disks.a] = 9 * GB
    add(db, 'x', disks.a)
    dq.tick()
    events.clear()
    disks.free[disks.a] = 8 * GB
    dq.tick()
    assert events == []
    assert '8.0 GB free' in holds(db)['x']['message']


# --- yt-dlp keeps its bytes across a requeue ---------------------------------

def test_resuming_a_stream_part_does_not_name_it_twice():
    from backend.ytdlp_handler import FORMAT_PART
    strip = lambda name: FORMAT_PART.sub('', name)  # noqa: E731
    assert strip('Clip.f137.mp4') == 'Clip.mp4'
    assert strip('Clip.f140-1.m4a') == 'Clip.m4a'
    assert strip('Clip.fhls-1080.mp4') == 'Clip.mp4'
    for name in ('Clip.mp4', 'My.file.mp4', 'Race.f1.mp4', 'bare'):
        assert strip(name) == name


def test_setting_is_stored_as_one_blob(db):
    dg.save_settings({'min_free': 5 * GB})
    assert json.loads(db.get_setting('disk_guard')) == {'enabled': True, 'min_free': 5 * GB, 'disks': {}}
