"""Errors in plain words (backend/errors.py).

The messages are whole and real: built by the installed libraries' own
exception classes where those exist, else copied from yt-dlp's output. Each is
checked against the *code* it must get, and the lookalikes that must get none.
"""
import re
from pathlib import Path

import pytest
from paramiko.ssh_exception import BadAuthenticationType, NoValidConnectionsError
from telethon import errors as tg_errors
from telethon.errors import rpcerrorlist as rpc
from yt_dlp.utils import ExtractorError, GeoRestrictedError, UnsupportedError

from backend import errors

HINT = ('Use --cookies-from-browser or --cookies for the authentication. '
        'See  https://github.com/yt-dlp/yt-dlp/wiki/FAQ#how-do-i-pass-cookies-to-yt-dlp  '
        'for how to manually pass cookies')
YT_HINT = (f'{HINT}. Also see  https://github.com/yt-dlp/yt-dlp/wiki/Extractors#exporting-youtube-cookies  '
           'for tips on effectively exporting YouTube cookies')


def yt(message, ie='youtube', video_id='dQw4w9WgXcQ', expected=True):
    return f'ERROR: {ExtractorError(message, expected=expected, ie=ie, video_id=video_id)}'


def code(message, source='youtube'):
    info = errors.explain(message, source)
    return info and info['code']


# --- yt-dlp -----------------------------------------------------------------

