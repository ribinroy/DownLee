"""Download later: a waiting download with a start time ahead of it. The
clock is moved by hand; what the queue starts is recorded, not run."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, inspect, text

from backend import download_queue as dq
from backend.database import DatabaseManager

NOW = datetime(2026, 12, 27, 22, 0)
HOUR = timedelta(hours=1)


@pytest.fixture
def clock(monkeypatch):
    now = {'t': NOW}
    monkeypatch.setattr(dq, '_utcnow', lambda: now['t'])

    def move(**kw):
        now['t'] += timedelta(**kw)
    return move


@pytest.fixture
def started(monkeypatch, clock):
    calls = []
    monkeypatch.setattr(dq, '_source_ready', lambda source: True)
    monkeypatch.setattr('backend.resume.resume_download',
                        lambda d, force=False, count_retry=True: calls.append(d['message_id']) or True)
    monkeypatch.setattr(dq, '_run_in_background', lambda fn: fn())
    return calls


@pytest.fixture
def arrivals(monkeypatch):
    """The 'start' events a download's theme song hangs on."""
    calls = []
    monkeypatch.setattr('backend.movie_folders.download_event', lambda mid, phase: calls.append((mid, phase)))
    return calls


def add(db, name, start_at=None, **kw):
    download, ran = dq.admit('ytdlp', lambda status, position: db.add_download(
        file=name, status=status, queue_position=position, message_id=f'id-{name}',
        downloaded_from='example.com', url=f'https://x/{name}', start_at=start_at, **kw), start_at=start_at)
    return ran


def get(db, name):
    return db.get_download_by_message_id(f'id-{name}')


def names(rows):
    return [d['file'] for d in rows]


# --- the time itself ---------------------------------------------------------

def test_a_time_is_stored_as_utc_whatever_offset_it_came_with(clock):
    assert dq.parse_start_at('2026-12-28T02:00:00+01:00') == datetime(2026, 12, 28, 1, 0)
    assert dq.parse_start_at('2026-12-28T02:00:00.123Z') == datetime(2026, 12, 28, 2, 0)
    assert dq.parse_start_at(None) is None


def test_a_time_that_just_ran_out_means_now(clock):
    assert dq.parse_start_at('2026-12-27T21:59:00Z') is None


@pytest.mark.parametrize('value, reason', [
    ('2026-12-27T21:00:00Z', 'passed'),
    ('2028-01-01T00:00:00Z', 'a year'),
    ('2026-12-28T02:00:00', 'offset'),          # whose 02:00?
    ('9999-12-31T23:59:59-23:00', 'offset'),
    ('tonight', 'offset'),
    (1798423200, 'offset'),
    ({}, 'offset'),
])
def test_a_bad_time_is_refused(clock, value, reason):
    with pytest.raises(ValueError, match=reason):
        dq.parse_start_at(value)


# --- waiting for it ----------------------------------------------------------

def test_a_scheduled_download_waits_with_slots_free_and_blocks_nobody(db, started):
    dq.set_limits({'global': 1})
    assert add(db, 'later', NOW + HOUR) is False
    assert dq.pump() == 0 and started == []
    assert add(db, 'now') is True               # it isn't kept behind the scheduled one
    assert add(db, 'next') is False             # the slot is taken, not the schedule's doing
    snap = dq.snapshot()
    assert names(snap['scheduled']) == ['later'] and names(snap['waiting']) == ['next']


def test_at_its_time_it_joins_the_back_of_the_line(db, started, clock):
    dq.set_limits({'global': 1})
    add(db, 'late', NOW + 2 * HOUR)
    add(db, 'early', NOW + HOUR)
    add(db, 'running')
    add(db, 'waiting')
    clock(hours=3)                              # e.g. the server was down over both times
    assert dq.pump() == 0
    assert names(dq.snapshot()['waiting']) == ['waiting', 'early', 'late']
    assert get(db, 'early')['start_at'] is None
    for name in ('running', 'waiting', 'early'):
        db.update_download_by_message_id(f'id-{name}', status='done')
        dq.pump()
    assert started == ['id-waiting', 'id-early', 'id-late']


