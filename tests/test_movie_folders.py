"""Movie folders + theme songs (backend/movie_folders.py): the per-folder
options, where a download lands, organising what is already there, the theme
fetch (yt-dlp faked) and the routes behind Settings -> Folders."""
import json
import os
import subprocess
import time
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import movie_folders as mf

# The real ffmpeg cut, kept before the autouse fixture swaps in a copy
_REAL_CUT = mf._cut
from backend.web_app.helpers import candidate_file_paths, local_copy_exists


@pytest.fixture
def lib(tmp_path, db):
    """A destination folder with movie folders + themes on."""
    folder = tmp_path / 'To6'
    folder.mkdir()
    mf.set_options(folder, movie_folders=True, theme_song=True)
    return folder


def old(path, seconds=3600):
    t = time.time() - seconds
    os.utime(path, (t, t))
    return path


# --- options ----------------------------------------------------------------

def test_options_default_off_and_are_saved_per_folder(db, tmp_path):
    assert mf.options_for(tmp_path) == {'movie_folders': False, 'theme_song': False,
                                        'include_existing': False}
    assert mf.options_for(None)['movie_folders'] is False
    mf.set_options(str(tmp_path) + '/', movie_folders=True)
    assert mf.options_for(tmp_path)['movie_folders'] is True          # trailing slash, same folder
    assert mf.options_for(tmp_path / 'deeper')['movie_folders'] is False   # exact folder only
    assert json.loads(db.get_setting(mf.SETTING_KEY)) == {
        str(tmp_path): {'movie_folders': True, 'theme_song': False, 'include_existing': False}}


def test_a_theme_needs_a_movie_folder_and_all_off_drops_the_entry(db, tmp_path):
    assert mf.set_options(tmp_path, theme_song=True) == {
        'movie_folders': True, 'theme_song': True, 'include_existing': False}
    mf.set_options(tmp_path, include_existing=True)
    assert mf.set_options(tmp_path, movie_folders=False) == {
        'movie_folders': False, 'theme_song': False, 'include_existing': False}
    assert json.loads(db.get_setting(mf.SETTING_KEY)) == {}
    with pytest.raises(ValueError):
        mf.set_options('relative/path', movie_folders=True)
    with pytest.raises(ValueError):
        mf.set_options('', movie_folders=True)


def test_a_broken_blob_reads_as_no_options(db, tmp_path):
    db.set_setting(mf.SETTING_KEY, 'not json')
    assert mf.all_options() == {}
    db.set_setting(mf.SETTING_KEY, '[1, 2]')
    assert mf.all_options() == {}
    db.set_setting(mf.SETTING_KEY, json.dumps({str(tmp_path): 'x', '': {}, '/a': {'theme_song': 1}}))
    assert mf.all_options() == {'/a': {'movie_folders': False, 'theme_song': True, 'include_existing': False}}


# --- names ------------------------------------------------------------------

def test_only_a_movie_gets_a_folder_of_its_own(lib, tmp_path):
    assert mf.movie_subfolder(lib, 'ABC.mp4') == 'ABC'
    assert mf.movie_subfolder(lib, 'The.Matrix.1999.1080p.mkv') == 'The.Matrix.1999.1080p'
    assert mf.movie_subfolder(lib, 'Show.S01E02.mkv') is None       # an episode
    assert mf.movie_subfolder(lib, 'Show 1x02.mkv') is None
    assert mf.movie_subfolder(lib, 'poster.jpg') is None             # not a video
    assert mf.movie_subfolder(lib, 'Some Folder') is None            # a folder pull
    assert mf.movie_subfolder(lib, '') is None
    assert mf.movie_subfolder(tmp_path / 'other', 'ABC.mp4') is None  # option off


@pytest.mark.parametrize('name, expected', [
    ('The.Matrix.1999.1080p.BluRay.x264.mkv', ('The Matrix', '1999')),
    ('www.UIndex.org  -  Thunderbolts 2025 1080p', ('Thunderbolts', '2025')),
    ('2001 A Space Odyssey (1968).mkv', ('2001 A Space Odyssey', '1968')),
    ('Inception [2160p] HDR.mp4', ('Inception', None)),
    ('Some_Movie_Name.mp4', ('Some Movie Name', None)),
    ('[Group] Title (2020) [1080p].mkv', ('Title', '2020')),
    ('', (None, None)),
])
def test_the_title_is_guessed_from_the_release_name(name, expected):
    assert mf.movie_title(name) == expected


def test_the_search_query():
    assert mf.theme_query('Dune.2021.2160p.mkv') == 'Dune 2021 theme song'
    assert mf.theme_query('Dune.mkv') == 'Dune movie theme song'
    assert mf.theme_query('1080p.mkv') is None


# --- paths: the downloads list still finds the file -------------------------

def test_candidate_paths_look_in_the_movie_folder_first(db, tmp_path):
    d = {'file': 'ABC.mp4', 'downloaded_from': 'vps', 'dest_base': str(tmp_path), 'subfolder': 'ABC'}
    paths = candidate_file_paths(d, 'ABC.mp4')
    assert paths[0] == tmp_path / 'ABC' / 'ABC.mp4'
    assert tmp_path / 'ABC.mp4' in paths          # flat stays as a fallback
    assert not local_copy_exists(d)
    (tmp_path / 'ABC').mkdir()
    (tmp_path / 'ABC' / 'ABC.mp4').write_bytes(b'x')
    assert local_copy_exists(d)


def test_find_file_looks_in_the_movie_folder(db, tmp_path):
    from backend.file_meta import find_file
    db.add_download_type_map('telegram', folder=str(tmp_path))
    (tmp_path / 'ABC').mkdir()
    (tmp_path / 'ABC' / 'ABC.mp4').write_bytes(b'x')
    assert find_file('ABC.mp4', 'telegram') is None
    assert find_file('ABC.mp4', 'telegram', subfolder='ABC') == tmp_path / 'ABC' / 'ABC.mp4'


def test_destination_base(db, tmp_path):
    from backend.config import DOWNLOAD_DIR
    assert mf.destination_base({'dest_base': str(tmp_path)}) == tmp_path
    assert mf.destination_base({'downloaded_from': 'vps'}) == DOWNLOAD_DIR / 'VPS'
    assert mf.destination_base({'downloaded_from': 'youtube.com'}) == DOWNLOAD_DIR / 'Videos'
    db.add_download_type_map('telegram', folder=str(tmp_path / 'tg'))
    assert mf.destination_base({}) == tmp_path / 'tg'


# --- theme fetch (yt-dlp faked) ---------------------------------------------

def fake_ytdlp(monkeypatch, write=True, returncode=0, raises=None):
    calls = []

    def run(cmd, timeout):
        calls.append(cmd)
        if raises:
            raise raises
        out = Path(cmd[cmd.index('-o') + 1]).parent
        if write:
            (out / 'theme.mp3').write_bytes(b'ID3')
        return SimpleNamespace(returncode=returncode, stdout='', stderr='')
    monkeypatch.setattr(mf, '_run', run)
    monkeypatch.setattr(mf, '_ytdlp_path', lambda: 'yt-dlp')
    return calls


def test_a_theme_is_fetched_into_the_movie_folder(monkeypatch, tmp_path):
    calls = fake_ytdlp(monkeypatch)
    movie = tmp_path / 'Dune.2021.2160p'
    assert mf.fetch_theme(movie, 'Dune.2021.2160p.mkv') == 'done'
    assert (movie / 'theme.mp3').read_bytes() == b'ID3'
    assert calls[0][1] == 'ytsearch5:Dune 2021 theme song'
    assert '--max-downloads' in calls[0] and 'mp3' in calls[0]
    assert [p.name for p in movie.iterdir()] == ['theme.mp3']       # temp folder cleaned up
    assert mf.fetch_theme(movie) == 'exists'
    assert len(calls) == 1