@pytest.mark.parametrize('message, expected', [
    # Copied from yt-dlp 2026.12.12 run against a local server
    ('ERROR: [generic] 401: Unable to download webpage: HTTP Error 401: Unauthorized (caused by <HTTPError 401: Unauthorized>)', 'login_needed'),
    ('ERROR: [generic] 403: Unable to download webpage: HTTP Error 403: Forbidden (caused by <HTTPError 403: Forbidden>)', 'http_403'),
    ('ERROR: [generic] 404: Unable to download webpage: HTTP Error 404: Not Found (caused by <HTTPError 404: Not Found>)', 'http_404'),
    ('ERROR: [generic] 410: Unable to download webpage: HTTP Error 410: Gone (caused by <HTTPError 410: Gone>)', 'http_404'),
    ('ERROR: [generic] 429: Unable to download webpage: HTTP Error 429: Too Many Requests (caused by <HTTPError 429: Too Many Requests>)', 'rate_limited'),
    ('ERROR: [generic] 503: Unable to download webpage: HTTP Error 503: Service Unavailable (caused by <HTTPError 503: Service Unavailable>)', 'http_5xx'),
    ('ERROR: unable to download video data: HTTP Error 403: Forbidden', 'stream_refused'),
    ('ERROR: [generic] v: Requested format is not available. Use --list-formats for a list of available formats', 'format_gone'),
    ("ERROR: unable to open for writing: [Errno 13] Permission denied: '/mnt/media/Private video.mp4.part'", 'no_permission'),
    ("ERROR: Unable to create directory: [Errno 13] Permission denied: '/mnt/media/x'", 'no_permission'),
    ("ERROR: unable to open for writing: [Errno 30] Read-only file system: '/mnt/media/x.part'", 'read_only'),
    ('ERROR: unable to write data: [Errno 28] No space left on device', 'disk_full'),
    ('ERROR: unable to write data: [Errno 122] Disk quota exceeded', 'disk_quota'),
    ("ERROR: [generic] x: Unable to download webpage: <urllib3.connection.HTTPConnection object at 0x74bf>: Failed to establish a new connection: [Errno 111] Connection refused (caused by TransportError('...'))", 'connection'),
    ("ERROR: [generic] x: Unable to download webpage: <urllib3.connection.HTTPConnection object at 0x7b8d>: Failed to resolve 'nope.invalid' ([Errno -2] Name or service not known)", 'host_unknown'),
    ("ERROR: [generic] x: Unable to download webpage: <urllib3.connection.HTTPSConnection object at 0x7b8d>: Failed to resolve 'www.youtube.com' ([Errno -3] Temporary failure in name resolution)", 'offline'),
    ("ERROR: [generic] x: Unable to download webpage: (<urllib3.connection.HTTPConnection object at 0x7e45>, 'Connection to 10.255.255.1 timed out. (connect timeout=3.0)')", 'timeout'),
    ('ERROR: content too short (expected 5000 bytes and served 1200)', 'connection'),
    ("ERROR: [generic] 'private video' is not a valid URL", 'not_a_link'),
    ('ERROR: Cookies file must be Netscape formatted, not JSON. See  https://github.com/yt-dlp/yt-dlp/wiki/FAQ#how-do-i-pass-cookies-to-yt-dlp', 'cookies_format'),
    ("ERROR: 'cookies.txt' does not look like a Netscape format cookies file", 'cookies_format'),
    ('ERROR: Postprocessing: ffmpeg not found. Please install or provide the path using --ffmpeg-location', 'ffmpeg_missing'),
    ('ERROR: Postprocessing: ffprobe and ffmpeg not found. Please install or provide the path using --ffmpeg-location', 'ffmpeg_missing'),
    # YouTube's own reasons, as yt-dlp passes them on
    (yt(f"Sign in to confirm you're not a bot. {YT_HINT}"), 'bot_check'),
    (yt(f'Sign in to confirm you\u2019re not a bot. {YT_HINT}'), 'bot_check'),
    (yt(f'Sign in to confirm your age. This video may be inappropriate for some users. {YT_HINT}'), 'age_restricted'),
    (yt(f"Private video. Sign in if you've been granted access to this video. {YT_HINT}"), 'private'),
    (yt("Join this channel to get access to members-only content like this video, and other exclusive perks."), 'paid'),
    (yt('Video unavailable'), 'unavailable'),
    (yt('Video unavailable. This video is not available'), 'unavailable'),
    (yt('Video unavailable. This video has been removed by the uploader'), 'removed'),
    (yt('Video unavailable. This video is no longer available because the YouTube account associated with this video has been terminated.'), 'removed'),
    (yt('Video unavailable. This video contains content from SME, who has blocked it in your country on copyright grounds'), 'geo_blocked'),
    (yt("This content isn't available, try again later. The current session has been rate-limited by YouTube for up to an hour. It is recommended to use `-t sleep` to add a delay between video requests"), 'rate_limited'),
    (yt('This live event will begin in 3 hours.'), 'not_started'),
    (yt('Premieres in 12 minutes'), 'not_started'),
    (yt('This video is DRM protected'), 'drm'),
    # Other sites
    (yt(f'This video is only available for registered users. {HINT}', ie='vimeo'), 'login_needed'),
    (yt(f'NSFW tweet requires authentication. {HINT}', ie='twitter'), 'login_needed'),
    (yt(f'This video is age-restricted and requires authentication. {HINT}', ie='facebook'), 'age_restricted'),
    (yt('This video is only available for premium users'), 'paid'),
    (yt(f'This video is only available for registered users with the appropriate subscription. {HINT}'), 'paid'),
    (yt('This video requires a subscription'), 'paid'),
    (yt('Video 123 is no longer available, because it has been deleted.', ie='vk'), 'removed'),
    (yt('Your IP address is blocked from accessing this post', ie='TikTok'), 'ip_blocked'),
    (yt('Got HTTP Error 403 caused by Cloudflare anti-bot challenge; try again with  --extractor-args "generic:impersonate"', ie='generic'), 'bot_check'),
    (yt('Unable to extract video info', expected=False), 'ytdlp_outdated'),
    (yt('No video formats found!', expected=False), 'ytdlp_outdated'),
    # What the handler says itself
    ('Request timed out', 'timeout'),
    ('yt-dlp is not installed', 'ytdlp_missing'),
    ("[Errno 2] No such file or directory: '/home/hs/app/venv/bin/yt-dlp'", 'ytdlp_missing'),
    # Failures from before yt-dlp's own reason was stored
    ('Unsupported URL', 'unsupported'),
    ('Private video', 'private'),
    ('No video sources found', 'no_reason'),
    ('Browser fallback not available (Playwright not installed)', 'no_reason'),
    ('Page.goto: Timeout 60000ms exceeded.', 'timeout'),
    ('HTTP 403', 'http_403'),
])
def test_ytdlp_messages(message, expected):
    assert code(message) == expected