def test_a_time_missed_while_the_server_was_down_starts_on_the_first_tick(db, started):
    db.add_download(file='missed', status='waiting', message_id='id-missed', url='https://x/m',
                    downloaded_from='example.com', start_at=NOW - 5 * HOUR, queue_position=0)
    dq.tick()
    assert started == ['id-missed']


def test_a_full_disk_holds_it_like_any_other_once_its_time_has_come(db, started, clock, monkeypatch):
    add(db, 'later', NOW + HOUR, total_bytes=1)
    monkeypatch.setattr('backend.disk_guard._read_space', lambda path: (100 * 1024 ** 3, 1024 ** 3))
    dq.tick()
    assert dq.snapshot()['scheduled'][0]['file'] == 'later'
    clock(hours=1)
    dq.tick()
    assert started == [] and dq.snapshot()['waiting'][0]['hold']['kind'] == 'low'


def test_a_reorder_neither_starts_it_nor_costs_it_its_time(db, started):
    dq.set_limits({'global': 1})
    add(db, 'running')
    add(db, 'waiting')
    add(db, 'later', NOW + HOUR)
    bumped = []
    dq.reorder(['id-later', 'id-running', 'id-waiting'], requeue_one=lambda m: bumped.append(m))
    assert bumped == [] and started == []
    assert dq.is_scheduled(get(db, 'later'))


def test_the_watchdog_leaves_it_alone(db, started, monkeypatch):
    from backend.netwatch import NetworkWatchdog
    add(db, 'later', NOW + HOUR)
    resumed = []
    monkeypatch.setattr('backend.netwatch.resume_download', lambda d, force=False: resumed.append(d) or True)
    dog = NetworkWatchdog()
    for online in (True, False, True):
        monkeypatch.setattr(dog, '_probe', lambda online=online: online)
        dog.tick()
    dog._resume_interrupted()
    assert resumed == [] and dq.is_scheduled(get(db, 'later'))


# --- changing one's mind -----------------------------------------------------

def test_the_time_can_be_set_moved_and_taken_off(db, started, arrivals):
    dq.set_limits({'global': 1})
    add(db, 'running')
    add(db, 'first')
    add(db, 'second')
    assert dq.set_start_at('id-first', NOW + HOUR) == (True, None)
    assert names(dq.snapshot()['waiting']) == ['second']
    assert dq.set_start_at('id-first', NOW + 5 * HOUR) == (True, None)
    assert get(db, 'first')['start_at'] == '2026-12-28T03:00:00Z'
    assert dq.set_start_at('id-first', None) == (True, None)
    assert names(dq.snapshot()['waiting']) == ['second', 'first']
    assert dq.set_start_at('id-second', None) == (True, None)   # nothing to take off: keeps its place
    assert names(dq.snapshot()['waiting']) == ['second', 'first']


def test_only_a_waiting_download_can_be_scheduled(db, started):
    add(db, 'running')
    assert dq.set_start_at('id-running', NOW + HOUR) == (False, 'It is downloading, not waiting')
    assert dq.set_start_at('id-nope', NOW + HOUR) == (False, 'Download not found')


def test_start_now_goes_ahead_of_the_time_and_uses_it_up(db, started, arrivals):
    add(db, 'later', NOW + HOUR)
    assert dq.start_now('id-later') == (True, None)
    assert started == ['id-later'] and get(db, 'later')['start_at'] is None
    assert arrivals == [('id-later', 'start')]


def test_start_now_refused_by_the_disk_keeps_the_time(db, started, monkeypatch):
    add(db, 'later', NOW + HOUR)
    monkeypatch.setattr('backend.disk_guard._read_space', lambda path: (100 * 1024 ** 3, 1024 ** 3))
    ok, error = dq.start_now('id-later')
    assert not ok and 'Low disk space' in error
    assert dq.is_scheduled(get(db, 'later'))


