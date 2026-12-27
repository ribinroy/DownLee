"""Audio-only downloads: the sound of a link as MP3 or M4A, with its cover and
tags, in one music folder.

What is asked for lives on the record - `downloads.audio` ("mp3:best") and
`dest_base` (the folder) - and is never looked up again, so a queued, scheduled,
stopped, requeued or restarted download keeps the format and folder it was
added with, whatever the settings say by then.

- **It is made in a folder of its own**, `<music folder>/.downlee-audio-<id>/`,
  and moved into place when it is whole. yt-dlp downloads `x.webm` and writes
  `x.mp3` beside it; done in the music folder, a conversion that was cut off
  leaves half an mp3 there which the next run takes for the finished one, and
  another song of the same name is taken for this one. Same disk, so the move
  is a rename and the space is counted where it is used.
- **Only the sound matters.** yt-dlp runs with -i: without a cover, or with one
  that can't be read, there is still a song. Whether it worked is decided by the
  file it names at the end, not by its exit code.
- **AAC is kept as it is for M4A** (copied, not encoded again); the quality is
  for what has to be converted.
- **A secured source** keeps its audio in its own folder, next to its videos:
  the music folder is in plain view. Picking a folder in the dialog overrides
  that, as it does for any source.
"""
import json
import logging
import os
import re
import shutil
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

SETTING_KEY = 'audio_settings'
FORMATS = ('mp3', 'm4a')
QUALITIES = ('best', '320', '256', '192', '128')
DEFAULTS = {'folder': None, 'format': 'mp3', 'quality': 'best'}
WORK_PREFIX = '.downlee-audio-'
# What yt-dlp prints in front of the finished file's path
MARKER = 'DOWNLEE_AUDIO\t'
# From here on it is converting and tagging, which reports no progress. At 99
# the watchdog and the disk guard leave a download alone (it moves no bytes).
CONVERTING = 99.0
NO_SOUND = 'This link has no sound to save'

_AAC = r"ba[acodec~='^(mp4a|aac)']/ba[ext=m4a]/"
# Files yt-dlp keeps beside the sound: covers, chapters, partial downloads
_BESIDE = {'.jpg', '.jpeg', '.png', '.webp', '.gif', '.avif', '.meta', '.part', '.ytdl'}
_WORK_NAME = re.compile(re.escape(WORK_PREFIX) + r'[\w-]+')
_CONVERT_LINE = re.compile(
    r'\[(?:ExtractAudio|Fixup\w+|Metadata|EmbedThumbnail)\]|\[download\] 100% of .* in |'
    r'\[download\] .* has already been downloaded')
_move_lock = threading.Lock()


class AudioError(ValueError):
    """A refusal with a reason for the user."""


# --- settings ----------------------------------------------------------------

def default_folder() -> str:
    from backend.config import DOWNLOAD_DIR
    return str(Path(DOWNLOAD_DIR) / 'Music')


def get_settings() -> dict:
    """{folder (None = default_folder()), format, quality}, always usable."""
    from backend.database import get_db
    try:
        saved = json.loads(get_db().get_setting(SETTING_KEY) or '{}')
    except ValueError:
        saved = {}
    out = dict(DEFAULTS)
    if isinstance(saved, dict):
        if isinstance(saved.get('folder'), str) and saved['folder']:
            out['folder'] = saved['folder']
        if saved.get('format') in FORMATS:
            out['format'] = saved['format']
        if saved.get('quality') in QUALITIES:
            out['quality'] = saved['quality']
    return out


def save_settings(changes: dict) -> dict:
    """Any of {folder, format, quality}; a null folder goes back to the default."""
    from backend.database import get_db
    unknown = set(changes) - set(DEFAULTS)
    if unknown:
        raise AudioError(f'Unknown setting: {", ".join(sorted(unknown))}')
    settings = get_settings()
    if 'format' in changes:
        settings['format'] = _one_of('format', changes['format'], FORMATS)
    if 'quality' in changes:
        settings['quality'] = _one_of('quality', changes['quality'], QUALITIES)
    if 'folder' in changes:
        folder = changes['folder']
        settings['folder'] = check_folder(folder) if folder else None
    get_db().set_setting(SETTING_KEY, json.dumps(settings))
    return settings


def music_folder() -> str:
    return get_settings()['folder'] or default_folder()


