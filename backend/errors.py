"""Plain words for the errors downloads fail with.

yt-dlp, Telethon and paramiko describe a failure for whoever is debugging them.
`explain()` turns the messages we know into what happened, what to do about it
and - where the app has one - the button that does it. A message it doesn't
know gets no explanation at all and is shown as it is: a wrong cause sends
somebody off to fix the wrong thing, which is worse than a cryptic line.

Everything is worked out when an error is *read* (`annotate`, `status_payload`,
`with_info`). The stored error is never touched, so a pattern added here also
explains downloads that failed long ago.

`RULES` is ordered and the first match wins, so a specific cause has to come
before the generic one its message also contains: YouTube's "Private video.
Sign in ..." ends in the same cookies hint as every sign-in error.

The patterns come from the messages in the installed libraries' sources;
tests/test_errors.py runs them against exceptions built by those libraries.
"""
import re
from functools import lru_cache
from typing import NamedTuple, Optional

from backend.logsafe import redact

# What a handler appends when its browser fallback failed too. yt-dlp's own
# reason comes first and is the one explained.
FALLBACK_MARK = '\nBrowser fallback: '

# --- keeping credentials out of what is shown -------------------------------

_HIDDEN = '[redacted]'
_CLEANERS = (
    # user:password@ in a URL
    (re.compile(r'(?i)\b([a-z][a-z0-9+.-]*://)[^/\s@\'"]+@'), rf'\1{_HIDDEN}@'),
    # Any query parameter whose name says it is a credential or a signature
    (re.compile(r'(?i)([?&;](?:[\w.\-]*[_.\-])?(?:\w*token|\w*secret|passw\w*|pass|pwd|auth|authorization|l?sig|'
                r'signature|\w*session\w*|sid|credentials?|\w*key|cookies?|jwt|policy|hmac|hash|hdn\w+)'
                r'(?:[_.\-][\w.\-]*)?=)[^&\s"\'<>)]+'), rf'\1{_HIDDEN}'),
    (re.compile(r'(?i)\b((?:proxy-)?authorization|(?:set-)?cookie)(["\']?\s*[:=]\s*["\']?)[^\r\n"\']+'),
     rf'\1\2{_HIDDEN}'),
    # yt-dlp quotes the cookies.txt line it couldn't read
    (re.compile(r'(skipping cookie file entry due to [^:\r\n]+: )[^\r\n]+'), rf'\1{_HIDDEN}'),
)
_ANSI = re.compile(r'\x1b\[[0-9;]*m')


def clean(error):
    """The error as it may be shown: the original words, credentials out."""
    if not error:
        return error
    text = redact(_ANSI.sub('', str(error)))
    for pattern, replacement in _CLEANERS:
        text = pattern.sub(replacement, text)
    return text


# --- the table --------------------------------------------------------------

class Rule(NamedTuple):
    code: str
    pattern: str
    title: str
    hint: str
    action: Optional[dict] = None
    sources: Optional[tuple] = None   # None = every handler


def _settings(tab, label):
    return {'kind': 'settings', 'tab': tab, 'label': label}


# `kind` is what the page does; it drops an action whose settings tab is hidden.
# So a hint never says where in Settings something is - the button does.
RETRY = {'kind': 'retry', 'label': 'Retry'}
UPGRADE = {'kind': 'upgrade_ytdlp', 'label': 'Upgrade yt-dlp'}
QUALITY = {'kind': 'quality', 'label': 'Choose another quality'}
COOKIES = _settings('cookies', 'Update cookies')
SOURCES = _settings('sources', 'Destination folders')
STORAGE = _settings('storage', 'Storage settings')
VPS = _settings('vps', 'VPS connection')
TELEGRAM = _settings('telegram', 'Telegram settings')

_YT, _TG, _SSH = ('ytdlp',), ('telegram',), ('vps',)

