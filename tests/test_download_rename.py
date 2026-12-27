"""Renaming a download (backend/download_rename.py): from the downloads list
and from the file explorer. Everything on disk is under tmp_path; the point of
each test is that the row still leads to the file afterwards."""
import json
import os
import shutil
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

import backend.files as fs
from backend import download_rename as dr
from backend import movie_folders as mf
from backend.config import DOWNLOAD_DIR, SCREENSHOTS_DIR
from backend.rename import find_current_path
from tests.conftest import FakeSFTP

FREE = fs.FsError


@pytest.fixture
def lib(db, tmp_path):
    """The destination folder of the 'telegram' source."""
    folder = tmp_path / 'Films'
    folder.mkdir()
    db.add_download_type_map('telegram', folder=str(folder))
    return folder


@pytest.fixture
def events(monkeypatch):
    seen = []
    from backend.web_app import base
    monkeypatch.setattr(base, 'socketio', type('S', (), {'emit': lambda self, e, d: seen.append((e, d))})())
    return seen


def put(path, data=b'x' * 100):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def done(db, name, **over):
    fields = {'status': 'done', 'progress': 100, 'downloaded_from': 'telegram', **over}
    return db.add_download(file=name, **fields)


def movie(db, lib, name='ABC', ext='.mp4', **over):
    put(lib / name / f'{name}{ext}', b'0123456789')
    return done(db, f'{name}{ext}', subfolder=name, **over)


def row(db, d):
    return db.get_download_by_id(d['id'])


def where(db, d):
    return find_current_path(row(db, d))


def refused(status, fn, *args):
    with pytest.raises(FREE) as e:
        fn(*args)
    assert e.value.status == status, e.value.message
    return e.value.message


# --- from the list: a plain file --------------------------------------------

def test_a_flat_file_is_renamed_with_its_sidecars(db, lib, events):
    put(lib / 'ABC.mp4')
    for n in ('ABC.srt', 'ABC.en.srt', 'ABC en.srt', 'ABC.nfo', 'ABC-poster.jpg'):
        put(lib / n)
    d = done(db, 'ABC.mp4')
    out = dr.rename_download(d['id'], 'The Film')
    assert out['renamed'] and out['sidecars'] == 5 and out['folder'] is None
    assert sorted(os.listdir(lib)) == ['The Film en.srt', 'The Film-poster.jpg', 'The Film.en.srt',
                                       'The Film.mp4', 'The Film.nfo', 'The Film.srt']
    assert where(db, d) == lib / 'The Film.mp4'
    assert events == [('download:renamed', {
        'id': d['id'], 'message_id': d['message_id'], 'file': 'The Film.mp4', 'subfolder': None,
        'file_deleted': False, 'theme': None})]


def test_neighbours_keep_their_files(db, lib):
    for n in ('ABC.mp4', 'ABC-2.mkv', 'ABC-2.srt', 'ABC.zip', 'ABCD.srt', 'ABC.f137.mp4.part'):
        put(lib / n)
    d = done(db, 'ABC.mp4')
    dr.rename_download(d['id'], 'New')
    assert sorted(os.listdir(lib)) == ['ABC-2.mkv', 'ABC-2.srt', 'ABC.f137.mp4.part', 'ABC.zip',
                                       'ABCD.srt', 'New.mp4']


def test_two_videos_with_one_stem_share_their_sidecars(db, lib):
    for n in ('ABC.mp4', 'ABC.mkv', 'ABC.srt'):
        put(lib / n)
    dr.rename_download(done(db, 'ABC.mp4')['id'], 'New')
    assert sorted(os.listdir(lib)) == ['ABC.mkv', 'ABC.srt', 'New.mp4']


def test_a_sidecar_that_is_a_download_itself_keeps_its_record(db, lib):
    put(lib / 'ABC.mp4')
    put(lib / 'ABC.srt')
    d, s = done(db, 'ABC.mp4'), done(db, 'ABC.srt')
    dr.rename_download(d['id'], 'New')
    assert where(db, s) == lib / 'New.srt'


def test_the_extension_is_kept(db, lib):
    put(lib / 'ABC.mp4')
    d = done(db, 'ABC.mp4')
    dr.rename_download(d['id'], 'New.mp4')         # typed with it
    assert row(db, d)['file'] == 'New.mp4'
    dr.rename_download(d['id'], 'Vol. 2 v1.5')
    assert row(db, d)['file'] == 'Vol. 2 v1.5.mp4'
    put(lib / 'Linux.torrent')
    t = done(db, 'Linux.torrent')
    dr.rename_download(t['id'], 'Other')
    assert row(db, t)['file'] == 'Other.torrent'


