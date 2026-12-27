"""Audio-only downloads (backend/audio.py and its part of the yt-dlp handler).
yt-dlp is a stub that writes what the real one would into the work folder."""
import asyncio
import json
import os
import signal
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from backend import audio, disk_guard, download_rename, media_servers, movie_folders
from backend import ytdlp_handler as yh
from backend.config import DOWNLOAD_DIR
from backend.web_app.routes.folder_options import configured_destinations
from tests.test_ytdlp_handler import LOOP, StubProcess, dl, scheduled, sock, spawn  # noqa: F401 - fixtures

MP3 = {'format': 'mp3', 'quality': 'best'}


@pytest.fixture
def music(db, tmp_path):
    folder = tmp_path / 'Music'
    folder.mkdir()
    audio.save_settings({'folder': str(folder)})
    return folder


def song(db, folder, file='Song.mp3', message_id='a-1', **over):
    fields = {'status': 'downloading', 'downloaded_from': 'youtube', 'url': 'https://youtube.com/1',
              'dest_base': str(folder), 'audio': 'mp3:best', **over}
    return db.add_download(file=file, message_id=message_id, **fields)


def row(db, message_id='a-1'):
    return db.get_download_by_message_id(message_id)


def made(d, name='audio.1.mp3', data=b'song'):
    """Lines of a run that ends with `name` in the work folder."""
    path = audio.work_dir(d) / name
    return [lambda: path.write_bytes(data), f'{audio.MARKER}{path}\n']


# --- settings ---------------------------------------------------------------

def test_settings_default_to_a_music_folder_and_survive_a_broken_blob(db):
    assert audio.get_settings() == {'folder': None, 'format': 'mp3', 'quality': 'best'}
    assert audio.music_folder() == str(DOWNLOAD_DIR / 'Music')
    for blob in ('nope', '[]', '{"folder": 3, "format": "ogg", "quality": 9}'):
        db.set_setting(audio.SETTING_KEY, blob)
        assert audio.get_settings() == audio.DEFAULTS


def test_the_settings_api_saves_what_is_sent_and_keeps_the_rest(client, auth, tmp_path):
    def put(body):
        return client.put('/api/settings/audio', headers=auth, json=body)
    assert put({'folder': f'{tmp_path}/', 'quality': '192'}).get_json()['folder'] == str(tmp_path)
    body = put({'format': 'm4a'}).get_json()
    assert (body['folder'], body['format'], body['quality'], body['is_default'], body['problem']) == \
        (str(tmp_path), 'm4a', '192', False, None)
    assert put({'folder': None}).get_json()['is_default'] is True
    assert client.get('/api/settings/audio', headers=auth).get_json()['format'] == 'm4a'
    for bad in ([], {'format': 'flac'}, {'quality': 320}, {'nope': 1}):
        assert put(bad).status_code == 400
    assert client.get('/api/settings/audio').status_code == 401


def test_a_folder_has_to_be_a_writable_one_of_the_users(db, tmp_path):
    (tmp_path / 'file').write_text('')
    (tmp_path / 'link').symlink_to('/etc')
    closed = tmp_path / 'closed'
    closed.mkdir(mode=0o500)
    for bad, why in ((None, 'full path'), ('Music', 'full path'), ('vps:/x', 'full path'), ('/', 'operating system'),
                     ('/usr/share', 'operating system'), (f'{tmp_path}/link', 'operating system'),
                     (f'{tmp_path}/../../../../../etc', 'operating system'),
                     (f'{tmp_path}/file', 'not a folder'), (f'{tmp_path}/gone', 'mounted')):
        with pytest.raises(audio.AudioError, match=why):
            audio.check_folder(bad)
    if os.geteuid():
        with pytest.raises(audio.AudioError, match='not writable'):
            audio.check_folder(str(closed))


