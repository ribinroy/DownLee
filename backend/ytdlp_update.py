"""Updating yt-dlp, and going back when the new version doesn't work.

One path for the weekly job and the button (Settings -> Jobs): `start()` runs
`jobs.run_job('ytdlp_upgrade')`, which is `run()`, on a thread of its own - an
update can wait hours for a download to finish, and neither the job scheduler
nor a request should.

1. **Look** for a newer version with pip, against the index and never the
   installed copy: offline, `pip install --upgrade` says "already satisfied",
   which would read as up to date. yt-dlp-ejs (the YouTube solver) goes along
   when it is installed: each yt-dlp takes exactly one version of it.
2. **Prepare** while downloads run on: fetch the wheels, try the *old* version
   with the checks below, copy every file that will change into the backup.
3. **Wait** for a moment with no yt-dlp running (backend/ytdlp_gate.py), up to
   WAIT_SECONDS. Nothing is held back meanwhile and no download is stopped.
   No such moment: `postponed`, and tried again RETRY_SECONDS later.
4. **Swap**, offline from the wheels, then **check** (`check()`): it starts, a
   link check, a download, an audio-only one, a theme and a search work with the very options
   DownLee passes, and DownLee's plugin takes part in the download. Against a
   web server on this machine, so a site being down never counts against a
   version - and neither does a check the old version failed too.
5. **Go back** if anything broke, by putting the backed up files back: no pip,
   no internet, exactly what was there. That version is remembered and skipped
   until a newer one is out (or somebody asks for it again).

Interrupted halfway (a restart, a power cut), the journal written before the
swap makes `recover()` put the old version back before anything uses yt-dlp.
The backup, wheels, journal and a lock against a second DownLee process live in
`<venv>/.ytdlp-update`.
"""
import asyncio
import fcntl
import http.server
import importlib.metadata
import io
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from backend.database import get_db
from backend.heartbeat import safe_text
from backend.ytdlp_gate import gate

logger = logging.getLogger(__name__)

SETTINGS_KEY = 'ytdlp_update'
WAIT_SECONDS = 2 * 3600     # for a moment without a running yt-dlp
RETRY_SECONDS = 3 * 3600    # after that, or without internet
PIP_TIMEOUT = 300
CHECK_TIMEOUT = 90
YTDLP, EJS = 'yt-dlp', 'yt-dlp-ejs'
# Outcomes worth a red line; the others are business as usual
CHECKS = ('download', 'link', 'theme', 'search', 'audio')
FAILURES = ('rolled_back', 'rollback_failed', 'failed', 'interrupted')


class Unreachable(Exception):
    """No answer from the package index."""


class PipFailed(Exception):
    pass


# --------------------------------------------------------------------------
# Versions
# --------------------------------------------------------------------------

def version_key(version):
    """2026.01.09 and 2026.1.9 are the same version: yt-dlp prints the first,
    pip the second."""
    numbers = re.match(r'\d+(?:\.\d+)*', version or '')
    return tuple(int(n) for n in numbers.group().split('.')) if numbers else ()


def shown_version(version):
    """The way yt-dlp writes it."""
    parts = (version or '').split('.')
    if len(parts) >= 3 and all(p.isdigit() for p in parts[:3]) and len(parts[0]) == 4:
        parts[1:3] = [p.zfill(2) for p in parts[1:3]]
    return '.'.join(parts)


# --------------------------------------------------------------------------
# The installation
# --------------------------------------------------------------------------

_OFFLINE = re.compile(
    r'from versions: none|NewConnectionError|ConnectTimeout|Read timed out|ReadTimeout|ProxyError'
    r'|connection broken|Connection (?:refused|reset|aborted)|name resolution|HTTP error 5\d\d|5\d\d Server Error',
    re.IGNORECASE)


def _why(text):
    """The line of a tool's output that says what went wrong."""
    lines = [ln.strip() for ln in (text or '').splitlines() if ln.strip()]
    errors = [ln for ln in lines if ln.upper().startswith('ERROR')]
    line = safe_text((errors or lines or [''])[-1])
    return re.sub(r'^ERROR:\s*', '', line)[:160]