def test_the_temp_folder_is_readable_by_a_media_server(monkeypatch, tmp_path):
    modes = []

    def run(cmd, timeout):
        out = Path(cmd[cmd.index('-o') + 1]).parent
        modes.append(out.stat().st_mode & 0o777)
        (out / 'theme.mp3').write_bytes(b'ID3')
        return SimpleNamespace(returncode=0, stdout='', stderr='')
    monkeypatch.setattr(mf, '_run', run)
    monkeypatch.setattr(mf, '_ytdlp_path', lambda: 'yt-dlp')
    assert mf.fetch_theme(tmp_path / 'Dune.2021', 'Dune.2021.mkv') == 'done'
    assert modes == [0o755]


def test_no_result_is_remembered_for_a_while(monkeypatch, tmp_path):
    calls = fake_ytdlp(monkeypatch, write=False, returncode=101)
    assert mf.fetch_theme(tmp_path / 'Dune', 'Dune.mkv') == 'not_found'
    assert mf.fetch_theme(tmp_path / 'Dune', 'Dune.mkv') == 'recent_failure'
    assert len(calls) == 1
    mf._failed[str(tmp_path / 'Dune')] -= mf.THEME_RETRY_SECONDS + 1
    assert mf.fetch_theme(tmp_path / 'Dune', 'Dune.mkv') == 'not_found'
    assert not (tmp_path / 'Dune' / 'theme.mp3').exists()


def test_a_ytdlp_that_cannot_run_is_a_failure(monkeypatch, tmp_path):
    fake_ytdlp(monkeypatch, raises=subprocess.TimeoutExpired('yt-dlp', 1))
    assert mf.fetch_theme(tmp_path / 'Dune', 'Dune.mkv') == 'failed'
    assert mf.fetch_theme(tmp_path / 'x', '1080p.mkv') == 'no_title'


def test_the_real_run_and_ytdlp_path():
    from backend.ytdlp_handler import YtdlpDownloader
    assert mf._ytdlp_path() == YtdlpDownloader.YTDLP_PATH
    assert mf._run(['true'], 5).returncode == 0


# --- organising what is already there ---------------------------------------

def test_existing_movies_move_into_folders_of_their_own(lib, db, movie_worker):
    (lib / 'ABC.mp4').write_bytes(b'v'); old(lib / 'ABC.mp4')
    (lib / 'ABC.en.srt').write_text('sub')
    (lib / 'ABC.nfo').write_text('nfo')
    (lib / 'ABCD.mp4').write_bytes(b'v'); old(lib / 'ABCD.mp4')   # another movie, not a sidecar
    (lib / 'Show.S01E01.mkv').write_bytes(b'v'); old(lib / 'Show.S01E01.mkv')
    (lib / 'notes.txt').write_text('x')
    (lib / 'Fresh.mkv').write_bytes(b'v')                         # just modified
    (lib / 'Busy.mkv').write_bytes(b'v'); old(lib / 'Busy.mkv')   # a download still running
    (lib / 'Already').mkdir(); (lib / 'Already' / 'Already.mkv').write_bytes(b'v')
    (lib / 'Already.mkv').write_bytes(b'v'); old(lib / 'Already.mkv')
    (lib / 'Blocked').write_text('a file, not a folder')
    (lib / 'Blocked.mkv').write_bytes(b'v'); old(lib / 'Blocked.mkv')
    (lib / 'Themed').mkdir(); (lib / 'Themed' / 'x.mkv').write_bytes(b'v')
    (lib / 'Themed' / 'theme.mp3').write_bytes(b'ID3')
    (lib / 'Music').mkdir(); (lib / 'Music' / 'song.flac').write_bytes(b'a')
    done = db.add_download(file='ABC.mp4', status='done', downloaded_from='vps',
                           message_id='abc', dest_base=str(lib))
    db.add_download(file='Busy.mkv', status='downloading', downloaded_from='vps',
                    message_id='busy', dest_base=str(lib))

    plan = mf.organize_folder(lib, dry_run=True)
    assert sorted(Path(m['from']).name for m in plan['moved']) == ['ABC.mp4', 'ABCD.mp4']
    assert {Path(s['path']).name: s['reason'] for s in plan['skipped']} == {
        'Fresh.mkv': 'modified in the last minute',
        'Busy.mkv': 'download in progress',
        'Already.mkv': 'already in its folder',
        'Blocked.mkv': 'a file is in the way',
    }
    assert sorted(Path(p).name for p in plan['themes']) == ['ABC', 'ABCD', 'Already']
    assert (lib / 'ABC.mp4').exists() and not movie_worker.jobs       # a dry run touches nothing

    report = mf.organize_folder(lib)
    assert (lib / 'ABC' / 'ABC.mp4').exists() and not (lib / 'ABC.mp4').exists()
    assert (lib / 'ABC' / 'ABC.en.srt').exists() and (lib / 'ABC' / 'ABC.nfo').exists()
    assert (lib / 'ABCD' / 'ABCD.mp4').exists()
    assert (lib / 'Show.S01E01.mkv').exists() and (lib / 'notes.txt').exists()
    assert db.get_download_by_id(done['id'])['subfolder'] == 'ABC'
    assert local_copy_exists(db.get_download_by_id(done['id']))
    # Every movie folder without a theme is queued for one - not the themed
    # one, not a folder without a video
    queued = sorted(Path(k[1]).name for k in movie_worker.keys())
    assert queued == ['ABC', 'ABCD', 'Already'] and len(report['themes']) == 3


def test_organising_without_themes_and_a_missing_folder(db, tmp_path, movie_worker):
    folder = tmp_path / 'base'
    folder.mkdir()
    mf.set_options(folder, movie_folders=True)
    (folder / 'X.mkv').write_bytes(b'v'); old(folder / 'X.mkv')
    report = mf.organize_folder(folder)
    assert report['themes'] == [] and (folder / 'X' / 'X.mkv').exists()
    assert not movie_worker.jobs
    assert mf.organize_folder(tmp_path / 'nope') == {'moved': [], 'skipped': [], 'themes': []}


def test_a_move_that_fails_is_reported_not_raised(lib, monkeypatch):
    (lib / 'X.mkv').write_bytes(b'v'); old(lib / 'X.mkv')

    def boom(*a):
        raise OSError('disk on fire')
    monkeypatch.setattr(mf.shutil, 'move', boom)
    report = mf.organize_folder(lib)
    assert report['moved'] == [] and report['skipped'][0]['reason'] == 'disk on fire'


# --- download events --------------------------------------------------------

def test_a_movie_in_its_own_folder_gets_its_theme_when_the_download_starts(lib, db, movie_worker):
    db.add_download(file='Dune.2021.mkv', status='downloading', downloaded_from='vps',
                    message_id='m1', dest_base=str(lib), subfolder='Dune.2021')
    mf.download_event('m1', 'start')
    assert movie_worker.keys() == [('event', 'm1', 'start')]
    movie_worker.jobs.pop(0)[1]()
    assert movie_worker.keys() == [('theme', str(lib / 'Dune.2021'))]
    rec = db.get_download_by_message_id('m1')
    assert movie_worker.jobs[0][2] == (str(lib / 'Dune.2021'), 'Dune.2021.mkv', False, rec['id'])


def test_a_folder_pull_gets_its_theme_when_it_ends_and_holds_a_video(lib, db, movie_worker):
    rec = db.add_download(file='Movie.2024.1080p', status='done', downloaded_from='vps',
                          message_id='f1', dest_base=str(lib))
    mf.handle_event(rec, 'start')
    assert not movie_worker.jobs                      # not known to be a film yet
    mf.handle_event(rec, 'done')
    assert not movie_worker.jobs                      # not on disk
    (lib / 'Movie.2024.1080p' / 'Sub').mkdir(parents=True)
    (lib / 'Movie.2024.1080p' / 'Sub' / 'm.mkv').write_bytes(b'v')
    mf.handle_event(rec, 'done')
    assert movie_worker.keys() == [('theme', str(lib / 'Movie.2024.1080p'))]
    assert movie_worker.jobs[0][2][1] == 'Movie.2024.1080p'