def test_the_same_name_does_nothing(db, lib, events):
    put(lib / 'ABC.mp4')
    d = done(db, 'ABC.mp4')
    assert dr.rename_download(d['id'], ' ABC ')['renamed'] is False
    assert events == []


@pytest.mark.parametrize('name', [None, 5, '', '   ', '.', '..', '...', 'a/b', '../x', 'a\\b', 'a\x00b',
                                  'a\nb', '.mp4', '???', 'x' * 252, 'é' * 126])
def test_unsafe_names_are_refused(db, lib, name):
    put(lib / 'ABC.mp4')
    d = done(db, 'ABC.mp4')
    refused(400, dr.rename_download, d['id'], name)
    assert os.listdir(lib) == ['ABC.mp4'] and row(db, d)['file'] == 'ABC.mp4'


def test_a_sidecar_name_can_be_the_one_that_is_too_long(db, lib):
    put(lib / 'ABC.mp4')
    put(lib / 'ABC.forced.en.srt')
    assert 'ABC.forced.en.srt' in refused(400, dr.rename_download, done(db, 'ABC.mp4')['id'], 'x' * 245)
    assert (lib / 'ABC.mp4').exists()


def test_characters_a_windows_share_refuses_are_dropped(db, lib):
    put(lib / 'ABC.mp4')
    d = done(db, 'ABC.mp4')
    dr.rename_download(d['id'], 'Movie: Part 2?')
    assert where(db, d) == lib / 'Movie Part 2.mp4'


# --- refusals ---------------------------------------------------------------

@pytest.mark.parametrize('status', ['downloading', 'waiting', 'paused', 'stopped', 'failed', 'held'])
def test_only_a_finished_download_is_renamed(db, lib, status):
    put(lib / 'ABC.mp4')
    d = done(db, 'ABC.mp4', status=status)
    assert refused(409, dr.rename_download, d['id'], 'New')
    assert os.listdir(lib) == ['ABC.mp4']


def test_missing_deleted_and_unknown_downloads(db, lib):
    d = done(db, 'ABC.mp4')
    assert 'no longer on disk' in refused(404, dr.rename_download, d['id'], 'New')
    put(lib / 'ABC.mp4')
    db.delete_download_by_id(d['id'])
    refused(404, dr.rename_download, d['id'], 'New')
    refused(404, dr.rename_download, 9999, 'New')


def test_read_only_mode_and_protected_folders(db, lib, monkeypatch):
    put(lib / 'ABC.mp4')
    d = done(db, 'ABC.mp4')
    monkeypatch.setattr(fs, 'EXPLORER_READONLY', True)
    assert 'read-only' in refused(403, dr.rename_download, d['id'], 'New')
    monkeypatch.setattr(fs, 'EXPLORER_READONLY', False)
    monkeypatch.setattr(fs, 'PROTECTED_ROOTS', (str(lib),))
    refused(403, dr.rename_download, d['id'], 'New')
    assert os.listdir(lib) == ['ABC.mp4']


def test_nothing_is_overwritten(db, lib):
    put(lib / 'ABC.mp4', b'mine')
    put(lib / 'New.mp4', b'theirs')
    d = done(db, 'ABC.mp4')
    refused(409, dr.rename_download, d['id'], 'New')
    os.remove(lib / 'New.mp4')
    os.symlink('/nowhere', lib / 'New.mp4')         # a dangling link is something too
    refused(409, dr.rename_download, d['id'], 'New')
    os.remove(lib / 'New.mp4')
    put(lib / 'ABC.srt')
    put(lib / 'New.srt', b'theirs')
    assert 'New.srt' in refused(409, dr.rename_download, d['id'], 'New')
    assert (lib / 'ABC.mp4').read_bytes() == b'mine' and (lib / 'New.srt').read_bytes() == b'theirs'


def test_a_name_an_unfinished_download_writes_to_is_refused(db, lib):
    put(lib / 'ABC.mp4')
    done(db, 'New.mp4', status='stopped')
    assert 'another download' in refused(409, dr.rename_download, done(db, 'ABC.mp4')['id'], 'New')


def test_case_only_renames(db, lib, monkeypatch):
    put(lib / 'abc.mp4', b'mine')
    d = done(db, 'abc.mp4')
    dr.rename_download(d['id'], 'ABC')
    assert os.listdir(lib) == ['ABC.mp4'] and where(db, d) == lib / 'ABC.mp4'
    # A different file under the other case - even a hard link to this one
    os.link(lib / 'ABC.mp4', lib / 'abc.mp4')
    refused(409, dr.rename_download, d['id'], 'abc')
    os.remove(lib / 'abc.mp4')

    # A case-insensitive disk: the new name "exists", but it is the same file
    real_lexists = os.path.lexists

    def lexists(p):
        p = Path(p)
        return real_lexists(p) or (p.parent.is_dir() and p.name.lower() in
                                   [n.lower() for n in os.listdir(p.parent)])
    monkeypatch.setattr(os.path, 'lexists', lexists)
    monkeypatch.setattr(os.path, 'samefile', lambda a, b: str(a).lower() == str(b).lower())
    dr.rename_download(d['id'], 'aBc')
    assert os.listdir(lib) == ['aBc.mp4'] and (lib / 'aBc.mp4').read_bytes() == b'mine'