class Installation:
    """yt-dlp inside one virtualenv, found from the path of its command."""

    def __init__(self, command):
        self.command = str(command)
        self.venv = Path(command).parent.parent
        self.python = str(self.venv / 'bin' / 'python')
        self.home = self.venv / '.ytdlp-update'
        self.journal = self.home / 'journal.json'
        self.backup = self.home / 'backup'
        self.wheels = self.home / 'wheels'
        self._lock_fd = None

    @property
    def site(self):
        found = sorted(self.venv.glob('lib/python*/site-packages'))
        if not found:
            raise RuntimeError('there is no virtualenv around yt-dlp')
        # Several after a Python upgrade: the one the venv's python uses
        return next((p for p in found if p.parent.name == Path(os.path.realpath(self.python)).name), found[-1])

    @contextmanager
    def lock(self, wait=0):
        """Against another DownLee process, or a pip that outlived one: pip
        inherits the lock and holds it until it has ended."""
        self.home.mkdir(exist_ok=True)
        fd = os.open(self.home / 'lock', os.O_RDWR | os.O_CREAT, 0o600)
        try:
            deadline = time.monotonic() + wait
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise RuntimeError('another process is updating it') from None
                    time.sleep(0.5)
            self._lock_fd = fd
            yield
        finally:
            self._lock_fd = None
            os.close(fd)

    # --- what is there ---

    def running_version(self):
        """What the command says it is; None when it doesn't start."""
        try:
            run = subprocess.run([self.command, '--version'], capture_output=True, text=True, timeout=CHECK_TIMEOUT)
        except (OSError, subprocess.SubprocessError):
            return None
        return (run.stdout.strip() or None) if run.returncode == 0 else None

    def _package(self, name):
        importlib.metadata.MetadataPathFinder.invalidate_caches()
        found = importlib.metadata.distributions(name=name, path=[str(self.site)])
        return next(iter(found), None)

    def installed(self, name):
        package = self._package(name)
        return package.version if package else None

    def _inside(self, path):
        """A path relative to the venv, or None for one outside it."""
        relative = os.path.relpath(path, self.venv)
        return None if relative.startswith('..') else relative

    def _footprint(self, name):
        """What a package put into the venv: whole folders where they are its
        own, single files elsewhere (the command, its man page)."""
        found = set()
        package = self._package(name)
        for file in (package.files or []) if package else []:
            path = os.path.normpath(self.site / file)
            top = self.site / Path(file).parts[0]
            own = top.name.endswith('.dist-info') or (top / '__init__.py').exists()
            found.add(self._inside(top if own else path))
        # Its folders by name too, for an installation that lost its records
        folder = name.replace('-', '_')
        for path in (self.site / folder, *self.site.glob(f'{folder}-*.dist-info')):
            found.add(self._inside(path))
        if name == YTDLP:
            found.add(self._inside(self.command))
        return sorted(p for p in found if p and os.path.lexists(self.venv / p))

    # --- pip ---

    def _pip(self, *args, timeout=PIP_TIMEOUT):
        env = {k: v for k, v in os.environ.items() if k not in ('PYTHONPATH', 'PYTHONHOME')}
        env.update(PIP_DISABLE_PIP_VERSION_CHECK='1', PIP_NO_INPUT='1')
        try:
            run = subprocess.run([self.python, '-m', 'pip', *args], capture_output=True, text=True, timeout=timeout,
                                 env=env, pass_fds=(self._lock_fd,) if self._lock_fd is not None else ())
        except subprocess.TimeoutExpired:
            raise PipFailed('pip took too long') from None
        except OSError as e:
            raise PipFailed(f'pip could not run: {safe_text(e)}') from None
        if run.returncode != 0:
            if _OFFLINE.search(run.stderr):
                raise Unreachable()
            raise PipFailed(_why(run.stderr) or 'pip failed')
        return run.stdout

    def _dry_run(self, *args):
        out = self._pip('install', '--dry-run', '--quiet', '--only-binary', ':all:', '--retries', '1',
                        '--timeout', '15', '--report', '-', *args)
        try:
            return [item['metadata'] for item in json.loads(out)['install']]
        except (ValueError, KeyError, TypeError):
            raise PipFailed("pip's answer made no sense") from None

    def newest(self):
        """(version, the yt-dlp-ejs that goes with it) on the index."""
        for package in self._dry_run('--ignore-installed', '--no-deps', YTDLP):
            if package['name'].lower() == YTDLP:
                pins = [re.match(r'yt-dlp-ejs\s*==\s*([\w.]+)', r) for r in package.get('requires_dist') or []]
                return package['version'], next((p.group(1) for p in pins if p), None)
        raise Unreachable()

    def with_requirements(self, pins):
        """`pins` plus whatever else pip would have to change for them."""
        needed = {p['name'].lower(): p['version'] for p in
                  self._dry_run('--upgrade', *(f'{n}=={v}' for n, v in pins.items()))}
        return {**needed, **pins}

    def download(self, pins):
        self._pip('download', '--quiet', '--no-deps', '--only-binary', ':all:', '--retries', '2', '--timeout', '15',
                  '-d', str(self.wheels), *(f'{n}=={v}' for n, v in pins.items()))

    def install(self, pins):
        self._pip('install', '--quiet', '--no-deps', '--no-index', '--find-links', str(self.wheels),
                  '--force-reinstall', *(f'{n}=={v}' for n, v in pins.items()))

    # --- going back ---

    def back_up(self, pins, version):
        """Copy what the swap will replace. The journal, written last and
        durably, is what says the backup is whole and in use."""
        paths = sorted({p for name in pins for p in self._footprint(name)})
        for path in paths:
            source, target = self.venv / path, self.backup / path
            target.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir() and not source.is_symlink():
                shutil.copytree(source, target, symlinks=True)
            else:
                shutil.copy2(source, target, follow_symlinks=False)
        os.sync()
        return {'pins': pins, 'paths': paths, 'version': version}

    def write_journal(self, entry):
        partial = self.journal.with_suffix('.tmp')
        with open(partial, 'w') as f:
            json.dump(entry, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(partial, self.journal)
        folder = os.open(self.home, os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)

    def _remove(self, path):
        path = self.venv / path
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        elif os.path.lexists(path):
            path.unlink()

    def restore(self):
        """Put the backed up files back, whatever state the swap got to. Can
        be repeated: the backup stays until `settle()`."""
        entry = json.loads(self.journal.read_text())
        for name in entry['pins']:
            for path in self._footprint(name):
                self._remove(path)
        for path in entry['paths']:
            self._remove(path)
            # pip parks a package it is replacing under the same name with a ~
            if Path(path).parent == Path(self._inside(self.site)):
                self._remove(Path(path).with_name('~' + Path(path).name[1:]))
        for path in entry['paths']:
            source, target = self.backup / path, self.venv / path
            target.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir() and not source.is_symlink():
                shutil.copytree(source, target, symlinks=True)
            else:
                shutil.copy2(source, target, follow_symlinks=False)
        return entry

    def settle(self):
        """What is installed now stays: on the disk first, then the way back
        is given up."""
        if self.journal.exists():
            os.sync()
            self.journal.unlink()
        shutil.rmtree(self.backup, ignore_errors=True)
        shutil.rmtree(self.wheels, ignore_errors=True)


# --------------------------------------------------------------------------
# Does it work?
# --------------------------------------------------------------------------

def _sound():
    """Two seconds of silence: a real media file, for ffmpeg's sake."""
    out = io.BytesIO()
    with wave.open(out, 'wb') as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(44100)
        f.writeframes(bytes(4 * 44100 * 2))
    return out.getvalue()


@contextmanager
def _test_site():
    """A web server on this machine with one file on it -> (address, bytes)."""
    content = _sound()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_HEAD(self):
            self.send_response(200)
            self.send_header('Content-Type', 'audio/wav')
            self.send_header('Content-Length', str(len(content)))
            self.end_headers()

        def do_GET(self):
            self.do_HEAD()
            try:
                self.wfile.write(content)
            except OSError:
                pass  # yt-dlp reads the start to see what it is, and hangs up

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f'http://127.0.0.1:{server.server_port}/test.wav', content
    finally:
        server.shutdown()
        server.server_close()


class _Till:
    """Stands in for the speed limiter: a limit is on, and it counts what the
    plugin reports."""

    def __init__(self):
        self.paid = 0

    def current(self):
        return 1024 ** 3

    async def acquire_async(self, size, key=None):
        self.paid += size


class _Checks:
    """Each returns what is wrong, or None."""

    def __init__(self, command, url, content, folder):
        self.command = command
        self.url = url
        self.content = content
        self.folder = Path(folder)
        jar = self.folder / 'cookies.txt'
        jar.write_text('# Netscape HTTP Cookie File\n')
        self.common = ['--proxy', '', '--cookies', str(jar)]

    def _run(self, *args):
        return subprocess.run([self.command, *args, *self.common, self.url],
                              capture_output=True, text=True, timeout=CHECK_TIMEOUT)

    @staticmethod
    def _reads_as_json(run):
        try:
            return bool(json.loads(run.stdout)['title'])
        except (ValueError, KeyError, TypeError):
            return False

    def link(self):
        from backend.ytdlp_handler import YtdlpDownloader
        run = self._run(*YtdlpDownloader.check_args())
        if run.returncode != 0 or not self._reads_as_json(run):
            return f"it can't look up a link ({_why(run.stderr) or 'no answer'})"

    def search(self):
        from backend import movie_folders
        # Two filters are an "or": the first only has to be understood
        run = self._run(*movie_folders.search_args(), '--match-filter', movie_folders.theme_match(['x']),
                        '--match-filter', 'title')
        if run.returncode != 0 or not self._reads_as_json(run):
            return f"theme searches don't work ({_why(run.stderr) or 'no answer'})"

    def theme(self):
        from backend import movie_folders
        run = self._run(*movie_folders.theme_args(self.folder))
        made = self.folder / movie_folders.THEME_NAME
        if not made.exists() or not made.stat().st_size or not movie_folders._picked(run.stdout):
            return f"theme songs don't work ({_why(run.stderr) or 'no file'})"

    def audio(self):
        from backend import audio
        from backend.ytdlp_handler import YtdlpDownloader
        run = self._run(*YtdlpDownloader.download_args(),
                        *audio.ytdlp_args({'format': 'mp3', 'quality': 'best'}, self.folder))
        made = [ln[len(audio.MARKER):] for ln in run.stdout.splitlines() if ln.startswith(audio.MARKER)]
        # No cover on the test site, so only the file counts, as in a real one
        if not made or not made[-1].endswith('.mp3') or not os.path.isfile(made[-1]):
            return f"audio-only downloads don't work ({_why(run.stderr) or 'no file'})"

    def download(self):
        """A download the way YtdlpDownloader does one, speed limit included."""
        from backend.ytdlp_governor import YtdlpGovernor
        from backend.ytdlp_handler import YtdlpDownloader
        till = _Till()

        async def go():
            governor = YtdlpGovernor('update-check', limiter=till)
            try:
                process = await asyncio.create_subprocess_exec(
                    self.command, *YtdlpDownloader.download_args(str(self.folder / 'download.%(ext)s')),
                    '-f', YtdlpDownloader.format_selector('best', 1080), *governor.args, *self.common, self.url,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, **governor.spawn_kwargs())
                governor.start()
                try:
                    out, _ = await asyncio.wait_for(process.communicate(), CHECK_TIMEOUT)
                except asyncio.TimeoutError:
                    process.kill()
                    await process.wait()
                    raise subprocess.TimeoutExpired('yt-dlp', CHECK_TIMEOUT) from None
                return process.returncode, out.decode(errors='replace'), governor.attached
            finally:
                await governor.close()

        code, out, attached = asyncio.run(go())
        got = self.folder / 'download.wav'
        if code != 0 or not got.exists() or got.read_bytes() != self.content:
            return f"a test download failed ({_why(out) or 'no file'})"
        # A real download reports its progress in lines we read
        if not any(YtdlpDownloader({}).parse_progress(line) for line in out.splitlines()):
            return "its progress can't be read"
        if not attached or not till.paid:
            return "DownLee's speed limit no longer reaches it"


def check(installation, version=None) -> dict:
    """{check: what is wrong}, empty when all is well. `version` is what it
    should say it is. Nothing here leaves the machine."""
    says = installation.running_version()
    if not says:
        return {'start': "it doesn't start"}
    if version and version_key(says) != version_key(version):
        return {'start': f'it still says it is {says}'}
    with _test_site() as (url, content), ThreadPoolExecutor(max_workers=2) as pool:
        def attempt(name):
            with tempfile.TemporaryDirectory(prefix='downlee-ytdlp-') as folder:
                try:
                    return getattr(_Checks(installation.command, url, content, folder), name)()
                except subprocess.TimeoutExpired:
                    return 'it took too long'
                except Exception as e:  # noqa: BLE001 - whatever it is, it didn't work
                    logger.warning("yt-dlp check %s failed", name, exc_info=True)
                    return f'the {name} check failed ({safe_text(e) or type(e).__name__})'

        def twice(name):
            # A busy machine must not cost a good version its chance
            return attempt(name) and attempt(name)
        return {name: wrong for name, wrong in zip(CHECKS, pool.map(twice, CHECKS)) if wrong}


# --------------------------------------------------------------------------
# An update
# --------------------------------------------------------------------------

_busy = threading.Lock()
_start_lock = threading.Lock()
_thread = None
_live = {}


def _installation():
    from backend.ytdlp_handler import YtdlpDownloader
    return Installation(YtdlpDownloader.YTDLP_PATH)


def _load():
    try:
        stored = json.loads(get_db().get_setting(SETTINGS_KEY) or '{}')
    except (ValueError, TypeError):
        stored = {}
    return stored if isinstance(stored, dict) else {}


def _remember(outcome):
    """`last` the last run, `last_update` the last one with a new version,
    `skipped` a version that didn't work here."""
    stored = _load()
    at = datetime.now().isoformat()
    stored['last'] = {k: outcome.get(k) for k in ('status', 'message', 'from', 'to')} | {'at': at}
    if outcome['status'] == 'updated':
        if outcome['from'] != outcome['to']:
            stored['last_update'] = {'from': outcome['from'], 'to': outcome['to'], 'at': at}
        stored.pop('skipped', None)
    if outcome.get('skip'):
        stored['skipped'] = {**outcome['skip'], 'at': at}
    get_db().set_setting(SETTINGS_KEY, json.dumps(stored))


def _outcome(status, message, before=None, after=None, **extra):
    return {'status': status, 'message': message, 'from': before, 'to': after, **extra}


def running() -> bool:
    return _busy.locked() or bool(_thread and _thread.is_alive())


def status() -> dict:
    """For the page: what is going on now, and how it went before."""
    live = dict(_live)
    stored = _load()
    return {
        'running': running(),
        'phase': live.get('phase'),
        'target': live.get('target'),
        'waiting_for': gate.inside if live.get('phase') == 'waiting' else 0,
        'last': stored.get('last'),
        'last_update': stored.get('last_update'),
        'skipped': stored.get('skipped'),
    }


def start(retry_skipped=False) -> bool:
    """Run it as the job it is, on a thread. False if one is already going."""
    global _thread

    def work():
        from backend import jobs
        try:
            jobs.run_job('ytdlp_upgrade', retry_skipped=retry_skipped)
        except Exception as e:  # noqa: BLE001 - recorded on the job already
            logger.warning("yt-dlp update failed: %s", safe_text(e))

    with _start_lock:
        if running():
            return False
        _thread = threading.Thread(target=work, daemon=True, name='ytdlp-update')
        _thread.start()
        return True


def run(retry_skipped=False) -> dict:
    """The job. -> {status, message, from, to, retry_after?}; every outcome is
    an answer rather than an exception, except finding one already running."""
    if not _busy.acquire(blocking=False):
        raise RuntimeError('yt-dlp is already being updated')
    try:
        _live.update(phase='checking')
        try:
            outcome = _update(_installation(), retry_skipped)
        except Unreachable:
            outcome = _outcome('offline', "couldn't reach the package index (no internet?), nothing changed",
                               retry_after=RETRY_SECONDS)
        except Exception as e:  # noqa: BLE001
            logger.exception("yt-dlp update failed")
            outcome = _outcome('failed', f"couldn't update, nothing changed ({safe_text(e) or type(e).__name__})")
        logger.info("yt-dlp update: %s: %s", outcome['status'], outcome['message'])
        _remember(outcome)
        return outcome
    finally:
        _live.clear()
        _busy.release()


def _update(inst, retry_skipped):
    with inst.lock():
        if inst.journal.exists():  # one that recover() couldn't undo at startup
            try:
                inst.restore()
            except Exception:  # noqa: BLE001 - installing it anew is the other way out
                logger.exception("could not undo the last yt-dlp update")
        inst.settle()
        before = inst.running_version()
        have = inst.installed(YTDLP)
        name = before or shown_version(have)
        newest, ejs = inst.newest()

        pins = {}
        if not before or version_key(newest) > version_key(have):
            pins[YTDLP] = newest
        if pins or version_key(newest) == version_key(have):
            if ejs and inst.installed(EJS) not in (None, ejs):
                pins[EJS] = ejs
        if not pins:
            return _outcome('current', f'already up to date ({name})', name, name)
        target = shown_version(newest)
        _live['target'] = target
        skipped = _load().get('skipped') or {}
        if before and skipped.get('pins') == pins and not retry_skipped:
            return _outcome('skipped', f"still {name}: {target} didn't work here, waiting for a newer version",
                            name, name)

        _live['phase'] = 'preparing'
        try:
            if before:
                pins = inst.with_requirements(pins)
            inst.download(pins)
            # What the old one can't do isn't the new one's fault. One that
            # doesn't even start can only get better.
            already = set(check(inst)) if before else set(CHECKS)
            entry = inst.back_up(pins, before)
            _live['phase'] = 'waiting'
            if not gate.close(WAIT_SECONDS):
                inst.settle()
                return _outcome('postponed', f'{target} is waiting: yt-dlp was downloading for '
                                             f'{WAIT_SECONDS // 3600} hours on end, nothing changed',
                                name, name, retry_after=RETRY_SECONDS)
            try:
                outcome = _swap(inst, entry, name, target, already)
            finally:
                gate.open()
        except BaseException:
            if not inst.journal.exists():
                inst.settle()
            raise
        if outcome['status'] != 'rollback_failed':
            inst.settle()
        return outcome


def _swap(inst, entry, name, target, already):
    """The part nobody may run yt-dlp in."""
    pins = entry['pins']
    changed = f'updated {name} -> {target}'
    if not entry['version']:
        changed = f"installed {target} anew, since it didn't start"
    elif YTDLP not in pins:  # only what goes with it was behind
        changed = f'updated {target}, with ' + ', '.join(f'{n} {inst.installed(n)} -> {v}' for n, v in pins.items())
    skip = None
    _live['phase'] = 'installing'
    inst.write_journal(entry)
    try:
        inst.install(pins)
    except (PipFailed, Unreachable) as e:
        reason = f"it couldn't be installed: {e or 'incomplete download'}"
    else:
        _live['phase'] = 'verifying'
        try:
            wrong = check(inst, pins.get(YTDLP) or name)
        except Exception as e:  # noqa: BLE001 - unproven is not good enough to keep
            logger.exception("the new yt-dlp could not be checked")
            wrong = {'check': f"it couldn't be checked ({safe_text(e) or type(e).__name__})"}
        new = [text for key, text in wrong.items() if key not in already]
        if not new:
            still = f' (as before, {next(iter(wrong.values()))})' if wrong else ''
            return _outcome('updated', f'{changed}{still}', name, target)
        reason = new[0]
        # The pins asked for, not what came along: that is what the next run compares
        skip = {'version': target, 'reason': reason, 'pins': {n: v for n, v in pins.items() if n in (YTDLP, EJS)}}

    logger.warning("yt-dlp %s: %s; going back", target, reason)
    _live['phase'] = 'rolling_back'
    try:
        inst.restore()
        back = inst.running_version()
        if entry['version'] and back != entry['version']:
            raise RuntimeError(f"it says it is {back}" if back else "it doesn't start")
    except Exception as e:  # noqa: BLE001
        logger.exception("yt-dlp could not be rolled back")
        return _outcome('rollback_failed', f"{target} doesn't work and going back to {name} failed too "
                                           f"({safe_text(e)}): downloads from links may not work. {reason}",
                        name, None, skip=skip)
    if not entry['version']:
        return _outcome('failed', f"it doesn't start, and {target} didn't help: {reason}", name, name)
    return _outcome('rolled_back', f"went back to {name}: {target} doesn't work here, {reason}", name, name, skip=skip)


def recover(wait=60):
    """At startup, before anything runs yt-dlp: undo an update that a restart
    or a power cut interrupted. Never raises."""
    try:
        inst = _installation()
        if not inst.journal.exists():
            return False
        with inst.lock(wait):
            if not inst.journal.exists():
                return False
            entry = inst.restore()
            inst.settle()
        to = shown_version(entry['pins'].get(YTDLP)) or 'yt-dlp-ejs'
        logger.warning("an interrupted yt-dlp update was undone")
        _remember(_outcome('interrupted', f"the update to {to} was interrupted, went back to "
                                          f"{entry['version'] or 'what was there'}", entry['version'], entry['version']))
        return True
    except Exception:  # noqa: BLE001 - DownLee has to start without yt-dlp too
        logger.exception("could not undo an interrupted yt-dlp update")
        return False