def test_the_music_folder_is_a_destination_but_not_a_movie_folder(db, client, auth, music):
    assert {'path': str(music), 'sources': ['Audio'], 'exists': True} in configured_destinations()
    roots = client.get('/api/files/roots', headers=auth).get_json()['roots']
    assert [r['path'] for r in roots if r['group'] == 'configured' and 'Audio' in json.dumps(r)] == [str(music)]
    disks = client.get('/api/settings/disk-guard', headers=auth).get_json()['disks']
    assert any('Audio' in d['sources'] for d in disks)
    defaults = client.get('/api/duplicates', headers=auth).get_json()['defaults']
    assert str(music) in [d['path'] for d in defaults]
    assert client.get('/api/settings/folders', headers=auth).get_json()['folders'] == []


# --- what is asked for ------------------------------------------------------

def test_a_request_is_filled_in_from_the_settings(db, music, tmp_path):
    audio.save_settings({'format': 'm4a', 'quality': '256'})
    assert audio.parse_request({}, 'youtube') == {'format': 'm4a', 'quality': '256', 'folder': str(music)}
    assert audio.parse_request({'format': 'mp3', 'folder': str(tmp_path)}, 'youtube') == \
        {'format': 'mp3', 'quality': '256', 'folder': str(tmp_path)}
    for bad in ('mp3', {'format': 'wav'}, {'quality': '64'}, {'folder': '/etc'}):
        with pytest.raises(audio.AudioError):
            audio.parse_request(bad, 'youtube')
    music.rmdir()
    with pytest.raises(audio.AudioError, match='mounted.*Settings'):
        audio.parse_request({}, 'youtube')


def test_a_secured_source_keeps_its_audio_in_its_own_folder(db, music, tmp_path):
    private = tmp_path / 'Private'
    db.add_download_type_map('secret', is_secured=True, folder=str(private))
    db.add_download_type_map('homeless', is_secured=True)
    db.add_download_type_map('plain', folder=str(tmp_path / 'Plain'))
    assert audio.folder_for('secret') == str(private)
    assert audio.folder_for('homeless') == str(DOWNLOAD_DIR / 'Videos')
    assert audio.folder_for('plain') == str(music)
    assert audio.parse_request({'folder': str(music)}, 'secret')['folder'] == str(music)


VIDEO = {'format_id': 'v', 'ext': 'mp4', 'vcodec': 'avc1', 'acodec': 'none', 'height': 720}
OPUS = {'format_id': 'o', 'ext': 'webm', 'vcodec': 'none', 'acodec': 'opus', 'filesize': 500}
AAC = {'format_id': 'a', 'ext': 'm4a', 'vcodec': 'none', 'acodec': 'mp4a.40.2', 'tbr': 80}


@pytest.mark.parametrize('info, expected', [
    ({'formats': [VIDEO]}, None),
    ({'formats': [{'ext': 'mhtml'}, VIDEO]}, None),
    ({'duration': 100, 'formats': [AAC, OPUS, VIDEO]},
     {'aac': True, 'only': False, 'size': {'mp3': 500, 'm4a': 1_000_000}}),
    ({'formats': [OPUS]}, {'aac': False, 'only': True, 'size': {'mp3': 500, 'm4a': 500}}),
    # a plain file link: nothing is known, so it is offered
    ({'ext': 'mp4', 'filesize_approx': 9}, {'aac': False, 'only': False, 'size': {'mp3': 9, 'm4a': 9}}),
])
def test_what_a_link_has_to_offer(db, music, info, expected):
    assert audio.describe(info, 'youtube') == (expected and {**expected, 'folder': str(music)})


def test_the_command_copies_aac_and_only_treats_the_sound(tmp_path):
    def args(fmt, quality='best'):
        return audio.ytdlp_args({'format': fmt, 'quality': quality}, tmp_path / '100% x')
    mp3, m4a = args('mp3'), args('m4a')
    assert mp3[mp3.index('-f') + 1] == 'ba/b' and mp3[mp3.index('--audio-quality') + 1] == '0'
    assert m4a[m4a.index('-f') + 1].startswith('ba[acodec~=') and m4a[m4a.index('--audio-quality') + 1] == '256K'
    assert args('mp3', '192')[args('mp3').index('--audio-quality') + 1] == '192K'
    assert mp3[mp3.index('-o') + 1] == f'{tmp_path}/100%% x/audio.%(format_id)s.%(ext)s'


# --- adding one ---------------------------------------------------------------