# --- several records, several places ----------------------------------------

def test_every_record_of_the_file_follows_and_same_names_elsewhere_do_not(db, lib, tmp_path):
    other = tmp_path / 'YT'
    db.add_download_type_map('youtube.com', folder=str(other))
    put(lib / 'ABC.mp4')
    put(other / 'ABC.mp4')
    a, b = done(db, 'ABC.mp4'), done(db, 'ABC.mp4')
    yt = done(db, 'ABC.mp4', downloaded_from='youtube.com', url='https://y/1')
    old_try = done(db, 'ABC.mp4', status='failed')           # fetched again since
    dr.rename_download(a['id'], 'New')
    assert where(db, a) == where(db, b) == lib / 'New.mp4'
    assert where(db, yt) == other / 'ABC.mp4'
    assert row(db, old_try)['file'] == 'ABC.mp4'


def test_a_file_found_by_fallback_stays_found(db, lib):
    """It sits in the default folder; the source's folder, looked in first,
    has a file of the new name."""
    put(lib / 'New.mp4', b'theirs')
    put(DOWNLOAD_DIR / 'Videos' / 'fallback-1.mp4', b'mine')
    d = done(db, 'fallback-1.mp4')
    try:
        dr.rename_download(d['id'], 'New')
        assert where(db, d).read_bytes() == b'mine'
        assert row(db, d)['dest_base'] == str(DOWNLOAD_DIR / 'Videos')
    finally:
        (DOWNLOAD_DIR / 'Videos' / 'New.mp4').unlink(missing_ok=True)


# --- movie folders ----------------------------------------------------------

def test_a_movie_folder_goes_along(db, lib, events, movie_worker):
    d = movie(db, lib)
    for n in ('ABC.en.srt', 'ABC.nfo', 'ABC-poster.jpg', 'ABC.pdf', 'theme.mp3', 'fanart.jpg'):
        put(lib / 'ABC' / n)
    theme = db.add_theme_download(lib / 'ABC', download_id=d['id'], status='done', video_url='u')
    other = db.add_theme_download(lib / 'ABCD', status='done')
    mf._failed[str(lib / 'ABC')] = 1.0
    mf.request_theme(lib / 'ABC', force=True)

    info = dr.describe(d['id'])
    assert info == {'name': 'ABC', 'ext': '.mp4', 'is_dir': False, 'path': str(lib / 'ABC' / 'ABC.mp4'),
                    'folder': 'ABC', 'sidecars': ['ABC-poster.jpg', 'ABC.en.srt', 'ABC.nfo', 'ABC.pdf']}
    out = dr.rename_download(d['id'], 'New Film (2024)')
    assert out['folder'] == 'New Film (2024)'
    assert os.listdir(lib) == ['New Film (2024)']
    folder = lib / 'New Film (2024)'
    assert sorted(os.listdir(folder)) == [
        'New Film (2024)-poster.jpg', 'New Film (2024).en.srt', 'New Film (2024).mp4',
        'New Film (2024).nfo', 'New Film (2024).pdf', 'fanart.jpg', 'theme.mp3']
    after = row(db, d)
    assert after['subfolder'] == 'New Film (2024)' and after['dest_base'] is None
    assert where(db, d) == folder / 'New Film (2024).mp4'
    dirs = {t['id']: t['movie_dir'] for t in db.get_theme_downloads()['items']}
    assert dirs == {theme['id']: str(folder), other['id']: str(lib / 'ABCD')}
    # The badge plays <movie_dir>/theme.mp3, so the event carries the theme
    assert events[0][1]['theme']['movie_dir'] == str(folder)
    assert mf.theme_target(after)[0] == folder and mf.download_for_dir(folder) == d['id']
    # What the worker had waiting or remembered moved too: the old folder
    # must not come back
    assert list(mf._failed) == [str(folder)]
    assert ('theme', str(folder)) in movie_worker.keys() and ('theme', str(lib / 'ABC')) not in movie_worker.keys()


@pytest.mark.parametrize('extra', ['Other.mkv', 'Extras/trailer.mp4'])
def test_a_folder_with_another_video_is_left_alone(db, lib, extra):
    d = movie(db, lib)
    put(lib / 'ABC' / 'ABC.srt')
    put(lib / 'ABC' / extra)
    assert dr.rename_download(d['id'], 'New')['folder'] is None
    assert row(db, d)['subfolder'] == 'ABC'
    assert where(db, d) == lib / 'ABC' / 'New.mp4' and (lib / 'ABC' / 'New.srt').exists()