def configured_folder():
    """The music folder as one of DownLee's destinations, or None while it is
    the default one and nothing has been saved there."""
    folder = get_settings()['folder']
    return folder or (default_folder() if os.path.isdir(default_folder()) else None)


def _one_of(what, value, allowed):
    if value not in allowed:
        raise AudioError(f'{what} must be one of: {", ".join(allowed)}')
    return value


def folder_problem(folder):
    """Why nothing can be saved in `folder`, or None. Only one inside
    DOWNLOAD_DIR may be missing (it is made when first needed): any other that
    isn't there is most likely a disk that isn't mounted, and creating it would
    fill the system disk instead."""
    from backend.config import DOWNLOAD_DIR
    if os.path.isdir(folder):
        return None if os.access(folder, os.W_OK | os.X_OK) else f'{folder} is not writable'
    if os.path.lexists(folder):
        return f'{folder} is not a folder'
    if Path(DOWNLOAD_DIR) in Path(folder).parents:
        return None
    return f'{folder} is not there - is its disk mounted?'


def check_folder(folder) -> str:
    """The folder in one spelling, or AudioError with what is wrong with it."""
    from backend.files import PROTECTED_ROOTS
    text = folder.strip() if isinstance(folder, str) else ''
    if not text or '\0' in text or not os.path.isabs(text):
        raise AudioError('Pick a folder by its full path')
    path = os.path.normpath(text)
    real = os.path.realpath(path)
    if real == '/' or any(real == p or real.startswith(p + '/') for p in PROTECTED_ROOTS):
        raise AudioError(f'{path} belongs to the operating system')
    problem = folder_problem(path)
    if problem:
        raise AudioError(problem)
    return path


# --- one download ------------------------------------------------------------

def folder_for(source) -> str:
    """Where a source's audio goes when no folder was picked for it."""
    from backend.config import DOWNLOAD_DIR
    from backend.utils import resolve_spec, spec_folder
    spec = resolve_spec(source)
    if spec['is_secured']:
        return str(spec_folder(spec, Path(DOWNLOAD_DIR) / 'Videos'))
    return music_folder()


def parse_request(data, source) -> dict:
    """The dialog's {format?, quality?, folder?} -> {format, quality, folder},
    what was left out taken from the settings. Raises AudioError."""
    if not isinstance(data, dict):
        raise AudioError('audio must be an object')
    settings = get_settings()
    out = {
        'format': _one_of('format', data.get('format') or settings['format'], FORMATS),
        'quality': _one_of('quality', data.get('quality') or settings['quality'], QUALITIES),
    }
    if data.get('folder'):
        out['folder'] = check_folder(data['folder'])
    else:
        out['folder'] = folder_for(source)
        problem = folder_problem(out['folder'])
        if problem:
            raise AudioError(f'{problem} (Settings → Audio)')
    return out


def encode(choice: dict) -> str:
    """{format, quality} as the record keeps it."""
    return f"{choice['format']}:{choice['quality']}"


def decode(stored):
    """`downloads.audio` -> {format, quality}, or None for a normal download."""
    fmt, _, quality = (stored or '').partition(':')
    if fmt not in FORMATS:
        return None
    return {'format': fmt, 'quality': quality if quality in QUALITIES else 'best'}


def file_name(title, fmt, source, folder) -> str:
    """The final name, rename rules applied, that nothing in `folder` has."""
    from backend.rename import rename_for_download, unique_name
    name = rename_for_download(f'{title}.{fmt}', source)
    if not name.lower().endswith(f'.{fmt}'):
        name = f'{name}.{fmt}'
    return unique_name(Path(folder), name)


def describe(info: dict, source):
    """What the add dialog needs to know about a checked link's sound:
    {aac, only, size: {mp3, m4a}, folder}; None when it has none.
    `size` is what gets downloaded, not what comes out; `only`: no picture."""
    formats = [f for f in (info.get('formats') or [info]) if f.get('ext') != 'mhtml']
    # A site that doesn't say (acodec missing) most likely has sound
    sounding = [f for f in formats if f.get('acodec') != 'none']
    if not sounding:
        return None
    # yt-dlp lists the best last
    apart = [f for f in sounding if f.get('vcodec') == 'none']
    aac = [f for f in apart if re.match(r'mp4a|aac', f.get('acodec') or '') or f.get('ext') == 'm4a']

    def size(candidates):
        f = (candidates or apart or sounding)[-1]
        known = f.get('filesize') or f.get('filesize_approx')
        if not known and f.get('tbr') and info.get('duration'):
            known = f['tbr'] * 1000 / 8 * info['duration']
        return int(known) if known else None

    return {'aac': bool(aac), 'only': all(f.get('vcodec') == 'none' for f in formats),
            'size': {'mp3': size(apart), 'm4a': size(aac)}, 'folder': folder_for(source)}