def test_messages_from_ytdlps_own_exceptions():
    assert code(f"ERROR: {UnsupportedError('https://site/private-video?sign-in=1')}") == 'unsupported'
    geo = GeoRestrictedError('This video is not available from your location due to geo restriction')
    assert code(f'ERROR: {geo}') == 'geo_blocked'
    geo = GeoRestrictedError('The uploader has not made this video available in your country')
    assert code(f'ERROR: {geo}') == 'geo_blocked'


def test_expired_cookies_win_over_the_sign_in_error_they_cause():
    said = ('WARNING: [youtube] The provided YouTube account cookies are no longer valid. They have likely been '
            'rotated in the browser as a security measure.\n' + yt(f"Sign in to confirm you're not a bot. {YT_HINT}"))
    info = errors.explain(said, 'youtube')
    assert info['title'] == 'Your cookies have expired'
    assert info['action'] == {'kind': 'settings', 'tab': 'cookies', 'label': 'Update cookies'}


@pytest.mark.parametrize('message', [
    # Undecided by the site itself, or needing something we have no answer to
    yt('This video is either unavailable in your region or is DRM protected'),
    yt('This video may be deleted or geo-restricted. You might want to try a VPN'),
    yt('This video is not available from your location due to geo-restriction, or not being authenticated'),
    yt('Video not available. Likely due to geo-restriction.'),
    yt('This video is private and requires a password'),
    yt('This video is protected by a password, use the --video-password option'),
    # Our words inside somebody else's: links, paths, ids
    "ERROR: unable to open for writing: [Errno 36] File name too long: '/mnt/Private video - ffmpeg not found.mp4'",
    'ERROR: Something odd at https://site/HTTP-Error-404/private-video?q=timed+out',
    'ERROR: [site] 404: Something odd',
    yt('Unable to fetch age verification token'),
    'ERROR: fragment 12 not found, unable to continue',
    'ERROR: Postprocessing: Conversion failed!',
    # Plain already, or unknown
    'Interrupted by a restart and could not be resumed automatically',
    "Couldn't start this download from the queue",
    'Unknown error', 'boom', '', None,
])
def test_lookalikes_and_unknown_errors_get_no_explanation(message):
    assert errors.explain(message, 'youtube') is None


def test_only_ytdlps_part_is_explained_not_the_fallbacks():
    assert code(f'ERROR: Something odd{errors.FALLBACK_MARK}HTTP 404') is None
    assert code(yt('Video unavailable') + errors.FALLBACK_MARK + 'No video sources found') == 'unavailable'


# --- Telegram ---------------------------------------------------------------

@pytest.mark.parametrize('exc, expected', [
    (rpc.FileReferenceExpiredError(None), 'tg_file_expired'),
    (tg_errors.FilerefUpgradeNeededError(None), 'tg_file_expired'),
    (rpc.ChannelPrivateError(None), 'tg_no_access'),
    (rpc.UserNotParticipantError(None), 'tg_no_access'),
    (ValueError('Cannot find any entity corresponding to "-100123"'), 'tg_no_access'),
    (rpc.AuthKeyUnregisteredError(None), 'tg_signed_out'),
    (rpc.AuthKeyDuplicatedError(None), 'tg_signed_out'),
    (rpc.SessionRevokedError(None), 'tg_signed_out'),
    (rpc.RpcCallFailError(None), 'tg_trouble'),
    (rpc.TimeoutError(None), 'tg_trouble'),
    (ValueError('Request was unsuccessful 5 time(s)'), 'tg_trouble'),
    (ConnectionError('Cannot send requests while disconnected'), 'tg_unreachable'),
    (ConnectionError('Connection to Telegram failed 5 time(s)'), 'tg_unreachable'),
    (TimeoutError(), 'tg_unreachable'),
    (OSError(28, 'No space left on device'), 'disk_full'),
    (PermissionError(13, 'Permission denied', '/mnt/x/film.mkv'), 'no_permission'),
    # Not ours to explain
    (rpc.FileIdInvalidError(None), None),
    (rpc.ChatForbiddenError(None), None),
    (RuntimeError('dropped'), None),
])
def test_telegram_errors(exc, expected):
    assert code(f'Attempt 6/6 failed: {errors.reason(exc)}', 'telegram') == expected