def test_a_folder_with_another_downloads_file_is_left_alone(db, lib):
    d = movie(db, lib)
    put(lib / 'ABC' / 'Soundtrack.flac')
    s = done(db, 'Soundtrack.flac', dest_base=str(lib / 'ABC'))
    dr.rename_download(d['id'], 'New')
    assert where(db, d) == lib / 'ABC' / 'New.mp4' and where(db, s) == lib / 'ABC' / 'Soundtrack.flac'


def test_a_movie_folder_name_already_there_is_refused(db, lib):
    d = movie(db, lib)
    (lib / 'New').mkdir()
    assert '"New"' in refused(409, dr.rename_download, d['id'], 'New')
    assert where(db, d) == lib / 'ABC' / 'ABC.mp4'


# --- the worker ---------------------------------------------------------------

@pytest.fixture
def worker(monkeypatch):
    w = mf._Worker(workers=1)
    monkeypatch.setattr(mf, '_worker', w)
    monkeypatch.setattr(mf, 'HOLD_WAIT', 0.3)
    return w


def test_a_rename_waits_for_a_theme_fetch_in_its_folder_then_gives_up(db, lib, worker):
    d = movie(db, lib)
    go, started = threading.Event(), threading.Event()

    def job():
        started.set()
        go.wait(5)
    worker.submit(('theme', str(lib / 'ABC')), job)
    assert started.wait(5)
    try:
        assert 'try again' in refused(409, dr.rename_download, d['id'], 'New')
    finally:
        go.set()
    assert where(db, d) == lib / 'ABC' / 'ABC.mp4'
    mf.HOLD_WAIT = 5
    dr.rename_download(d['id'], 'New')
    assert where(db, d) == lib / 'New' / 'New.mp4'


def test_a_job_submitted_during_a_rename_starts_after_it(worker, tmp_path):
    ran = threading.Event()
    with worker.hold([str(tmp_path)]):
        worker.submit(('theme', str(tmp_path / 'A')), ran.set)
        assert not ran.wait(0.2)
        waiting = worker.take_themes(str(tmp_path))
        assert [e['target'] for e in waiting] == [str(tmp_path / 'A')]
        worker.submit(('organize', str(tmp_path)), ran.set)
        assert not ran.wait(0.2)
    assert ran.wait(5)


def test_a_rename_waits_for_the_daily_jobs_organising(db, lib, monkeypatch):
    monkeypatch.setattr(mf, 'HOLD_WAIT', 0.2)
    d = movie(db, lib)
    inside, go = threading.Event(), threading.Event()

    def organising():
        with mf._folder_lock:
            inside.set()
            go.wait(5)
    t = threading.Thread(target=organising)
    t.start()
    inside.wait(5)
    try:
        assert 'organised' in refused(409, dr.rename_download, d['id'], 'New')
    finally:
        go.set()
        t.join()


# --- rollback -----------------------------------------------------------------

def tree(folder):
    return sorted(str(p.relative_to(folder)) for p in folder.rglob('*'))


def test_a_failed_disk_step_undoes_the_ones_before(db, lib, monkeypatch, events):
    d = movie(db, lib)
    put(lib / 'ABC' / 'ABC.srt')
    before = tree(lib)
    real = os.rename

    def rename(src, dst):
        if Path(dst) == lib / 'New':
            raise PermissionError(13, 'Permission denied')
        return real(src, dst)
    monkeypatch.setattr(os, 'rename', rename)
    assert refused(403, dr.rename_download, d['id'], 'New') == 'Permission denied'
    assert tree(lib) == before and row(db, d)['file'] == 'ABC.mp4' and events == []


@pytest.mark.parametrize('how', ['list', 'explorer'])
def test_a_failed_record_update_undoes_the_rename(db, lib, monkeypatch, events, how):
    d = movie(db, lib)
    put(lib / 'ABC' / 'ABC.srt')
    before = tree(lib)

    def broken(*_a):
        raise RuntimeError('database is gone')
    monkeypatch.setattr(db, 'apply_rename', broken)
    fn, args = ((dr.rename_download, (d['id'], 'New')) if how == 'list'
                else (dr.rename_path, (str(lib / 'ABC'), 'New')))
    assert 'nothing was renamed' in refused(500, fn, *args)
    assert tree(lib) == before and where(db, d) == lib / 'ABC' / 'ABC.mp4' and events == []