def test_adding_one_records_the_final_name_the_choice_and_the_folder(dl, db, music, scheduled):  # noqa: F811
    db.add_rename_rule(name='dots', pattern=r'\.', replacement=' ')
    movie_folders.set_options(str(music), movie_folders=True, theme_song=True)
    (music / 'My Song.mp3').write_bytes(b'another one')
    d = dl.start_download('https://youtube.com/1', LOOP, title='My.Song', ext='mp4', format_id='137', resolution='1080p',
                          filesize=5, audio={**MP3, 'folder': str(music)})
    assert (d['file'], d['audio'], d['dest_base'], d['subfolder'], d['format_id'], d['format_height']) == \
        ('My Song (2).mp3', MP3, str(music), None, None, None)
    assert len(scheduled) == 1   # the download, and no screenshot job


def test_a_scheduled_one_keeps_its_choice(dl, db, music, scheduled):  # noqa: F811
    d = dl.start_download('https://youtube.com/1', LOOP, title='Later', start_at=datetime.utcnow() + timedelta(hours=1),
                          audio={'format': 'm4a', 'quality': '128', 'folder': str(music)})
    audio.save_settings({'folder': None, 'format': 'mp3'})
    assert scheduled == [] and d['status'] == 'waiting'
    assert row(db, d['message_id'])['audio'] == {'format': 'm4a', 'quality': '128'}
    assert row(db, d['message_id'])['dest_base'] == str(music)


def test_the_route_refuses_a_bad_folder_and_passes_a_good_one_on(app, client, auth, music):
    class Handler:
        get_domain = staticmethod(lambda url: 'youtube')

        def start_download(self, url, loop, **kw):
            self.audio = kw['audio']
            return {'message_id': 'x'}
    app.ytdlp_downloader, app.event_loop = Handler(), object()

    def post(sound):
        return client.post('/api/url/download', headers=auth, json={'url': 'https://youtube.com/1', 'audio': sound})
    assert post({'folder': '/etc'}).status_code == 400
    assert post({'quality': '320'}).status_code == 200
    assert app.ytdlp_downloader.audio == {'format': 'mp3', 'quality': '320', 'folder': str(music)}


# --- running it ----------------------------------------------------------------

def test_a_run_ends_with_the_song_in_place_and_nothing_else(dl, db, sock, spawn, music):  # noqa: F811
    d = song(db, music)
    during = []
    spawn.process = StubProcess([
        '[download] Destination: /w/audio.1.webm\n',
        '[download]  100.0% of 2.00MiB at 1.00MiB/s ETA 00:00\n',
        lambda: during.append(row(db)),
        '[download] 100% of 2.00MiB in 00:02\n',
        lambda: during.append(row(db)),
        '[ExtractAudio] Destination: /w/audio.1.mp3\n', *made(d)])
    asyncio.run(dl.download(d['url'], 'a-1', None, 'Song'))
    assert during[0]['progress'] == 98.9 and during[0]['file'] == 'Song.mp3'
    assert (during[1]['progress'], during[1]['speed'], during[1]['downloaded_bytes']) == (99, 0, 2 * 1024 ** 2)
    done = row(db)
    assert (done['status'], done['file'], done['total_bytes'], done['downloaded_bytes']) == ('done', 'Song.mp3', 4, 4)
    assert os.listdir(music) == ['Song.mp3']
    assert sock.of('download:progress')[-1]['total_bytes'] == 4
    assert '-x' in spawn.cmds[0] and spawn.cmds[0].count('-o') == 1
    assert sock.of('download:renamed') == []


def test_a_cover_that_fails_is_not_a_failure(dl, db, spawn, music):  # noqa: F811
    d = song(db, music)
    spawn.process = StubProcess([*made(d), 'ERROR: Unable to embed using ffprobe & ffmpeg; no\n'], returncode=1)
    asyncio.run(dl.download(d['url'], 'a-1'))
    assert row(db)['status'] == 'done' and row(db)['error'] is None