# Messages that name two possible causes themselves, or a need we have no answer
# to. Picking one would be a guess.
_UNDECIDED = re.compile(
    r'(?i)either unavailable in your region or is DRM|may be deleted or|'
    r'(?:possibly|likely) due to geo|geo.?restriction, or not being|might not be available in your|'
    r'requires a password|protected by a password|--video-password')

RULES = (
    # -- the server's own disk, whichever handler was writing
    Rule('disk_full', r'\[Errno 28\]|No space left on device',
         'The disk is full',
         'Free up some space on the destination disk, then retry.', STORAGE),
    Rule('disk_quota', r'\[Errno 122\]|Disk quota exceeded',
         'The disk quota is used up',
         "DownLee's user may not store any more on that disk. Free up some space, then retry.", STORAGE),
    Rule('read_only', r'\[Errno 30\]|Read-only file system',
         'The destination disk is read-only',
         'Disks are often switched to read-only after a disk error. Check the disk on the server, '
         'or download to another folder.', SOURCES),
    Rule('no_permission', r'\[Errno 13\] Permission denied: PATH',
         "DownLee isn't allowed to write there",
         "Give DownLee's user write access to the destination folder, or download to another one.", SOURCES),

    # -- yt-dlp: the setup
    Rule('ytdlp_missing', r'yt-dlp is not installed|No such file or directory: YTDLP',
         "yt-dlp isn't installed",
         "Its program file is missing on the server. Install yt-dlp into DownLee's Python environment, then retry.",
         None, _YT),
    Rule('ffmpeg_missing', r'ffmpeg not found\. Please install|ffmpeg is not installed',
         "ffmpeg isn't installed",
         'yt-dlp needs it to join video and sound. Install ffmpeg on the server, then retry.', RETRY, _YT),
    Rule('cookies_format', r'does not look like a Netscape format cookies file|'
                           r'Cookies file must be Netscape formatted|failed to load cookies',
         "The saved cookies can't be read",
         'Export them again in the "Netscape" cookies.txt format and save them.', COOKIES, _YT),
    Rule('cookies_expired', r'account cookies are no longer valid',
         'Your cookies have expired',
         'Export fresh ones from a browser that is signed in to the site and save them.', COOKIES, _YT),

    # -- yt-dlp: what was asked for
    Rule('not_a_link', r'is not a valid URL',
         "This isn't a web link", 'Copy the full address of the video page and try again.', None, _YT),
    Rule('drm', r'\bis DRM protected|known to use DRM protection',
         'This video is copy-protected', "It uses DRM, which can't be downloaded.", None, _YT),
    Rule('unsupported', r'\bUnsupported URL\b',
         "This link isn't supported",
         "yt-dlp doesn't know this site, or found no video on the page. "
         "Check that it is the video's own page.", None, _YT),
    Rule('format_gone', r'Requested format is not available',
         "That quality isn't available any more",
         'Choose another one. It is added as a new download.', QUALITY, _YT),

    # -- yt-dlp: the site says no, most specific first
    Rule('bot_check', r"confirm you're not a bot|captcha challenge before playback|solve a CAPTCHA|"
                      r'Cloudflare anti-bot challenge',
         "The site thinks we're a bot",
         'Cookies from a browser that has opened the site usually get past this. Waiting a while can help too.',
         COOKIES, _YT),
    Rule('rate_limited', r'\bHTTP (?:Error )?429\b|Too Many Requests|\brate.limited\b|exceeded the rate.limit',
         'Too many requests to this site',
         'It is limiting us for now. Wait a while, up to an hour, then retry.', RETRY, _YT),
    Rule('ip_blocked', r'Your IP address is blocked',
         "The site blocks this server's address", 'Another link to the same video may work.', None, _YT),
    Rule('geo_blocked', r"(?:\bnot|n't|no longer|\bun)\s?(?:\w+ ){0,3}available[^.]{0,30} in your (?:country|region|location|area)\b|"
                        r'blocked it in your country|not available from your location|\bgeo.?(?:restricted|blocked)\b|'
                        r'due to (?:geo.?restriction|geoblocking)',
         "This video isn't available in your country",
         'The site only offers it in certain countries. Another upload of it may work.', None, _YT),
    Rule('age_restricted', r'confirm your age|\bis age.restricted|age verified users',
         'This video is age-restricted',
         'Save cookies from a browser signed in to an account that may watch it. '
         'If you already did, they have probably expired.', COOKIES, _YT),
    Rule('paid', r'members.only|\b(?:for|to) (?:\w+ )?(?:premium|subscribers?)\b|with the appropriate subscription|'
                 r'subscribers only|premium.only|requires an? (?:\w+ )?subscription|subscribe to (?:watch|download)|'
                 r'need to purchase|purchase is required',
         'This video needs a paid membership',
         'If you have one, save cookies from a browser that is signed in with it.', COOKIES, _YT),
    Rule('private', r'\bprivate video\b|\bset to private\b|'
                    r'\b(?:video|post|clip|track|playlist|content|account) is (?:now |currently )?private\b',
         'This video is private',
         'Only people it is shared with can watch it. If you are one of them, save cookies from a browser '
         'where you are signed in.', COOKIES, _YT),
    Rule('not_started', r'\bwill begin in\b|\bPremieres in\b|not currently live',
         "It isn't live yet", 'The stream or premiere has not started. Retry once it has.', RETRY, _YT),
    Rule('removed', r'\b(?:has|have) been (?:removed|deleted|taken down)\b|no longer available|'
                    r'\b(?:video|page|post|content|clip) does not exist',
         'The video has been removed', "The site doesn't have it any more. Look for another upload of it.", None, _YT),
    Rule('login_needed', r'only available for registered users|\bnot logged in\b|\b(?:login|log in) required|'
                         r'requir(?:es|ing) (?:authentication|login)|need to log ?in|must (?:be logged|log) in|'
                         r'Login details are needed|Use --cookies|\bHTTP (?:Error )?401\b',
         'The site wants you to sign in',
         'Save cookies from a browser that is signed in to the site. If you already did, they have probably expired.',
         COOKIES, _YT),
    Rule('unavailable', r"\bVideo (?:is )?unavailable\b|This (?:video|content) (?:is not|isn't) available",
         'The site says this video is unavailable',
         'It may have been removed or made private. Open the link in a browser to check.', None, _YT),

    # -- yt-dlp: only a status code to go on
    Rule('stream_refused', r'unable to download video data: HTTP Error 403',
         'The site refused the download (403)',
         'yt-dlp could open the page but not the video. A newer yt-dlp often fixes this.', UPGRADE, _YT),
    Rule('http_403', r'\bHTTP (?:Error )?403\b',
         'The site refused access (403)',
         'It may want you to be signed in. Cookies from a browser that can open the page often help.', COOKIES, _YT),
    Rule('http_404', r'\bHTTP (?:Error )?(?:404|410)\b',
         "The site says it isn't there (404)",
         'The page or file was removed, or the link has a typo.', None, _YT),
    Rule('http_5xx', r'\bHTTP (?:Error )?5\d\d\b',
         'The site is having problems', 'The error is on its side. Retry in a while.', RETRY, _YT),

    # -- Telegram
    Rule('tg_flood', r'A wait of (?P<seconds>\d+) seconds is required',
         'Telegram asked us to slow down', 'It wants a pause of {wait} before the next request. Retry after that.',
         RETRY, _TG),
    Rule('tg_file_expired', r'file reference (?:has expired|is invalid|needs to be refreshed)',
         "Telegram's link to the file expired", 'Retry to get a new one. What is already downloaded is kept.',
         RETRY, _TG),
    Rule('tg_gone', r'The Telegram message is gone or has no file',
         'The Telegram message is gone', 'It, or its file, was deleted from the chat. It has to be posted again.',
         None, _TG),
    Rule('tg_no_access', r'channel specified is private and you lack permission|not a member of the specified|'
                         r'Cannot find any entity|Could not find the input entity|Chat admin privileges are required',
         "DownLee can't see that Telegram chat",
         "Its account isn't in the chat or lost access to it. Add it again, then retry.", TELEGRAM, _TG),
    Rule('tg_signed_out', r'The key is not registered in the system|authorization key \(session file\)|'
                          r'authorization has (?:been invalidated|expired)|user has been deleted/deactivated',
         'DownLee is signed out of Telegram', 'Sign in again, then retry.', TELEGRAM, _TG),
    Rule('tg_trouble', r'Telegram is having internal issues|Timeout while fetching data|'
                       r'Request was unsuccessful \d+ time',
         'Telegram is having problems', 'The error is on its side. Retry in a while.', RETRY, _TG),
    Rule('tg_unreachable', r'Cannot send requests while disconnected|Connection to Telegram failed|'
                           r'Telegram is not connected|^Not connected$|TimeoutError|timed out|'
                           r'Connection (?:reset|refused)|Network is unreachable|failure in name resolution',
         "Couldn't reach Telegram", 'The connection was down at the time. Retry once it is back.', RETRY, _TG),

    # -- the VPS (SFTP). The first login rule is about the line, not the password.
    Rule('vps_not_set_up', r'VPS connection is not configured|No saved password for the VPS',
         "The VPS connection isn't set up", 'Fill in its address and password, then retry.', VPS, _SSH),
    Rule('vps_dropped', r'transport shut down or saw EOF|Authentication timeout|\bEOFError\b|Socket is closed|'
                        r'SSH session not active|Server connection dropped|Connection reset|Broken pipe',
         'The connection to the VPS dropped', 'Retry to carry on. What is already downloaded is kept.', RETRY, _SSH),
    Rule('vps_login', r'^Authentication failed\.?$|Bad authentication type|No authentication methods available|'
                      r'Partial authentication',
         'The VPS refused the login', 'Its user name or password is wrong or has changed.', VPS, _SSH),
    # Without a path these come from the VPS; Python names the path of a local one
    Rule('vps_gone', r'^\[Errno 2\] No such file(?: or directory)?\.?$',
         'The file is gone from the VPS', 'It was deleted, moved or renamed there.', None, _SSH),
    Rule('vps_denied', r'^\[Errno 13\] Permission denied\.?$',
         "The VPS won't let us read this file", 'Its account there has no permission for it.', None, _SSH),
    Rule('vps_host', r'Name or service not known|No address associated with hostname',
         "The VPS address can't be found", 'Check its host name for a typo.', VPS, _SSH),
    Rule('vps_unreachable', r'Unable to connect to port|Error reading SSH protocol banner|No existing session|'
                            r'\btimed out\b|TimeoutError|Connection refused|No route to host',
         "Couldn't reach the VPS",
         'It may be offline, or its address or port may have changed. Retry in a while.', RETRY, _SSH),

    # -- the network
    Rule('offline', r'failure in name resolution|Network is unreachable|ERR_INTERNET_DISCONNECTED',
         'The server was offline', 'Its internet connection or DNS was down. Retry once it is back.',
         RETRY, _YT + _SSH),
    Rule('host_unknown', r'Name or service not known|No address associated with hostname|ERR_NAME_NOT_RESOLVED',
         "That site can't be found", 'Check the link for a typo. The site may also be gone.', None, _YT),
    Rule('timeout', r'\btimed out\b|TimeoutError|Timeout \d+ms exceeded',
         'The site took too long to answer', 'It may be busy, or the connection slow. Retry in a while.', RETRY, _YT),
    Rule('connection', r'Connection (?:refused|reset|aborted)|No route to host|ERR_CONNECTION_|RemoteDisconnected|'
                       r'content too short|bytes read, \d+ more expected',
         'The connection to the site failed', 'Retry to carry on from where it stopped.', RETRY, _YT),

    # -- last: yt-dlp ends every error it didn't expect with this advice
    Rule('ytdlp_outdated', r'Confirm you are on the latest version',
         "yt-dlp couldn't read this site",
         'Sites change often, and a newer yt-dlp usually catches up. Upgrade it, then retry.', UPGRADE, _YT),
    # Downloads from before yt-dlp's own reason was kept
    Rule('no_reason', r'^(?:No video sources found|Could not determine video URL|Navigation download method failed|'
                      r'Browser fallback not available \(Playwright not installed\)|'
                      r'Download failed \(yt-dlp and browser fallback\))$',
         "yt-dlp couldn't download this", "Its reason wasn't kept. Retry to see it.", RETRY, _YT),
)
_COMPILED = tuple((rule, re.compile(rule.pattern, re.IGNORECASE)) for rule in RULES)