def test_an_undo_that_fails_is_said_plainly(db, lib, monkeypatch):
    put(lib / 'ABC.mp4')
    d = done(db, 'ABC.mp4')

    def broken(*_a):
        put(lib / 'ABC.mp4', b'someone else')       # took the old name meanwhile
        raise RuntimeError('gone')
    monkeypatch.setattr(db, 'apply_rename', broken)
    assert str(lib / 'New.mp4') in refused(500, dr.rename_download, d['id'], 'New')
    assert (lib / 'ABC.mp4').read_bytes() == b'someone else'


def test_the_record_update_is_all_or_nothing(db, lib):
    d = done(db, 'ABC.mp4')
    with pytest.raises(Exception):
        db.apply_rename({d['id']: {'file': 'New.mp4'}, 9999: {'file': 'x'}}, [])
    assert row(db, d)['file'] == 'ABC.mp4'


# --- VR projection -------------------------------------------------------------

def test_a_projection_guessed_from_the_name_is_kept(db, lib):
    from backend.vr import projection_for
    put(lib / 'Trip_180_LR.mp4')
    d = done(db, 'Trip_180_LR.mp4')
    assert dr.rename_download(d['id'], 'Trip')['note'] is None
    assert row(db, d)['vr_projection'] == '180-sbs' and projection_for(row(db, d))[0] == '180-sbs'
    # Tags in the new name are the user's correction, and a pick is a pick
    put(lib / 'B_180_LR.mp4')
    b = done(db, 'B_180_LR.mp4')
    dr.rename_download(b['id'], 'B_360_TB')
    assert row(db, b)['vr_projection'] is None
    put(lib / 'C_MKX200.mp4')
    c = done(db, 'C_MKX200.mp4')
    assert 'MKX200' in dr.rename_download(c['id'], 'C')['note']
    assert row(db, c)['vr_projection'].startswith('fisheye-')


# --- VPS pulls -----------------------------------------------------------------

REMOTE = '/home6/tester/downloads'
TREE = {REMOTE: {'Show': None, 'one.mkv': 10}, f'{REMOTE}/Show': {'ep01.mkv': 10, 'ep02.mkv': 10}}


@pytest.fixture
def vps(monkeypatch):
    from backend.vps_handler import VpsDownloader
    sftp = FakeSFTP(TREE)

    @contextmanager
    def session(timeout=15):
        yield object(), sftp
    monkeypatch.setattr('backend.web_app.vps.vps_session', session)
    return VpsDownloader(download_tasks={})


@pytest.fixture
def show(db, tmp_path):
    base = tmp_path / 'tv'
    for n in ('ep01.mkv', 'ep02.mkv'):
        put(base / 'Show' / n, b'x' * 10)
    d = done(db, 'Show', downloaded_from='vps', url=f'{REMOTE}/Show', dest_base=str(base))
    return db.update_download_by_id(d['id'], file_count=2)


def test_a_folder_pull_renames_its_top_folder(db, show, vps, tmp_path):
    base = tmp_path / 'tv'
    single = done(db, 'ep02.mkv', downloaded_from='vps', url=f'{REMOTE}/Show/ep02.mkv',
                  dest_base=str(base / 'Show'))
    assert dr.describe(show['id'])['is_dir'] is True
    dr.rename_download(show['id'], 'My.Show.S01.x264')          # no extension to keep
    assert where(db, show) == base / 'My.Show.S01.x264'
    assert where(db, single) == base / 'My.Show.S01.x264' / 'ep02.mkv'
    # The per-file view finds every file where it is now
    listing = vps.file_listing(row(db, show))
    assert {f['path']: f['state'] for f in listing['files']} == {'ep01.mkv': 'done', 'ep02.mkv': 'done'}
    # ...and it still counts as pulled
    assert row(db, show)['url'] == f'{REMOTE}/Show' and db.vps_download_exists(f'{REMOTE}/Show')
    assert vps.start_download(f'{REMOTE}/Show') == {'error': 'This item is already downloaded'}


def torrent(name, files):
    return {'name': name, 'download_dir': REMOTE, 'content_path': f'{REMOTE}/{name}',
            'percent_done': 100, 'total_size': sum(files), 'status': 'completed'}


def test_a_renamed_pull_is_not_offered_or_pulled_again(db, show, vps):
    from backend.web_app.torrent_pull import annotate_downlee_transfers, match_transfer, vps_transfer_index
    dr.rename_download(show['id'], 'Renamed')
    t = torrent('Show', [10, 10])
    assert annotate_downlee_transfers([dict(t)], 'qbittorrent')[0]['downlee']['id'] == show['id']
    assert match_transfer(t, vps_transfer_index(include_deleted=True))['id'] == show['id']