@pytest.mark.parametrize('lines, reason', [
    (['ERROR: unable to convert thumbnail\n', 'ERROR: [x] 1: HTTP Error 403\n'], '[x] 1: HTTP Error 403'),
    ([], 'yt-dlp ended without a file'),
])
def test_a_failure_says_why_and_never_opens_a_browser(dl, db, spawn, music, lines, reason):  # noqa: F811
    d = song(db, music)
    spawn.process = StubProcess([lambda: (audio.work_dir(d) / 'audio.1.webm.part').write_bytes(b'x'), *lines], returncode=1)
    asyncio.run(dl.download(d['url'], 'a-1'))
    assert (row(db)['status'], row(db)['error']) == ('failed', reason)
    assert audio.bytes_there(d) == 1   # for the retry


def test_a_link_without_sound_leaves_nothing_behind(dl, db, spawn, music):  # noqa: F811
    d = song(db, music)
    spawn.process = StubProcess(['ERROR: WARNING: unable to obtain file audio codec with ffprobe\n',
                                 *made(d, 'audio.1.mp4')], returncode=1)
    asyncio.run(dl.download(d['url'], 'a-1'))
    assert (row(db)['error'], row(db)['progress']) == (audio.NO_SOUND, 0)
    assert os.listdir(music) == []


def test_a_name_taken_meanwhile_is_not_overwritten(dl, db, sock, spawn, music):  # noqa: F811
    d = song(db, music)
    (music / 'Song.mp3').write_bytes(b'somebody else')
    spawn.process = StubProcess(made(d))
    asyncio.run(dl.download(d['url'], 'a-1'))
    assert (music / 'Song.mp3').read_bytes() == b'somebody else'
    assert row(db)['file'] == 'Song (2).mp3' and (music / 'Song (2).mp3').read_bytes() == b'song'
    assert sock.of('download:renamed')[0]['file'] == 'Song (2).mp3'


def test_a_missing_disk_fails_it_instead_of_filling_the_system_one(dl, db, spawn, tmp_path):  # noqa: F811
    d = song(db, tmp_path / 'usb' / 'Music')
    asyncio.run(dl.download(d['url'], 'a-1'))
    assert row(db)['status'] == 'failed' and 'mounted' in row(db)['error']
    assert spawn.cmds == [] and not (tmp_path / 'usb').exists()


def test_a_restart_drops_what_a_cut_off_conversion_wrote(db, music):
    d = song(db, music)
    work = audio.prepare(d)
    for name in ('audio.1.webm', 'audio.1.mp3', 'audio.1.temp.mp3', 'audio.1.jpg', 'audio.2.webm.part'):
        (work / name).write_bytes(b'x')
    audio.prepare(d)
    assert sorted(os.listdir(work)) == ['audio.1.jpg', 'audio.1.webm', 'audio.2.webm.part']
    # Converted, and stopped while it was tagged: that one is whole
    (work / 'audio.1.webm').unlink()
    for name in ('audio.1.mp3', 'audio.1.meta'):
        (work / name).write_bytes(b'x')
    audio.prepare(d)
    assert (work / 'audio.1.mp3').exists()


def test_a_resume_keeps_format_and_folder_and_starts_below_converting(dl, db, spawn, music, scheduled):  # noqa: F811
    d = song(db, music, status='stopped', progress=99, audio='m4a:192')
    audio.save_settings({'folder': None, 'format': 'mp3', 'quality': 'best'})
    assert dl.resume_download(d, LOOP) is True
    seen = []
    spawn.process = StubProcess([lambda: seen.append(row(db)['progress']), *made(d, 'audio.1.m4a')])
    asyncio.run(dl.download(d['url'], 'a-1'))
    cmd = spawn.cmds[0]
    assert cmd[cmd.index('--audio-format') + 1] == 'm4a' and cmd[cmd.index('--audio-quality') + 1] == '192K'
    assert seen == [98.9] and row(db)['status'] == 'done'


def test_stopping_takes_its_ffmpeg_along_and_a_deleted_one_is_cleared(dl, db, spawn, music, monkeypatch):  # noqa: F811
    d = song(db, music)
    killed = []
    monkeypatch.setattr(yh.os, 'killpg', lambda pid, sig: killed.append((pid, sig)))
    spawn.process = StubProcess(made(d)[:1], block=True)

    async def scenario():
        task = asyncio.create_task(dl.download(d['url'], 'a-1'))
        await asyncio.sleep(0.05)
        db.delete_download_by_message_id('a-1')
        dl.stop_download('a-1')
        task.cancel()
        await task
    asyncio.run(scenario())
    assert killed == [(4242, signal.SIGTERM), (4242, signal.SIGTERM), (4242, signal.SIGKILL)]
    assert os.listdir(music) == []