@pytest.mark.parametrize('seconds, wait', [(42, '42 seconds'), (600, '10 minutes'), (7200, '2 hours')])
def test_a_flood_wait_says_how_long(seconds, wait):
    message = str(rpc.FloodWaitError(None, capture=seconds))
    assert wait in errors.explain(f'Attempt 1/6 failed: {message}', 'telegram')['hint']


# --- VPS --------------------------------------------------------------------

@pytest.mark.parametrize('exc, expected', [
    ('Authentication failed.', 'vps_login'),
    (BadAuthenticationType('Bad authentication type', ['publickey']), 'vps_login'),
    ('Authentication failed: transport shut down or saw EOF', 'vps_dropped'),
    ('Authentication timeout.', 'vps_dropped'),
    (EOFError(), 'vps_dropped'),
    ('Socket is closed', 'vps_dropped'),
    (NoValidConnectionsError({('1.2.3.4', 22): OSError(111, 'Connection refused')}), 'vps_unreachable'),
    (OSError(110, 'Connection timed out'), 'vps_unreachable'),
    ('Error reading SSH protocol banner', 'vps_unreachable'),
    (TimeoutError('timed out'), 'vps_unreachable'),
    (OSError(-2, 'Name or service not known'), 'vps_host'),
    (OSError(-3, 'Temporary failure in name resolution'), 'offline'),
    ('VPS connection is not configured', 'vps_not_set_up'),
    # Remote ones carry no path, local ones do
    (OSError(2, 'No such file'), 'vps_gone'),
    (OSError(2, 'No such file or directory', '/mnt/gone/film.mkv'), None),
    (OSError(13, 'Permission denied'), 'vps_denied'),
    (OSError(13, 'Permission denied', '/mnt/media/film.mkv'), 'no_permission'),
    ('Failure', None),
    ('size mismatch in put!', None),
])
def test_vps_errors(exc, expected):
    message = exc if isinstance(exc, str) else errors.reason(exc)
    assert code(message, 'vps') == expected


def test_a_rule_only_speaks_for_its_own_handler():
    assert code('Authentication failed.', 'youtube') is None
    assert code('Video unavailable', 'vps') is None
    assert code('Private video', None) is None              # no source means Telegram


# --- the table itself -------------------------------------------------------

def test_every_action_leads_somewhere():
    page = (Path(__file__).parent.parent / 'frontend/src/pages/SettingsPage.tsx').read_text()
    tabs = re.findall(r"'([\w-]+)'", re.search(r'const TAB_IDS.*?=\s*\[(.*?)\]', page, re.S).group(1))
    for rule in errors.RULES:
        if rule.action and rule.action['kind'] == 'settings':
            assert rule.action['tab'] in tabs, rule.code
        elif rule.action:
            assert rule.action in (errors.RETRY, errors.UPGRADE, errors.QUALITY)
        # The tab may be hidden; only the button (dropped then) may name it
        assert 'Settings' not in rule.title + rule.hint, rule.code
    codes = [r.code for r in errors.RULES]
    assert len(codes) == len(set(codes))


# --- what is shown ----------------------------------------------------------