# --- matching ---------------------------------------------------------------

def _path(match):
    return 'YTDLP' if match.group(0)[1:-1].endswith('/yt-dlp') else 'PATH'


def _subject(error):
    """The part of an error that says what went wrong. Links, paths, video ids
    are cut out first: they are somebody else's words, and a file called
    "Private video.mp4" says nothing about why it failed."""
    text = _ANSI.sub('', error)[:4000].split(FALLBACK_MARK)[0].replace('\u2019', "'")
    text = re.sub(r'\b[a-zA-Z][\w+.-]*://[^\s\'"<>]+', 'LINK', text)
    text = re.sub(r"""'/[^'\n]*'|"/[^"\n]*\"""", _path, text)
    text = re.sub(r'(?m)^ERROR: (?:\[[^\]\s]+\] (?:[^\s:]+: )?)?', '', text)
    text = re.sub(r'^Attempt \d+/\d+ failed: ', '', text)
    return ' '.join(text.split())


def _wait(seconds):
    if seconds < 90:
        return f'{seconds} seconds'
    if seconds < 90 * 60:
        return f'{round(seconds / 60)} minutes'
    return f'{round(seconds / 3600)} hours'


def _family(source):
    """Which handler's rules apply to a `downloaded_from`."""
    source = (source or 'telegram').lower()
    return source if source in ('telegram', 'vps') else 'ytdlp'