def test_stop_all_then_resume_all_schedules_it_again(db, started):
    add(db, 'later', NOW + HOUR)
    dq.stop_all(lambda m: db.update_download_by_message_id(m, status='stopped') and None)
    assert get(db, 'later')['status'] == 'stopped'
    dq.resume_all()
    dq.pump()
    assert started == [] and names(dq.snapshot()['scheduled']) == ['later']


def test_resume_all_after_the_time_has_passed_just_queues_it(db, started, clock):
    add(db, 'later', NOW + HOUR)
    db.update_download_by_message_id('id-later', status='stopped')
    clock(hours=2)
    dq.resume_all()
    assert get(db, 'later')['start_at'] is None
    dq.pump()
    assert started == ['id-later']


def test_retrying_one_means_now(db, started, arrivals):
    add(db, 'later', NOW + HOUR)
    db.update_download_by_message_id('id-later', status='stopped')
    assert dq.admit_existing(get(db, 'later')) == 'start'
    assert get(db, 'later')['start_at'] is None and arrivals == [('id-later', 'start')]


def test_changing_the_files_of_a_stopped_pull_keeps_its_time(db, started):
    add(db, 'later', NOW + HOUR)
    db.update_download_by_message_id('id-later', status='paused')
    assert dq.admit_existing(get(db, 'later'), keep_schedule=True) == 'queued'
    assert get(db, 'later')['status'] == 'waiting' and dq.is_scheduled(get(db, 'later'))


@pytest.mark.parametrize('status', ['failed', 'done', 'downloading'])
def test_an_outcome_uses_the_time_up(db, clock, status):
    add(db, 'x', NOW + HOUR)
    assert db.update_download_by_message_id('id-x', status=status)['start_at'] is None


def test_its_theme_waits_until_its_time(db, started, arrivals, clock):
    add(db, 'later', NOW + HOUR)
    dq.pump()
    assert arrivals == []
    clock(hours=1)
    dq.pump()
    assert arrivals == [('id-later', 'start')]


def test_header_totals_count_it_apart(app, db, clock):
    add(db, 'later', NOW + HOUR, total_bytes=500)
    add(db, 'folder', NOW + 2 * HOUR)
    db.add_download(file='w', status='waiting', message_id='w', total_bytes=70)
    stats = app.get_stats()
    assert (stats['remaining_bytes'], stats['waiting_count'], stats['unsized_count']) == (70, 1, 0)
    assert (stats['scheduled_bytes'], stats['scheduled_count'], stats['scheduled_unsized']) == (500, 2, 1)
    assert stats['next_start_at'] == '2026-12-27T23:00:00Z'


# --- routes ------------------------------------------------------------------

def in_an_hour():
    return (datetime.now(timezone.utc) + HOUR).isoformat()


def test_start_at_route(app, client, auth, db):
    db.add_download(file='w', status='waiting', message_id='u-1', url='https://x/w',
                    downloaded_from='example.com', queue_position=0)

    def put(body):
        return client.put('/api/queue/start-at', json=body, headers=auth)
    res = put({'message_id': 'u-1', 'start_at': in_an_hour()})
    assert res.status_code == 200 and names(res.get_json()['scheduled']) == ['w']
    assert names(put({'message_id': 'u-1', 'start_at': None}).get_json()['waiting']) == ['w']
    assert put({'message_id': 'u-1'}).status_code == 400
    assert put({'message_id': 'u-1', 'start_at': '2001-01-01T00:00:00Z'}).status_code == 400
    assert put({'message_id': 'nope', 'start_at': None}).status_code == 400
    assert client.put('/api/queue/start-at', json={}).status_code == 401


def test_a_telegram_reply_says_until_when(app, client, auth, db, monkeypatch):
    db.add_download(file='t', status='waiting', message_id='77', queue_position=0)
    said = []

    class Telegram:
        loop = object()

        def update_status_message(self, message_id, status):
            said.append((message_id, status))
    monkeypatch.setattr(app, 'telegram_downloader', Telegram())
    monkeypatch.setattr('backend.web_app.routes.downloads.asyncio.run_coroutine_threadsafe', lambda c, loop: None)
    for value in (in_an_hour(), None):
        assert client.put('/api/queue/start-at', json={'message_id': '77', 'start_at': value},
                          headers=auth).status_code == 200
    assert said[0][0] == 77 and said[0][1].startswith('Waiting until ') and said[1] == (77, 'Waiting')