def test_files_pulled_one_by_one_count_after_a_rename(db, vps, tmp_path):
    """A renamed single file, then its folder renamed in the explorer: a
    whole-torrent pull must not fetch either again."""
    from backend.web_app.torrent_pull import fully_on_disk
    folder = DOWNLOAD_DIR / 'VPS' / 'Show'
    ids = []
    for n in ('ep01.mkv', 'ep02.mkv'):
        put(folder / n, b'x' * 10)
        ids.append(done(db, n, downloaded_from='vps', url=f'{REMOTE}/Show/{n}', dest_base=str(folder)))
    moved = folder.with_name('Show renamed')
    try:
        dr.rename_download(ids[0]['id'], 'Pilot')
        whole = {'message_id': 'none', 'url': f'{REMOTE}/Show', 'downloaded_from': 'vps'}
        assert {f['path']: f['state'] for f in vps.file_listing(whole)['files']} == {
            'Pilot.mkv': 'done', 'ep02.mkv': 'done'}
        dr.rename_path(str(folder), moved.name)
        assert where(db, ids[0]) == moved / 'Pilot.mkv'
        assert {f['state'] for f in vps.file_listing(whole)['files']} == {'done'}
        assert fully_on_disk(torrent('Show', [10, 10]), 'qbittorrent')
        assert not fully_on_disk(torrent('Show', [10, 10, 5]), 'qbittorrent')
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        shutil.rmtree(moved, ignore_errors=True)


def test_a_single_movie_pull_keeps_its_place_and_its_remote_path(db, vps, tmp_path):
    base = tmp_path / 'm'
    put(base / 'one' / 'one.mkv', b'x' * 10)
    d = done(db, 'one.mkv', downloaded_from='vps', url=f'{REMOTE}/one.mkv', dest_base=str(base), subfolder='one')
    dr.rename_download(d['id'], 'Two')
    listing = vps.file_listing(row(db, d))
    assert listing['files'][0] == {'path': 'Two.mkv', 'size': 10, 'local_size': 10, 'state': 'done',
                                   'local_path': str(base / 'Two' / 'Two.mkv')}


def test_autosync_leaves_a_renamed_file_alone(db, vps, tmp_path, monkeypatch):
    base = tmp_path / 'sync'
    put(base / 'one.mkv', b'x' * 10)
    d = done(db, 'one.mkv', downloaded_from='vps', url=f'{REMOTE}/one.mkv', dest_base=str(base))
    dr.rename_download(d['id'], 'Two')
    monkeypatch.setattr('backend.web_app.load_vps_credentials', lambda: {'host': 'h', 'username': 'u', 'port': 22})
    folder = db.add_vps_watch_folder(REMOTE, host='h', port=22, username='u')
    db.update_vps_watch_folder(folder['id'], auto_sync=True)
    monkeypatch.setattr(vps, '_open_sftp', lambda timeout=15: (type('C', (), {'close': lambda s: None})(), FakeSFTP(TREE)))
    vps._seen[REMOTE] = set()                       # everything there is news
    vps.start_download = lambda *a, **k: pytest.fail('fetched again')
    vps.sync_once()


# --- through the API: everything the row leads to -------------------------------

@pytest.fixture
def media(client, auth):
    token = client.get('/api/auth/media-token', headers=auth).get_json()
    return next(v for k, v in token.items() if 'token' in k)


def test_the_row_plays_after_a_rename(client, auth, db, lib, media, request):
    from backend.jobs import run_check_files
    d = movie(db, lib)
    put(lib / 'ABC' / 'ABC.en.srt', b'1\n00:00:01,000 --> 00:00:02,000\nHi\n')
    thumb = put(Path(SCREENSHOTS_DIR) / str(d['id']) / '1.jpg')
    request.addfinalizer(lambda: shutil.rmtree(thumb.parent, ignore_errors=True))    # shared by the suite
    url = f"/api/downloads/{d['id']}/rename"
    assert client.get(url, headers=auth).get_json()['folder'] == 'ABC'
    res = client.post(url, headers=auth, json={'name': 'New Film', 'path': '/etc/passwd'})
    assert res.status_code == 200, res.get_json()
    body = res.get_json()
    assert body['download']['file'] == 'New Film.mp4' and body['download']['dest_folder'] == str(lib)

    stream = client.get(f"/api/video/stream/{d['id']}?token={media}", headers={'Range': 'bytes=2-4'})
    assert stream.status_code == 206 and stream.data == b'234'
    check = client.get(f"/api/video/check/{d['id']}", headers=auth).get_json()
    assert check['kind'] == 'video' and check['path'] == str(lib / 'New Film' / 'New Film.mp4')
    tracks = client.get(f"/api/video/subtitles/{d['id']}", headers=auth).get_json()['tracks']
    assert [t['id'] for t in tracks] == ['f:New Film.en.srt']
    vtt = client.get(f"/api/video/subtitle/{d['id']}?track=f:New%20Film.en.srt&token={media}")
    assert b'Hi' in vtt.data
    assert client.get(f"/api/thumbs/{d['id']}/1.jpg?token={media}").status_code == 200
    on_disk = client.get('/api/downloads?filter=on_disk', headers=auth).get_json()['downloads']
    assert [x['file'] for x in on_disk] == ['New Film.mp4']
    assert run_check_files()['present'] == 1 and row(db, d)['file_deleted'] is False
    # The thumbnails job finds it too, so it doesn't take them for orphans
    from backend.jobs import JOBS
    assert JOBS['sync_thumbnails']['run']()['orphan_deleted'] == 0 and thumb.exists()
    # The headset feed
    from backend.vr import library_downloads
    assert [x['file'] for x in library_downloads(db, lambda r: r)] == ['New Film.mp4']