def ytdlp_args(choice: dict, folder: Path) -> list:
    """yt-dlp's arguments for the sound alone, written into `folder`."""
    m4a = choice['format'] == 'm4a'
    if choice['quality'] == 'best':
        # LAME's best variable rate; ffmpeg's AAC has no such setting worth using
        quality = '256K' if m4a else '0'
    else:
        quality = f"{choice['quality']}K"
    return [
        # Named by its format: a partial file is only ever continued with the
        # stream it came from, though the page may offer another one by then
        '-o', str(folder).replace('%', '%%') + '/audio.%(format_id)s.%(ext)s',
        '-i',
        '-f', (_AAC if m4a else '') + 'ba/b',
        '-x', '--audio-format', choice['format'], '--audio-quality', quality,
        '--embed-metadata', '--embed-thumbnail', '--convert-thumbnails', 'jpg',
        # The day it came out where the site knows it, else the upload
        '--parse-metadata', '%(release_date>%Y-%m-%d,release_year,upload_date>%Y-%m-%d)s:%(meta_date)s',
        '--no-quiet', '--print', f'after_move:{MARKER}%(filepath)s',
    ]


def is_converting(line: str) -> bool:
    """The download itself is over; ffmpeg has it now."""
    return bool(_CONVERT_LINE.match(line))


def work_dir(download: dict):
    """Where an audio download is made, or None for any other download."""
    if not download.get('audio') or not download.get('dest_base'):
        return None
    name = f"{WORK_PREFIX}{download.get('message_id')}"
    return Path(download['dest_base']) / name if _WORK_NAME.fullmatch(name) else None


def bytes_there(download: dict) -> int:
    """Bytes a stopped or waiting one has on disk already."""
    folder = work_dir(download)
    if not folder or not folder.is_dir():
        return 0
    return sum(e.stat().st_size for e in os.scandir(folder) if e.is_file())


def prepare(download: dict) -> Path:
    """The work folder, ready for a (re)start. Raises AudioError."""
    problem = folder_problem(download['dest_base'])
    if problem:
        raise AudioError(problem)
    folder = work_dir(download)
    folder.mkdir(parents=True, exist_ok=True)
    fmt = download['audio']['format']
    names = os.listdir(folder)
    for name in names:
        stem, ext = os.path.splitext(name)
        source_left = any(other.startswith(stem + '.') and other != name
                          and os.path.splitext(other)[1].lower() not in _BESIDE for other in names)
        # yt-dlp deletes the source once converted. With both there it was cut
        # off, and yt-dlp would take the half it wrote for a finished file.
        if '.temp.' in name or (ext == f'.{fmt}' and source_left):
            (folder / name).unlink(missing_ok=True)
    return folder


def finish(download: dict, produced) -> tuple:
    """Move the finished file into the music folder -> (its name, its size)."""
    from backend.rename import unique_name
    base = Path(download['dest_base'])
    with _move_lock:
        name = unique_name(base, download['file'])
        os.replace(produced, base / name)
    discard(download)
    return name, (base / name).stat().st_size


def discard(download: dict):
    """Drop what an unfinished download left; nothing else points at it."""
    folder = work_dir(download)
    if folder:
        shutil.rmtree(folder, ignore_errors=True)


def failure(errors: list) -> str:
    """yt-dlp's errors -> what says why there is no file. A cover that
    couldn't be used is reported the same way, but is never the reason."""
    if any('unable to obtain file audio codec' in e for e in errors):
        return NO_SOUND
    fatal = [e for e in errors if not re.search(r'thumbnail|metadata|ffprobe & ffmpeg', e, re.I)] or errors
    if not fatal:
        return 'yt-dlp ended without a file'
    # All of it: a warning about expired cookies explains the error after it
    return re.sub(r'^ERROR:\s*', '', '\n'.join(dict.fromkeys(fatal)))[:4000]