def test_events_in_other_folders_or_episodes_do_nothing(lib, db, tmp_path, movie_worker):
    mf.handle_event(None, 'done')
    mf.handle_event({'deleted_at': 'x'}, 'done')
    mf.handle_event({'file': 'A.mkv', 'dest_base': str(tmp_path / 'plain'), 'subfolder': 'A'}, 'start')
    mf.handle_event({'file': 'Show S01', 'downloaded_from': 'vps', 'dest_base': str(lib)}, 'done')
    mf.handle_event({'file': 'A.mkv', 'downloaded_from': 'vps', 'dest_base': str(lib)}, 'done')
    assert not movie_worker.jobs


def test_with_existing_files_on_every_event_organises_the_folder(lib, db, movie_worker):
    mf.set_options(lib, include_existing=True)
    mf.handle_event({'file': 'A.mkv', 'dest_base': str(lib)}, 'start')
    mf.handle_event({'file': 'B.mkv', 'dest_base': str(lib)}, 'done')
    assert movie_worker.keys() == [('organize', str(lib))]          # queued once


def test_a_theme_already_there_is_not_queued(lib, movie_worker):
    (lib / 'A').mkdir()
    (lib / 'A' / 'theme.mp3').write_bytes(b'ID3')
    assert mf.request_theme(lib / 'A') is False and not movie_worker.jobs


def test_download_event_never_raises(monkeypatch):
    class Broken:
        def submit(self, *a):
            raise RuntimeError('no')
    monkeypatch.setattr(mf, '_worker', Broken())
    mf.download_event('x', 'done')


def test_the_real_worker_runs_jobs_once_and_survives_a_failure():
    import threading
    worker = mf._Worker()
    seen, done = [], threading.Event()

    def boom():
        raise RuntimeError('job failed')
    assert worker.submit('a', boom)
    assert worker.submit('b', lambda x: (seen.append(x), done.set()), 1)
    assert done.wait(5)
    assert seen == [1]


# --- handlers write into the movie folder -----------------------------------

def test_a_vps_movie_pull_lands_in_its_own_folder(lib, db, movie_worker, monkeypatch):
    from backend.vps_handler import VpsDownloader
    from tests.conftest import FakeSFTP
    remote = '/home6/tester/downloads/Dune.2021.mkv'
    sftp = FakeSFTP({'/home6/tester/downloads': {'Dune.2021.mkv': 6}})
    handler = VpsDownloader(download_tasks={})
    spawned = []
    monkeypatch.setattr(handler, '_spawn', lambda *a: spawned.append(a))
    new = handler.start_download(remote, size=6, dest=str(lib))
    assert new['subfolder'] == 'Dune.2021' and spawned
    assert ('event', new['message_id'], 'start') in movie_worker.keys()
    plan = handler._plan(sftp, remote, new['message_id'], str(lib))
    assert plan['files'][0][2] == lib / 'Dune.2021' / 'Dune.2021.mkv'

    # The option is read when the download is created, never again: switched
    # off now, a resume still lands in the movie folder
    mf.set_options(lib, movie_folders=False)
    plan = handler._plan(sftp, remote, new['message_id'], str(lib))
    assert plan['files'][0][2] == lib / 'Dune.2021' / 'Dune.2021.mkv'


def test_a_vps_pull_named_like_a_video_that_is_a_folder_keeps_its_own(lib, db, monkeypatch):
    from backend.vps_handler import VpsDownloader
    from tests.conftest import FakeSFTP
    remote = '/home6/tester/downloads/Odd.mkv'
    sftp = FakeSFTP({'/home6/tester/downloads': {'Odd.mkv': None},
                     remote: {'a.mkv': 3}})
    handler = VpsDownloader(download_tasks={})
    monkeypatch.setattr(handler, '_spawn', lambda *a: None)
    new = handler.start_download(remote, size=3, dest=str(lib))
    plan = handler._plan(sftp, remote, new['message_id'], str(lib))
    assert plan['files'][0][2] == lib / 'Odd.mkv' / 'a.mkv'
    assert db.get_download_by_message_id(new['message_id'])['subfolder'] is None


def test_a_vps_episode_or_plain_folder_stays_flat(db, tmp_path, monkeypatch):
    from backend.vps_handler import VpsDownloader
    handler = VpsDownloader(download_tasks={})
    monkeypatch.setattr(handler, '_spawn', lambda *a: None)
    new = handler.start_download('/r/Dune.mkv', size=3, dest=str(tmp_path))
    assert new['subfolder'] is None


# --- routes -----------------------------------------------------------------

def test_the_folders_route_lists_destinations_with_their_options(client, auth, db, tmp_path):
    to6, base, secret = tmp_path / 'To6', tmp_path / 'base', tmp_path / 'secret'
    for f in (to6, base, secret):
        f.mkdir()
    db.add_download_type_map('vps', folder=str(to6))
    db.add_download_type_map('torr', folder=str(base), is_secured=True)
    db.add_download_type_map('telegram', folder=str(to6) + '/')
    mf.set_options(to6, theme_song=True)
    mf.set_options(tmp_path / 'gone', movie_folders=True)

    folders = client.get('/api/settings/folders', headers=auth).get_json()['folders']
    by_path = {f['path']: f for f in folders}
    assert set(by_path) == {str(to6), str(tmp_path / 'gone')}
    assert sorted(by_path[str(to6)]['sources']) == ['telegram', 'vps']
    assert by_path[str(to6)]['options']['theme_song'] is True
    assert by_path[str(tmp_path / 'gone')] == {
        'path': str(tmp_path / 'gone'), 'sources': [], 'exists': False,
        'options': {'movie_folders': True, 'theme_song': False, 'include_existing': False}}

    hidden = client.get('/api/settings/folders?include_hidden=1', headers=auth).get_json()['folders']
    assert {f['path']: f for f in hidden}[str(base)]['options']['movie_folders'] is False


def test_saving_options_and_switching_existing_files_on(client, auth, db, tmp_path, movie_worker):
    res = client.put('/api/settings/folders', headers=auth,
                     json={'path': str(tmp_path) + '/', 'theme_song': True})
    assert res.get_json() == {'path': str(tmp_path), 'organizing': False, 'options': {
        'movie_folders': True, 'theme_song': True, 'include_existing': False}}
    res = client.put('/api/settings/folders', headers=auth,
                     json={'path': str(tmp_path), 'include_existing': True})
    assert res.get_json()['organizing'] is True
    assert movie_worker.keys() == [('organize', str(tmp_path))]
    res = client.put('/api/settings/folders', headers=auth,
                     json={'path': str(tmp_path), 'include_existing': True})
    assert res.get_json()['organizing'] is False                     # already on
    assert client.put('/api/settings/folders', headers=auth, json={'path': 'rel'}).status_code == 400
    assert client.put('/api/settings/folders', headers=auth, json={}).status_code == 400


def test_the_organize_route(client, auth, db, lib, movie_worker):
    (lib / 'X.mkv').write_bytes(b'v'); old(lib / 'X.mkv')
    res = client.post('/api/settings/folders/organize', headers=auth, json={'path': str(lib)})
    body = res.get_json()
    assert body['dry_run'] is True and body['moved'][0]['to'] == str(lib / 'X' / 'X.mkv')
    assert body['themes'] == [str(lib / 'X')]
    assert (lib / 'X.mkv').exists()
    res = client.post('/api/settings/folders/organize', headers=auth,
                      json={'path': str(lib), 'dry_run': False})
    assert res.get_json() == {'dry_run': False, 'queued': True}
    assert client.post('/api/settings/folders/organize', headers=auth,
                       json={'path': 'rel'}).status_code == 400
    assert client.post('/api/settings/folders/organize', headers=auth,
                       json={'path': str(lib / 'nope')}).status_code == 404


def test_the_folders_routes_need_a_login(client):
    assert client.get('/api/settings/folders').status_code == 401


# --- activity: what the worker is doing -------------------------------------

