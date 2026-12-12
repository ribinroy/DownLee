"""Movie folders + theme songs (backend/movie_folders.py): the per-folder
options, where a download lands, organising what is already there, the theme
fetch (yt-dlp faked) and the routes behind Settings -> Folders."""
import json
import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import movie_folders as mf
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
    assert movie_worker.jobs[0][2] == (str(lib / 'Dune.2021'), 'Dune.2021.mkv')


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