@pytest.mark.parametrize('raw, shown', [
    ('Unsupported URL: https://x/v?id=5&token=abc&author=bob', 'Unsupported URL: https://x/v?id=5&token=[redacted]&author=bob'),
    ('at https://bob:hunter2@x/v', 'at https://[redacted]@x/v'),
    ('https://cdn/v.mp4?X-Amz-Signature=ff&lsig=aa&Key-Pair-Id=K1&n=1',
     'https://cdn/v.mp4?X-Amz-Signature=[redacted]&lsig=[redacted]&Key-Pair-Id=[redacted]&n=1'),
    ('Authorization: Bearer abc.def', 'Authorization: [redacted]'),
    ("WARNING: skipping cookie file entry due to invalid length 1: 'sid\\tabc'\nERROR: x",
     'WARNING: skipping cookie file entry due to [redacted]\nERROR: x'.replace('to [', 'to invalid length 1: [')),
    ('\x1b[0;31mERROR:\x1b[0m boom', 'ERROR: boom'),
    ('ERROR: plain, unchanged: design=5', 'ERROR: plain, unchanged: design=5'),
    (None, None),
])
def test_credentials_are_cut_from_what_is_shown(raw, shown):
    assert errors.clean(raw) == shown


def test_payloads_carry_the_explanation_only_when_there_is_one():
    assert errors.status_payload('m', 'stopped') == {'message_id': 'm', 'status': 'stopped'}
    assert errors.status_payload('m', 'failed', 'odd', 'vps') == {'message_id': 'm', 'status': 'failed', 'error': 'odd'}
    full = errors.status_payload('m', 'failed', 'Authentication failed.', 'vps')
    assert full['error'] == 'Authentication failed.' and full['error_info']['code'] == 'vps_login'
    assert errors.with_info({'supported': True}) == {'supported': True}
    assert errors.in_words('Authentication failed.', 'vps').startswith('The VPS refused the login. ')
    assert errors.in_words('odd', 'vps') == 'odd'


# --- through the API --------------------------------------------------------

def test_an_old_failure_is_explained_and_its_record_left_alone(client, db, auth):
    raw = 'ERROR: Unsupported URL: https://x/v?token=abc'
    db.add_download(file='a.mp4', status='failed', message_id='u-1', downloaded_from='site', url='https://x/v', error=raw)
    db.add_download(file='b.mp4', status='failed', message_id='u-2', downloaded_from='site', url='https://x/w', error='odd')
    rows = {d['file']: d for d in client.get('/api/downloads', headers=auth).get_json()['downloads']}
    assert rows['a.mp4']['error_info']['code'] == 'unsupported'
    assert 'abc' not in rows['a.mp4']['error']
    assert rows['b.mp4']['error'] == 'odd' and rows['b.mp4']['error_info'] is None
    assert db.get_download_by_message_id('u-1')['error'] == raw


def test_a_failed_retry_gives_the_reason_and_keeps_the_rows_error(app, client, db, auth, monkeypatch):
    from types import SimpleNamespace
    import backend.resume as resume
    monkeypatch.setattr(resume, 'resume_download', lambda d, **k: False)
    monkeypatch.setattr(app, 'telegram_downloader', SimpleNamespace(
        loop=object(), restart_errors={77: 'The Telegram message is gone or has no file any more'}))
    row = db.add_download(file='a.mp4', status='failed', message_id='77', downloaded_from='telegram', error='Attempt 6/6 failed: x')
    res = client.post('/api/retry', headers=auth, json={'id': row['id']})
    assert res.status_code == 500 and res.get_json()['error_info']['code'] == 'tg_gone'
    after = db.get_download_by_id(row['id'])
    assert after['status'] == 'failed' and after['error'] == 'Attempt 6/6 failed: x'

    app.telegram_downloader.loop = None
    assert client.post('/api/retry', headers=auth, json={'id': row['id']}).get_json()['error_info']['code'] == 'tg_unreachable'