def test_the_api_says_why_not(client, auth, db, lib):
    d = done(db, 'ABC.mp4', status='downloading')
    for call in (client.get, client.post):
        res = call(f"/api/downloads/{d['id']}/rename", headers=auth, json={'name': 'x'})
        assert res.status_code == 409 and 'still downloading' in res.get_json()['error']
    assert client.post(f"/api/downloads/{d['id']}/rename", json={'name': 'x'}).status_code == 401
    put(lib / 'B.mp4')
    b = done(db, 'B.mp4')
    assert client.post(f"/api/downloads/{b['id']}/rename", headers=auth, data='nope').status_code == 400


# --- from the file explorer ------------------------------------------------------

def explore(client, auth, path, name):
    return client.post('/api/files/rename', headers=auth, json={'path': str(path), 'name': name})


def test_the_explorer_renames_a_file_and_its_records(client, auth, db, lib, tmp_path, events):
    put(lib / 'ABC.mp4')
    put(lib / 'ABC.srt')
    put(tmp_path / 'elsewhere' / 'ABC.mp4')
    a, b = done(db, 'ABC.mp4'), done(db, 'ABC.mp4')
    other = done(db, 'ABC.mp4', dest_base=str(tmp_path / 'elsewhere'))
    res = explore(client, auth, lib / 'ABC.mp4', 'New.mkv')       # the extension may change here
    assert res.status_code == 200
    body = res.get_json()
    assert body['entry']['path'] == str(lib / 'New.mkv') and body['downloads'] == 2
    assert where(db, a) == where(db, b) == lib / 'New.mkv'
    assert where(db, other) == tmp_path / 'elsewhere' / 'ABC.mp4'
    assert (lib / 'ABC.srt').exists()                             # only what was asked
    assert [(e, d['id'], d['file']) for e, d in events if e == 'download:renamed'] == [
        ('download:renamed', a['id'], 'New.mkv'), ('download:renamed', b['id'], 'New.mkv')]


def test_a_file_no_download_points_at_is_renamed_as_before(client, auth, db, lib, tmp_path, events):
    put(lib / 'ABC.mp4')
    put(tmp_path / 'x' / 'ABC.mp4')
    done(db, 'ABC.mp4')
    done(db, 'part.mp4', status='stopped')
    assert explore(client, auth, tmp_path / 'x' / 'ABC.mp4', 'part.mp4').get_json()['downloads'] == 0
    assert (tmp_path / 'x' / 'part.mp4').exists() and events == []
    assert explore(client, auth, tmp_path / 'x' / 'part.mp4', '../y').status_code == 400
    put(tmp_path / 'x' / 'taken')
    assert explore(client, auth, tmp_path / 'x' / 'part.mp4', 'taken').status_code == 409
    assert explore(client, auth, tmp_path / 'x' / 'nope', 'z').status_code == 404
    assert explore(client, auth, lib / 'ABC.mp4', 'ABC.mp4').get_json()['downloads'] == 0


def test_the_explorer_renames_a_movie_folder(client, auth, db, lib):
    d = movie(db, lib)
    db.add_theme_download(lib / 'ABC', download_id=d['id'], status='done')
    db.add_theme_download(lib / 'ABC' / 'deep', status='done')
    explore(client, auth, lib / 'ABC', 'Better Name')
    assert row(db, d)['subfolder'] == 'Better Name' and row(db, d)['file'] == 'ABC.mp4'
    assert where(db, d) == lib / 'Better Name' / 'ABC.mp4'
    assert {t['movie_dir'] for t in db.get_theme_downloads()['items']} == {
        str(lib / 'Better Name'), str(lib / 'Better Name' / 'deep')}


def test_the_explorer_renames_a_folder_pull(client, auth, db, show, tmp_path):
    explore(client, auth, tmp_path / 'tv' / 'Show', 'Series')
    assert row(db, show)['file'] == 'Series' and where(db, show) == tmp_path / 'tv' / 'Series'