def picked_line(title='Main Theme', vid='abc123', url='https://youtu.be/abc123', duration='244.0', channel='Chan'):
    return f'[download] x\nDOWNLEE_THEME\t{title}\t{url}\t{duration}\t{channel}\t{vid}\n'


def fake_ytdlp_picking(monkeypatch, picks):
    """yt-dlp that takes the first of `picks` not ruled out by the match filter."""
    calls = []

    def run(cmd, timeout):
        calls.append(cmd)
        flt = cmd[cmd.index('--match-filter') + 1]
        for vid in picks:
            if f"id != '{vid}'" not in flt:
                out = Path(cmd[cmd.index('-o') + 1]).parent
                (out / 'theme.mp3').write_bytes(vid.encode())
                return SimpleNamespace(returncode=0, stdout=picked_line(title=f'T {vid}', vid=vid), stderr='')
        return SimpleNamespace(returncode=101, stdout='', stderr='WARNING: x\nERROR: nothing left\n')
    monkeypatch.setattr(mf, '_run', run)
    monkeypatch.setattr(mf, '_ytdlp_path', lambda: 'yt-dlp')
    return calls


def test_the_fetch_reports_the_video_it_took(monkeypatch, tmp_path):
    fake_ytdlp_picking(monkeypatch, ['aaa'])
    detail = {}
    assert mf.fetch_theme(tmp_path / 'Dune', 'Dune.2021.mkv', detail=detail) == 'done'
    assert detail == {'query': 'Dune 2021 theme song', 'replaced': False, 'size': 3,
                      'clip_start': 0, 'clip_from': 'start', 'video': {
        'title': 'T aaa', 'url': 'https://youtu.be/abc123', 'id': 'aaa', 'duration': 244, 'channel': 'Chan'}}


def test_fetching_again_replaces_the_theme_and_skips_earlier_picks(monkeypatch, tmp_path):
    calls = fake_ytdlp_picking(monkeypatch, ['aaa', 'bbb'])
    movie = tmp_path / 'Dune'
    assert mf.fetch_theme(movie, 'Dune.mkv') == 'done'
    assert mf.fetch_theme(movie, 'Dune.mkv') == 'exists'
    detail = {}
    assert mf.fetch_theme(movie, 'Dune.mkv', force=True, detail=detail, skip_ids=['aaa', 'bad id!']) == 'done'
    assert (movie / 'theme.mp3').read_bytes() == b'bbb'
    assert detail['replaced'] is True and detail['skipped_videos'] == 1     # an unsafe id is dropped
    assert calls[1][1] == 'ytsearch6:Dune movie theme song'
    # Nothing left: the theme already there is kept, the reason reported
    detail = {}
    assert mf.fetch_theme(movie, 'Dune.mkv', force=True, detail=detail, skip_ids=['aaa', 'bbb']) == 'not_found'
    assert (movie / 'theme.mp3').read_bytes() == b'bbb'
    assert detail['error'] == 'WARNING: x\nERROR: nothing left'
    # ... and a forced fetch ignores the "nothing found recently" memory
    assert mf.fetch_theme(movie, 'Dune.mkv', force=True, skip_ids=['aaa', 'bbb']) == 'not_found'


def test_a_recent_failure_says_when_it_retries(monkeypatch, tmp_path):
    fake_ytdlp(monkeypatch, write=False, returncode=1)
    detail = {}
    assert mf.fetch_theme(tmp_path / 'D', 'D.mkv', detail=detail) == 'not_found'
    assert detail['error'] == 'No video of the right length'
    detail = {}
    assert mf.fetch_theme(tmp_path / 'D', 'D.mkv', detail=detail) == 'recent_failure'
    assert detail['retry_at'] > time.time()


def test_picked_parses_ytdlp_output():
    assert mf._picked('nothing') is None
    assert mf._picked('DOWNLEE_THEME\tT\t\tNA\tNA\t') == {
        'title': 'T', 'url': None, 'id': None, 'duration': None, 'channel': None}


def test_the_worker_lists_running_waiting_and_finished_jobs():
    import threading
    worker = mf._Worker(workers=1)
    gate, started = threading.Event(), threading.Event()

    def slow():
        started.set()
        gate.wait(5)
        return {'status': 'done', 'query': 'q', 'video': {'title': 't'}}

    assert worker.submit(('theme', '/m/A'), slow, name='A')
    assert started.wait(5)
    assert worker.submit(('organize', '/m'), lambda: {'moved': [1, 2], 'skipped': [], 'themes': [3]})
    assert worker.submit(('event', 'x', 'start'), lambda: None)
    assert not worker.submit(('organize', '/m'), lambda: None)          # already waiting

    snap = worker.snapshot()
    assert snap['current']['kind'] == 'theme' and snap['current']['target'] == '/m/A'
    assert snap['current']['name'] == 'A' and 'started_at' in snap['current']
    assert snap['running'] == [snap['current']]
    assert [j['kind'] for j in snap['queued']] == ['organize']          # events aren't listed
    gate.set()

    def boom():
        raise RuntimeError('kaput')
    worker.submit(('theme', '/m/B'), boom)
    deadline = time.time() + 5
    while len(worker.snapshot()['recent']) < 3 and time.time() < deadline:
        time.sleep(0.02)
    recent = worker.snapshot()['recent']
    assert [(j['kind'], j['status']) for j in recent] == [('theme', 'error'), ('organize', 'done'), ('theme', 'done')]
    assert recent[0]['error'] == 'kaput'
    assert recent[1]['moved'] == 2 and recent[1]['themes'] == 1
    assert recent[2]['video'] == {'title': 't'} and recent[2]['finished_at'] >= recent[2]['started_at']
    assert worker.snapshot()['current'] is None


def test_the_worker_keeps_the_last_jobs_only(monkeypatch):
    monkeypatch.setattr(mf, 'RECENT_JOBS', 2)
    worker = mf._Worker()
    for i in range(4):
        worker.submit(('theme', f'/m/{i}'), lambda: 'plain return')
    deadline = time.time() + 5
    while (worker.snapshot()['queued'] or worker.snapshot()['current']) and time.time() < deadline:
        time.sleep(0.02)
    time.sleep(0.05)
    recent = worker.snapshot()['recent']
    assert [j['target'] for j in recent] == ['/m/3', '/m/2'] and recent[0]['status'] == 'done'


def test_a_forced_theme_is_queued_even_with_one_there(lib, movie_worker):
    (lib / 'A').mkdir()
    (lib / 'A' / 'theme.mp3').write_bytes(b'ID3')
    assert mf.request_theme(lib / 'A', force=True) is True
    key, fn, args = movie_worker.jobs[0]
    assert key == ('theme', str(lib / 'A')) and args == (str(lib / 'A'), None, True, None)