@lru_cache(maxsize=1024)
def _explain(error, family):
    subject = _subject(error)
    if family == 'ytdlp' and _UNDECIDED.search(subject):
        return None
    for rule, pattern in _COMPILED:
        if rule.sources and family not in rule.sources:
            continue
        match = pattern.search(subject)
        if match:
            hint = rule.hint
            if 'seconds' in pattern.groupindex:
                hint = hint.format(wait=_wait(int(match['seconds'])))
            return rule.code, rule.title, hint, rule.action
    return None


def explain(error, source=None):
    """`{code, title, hint, action}` for an error we know, else None.

    `source` is the download's `downloaded_from`; the same words can mean
    different things from different handlers."""
    if not error:
        return None
    found = _explain(str(error), _family(source))
    if not found:
        return None
    code, title, hint, action = found
    return {'code': code, 'title': title, 'hint': hint, 'action': dict(action) if action else None}


# --- putting it on what is sent ---------------------------------------------

def with_info(payload, source=None):
    """An API answer carrying `error`: cleaned, with `error_info` if known."""
    if payload.get('error'):
        info = explain(payload['error'], source)
        payload = {**payload, 'error': clean(payload['error'])}
        if info:
            payload['error_info'] = info
    return payload


def annotate(download):
    """Stamp a download row (a dict, not the record) for the page."""
    error = download.get('error')
    download['error_info'] = explain(error, download.get('downloaded_from'))
    download['error'] = clean(error)
    return download


def status_payload(message_id, status, error=None, source=None):
    """What a `download:status` event carries."""
    data = {'message_id': message_id, 'status': status}
    return with_info({**data, 'error': error}, source) if error else data


def in_words(error, source=None):
    """One line for places with no room for a button: a Telegram message."""
    info = explain(error, source)
    return f"{info['title']}. {info['hint']}" if info else clean(error)


def reason(exc):
    """An exception's message, or its name when it has none - a dropped SFTP
    connection is a bare EOFError(), which used to be stored as no error."""
    return str(exc).strip() or type(exc).__name__
