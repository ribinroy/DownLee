"""The player's seek-bar previews: how many, made when, thrown away how.

The worker is driven by hand (`work()`) in most tests, with the ffmpeg call
replaced; one test runs the real thread and a real ffmpeg over a tiny clip.
"""
import json
import os
import shutil
import subprocess
import threading
import time

import pytest

from backend import files as fs
from backend import seek_previews as sp
from backend.config import DOWNLOAD_DIR


@pytest.fixture
def seek(tmp_path, monkeypatch):
    """An isolated cache, a 2 h video, no thread, and a recorder for grabs."""
    class Rig:
        started = 0
        duration = 7200.0
        fail = False
        cache = tmp_path / 'thumbs' / '.seek'
        real_ensure = staticmethod(sp._ensure_worker)

    rig = Rig()
    rig.grabs, rig.probes = [], []

    def grab(path, at, out):
        rig.grabs.append(at)
        if rig.fail:
            return False
        out.write_bytes(b'jpeg')
        return True

    def probe(path):
        rig.probes.append(str(path))
        return rig.duration

    def ensure():
        rig.started += 1

    monkeypatch.setattr(sp, 'CACHE_DIR', rig.cache)
    monkeypatch.setattr(sp, '_grab', grab)
    monkeypatch.setattr(sp, '_ensure_worker', ensure)
    monkeypatch.setattr(fs, '_video_duration', probe)
    monkeypatch.setattr(fs, 'SETTLING_SECONDS', 0)
    for state in (sp._sessions, sp._failed, sp._active):
        state.clear()
    yield rig
    for state in (sp._sessions, sp._failed, sp._active):
        state.clear()


@pytest.fixture
def video(tmp_path):
    f = tmp_path / 'film.mkv'
    f.write_bytes(os.urandom(2000))
    return f


def work(steps=1000):
    """Run the worker's loop on this thread until there is nothing to do."""
    done = 0
    while done < steps:
        job = sp._next_session()
        if job is None:
            break
        sp._step(*job)
        done += 1
    return done


# --- how many, and where -----------------------------------------------------------

@pytest.mark.parametrize('duration, interval, count', [
    (4, 10, 1),              # a very short clip: one picture
    (25, 10, 3),             # the floor keeps tiny clips from near-identical frames
    (100, 10, 10),
    (600, 60, 10),           # 10 min: spaced tighter to get ten
    (2999, 299.9, 10),
    (3000, 300, 10),         # 50 min: where the normal spacing takes over
    (3001, 300, 11),
    (7200, 300, 24),         # 2 h
])
def test_the_spacing_follows_the_length(duration, interval, count):
    assert sp.preview_interval(duration) == pytest.approx(interval)
    times = sp.frame_times(duration)
    assert len(times) == count
    assert all(0 < t < duration for t in times) and times == sorted(times)
    # Nowhere in the video is further than half an interval from a picture
    edges = [0, *((a + b) / 2 for a, b in zip(times, times[1:])), duration]
    assert max(min(abs(e - t) for t in times) for e in edges) <= interval / 2 + 1e-6


@pytest.mark.parametrize('duration', [None, 0, -3, float('nan'), float('inf')])
def test_an_unknown_length_has_no_pictures(duration):
    assert sp.preview_interval(duration) is None
    assert sp.frame_times(duration) == []


def test_no_length_rounds_up_to_an_eleventh_sliver():
    assert {len(sp.frame_times(d / 7)) for d in range(100 * 7, 3000 * 7, 13)} == {10}
    # Containers rarely end on the dot
    assert len(sp.frame_times(3900.008)) == 13
    assert len(sp.frame_times(3910)) == 14


# --- making them ----------------------------------------------------------------------

def test_the_first_poll_asks_and_later_ones_see_frames_as_they_are_done(seek, video):
    first = sp.status(video, at=1000)
    assert first['state'] == 'working' and first['frames'] == [] and first['duration'] is None
    assert seek.started == 1 and seek.probes == []      # the request itself never waits on ffprobe

    work(1)
    assert seek.probes == [str(video)] and seek.grabs == []
    work(2)
    mid = sp.status(video, at=1000)
    assert mid['state'] == 'working'
    assert (mid['duration'], mid['interval']) == (7200.0, 300)
    assert mid['frames'] == [{'n': 2, 'at': 750.0}, {'n': 3, 'at': 1050.0}]

    work()
    end = sp.status(video)
    assert end['state'] == 'done' and [f['n'] for f in end['frames']] == list(range(24))
    assert len(seek.grabs) == 24 and sp._sessions == {}


def test_the_frame_nearest_the_playback_position_goes_first_and_follows_a_seek(seek, video):
    sp.status(video, at=3500)
    work(3)
    assert seek.grabs == [3450.0, 3750.0]
    sp.status(video, at=0)
    work(2)
    assert seek.grabs[2:] == [150.0, 450.0]


def test_a_finished_cache_costs_nothing_to_open_again_even_after_a_rename(seek, video):
    sp.status(video)
    work()
    seek.grabs.clear()
    seek.probes.clear()
    moved = video.rename(video.with_name('renamed.mkv'))
    started = seek.started
    assert sp.status(moved)['state'] == 'done'
    assert work() == 0 and seek.started == started and seek.probes == []