def test_every_fetch_is_logged_and_linked_to_its_download(db, lib, monkeypatch):
    fake_ytdlp_picking(monkeypatch, ['aaa', 'bbb'])
    rec = db.add_download(file='Dune.2021.mkv', status='done', downloaded_from='vps',
                          message_id='d1', dest_base=str(lib), subfolder='Dune.2021')
    movie = str(lib / 'Dune.2021')

    out = mf._theme_job(movie, 'Dune.2021.mkv')            # no id given: found from the folder
    assert out['status'] == 'done' and out['download_id'] == rec['id'] and out['video']['id'] == 'aaa'
    history = db.get_theme_downloads()
    assert history['total'] == 1
    row = history['items'][0]
    assert row['status'] == 'done' and row['download_id'] == rec['id'] and row['movie_dir'] == movie
    assert row['download'] == {'id': rec['id'], 'file': 'Dune.2021.mkv', 'status': 'done',
                               'downloaded_from': 'vps', 'deleted': False}
    assert row['video']['title'] == 'T aaa' and row['size'] == 3 and row['finished_at']
    assert row['query'] == 'Dune 2021 theme song' and row['forced'] is False

    # Nothing to do: reported, not logged
    assert mf._theme_job(movie, 'Dune.2021.mkv') == {'status': 'exists'}
    assert db.get_theme_downloads()['total'] == 1

    # Fetch again: the table says which video to skip - across restarts too
    out = mf._theme_job(movie, 'Dune.2021.mkv', force=True)
    assert out['video']['id'] == 'bbb' and out['skipped_videos'] == 1
    assert db.get_theme_video_ids(movie) == ['aaa', 'bbb']
    latest = db.get_theme_downloads()['items'][0]
    assert latest['forced'] is True and latest['replaced'] is True

    # A miss is logged with the reason, then remembered for a while
    out = mf._theme_job(movie, 'Dune.2021.mkv', force=True)
    assert out['status'] == 'not_found'
    assert db.get_theme_downloads(status='failed')['items'][0]['error'] == 'WARNING: x\nERROR: nothing left'
    other = str(lib / 'Obscure')
    fake_ytdlp(monkeypatch, write=False, returncode=1)
    mf._theme_job(other, 'Obscure.mkv')
    assert mf._theme_job(other, 'Obscure.mkv')['status'] == 'recent_failure'
    assert db.get_theme_downloads()['total'] == 4
    assert db.get_theme_downloads()['items'][0]['download_id'] is None   # no download behind it

    # Filters and paging
    assert db.get_theme_downloads(status='done')['total'] == 2
    assert db.get_theme_downloads(search='obscure')['total'] == 1
    assert db.get_theme_downloads(search='T bbb')['total'] == 1
    page = db.get_theme_downloads(limit=1, offset=1)
    assert len(page['items']) == 1 and page['total'] == 4