def test_url_route_schedules_without_starting(app, client, auth, db, monkeypatch, arrivals):
    from backend.ytdlp_handler import YtdlpDownloader
    dl = YtdlpDownloader({})
    monkeypatch.setattr(dl, 'emit_new_download', lambda d: None)
    monkeypatch.setattr(app, 'ytdlp_downloader', dl)
    monkeypatch.setattr(app, 'event_loop', object())
    monkeypatch.setattr('backend.ytdlp_handler.asyncio.run_coroutine_threadsafe',
                        lambda *a: pytest.fail('started a transfer'))
    body = {'url': 'https://x.com/v', 'title': 'Clip', 'ext': 'mp4', 'format_id': '137', 'resolution': '1080p'}
    res = client.post('/api/url/download', json={**body, 'start_at': in_an_hour()}, headers=auth)
    assert res.status_code == 200
    row = db.get_waiting_downloads()[0]
    assert row['start_at'] and (row['format_id'], row['format_height']) == ('137', 1080)
    assert arrivals == []
    bad = client.post('/api/url/download', json={**body, 'start_at': '2001-01-01T00:00:00Z'}, headers=auth)
    assert bad.status_code == 400 and len(db.get_all_downloads()) == 1


# --- the picked quality, hours later -----------------------------------------

def test_a_format_that_is_gone_falls_back_to_the_nearest_quality():
    yt_dlp = pytest.importorskip('yt_dlp')
    from backend.ytdlp_handler import YtdlpDownloader

    def pick(selector, formats):
        ydl = yt_dlp.YoutubeDL({'quiet': True})
        chosen = list(ydl.build_format_selector(selector)(
            {'formats': formats, 'has_merged_format': True, 'incomplete_formats': False}))
        return chosen[0]['format_id']

    def video(fid, height, acodec='none'):
        return {'format_id': fid, 'height': height, 'width': height * 2, 'vcodec': 'h264', 'acodec': acodec,
                'ext': 'mp4', 'url': 'https://x', 'protocol': 'https'}
    audio = {'format_id': 'a', 'vcodec': 'none', 'acodec': 'aac', 'ext': 'm4a', 'url': 'https://x', 'protocol': 'https'}
    selector = YtdlpDownloader.format_selector('old', 1080)
    now = [audio, video('low', 360, 'aac'), video('v720', 720), video('v1080', 1080), video('v2160', 2160)]
    assert pick(selector, now) == 'v1080+a'
    assert pick(selector, [*now, video('old', 1080)]) == 'old+a'
    assert pick(selector, [video('p480', 480, 'aac'), video('p2160', 2160, 'aac')]) == 'p480'
    assert pick(selector, [video('p2160', 2160, 'aac')]) == 'p2160'
    assert YtdlpDownloader.format_selector('137') == '137+bestaudio/best/137'


@pytest.mark.parametrize('resolution, height', [('1080p', 1080), ('best', None), (None, None), ('', None)])
def test_height_of_the_picked_quality(resolution, height):
    from backend.ytdlp_handler import YtdlpDownloader
    assert YtdlpDownloader._height_of(resolution) == height


# --- the database --------------------------------------------------------------

def test_an_older_database_gets_the_columns(tmp_path):
    url = f'sqlite:///{tmp_path}/old.db'
    DatabaseManager(url)
    engine = create_engine(url)
    with engine.begin() as conn:
        for column in ('start_at', 'format_height'):
            conn.execute(text(f'ALTER TABLE downloads DROP COLUMN {column}'))
    db = DatabaseManager(url)
    assert {'start_at', 'format_height'} <= {c['name'] for c in inspect(engine).get_columns('downloads')}
    row = db.add_download(file='x', status='waiting', start_at=NOW)
    assert row['start_at'] == '2026-12-27T22:00:00Z'