def test_the_work_stops_when_the_player_goes_away(seek, video):
    sp.status(video)
    work(3)
    sp._sessions[next(iter(sp._sessions))]['seen'] -= sp.PRESENCE_SECONDS + 1
    assert work() == 0
    assert len(seek.grabs) == 2 and sp._sessions == {}
    assert len(sp.status(video)['frames']) == 2        # what was made is kept, and it resumes
    work()
    assert len(seek.grabs) == 24


def test_two_viewers_of_one_file_share_the_work_and_two_files_take_turns(seek, video, tmp_path):
    copy = tmp_path / 'copy.mkv'
    shutil.copy(video, copy)
    sp.status(video)
    sp.status(copy)
    assert len(sp._sessions) == 1                       # same content, same pictures
    other = tmp_path / 'other.mkv'
    other.write_bytes(os.urandom(500))
    sp.status(other)
    first, second = sp._next_session()[0], sp._next_session()[0]
    assert first != second


def test_an_unknown_duration_gives_up_and_is_not_probed_on_every_poll(seek, video):
    seek.duration = None
    assert sp.status(video)['state'] == 'working'
    work()
    assert sp.status(video) == {'state': 'none', 'version': None, 'duration': None, 'interval': None, 'frames': []}
    assert work() == 0 and len(seek.probes) == 1
    # Worth another try later
    for k in sp._failed:
        sp._failed[k] -= sp.FAIL_RETRY_AFTER + 1
    assert sp.status(video)['state'] == 'working'


def test_a_bad_frame_is_skipped_but_three_in_a_row_end_it(seek, video):
    sp.status(video)
    work(1)
    seek.fail = True
    work(1)
    seek.fail = False
    work()
    end = sp.status(video)
    assert end['state'] == 'done' and len(end['frames']) == 23
    assert list(seek.cache.glob('*.tmp')) == []

    sp.clear()
    sp._failed.clear()
    seek.grabs.clear()
    seek.fail = True
    sp.status(video)
    work()
    assert len(seek.grabs) == 3
    assert sp.status(video)['state'] == 'done' and sp.status(video)['frames'] == []


def test_a_file_still_being_written_waits_and_an_unreadable_one_has_none(seek, video, monkeypatch, tmp_path):
    monkeypatch.setattr(fs, 'SETTLING_SECONDS', 60)
    assert sp.status(video)['state'] == 'waiting'
    assert sp._sessions == {}
    monkeypatch.setattr(fs, 'SETTLING_SECONDS', 0)
    assert sp.status(tmp_path / 'gone.mkv')['state'] == 'none'

    def refuse(*_a):
        raise PermissionError('no')
    monkeypatch.setattr(fs, '_thumb_key', refuse)
    assert sp.status(video)['state'] == 'none'
    assert sp.frame_file(video, 0) is None


def test_the_thread_survives_a_step_that_raises_and_ends_when_idle(seek, video, monkeypatch):
    monkeypatch.setattr(sp, '_ensure_worker', seek.real_ensure)

    def boom(*_a):
        raise RuntimeError('odd file')
    monkeypatch.setattr(sp, '_step', boom)
    sp.status(video)
    deadline = time.time() + 5
    while sp._worker is not None and time.time() < deadline:
        time.sleep(0.01)
    assert sp._worker is None
    assert sp.status(video)['state'] == 'none'


# --- cleanup ------------------------------------------------------------------------------

def test_clear_removes_every_preview_and_nothing_else(seek, video):
    neighbour = seek.cache.parent / '.explorer' / 'x.jpg'
    neighbour.parent.mkdir(parents=True)
    neighbour.write_bytes(b'keep')
    assert sp.clear() == {'deleted': 0, 'freed': 0}      # no cache yet
    sp.status(video)
    work()
    (seek.cache / 'dead.3.tmp').write_bytes(b'left by a killed ffmpeg')
    assert sp.clear() == {'deleted': 24, 'freed': 24 * 4}
    assert list(seek.cache.iterdir()) == []
    assert neighbour.exists()
    # The next open makes them again
    assert sp.status(video)['state'] == 'working'
    work()
    assert len(sp.status(video)['frames']) == 24


def test_clear_does_not_break_the_frame_being_made(seek, video, monkeypatch):
    def grab(path, at, out):
        out.write_bytes(b'half')
        assert sp.clear()['deleted'] == 0
        assert out.exists()
        out.write_bytes(b'whole')
        return True
    monkeypatch.setattr(sp, '_grab', grab)
    sp.status(video)
    work(2)
    assert sp.frame_file(video, 0).read_bytes() == b'whole'
    # Its folder went with the cleanup, length included: that is read again
    assert sp.status(video)['state'] == 'working'


def test_the_sync_job_empties_them_reports_it_and_makes_none(seek, video, db):
    from backend import jobs
    sp.status(video)
    work()
    stats = jobs.run_sync_thumbnails()
    assert (stats['seek_previews_deleted'], stats['seek_previews_freed']) == (24, 96)
    assert jobs.run_sync_thumbnails()['seek_previews_deleted'] == 0
    assert len(seek.grabs) == 24