def test_a_crashing_fetch_leaves_an_error_row_not_a_running_one(db, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('kaput')
    monkeypatch.setattr(mf, 'fetch_theme', boom)
    with pytest.raises(RuntimeError):
        mf._theme_job(str(tmp_path / 'X'), 'X.mkv')
    row = db.get_theme_downloads()['items'][0]
    assert row['status'] == 'error' and row['error'] == 'kaput' and row['finished_at']


def test_which_download_a_folder_belongs_to(db, lib):
    single = db.add_download(file='A.mkv', status='done', downloaded_from='vps', message_id='a',
                             dest_base=str(lib), subfolder='A')
    pull = db.add_download(file='B.2020', status='done', downloaded_from='vps', message_id='b',
                           dest_base=str(lib))
    db.add_download(file='C.mkv', status='done', downloaded_from='vps', message_id='c',
                    dest_base='/elsewhere', subfolder='C')
    assert mf.download_for_dir(lib / 'A') == single['id']
    assert mf.download_for_dir(lib / 'B.2020') == pull['id']
    assert mf.download_for_dir(lib / 'C') is None                 # same name, other folder
    assert mf.download_for_dir(lib / 'Nope') is None


def test_an_event_passes_its_download_on(lib, db, movie_worker):
    rec = db.add_download(file='Movie.2024', status='done', downloaded_from='vps', message_id='f9',
                          dest_base=str(lib))
    (lib / 'Movie.2024').mkdir()
    (lib / 'Movie.2024' / 'm.mkv').write_bytes(b'v')
    mf.handle_event(rec, 'done')
    assert movie_worker.jobs[0][2] == (str(lib / 'Movie.2024'), 'Movie.2024', False, rec['id'])


def test_the_theme_history_route(client, auth, db, tmp_path):
    db.add_theme_download(str(tmp_path / 'A'), status='done', video_url='https://y/1', video_title='A theme')
    db.add_theme_download(str(tmp_path / 'B'), status='not_found', error='none')
    body = client.get('/api/settings/folders/themes', headers=auth).get_json()
    assert body['total'] == 2 and [i['movie_dir'] for i in body['items']] == [str(tmp_path / 'B'), str(tmp_path / 'A')]
    assert body['items'][1]['video']['title'] == 'A theme' and body['items'][0]['video'] is None
    body = client.get('/api/settings/folders/themes?status=failed&search=B&limit=5', headers=auth).get_json()
    assert body['total'] == 1
    assert client.get('/api/settings/folders/themes?limit=x', headers=auth).status_code == 400
    assert client.get('/api/settings/folders/themes').status_code == 401


def test_the_activity_and_fetch_again_routes(client, auth, lib, movie_worker):
    body = client.get('/api/settings/folders/activity', headers=auth).get_json()
    assert body == {'current': None, 'running': [], 'queued': [], 'recent': []}
    (lib / 'A').mkdir()
    res = client.post('/api/settings/folders/theme', headers=auth, json={'path': str(lib / 'A')})
    body = res.get_json()
    assert body['started'] is True and body['queued'] == [{'kind': 'theme', 'target': str(lib / 'A')}]
    assert client.post('/api/settings/folders/theme', headers=auth, json={'path': 'x'}).status_code == 400
    assert client.post('/api/settings/folders/theme', headers=auth,
                       json={'path': str(lib / 'nope')}).status_code == 404
    assert client.get('/api/settings/folders/activity').status_code == 401


# --- picking a theme by hand ------------------------------------------------

def test_search_themes_lists_candidates(monkeypatch):
    calls = []

    def run(cmd, timeout):
        calls.append(cmd)
        lines = [
            json.dumps({'id': 'a1', 'title': 'Main Theme', 'url': 'https://www.youtube.com/watch?v=a1',
                        'duration': 244.0, 'channel': 'Studio'}),
            'not json',
            json.dumps({'id': 'b2', 'title': 'Suite', 'duration': 'x', 'uploader': 'Someone'}),
            json.dumps({'title': 'no url at all'}),
        ]
        return SimpleNamespace(returncode=0, stdout='\n'.join(lines), stderr='')
    monkeypatch.setattr(mf, '_run', run)
    monkeypatch.setattr(mf, '_ytdlp_path', lambda: 'yt-dlp')
    assert mf.search_themes(' Dune theme ', limit=50) == [
        {'id': 'a1', 'title': 'Main Theme', 'url': 'https://www.youtube.com/watch?v=a1', 'duration': 244, 'channel': 'Studio'},
        {'id': 'b2', 'title': 'Suite', 'url': 'https://www.youtube.com/watch?v=b2', 'duration': None, 'channel': 'Someone'},
    ]
    assert calls[0][1] == 'ytsearch20:Dune theme' and '--flat-playlist' in calls[0]


def test_search_themes_failures(monkeypatch):
    monkeypatch.setattr(mf, '_ytdlp_path', lambda: 'yt-dlp')
    with pytest.raises(ValueError, match='Nothing to search'):
        mf.search_themes('  ')
    monkeypatch.setattr(mf, '_run', lambda cmd, timeout: SimpleNamespace(returncode=1, stdout='', stderr='ERROR: blocked'))
    with pytest.raises(ValueError, match='blocked'):
        mf.search_themes('x')
    monkeypatch.setattr(mf, '_run', lambda cmd, timeout: SimpleNamespace(returncode=0, stdout='', stderr=''))
    assert mf.search_themes('x') == []

    def broken(cmd, timeout):
        raise OSError('no yt-dlp')
    monkeypatch.setattr(mf, '_run', broken)
    with pytest.raises(ValueError, match='could not run'):
        mf.search_themes('x')


def test_a_picked_url_is_taken_as_it_is(monkeypatch, tmp_path, db):
    calls = fake_ytdlp(monkeypatch)
    movie = tmp_path / 'Dune'
    movie.mkdir()
    (movie / 'theme.mp3').write_bytes(b'old')
    detail = {}
    assert mf.fetch_theme(movie, url='https://youtu.be/xyz', detail=detail) == 'done'   # replaces, no force needed
    cmd = calls[0]
    assert cmd[1] == 'https://youtu.be/xyz' and '--match-filter' not in cmd
    assert detail['query'] == 'https://youtu.be/xyz' and detail['replaced'] is True

    out = mf._theme_job(str(movie), None, url='https://youtu.be/xyz')
    assert out['status'] == 'done'
    row = db.get_theme_downloads()['items'][0]
    assert row['query'] == 'https://youtu.be/xyz' and row['forced'] is True

    fake_ytdlp(monkeypatch, write=False, returncode=1)
    detail = {}
    assert mf.fetch_theme(movie, url='https://youtu.be/bad', detail=detail) == 'not_found'
    assert detail['error'] == 'That video could not be fetched'


def test_request_theme_with_a_url(lib, movie_worker):
    (lib / 'A').mkdir()
    (lib / 'A' / 'theme.mp3').write_bytes(b'ID3')
    assert mf.request_theme(lib / 'A', 'A.mkv', url='https://y/1', download_id=7) is True
    assert movie_worker.jobs[0][2] == (str(lib / 'A'), 'A.mkv', False, 7, 'https://y/1')


def test_theme_target_of_a_download(lib, db):
    assert mf.theme_target(None) == (None, None)
    single = {'file': 'A.mkv', 'downloaded_from': 'vps', 'dest_base': str(lib), 'subfolder': 'A'}
    assert mf.theme_target(single) == (lib / 'A', 'A.mkv')
    assert mf.theme_target({'file': 'B.mkv', 'dest_base': str(lib)}) == (None, None)


def test_theme_changes_reach_the_downloads_list(db, lib, monkeypatch):
    import backend.web_app.base as base
    emitted = []
    monkeypatch.setattr(base, 'socketio', SimpleNamespace(emit=lambda e, d: emitted.append((e, d))))
    fake_ytdlp_picking(monkeypatch, ['aaa'])
    rec = db.add_download(file='A.mkv', status='done', downloaded_from='vps', message_id='uuid-a',
                          dest_base=str(lib), subfolder='A')
    mf._theme_job(str(lib / 'A'), 'A.mkv', download_id=rec['id'])
    assert [(e, d['message_id'], d['theme']['status']) for e, d in emitted] == [
        ('download:theme', 'uuid-a', 'running'), ('download:theme', 'uuid-a', 'done')]
    mf._emit_theme(None, {'x': 1})                        # nothing to tell
    mf._emit_theme(99999, {'x': 1})                       # gone
    assert len(emitted) == 2
    monkeypatch.setattr(base, 'socketio', SimpleNamespace(emit=lambda e, d: 1 / 0))
    mf._emit_theme(rec['id'], {'x': 1})                   # never raises


def test_latest_theme_per_download(db, tmp_path):
    a = db.add_download(file='A.mkv', status='done', message_id='a')
    b = db.add_download(file='B.mkv', status='done', message_id='b')
    db.add_theme_download(str(tmp_path / 'A'), download_id=a['id'], status='done', video_url='https://y/1')
    db.add_theme_download(str(tmp_path / 'A'), download_id=a['id'], status='not_found')     # a miss later
    db.add_theme_download(str(tmp_path / 'B'), download_id=b['id'], status='done', video_url='https://y/2')
    db.add_theme_download(str(tmp_path / 'B'), download_id=b['id'], status='running')
    latest = db.get_latest_themes([a['id'], b['id'], None])
    assert latest[a['id']]['status'] == 'done'           # the miss doesn't hide the theme there
    assert latest[b['id']]['status'] == 'running'        # a fetch in progress shows
    assert db.get_latest_themes([]) == {}


def test_the_downloads_list_carries_each_movies_theme(client, auth, db, tmp_path):
    a = db.add_download(file='A.mkv', status='done', message_id='a')
    db.add_download(file='B.mkv', status='done', message_id='b')
    db.add_theme_download(str(tmp_path / 'A'), download_id=a['id'], status='done',
                          video_url='https://y/1', video_title='A theme')
    items = {d['file']: d for d in client.get('/api/downloads', headers=auth).get_json()['downloads']}
    assert items['A.mkv']['theme']['video']['title'] == 'A theme'
    assert items['B.mkv']['theme'] is None


def test_the_pick_and_search_routes(client, auth, db, lib, movie_worker, monkeypatch):
    rec = db.add_download(file='Dune.2021.mkv', status='done', downloaded_from='vps', message_id='d',
                          dest_base=str(lib), subfolder='Dune.2021')
    flat = db.add_download(file='Flat.mkv', status='done', downloaded_from='vps', message_id='f',
                           dest_base=str(lib))
    searched = []

    def fake_search(query, limit=8):
        searched.append(query)
        return [{'id': 'a', 'title': 't', 'url': 'https://y/a', 'duration': 60, 'channel': None}]
    monkeypatch.setattr(mf, 'search_themes', fake_search)
    post = lambda path, body: client.post(path, headers=auth, json=body)

    body = post('/api/settings/folders/theme/search', {'download_id': rec['id']}).get_json()
    assert body['query'] == 'Dune 2021 theme song' and body['path'] == str(lib / 'Dune.2021')
    assert body['results'][0]['url'] == 'https://y/a'
    body = post('/api/settings/folders/theme/search', {'path': str(lib), 'query': 'my own words'}).get_json()
    assert searched[-1] == 'my own words'
    monkeypatch.setattr(mf, 'search_themes', lambda q, limit=8: (_ for _ in ()).throw(ValueError('blocked')))
    res = post('/api/settings/folders/theme/search', {'download_id': rec['id']})
    assert res.status_code == 502 and res.get_json()['error'] == 'blocked'
    (lib / '1080p').mkdir()
    assert post('/api/settings/folders/theme/search', {'path': str(lib / '1080p')}).status_code == 400

    res = post('/api/settings/folders/theme', {'download_id': rec['id'], 'url': 'https://y/a'})
    assert res.get_json()['started'] is True and res.get_json()['path'] == str(lib / 'Dune.2021')
    key, _fn, args = movie_worker.jobs[0]
    assert args == (str(lib / 'Dune.2021'), 'Dune.2021.mkv', True, rec['id'], 'https://y/a')
    assert post('/api/settings/folders/theme', {'download_id': rec['id'], 'url': 'ftp://x'}).status_code == 400
    assert post('/api/settings/folders/theme', {'download_id': flat['id']}).status_code == 400   # not in its own folder
    assert post('/api/settings/folders/theme', {'download_id': 'x'}).status_code == 404
    assert post('/api/settings/folders/theme', {'download_id': 999}).status_code == 404
    assert client.post('/api/settings/folders/theme/search', json={}).status_code == 401


def test_ytdlp_gets_node_and_ffmpeg_by_absolute_path_past_a_venv_only_path(monkeypatch, tmp_path):
    """The service runs with PATH = venv/bin: a bare "node"/"ffmpeg" isn't
    found there, so yt-dlp gets both by absolute path."""
    import backend.utils as u
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    for tool in ('node', 'ffmpeg'):
        f = bindir / tool
        f.write_text('#!/bin/sh\n')
        f.chmod(0o755)
    monkeypatch.setenv('PATH', str(tmp_path / 'venv-bin'))
    monkeypatch.setattr(u, '_TOOL_DIRS', (str(bindir),))
    assert u.ytdlp_tool_args() == ['--js-runtimes', f'node:{bindir}/node', '--ffmpeg-location', f'{bindir}/ffmpeg']
    monkeypatch.setattr(u, '_TOOL_DIRS', ())
    assert u.ytdlp_tool_args() == ['--js-runtimes', 'node']


def test_theme_fetch_and_search_pass_the_tool_paths(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(mf, 'ytdlp_tool_args', lambda: ['--ffmpeg-location', '/x/ffmpeg'])

    def fake_run(cmd, timeout):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 1, '', 'nothing')
    monkeypatch.setattr(mf, '_run', fake_run)
    mf.fetch_theme(tmp_path / 'Dune (2021)')
    with pytest.raises(ValueError):
        mf.search_themes('dune')
    assert all('/x/ffmpeg' in c for c in seen) and len(seen) == 2


# --- sync themes / stop -----------------------------------------------------

def test_sync_themes_queues_every_movie_folder_without_one_and_moves_nothing(lib, movie_worker):
    for name in ('A (2001)', 'B (2002)', 'C (2003)', 'Show S01E01'):
        (lib / name).mkdir()
        (lib / name / f'{name}.mkv').write_bytes(b'v')
    (lib / 'C (2003)' / 'theme.mp3').write_bytes(b'm')
    (lib / 'Empty').mkdir()
    (lib / 'Loose.mkv').write_bytes(b'v'); old(lib / 'Loose.mkv')
    out = mf.sync_themes(lib)
    assert out == {'themes': [str(lib / 'A (2001)'), str(lib / 'B (2002)')], 'started': 2}
    assert movie_worker.keys() == [('theme', str(lib / 'A (2001)')), ('theme', str(lib / 'B (2002)'))]
    assert (lib / 'Loose.mkv').exists()
    assert mf.sync_themes(lib)['started'] == 0          # already waiting
    assert mf.missing_themes(lib / 'nope') == []


def test_stop_drops_what_waits_and_kills_the_running_ytdlp():
    import threading
    worker = mf._Worker(workers=1)
    started, release, ran = threading.Event(), threading.Event(), []

    def slow():
        started.set()
        mf._run(['sleep', '30'], 60)       # killed by stop -> Cancelled

    assert worker.submit(('theme', '/m/A'), slow)
    assert started.wait(5)
    for _ in range(50):                    # until sleep is running
        if mf._procs:
            break
        time.sleep(0.05)
    assert worker.submit(('theme', '/m/B'), lambda: ran.append('B'))
    assert worker.submit(('event', '1'), lambda: (ran.append('event'), release.set()))
    out = worker.cancel()
    assert out == {'cancelled': 1, 'stopped': True}
    assert release.wait(5)
    assert ran == ['event']                # B was dropped, the bookkeeping ran
    snap = worker.snapshot()
    assert snap['recent'][0]['status'] == 'cancelled' and snap['current'] is None
    # A dropped key can be queued again and runs
    done = threading.Event()
    assert worker.submit(('theme', '/m/B'), done.set)
    assert done.wait(5)


def test_a_run_past_its_timeout_is_killed():
    with pytest.raises(subprocess.TimeoutExpired):
        mf._run(['sleep', '5'], 0.2)
    assert not mf._procs


def test_a_stopped_fetch_is_logged_as_cancelled(db, tmp_path, monkeypatch):
    def stopped(*a, **k):
        raise mf.Cancelled('Stopped')
    monkeypatch.setattr(mf, 'fetch_theme', stopped)
    with pytest.raises(mf.Cancelled):
        mf._theme_job(str(tmp_path / 'X'), 'X.mkv')
    row = db.get_theme_downloads()['items'][0]
    assert row['status'] == 'cancelled' and row['finished_at']


def test_the_sync_and_stop_routes(client, auth, lib, movie_worker):
    (lib / 'A (2001)').mkdir()
    (lib / 'A (2001)' / 'A.mkv').write_bytes(b'v')
    body = client.post('/api/settings/folders/sync-themes', headers=auth, json={'path': str(lib)}).get_json()
    assert body['started'] == 1 and body['themes'] == [str(lib / 'A (2001)')]
    assert body['queued'] == [{'kind': 'theme', 'target': str(lib / 'A (2001)')}]
    assert client.post('/api/settings/folders/sync-themes', headers=auth, json={'path': 'x'}).status_code == 400
    assert client.post('/api/settings/folders/sync-themes', headers=auth,
                       json={'path': str(lib / 'nope')}).status_code == 404
    body = client.post('/api/settings/folders/stop', headers=auth).get_json()
    assert body['cancelled'] == 1 and body['stopped'] is False and movie_worker.keys() == []


def test_three_jobs_run_at_once_and_one_folder_never_twice():
    import threading
    worker = mf._Worker()
    assert worker._workers == mf.WORKERS == 3
    gate, lock = threading.Event(), threading.Lock()
    live, peak, order = [0], [0], []

    def job(name):
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        gate.wait(5)
        with lock:
            live[0] -= 1
            order.append(name)

    for name in 'ABCD':
        assert worker.submit(('theme', f'/m/{name}'), job, name)
    deadline = time.time() + 5
    while len(worker.snapshot()['running']) < 3 and time.time() < deadline:
        time.sleep(0.02)
    snap = worker.snapshot()
    assert [j['target'] for j in snap['running']] == ['/m/A', '/m/B', '/m/C']
    assert [j['target'] for j in snap['queued']] == ['/m/D']
    # The same folder again, while A runs: queued, but waits for A
    assert worker.submit(('theme', '/m/A'), job, 'A2')
    gate.set()
    while len(worker.snapshot()['recent']) < 5 and time.time() < deadline:
        time.sleep(0.02)
    assert peak[0] == 3
    assert order.index('A') < order.index('A2')


def test_the_saved_theme_is_cut_to_a_minute_and_a_half_with_a_fade():
    assert mf._clip_args(0) == ['-t', '90', '-af', 'afade=t=out:st=86:d=4']
    # Mid-song: seek there and fade in too
    assert mf._clip_args(154) == ['-ss', '154.00', '-t', '90', '-af',
                                  'afade=t=in:st=0:d=1.5,afade=t=out:st=86:d=4']


# --- the most replayed part -------------------------------------------------

def _hm(values, duration):
    step = duration / len(values)
    return [{'start_time': i * step, 'end_time': (i + 1) * step, 'value': v} for i, v in enumerate(values)]


def test_the_most_replayed_stretch_not_the_single_top_point():
    # Interstellar's shape: rising to a climax in the last seconds
    heat = _hm([i / 99 for i in range(100)], 244)
    assert mf.most_replayed_start(heat, 244) == 154.0           # 154 + 90 = the end
    # A hump in the middle
    hump = _hm([0.1] * 40 + [1.0] * 20 + [0.1] * 40, 300)
    start = mf.most_replayed_start(hump, 300)
    assert 60 <= start <= 120 and start + 90 >= 180
    # Flat: the earliest start wins a tie
    assert mf.most_replayed_start(_hm([0.5] * 50, 200), 200) == 0.0
    # Shorter than the clip: from the top
    assert mf.most_replayed_start(_hm([0.2, 1.0], 80), 80) == 0.0


@pytest.mark.parametrize('heat', [None, [], 'junk', [{'nope': 1}], [{'start_time': 'x', 'end_time': 1, 'value': 1}],
                                  [{'start_time': 5, 'end_time': 5, 'value': 1}]])
def test_no_or_a_broken_heatmap_is_none(heat):
    assert mf.most_replayed_start(heat, 300) is None


def test_heatmap_parsed_from_ytdlp_output():
    out = 'DOWNLEE_THEME\tT\thttps://y/1\t200\tC\t1\nDOWNLEE_HEATMAP\t[{"start_time": 0, "end_time": 2, "value": 1}]\n'
    assert mf._heatmap(out) == [{'start_time': 0, 'end_time': 2, 'value': 1}]
    assert mf._heatmap('DOWNLEE_HEATMAP\tnull') is None
    assert mf._heatmap('DOWNLEE_HEATMAP\tNA') is None
    assert mf._heatmap('') is None


def _fake_fetch(monkeypatch, heatmap_line):
    seen = []

    def run(cmd, timeout):
        seen.append(cmd)
        out = Path(cmd[cmd.index('-o') + 1]).parent
        (out / 'theme.mp3').write_bytes(b'FULL')
        return SimpleNamespace(returncode=0, stderr='',
                               stdout=f'DOWNLEE_THEME\tT\thttps://y/1\t244\tC\tid1\n{heatmap_line}\n')
    monkeypatch.setattr(mf, '_run', run)
    return seen


def test_the_theme_starts_at_the_most_replayed_part(monkeypatch, tmp_path, movie_worker):
    heat = json.dumps(_hm([i / 99 for i in range(100)], 244))
    seen = _fake_fetch(monkeypatch, f'DOWNLEE_HEATMAP\t{heat}')
    detail = {}
    assert mf.fetch_theme(tmp_path / 'Interstellar (2014)', detail=detail) == 'done'
    assert movie_worker.cuts == [154.0]
    assert detail['clip_start'] == 154.0 and detail['clip_from'] == 'most_replayed'
    assert 'after_move:DOWNLEE_HEATMAP\t%(heatmap)j' in seen[0]
    assert '--postprocessor-args' not in seen[0]                 # the full song is downloaded, then cut


def test_no_heatmap_or_a_failed_cut_starts_at_zero(monkeypatch, tmp_path, movie_worker):
    _fake_fetch(monkeypatch, 'DOWNLEE_HEATMAP\tnull')
    detail = {}
    assert mf.fetch_theme(tmp_path / 'A (2001)', detail=detail) == 'done'
    assert movie_worker.cuts == [0] and detail['clip_from'] == 'start' and detail['clip_start'] == 0

    # The cut from the replayed part fails: from 0:00 instead
    heat = json.dumps(_hm([i / 99 for i in range(100)], 244))
    _fake_fetch(monkeypatch, f'DOWNLEE_HEATMAP\t{heat}')
    cuts = []

    def flaky(source, target, start):
        cuts.append(start)
        if start:
            return False
        target.write_bytes(b'CLIP')
        return True
    monkeypatch.setattr(mf, '_cut', flaky)
    detail = {}
    assert mf.fetch_theme(tmp_path / 'B (2002)', detail=detail) == 'done'
    assert cuts == [154.0, 0] and detail['clip_from'] == 'start'
    assert (tmp_path / 'B (2002)' / 'theme.mp3').read_bytes() == b'CLIP'

    # ffmpeg failing outright keeps the whole song rather than nothing
    monkeypatch.setattr(mf, '_cut', lambda *a: False)
    assert mf.fetch_theme(tmp_path / 'C (2003)') == 'done'
    assert (tmp_path / 'C (2003)' / 'theme.mp3').read_bytes() == b'FULL'


def test_the_clip_is_logged(db, tmp_path, monkeypatch, movie_worker):
    heat = json.dumps(_hm([i / 99 for i in range(100)], 244))
    _fake_fetch(monkeypatch, f'DOWNLEE_HEATMAP\t{heat}')
    mf._theme_job(str(tmp_path / 'Interstellar (2014)'))
    row = db.get_theme_downloads()['items'][0]
    assert row['clip_start'] == 154.0 and row['clip_from'] == 'most_replayed'


@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'), reason='needs ffmpeg')
def test_the_real_cut(tmp_path):
    full = tmp_path / 'full.mp3'
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=200',
                    '-c:a', 'libmp3lame', str(full)], check=True)
    out = tmp_path / 'clip.mp3'
    assert _REAL_CUT(full, out, 100)
    length = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0',
                                   str(out)], capture_output=True, text=True).stdout)
    assert 89 <= length <= 91
    assert not _REAL_CUT(tmp_path / 'missing.mp3', tmp_path / 'x.mp3', 0)