@pytest.mark.parametrize('through_link', [False, True])
def test_a_renamed_library_folder_takes_its_downloads_along(client, auth, db, tmp_path, through_link):
    """The mapping keeps the old path - settings aren't rewritten - and the
    records are pinned to where their files went."""
    real = tmp_path / 'disk' / 'Films'
    real.mkdir(parents=True)
    configured = real
    if through_link:
        configured = tmp_path / 'link'
        configured.symlink_to(real)
    db.add_download_type_map('telegram', folder=str(configured))
    flat, own = done(db, 'flat.mp4'), movie(db, real)
    put(real / 'flat.mp4')
    gone = done(db, 'gone.mp4')
    body = explore(client, auth, tmp_path / 'disk', 'nas').get_json()
    moved = tmp_path / 'nas' / 'Films'
    assert body['downloads'] == 2
    assert body['warnings'] == [f'{configured} is still where telegram saves - change it in Settings']
    assert db.get_all_download_type_maps()[0]['folder'] == str(configured)
    assert where(db, flat).samefile(moved / 'flat.mp4') and where(db, own).samefile(moved / 'ABC' / 'ABC.mp4')
    assert row(db, own)['subfolder'] == 'ABC' and row(db, own)['dest_base'] == str(moved)
    assert row(db, gone)['dest_base'] is None
    # And from there the list's own rename works on
    dr.rename_download(own['id'], 'DEF')
    assert where(db, own) == moved / 'DEF' / 'DEF.mp4'


def test_a_hidden_source_is_not_named(client, auth, db, tmp_path):
    folder = tmp_path / 'secret'
    folder.mkdir()
    db.add_download_type_map('private.example', folder=str(folder), is_secured=True)
    text = json.dumps(explore(client, auth, folder, 'x').get_json()['warnings'])
    assert 'a hidden source' in text and 'private' not in text


@pytest.mark.parametrize('status', ['downloading', 'waiting', 'paused', 'stopped', 'failed'])
def test_the_explorer_leaves_an_unfinished_downloads_files_alone(client, auth, db, lib, status):
    put(lib / 'sub' / 'half.mp4')
    done(db, 'half.mp4', status=status, subfolder='sub')
    for path in (lib / 'sub' / 'half.mp4', lib / 'sub', lib):
        res = explore(client, auth, path, 'zzz')
        assert res.status_code == 409 and 'half.mp4' in res.get_json()['error']
    # yt-dlp's partial has a name of its own
    part = put(lib / 'clip.f137.mp4.part')
    done(db, 'clip.mp4', status=status)
    assert explore(client, auth, part, 'zzz').status_code == 409


def test_a_failed_download_with_no_bytes_blocks_nothing(client, auth, db, lib):
    d = movie(db, lib)
    done(db, 'never.mp4', status='failed')
    assert explore(client, auth, lib, 'Films 2').status_code == 200
    assert where(db, d) == lib.with_name('Films 2') / 'ABC' / 'ABC.mp4'


def test_a_folder_pull_that_is_a_destination_is_not_renamed_from_the_list(db, show, tmp_path):
    db.add_download_type_map('youtube.com', folder=str(tmp_path / 'tv' / 'Show'))
    assert 'youtube.com' in refused(409, dr.rename_download, show['id'], 'New')


def test_a_big_library_is_quick_and_announced_once(client, auth, db, lib, events):
    from backend.database import Download
    session = db.get_session()
    session.add_all([Download(message_id=f'b{i}', file=f'f{i}.mp4', status='done', downloaded_from='telegram')
                     for i in range(5000)])
    session.commit()
    db.close_session()
    for i in range(200):
        put(lib / f'f{i}.mp4', b'')
    put(lib / 'loose.txt')
    began = time.time()
    dr.rename_path(str(lib / 'loose.txt'), 'other.txt')
    single = time.time() - began
    began = time.time()
    assert dr.rename_path(str(lib), 'Moved')['downloads'] == 200
    folder = time.time() - began
    print(f'5000 records: file {single:.2f}s, folder {folder:.2f}s')
    assert single < 3 and folder < 15
    assert events == [('download:renamed', {'bulk': True, 'count': 200})]


def test_media_servers_are_told_about_the_folder_around_it(db, lib, monkeypatch):
    told = []
    monkeypatch.setattr('backend.media_servers.path_changed', lambda p: told.append(str(p)))
    d = movie(db, lib)
    dr.rename_download(d['id'], 'XYZ')
    assert told == [str(lib)]
    put(lib / 'nobody.txt')
    dr.rename_path(str(lib / 'nobody.txt'), 'else.txt')
    assert told == [str(lib)]           # no download followed: nothing to announce