# --- routes ---------------------------------------------------------------------------------

@pytest.fixture
def media(client, auth):
    return client.get('/api/auth/media-token', headers=auth).get_json()['media_token']


def test_the_explorer_routes(client, auth, media, seek, video, tmp_path):
    url = '/api/files/seek-previews'
    assert client.post(url, json={'path': str(video)}).status_code == 401
    body = client.post(url, headers=auth, json={'path': str(video), 'at': 3500}).get_json()
    assert body['state'] == 'working'
    work(2)
    body = client.post(url, headers=auth, json={'path': str(video), 'at': 'nonsense'}).get_json()
    assert body['frames'] == [{'n': 11, 'at': 3450.0}] and body['interval'] == 300

    img = '/api/files/seek-preview'
    res = client.get(img, query_string={'path': str(video), 'n': 11, 'token': media})
    assert res.status_code == 200 and res.mimetype == 'image/jpeg' and res.data == b'jpeg'
    assert client.get(img, query_string={'path': str(video), 'n': 11}).status_code == 401
    for n in ('0', 'x', '../11', ''):
        assert client.get(img, query_string={'path': str(video), 'n': n, 'token': media}).status_code == 404
    assert client.get(img, query_string={'path': str(video), 'token': media}).status_code == 404
    assert client.get(img, query_string={'path': 'relative', 'n': 1, 'token': media}).status_code == 400

    # Paths are held to the same rules as the stream and thumb routes
    (tmp_path / 'a.txt').write_text('x')
    for path, code in (('vps:/home/x.mkv', 400), ('relative.mkv', 400), (str(tmp_path), 400),
                       (str(tmp_path / 'a.txt'), 400), (str(tmp_path / 'nope.mkv'), 404)):
        res = client.post(url, headers=auth, json={'path': path})
        assert res.status_code == code and res.get_json()['error']


def test_the_download_routes(client, db, auth, media, seek):
    (DOWNLOAD_DIR / 'Videos').mkdir(exist_ok=True)
    f = DOWNLOAD_DIR / 'Videos' / 'seek-clip.mkv'
    f.write_bytes(os.urandom(300))
    row = db.add_download(file='seek-clip.mkv', status='done', message_id='sk-1')
    running = db.add_download(file='seek-clip.mkv', status='downloading', message_id='sk-2')
    url = f"/api/video/seek-previews/{row['id']}"
    assert client.post(url).status_code == 401
    assert client.post(url, headers=auth, json={'at': 0}).get_json()['state'] == 'working'
    work(2)
    img = client.get(f"/api/video/seek-preview/{row['id']}?n=0&token={media}")
    assert img.status_code == 200 and img.data == b'jpeg'
    assert client.get(f"/api/video/seek-preview/{row['id']}?n=0").status_code == 401
    for bad in (running['id'], 99999):
        assert client.post(f'/api/video/seek-previews/{bad}', headers=auth).status_code == 404
        assert client.get(f'/api/video/seek-preview/{bad}?n=0&token={media}').status_code == 404


def test_listing_or_checking_a_video_makes_nothing(client, db, auth, seek):
    (DOWNLOAD_DIR / 'seek-idle.mkv').write_bytes(b'x' * 50)
    row = db.add_download(file='seek-idle.mkv', status='done', message_id='sk-3')
    client.get('/api/downloads', headers=auth)
    client.get(f"/api/video/check/{row['id']}", headers=auth)
    client.post('/api/files/list', headers=auth, json={'path': str(DOWNLOAD_DIR)})
    assert seek.started == 0 and sp._sessions == {} and not seek.cache.exists()


# --- the real thing ---------------------------------------------------------------------------

@pytest.mark.skipif(not (shutil.which('ffmpeg') and shutil.which('ffprobe')), reason='needs ffmpeg')
def test_a_real_clip_through_the_real_thread(tmp_path, monkeypatch):
    clip = tmp_path / 'clip_180_sbs.mp4'
    subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'lavfi', '-i',
                    'testsrc=size=1280x640:rate=5:duration=25', '-pix_fmt', 'yuv420p', str(clip)], check=True)
    monkeypatch.setattr(sp, 'CACHE_DIR', tmp_path / '.seek')
    monkeypatch.setattr(fs, 'SETTLING_SECONDS', 0)
    deadline = time.time() + 60
    while (s := sp.status(clip))['state'] != 'done' and time.time() < deadline:
        time.sleep(0.05)
    assert [f['at'] for f in s['frames']] == [5.0, 15.0, 22.5]
    assert json.loads((tmp_path / '.seek' / sp._key(clip) / 'meta.json').read_text())['duration'] == 25.0
    Image = pytest.importorskip('PIL.Image')
    with Image.open(sp.frame_file(clip, 2)) as im:
        assert im.size == (640, 320)                     # the whole frame, both eyes
    for t in threading.enumerate():
        if t.name == 'seek-previews':
            t.join(timeout=5)
    assert sp._worker is None