def test_running_fetches_lead_the_history_and_a_restart_ends_them(db, tmp_path):
    import backend.database as database
    old_run = db.add_theme_download('/m/Old', status='running')
    db.add_theme_download('/m/Done', status='done')
    items = db.get_theme_downloads()['items']
    assert [r['movie_dir'] for r in items] == ['/m/Old', '/m/Done']      # running first, even if older
    # The process that ran it is gone: a new start marks it interrupted
    again = database.DatabaseManager(f'sqlite:///{tmp_path / "t.db"}')
    row = [r for r in again.get_theme_downloads()['items'] if r['id'] == old_run['id']][0]
    assert row['status'] == 'cancelled' and row['error'] == 'Interrupted by a restart' and row['finished_at']


def test_a_hidden_torrent_clients_folder_is_secured(client, auth, db, tmp_path):
    base, to6 = tmp_path / 'base', tmp_path / 'To6'
    base.mkdir(); to6.mkdir()
    db.set_setting('torrent_config', json.dumps({
        'qbittorrent': {'url': 'http://q', 'local_dir': str(base), 'hidden': True},
        'transmission': {'url': 'http://t', 'local_dir': str(to6), 'hidden': False}}))
    shown = {f['path']: f for f in client.get('/api/settings/folders', headers=auth).get_json()['folders']}
    assert str(base) not in shown and shown[str(to6)]['sources'] == ['transmission']
    unlocked = {f['path']: f for f in
                client.get('/api/settings/folders?include_hidden=1', headers=auth).get_json()['folders']}
    assert unlocked[str(base)]['sources'] == ['qbittorrent']