# --- the rest of the app --------------------------------------------------------

def test_deleting_an_unfinished_one_spares_the_song_of_that_name(client, auth, db, music):
    d = song(db, music, status='stopped')
    (audio.prepare(d) / 'audio.1.webm.part').write_bytes(b'x')
    (music / 'Song.mp3').write_bytes(b'mine')
    res = client.post('/api/delete', headers=auth, json={'message_id': 'a-1', 'delete_file': True})
    assert res.status_code == 200 and os.listdir(music) == ['Song.mp3']


def test_a_finished_one_opens_like_any_file_and_can_be_deleted(client, auth, db, music):
    d = song(db, music, status='done')
    (music / 'Song.mp3').write_bytes(b'mine')
    seen = client.get(f"/api/video/check/{d['id']}", headers=auth).get_json()
    assert (seen['kind'], seen['path']) == ('file', str(music / 'Song.mp3'))
    listed = client.get('/api/downloads', headers=auth).get_json()['downloads'][0]
    assert listed['dest_folder'] == str(music) and listed['audio'] == MP3
    client.post('/api/delete', headers=auth, json={'message_id': 'a-1', 'delete_file': True})
    assert os.listdir(music) == []


def test_it_is_never_a_movie_but_media_servers_hear_of_it(db, music, movie_worker, media_worker, monkeypatch):
    movie_folders.set_options(str(music), movie_folders=True, theme_song=True, include_existing=True)
    asked, told = [], []
    monkeypatch.setattr(movie_folders, 'request_theme', lambda *a, **k: asked.append(a))
    monkeypatch.setattr(movie_folders, 'request_organize', lambda *a: asked.append(a))
    monkeypatch.setattr(media_servers, 'download_finished', told.append)
    d = song(db, music, status='done')
    movie_folders.handle_event(d, 'done')
    movie_folders.download_event('a-1', 'done')
    assert asked == [] and told == ['a-1']


def test_the_disk_guard_counts_what_is_in_the_work_folder(db, music):
    d = song(db, music, status='waiting')
    assert disk_guard._bytes_there(music, d) == 0
    (audio.prepare(d) / 'audio.1.webm.part').write_bytes(b'12345')
    (music / 'Song.mp3').write_bytes(b'another song')
    assert disk_guard._bytes_there(music, d) == 5


def test_a_rename_sees_its_work_folder_not_a_song_of_its_name(db, music):
    song(db, music, status='stopped')
    record = db.get_download_locations()[0]
    (music / 'Song.mp3').write_bytes(b'another song')
    specs = download_rename._Specs(db)
    assert download_rename._unfinished_paths(record, specs) == []
    work = audio.prepare(row(db))
    assert download_rename._unfinished_paths(record, specs) == [work]


def test_records_without_audio_have_no_work_folder(db):
    assert audio.decode(None) is None and audio.decode('wav:1') is None
    assert audio.decode('mp3:loud') == MP3
    assert audio.work_dir({'message_id': 'x', 'dest_base': '/x'}) is None
    assert audio.work_dir({'message_id': '../x', 'dest_base': '/x', 'audio': MP3}) is None
    assert Path(audio.default_folder()).parent == DOWNLOAD_DIR


def test_a_failure_is_explained_like_any_other(dl, db, spawn, music):  # noqa: F811
    from backend.errors import explain
    song(db, music)
    spawn.process = StubProcess(
        ['WARNING: [youtube] The provided YouTube account cookies are no longer valid. They have likely been rotated\n',
         "ERROR: [youtube] abc: Sign in to confirm you're not a bot\n"], returncode=1)
    asyncio.run(dl.download('https://youtube.com/1', 'a-1'))
    assert row(db)['status'] == 'failed' and 'not a bot' in row(db)['error']
    assert explain(row(db)['error'], 'youtube')['code'] == 'cookies_expired'