# --- the daily theme sync ---------------------------------------------------

def test_a_theme_whose_movie_was_deleted_goes_and_its_empty_folder_too(lib, db):
    gone, kept, extras, arriving, active = (lib / n for n in ('Gone', 'Kept', 'Extras', 'Arriving', 'Active'))
    for d in (gone, kept, extras, arriving, active):
        d.mkdir()
        (d / 'theme.mp3').write_bytes(b'm')
    (kept / 'Kept.mkv').write_bytes(b'v')
    (extras / 'poster.jpg').write_bytes(b'p')                 # movie gone, other files stay
    (arriving / 'Arriving.mp4.part').write_bytes(b'v')        # still downloading
    active_path = {str(active / 'Active.mkv')}
    out = mf.remove_orphan_themes(lib, active=active_path)
    assert out == {'themes_removed': [str(extras), str(gone)], 'folders_removed': [str(gone)]}
    assert not gone.exists() and (extras / 'poster.jpg').exists() and not (extras / 'theme.mp3').exists()
    for d in (kept, arriving, active):
        assert (d / 'theme.mp3').exists()
    assert mf.remove_orphan_themes(lib / 'nope') == {'themes_removed': [], 'folders_removed': []}


def test_resync_all_cleans_then_fills_every_movie_library(tmp_path, db, movie_worker):
    a, b, off = tmp_path / 'A', tmp_path / 'B', tmp_path / 'Off'
    for f in (a, b, off):
        f.mkdir()
    mf.set_options(a, movie_folders=True, theme_song=True)                      # themes only
    mf.set_options(b, movie_folders=True, theme_song=True, include_existing=True)
    (a / 'Dead').mkdir(); (a / 'Dead' / 'theme.mp3').write_bytes(b'm')
    (a / 'Live (2001)').mkdir(); (a / 'Live (2001)' / 'Live.mkv').write_bytes(b'v')
    (b / 'Loose.mkv').write_bytes(b'v'); old(b / 'Loose.mkv')
    (off / 'Dead').mkdir(); (off / 'Dead' / 'theme.mp3').write_bytes(b'm')     # no options: untouched
    stats = mf.resync_all()
    assert stats == {'folders': 2, 'themes_removed': 1, 'folders_removed': 1, 'moved': 1, 'themes_queued': 2}
    assert not (a / 'Dead').exists() and (off / 'Dead' / 'theme.mp3').exists()
    assert (b / 'Loose' / 'Loose.mkv').exists()
    assert sorted(k[1] for k in movie_worker.keys() if k[0] == 'theme') == [str(a / 'Live (2001)'), str(b / 'Loose')]


def test_the_theme_sync_job_is_on_daily_by_default_and_has_a_route(client, auth, db, monkeypatch):
    from backend import jobs
    sched = jobs.read_schedules()['theme_sync']
    assert sched['enabled'] is True and sched['time'] == '04:00' and sched['days'] == jobs.ALL_DAYS
    assert jobs.read_schedules()['check_files']['enabled'] is False          # others stay off
    jobs.save_schedule('theme_sync', enabled=False)
    assert jobs.read_schedules()['theme_sync']['enabled'] is False           # a choice sticks
    monkeypatch.setattr(mf, 'resync_all', lambda: {'folders': 2, 'themes_removed': 3, 'folders_removed': 1,
                                                   'moved': 0, 'themes_queued': 4})
    body = client.post('/api/jobs/theme-sync', headers=auth).get_json()
    assert body['themes_removed'] == 3
    summary = jobs.read_schedules()['theme_sync']['last_summary']
    assert summary == '2 folders, 3 themes of deleted movies removed, 1 empty folders removed, 4 themes queued'
    assert jobs._summarize_theme_sync({'folders': 1}) == '1 folder; nothing to do'
