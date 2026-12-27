"""yt-dlp updates: a made-up virtualenv and a pip that writes files into it.

The files, the backup, the journal and the outcomes are real; what pip and the
checks answer is scripted. The checks themselves run at the end of this file
against a small stand-in for yt-dlp - and DownLee's real plugin.
"""
import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta

import pytest

from backend import jobs
from backend import ytdlp_update as up
from backend.ytdlp_gate import gate

OLD, NEW, NEWER = '2026.1.5', '2026.2.9', '2026.3.1'
SITE = 'lib/python3.12/site-packages'


class FakeVenv:
    """`install(name, version)` writes a package the way pip does."""

    def __init__(self, root):
        self.root = root
        self.site = root / SITE
        self.site.mkdir(parents=True)
        (root / 'bin').mkdir()
        self.index = {'yt-dlp': NEW, 'yt-dlp-ejs': '0.9.0'}
        self.online = True
        self.wheels = {}
        self.calls = []
        self.on_install = None
        self.command = root / 'bin' / 'yt-dlp'

    def install(self, name, version):
        import shutil
        folder = name.replace('-', '_')
        shutil.rmtree(self.site / folder, ignore_errors=True)
        for old in self.site.glob(f'{folder}-*.dist-info'):
            shutil.rmtree(old)
        files = {f'{folder}/__init__.py': f'# {version}\n', f'{folder}/only_{version}.py': '',
                 f'{folder}-{version}.dist-info/METADATA': f'Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n'}
        if name == 'yt-dlp':
            files['../../../bin/yt-dlp'] = f"#!/bin/sh\necho {up.shown_version(version)}\n"
            files['../../../share/man/yt-dlp.1'] = f'manual {version}'
        for path, text in files.items():
            target = self.site / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        self.command.exists() and self.command.chmod(0o755)
        record = self.site / f'{folder}-{version}.dist-info' / 'RECORD'
        record.write_text(''.join(f'{p},,\n' for p in [*files, f'{folder}-{version}.dist-info/RECORD']))

    def pip(self, _inst, *args, timeout=None):
        self.calls.append(args)
        wanted = [a for a in args if a.startswith('yt-dlp') or '==' in a]
        if '--dry-run' in args:
            if not self.online:
                raise up.Unreachable()
            if '--ignore-installed' in args:
                requires = [f"yt-dlp-ejs=={self.index['yt-dlp-ejs']}; extra == 'default'", 'brotli; extra == "default"']
                found = [{'name': 'yt-dlp', 'version': self.index['yt-dlp'], 'requires_dist': requires}]
            else:
                found = [dict(zip(('name', 'version'), w.split('=='))) for w in wanted]
            return json.dumps({'install': [{'metadata': m} for m in found]})
        if args[0] == 'download':
            self.wheels = dict(w.split('==') for w in wanted)
            return ''
        assert args[0] == 'install' and '--no-index' in args and '--no-deps' in args
        assert gate.closed, 'installed while yt-dlp could run'
        for w in wanted:
            name, version = w.split('==')
            assert self.wheels[name] == version
            self.install(name, version)
        if self.on_install:
            self.on_install()
        return ''

    def files(self):
        return {str(p.relative_to(self.root)): p.read_bytes() for p in sorted(self.root.rglob('*'))
                if p.is_file() and '.ytdlp-update' not in p.parts}

    def leftovers(self):
        home = self.root / '.ytdlp-update'
        return sorted(p.name for p in home.iterdir()) if home.exists() else []


@pytest.fixture
def venv(ytdlp_env, monkeypatch, db):
    fake = FakeVenv(ytdlp_env.venv)
    fake.install('yt-dlp', OLD)
    fake.install('yt-dlp-ejs', '0.3.1')
    monkeypatch.setattr(up.Installation, '_pip', lambda inst, *a, **k: fake.pip(inst, *a, **k))
    monkeypatch.setattr(up, 'WAIT_SECONDS', 0.05)
    # {version: what is wrong with it}
    fake.wrong = {}

    def check(inst, version=None):
        says = inst.running_version()
        return dict(fake.wrong.get(says, {})) if says else {'start': "it doesn't start"}
    monkeypatch.setattr(up, 'check', check)
    return fake


@pytest.fixture
def inst():
    return up._installation()


def schedule():
    return jobs.read_schedules()['ytdlp_upgrade']


PLUGIN = {'download': "DownLee's speed limit no longer reaches it"}


# --- versions ---------------------------------------------------------------------

def test_pip_and_ytdlp_write_the_same_version_differently():
    assert up.version_key('2026.01.09') == up.version_key('2026.1.9')
    assert up.version_key('2026.1.10') > up.version_key('2026.1.9')
    assert up.version_key('2026.1.9.232000.dev0') > up.version_key('2026.1.9')
    assert up.version_key(None) == () and up.version_key('') == ()
    assert up.shown_version('2026.1.9') == '2026.01.09'
    assert up.shown_version('0.9.0') == '0.9.0' and up.shown_version(None) == ''


# --- the ways it can end --------------------------------------------------------------

def test_an_update_takes_the_solver_along(venv, inst):
    outcome = jobs.run_job('ytdlp_upgrade')
    assert outcome['status'] == 'updated'
    assert inst.running_version() == '2026.02.09' and inst.installed('yt-dlp-ejs') == '0.9.0'
    assert schedule()['last_status'] == 'ok' and schedule()['last_summary'] == 'updated 2026.01.05 -> 2026.02.09'
    state = up.status()
    assert state['last_update']['from'] == '2026.01.05' and state['last_update']['to'] == '2026.02.09'
    assert not state['running'] and state['phase'] is None and state['skipped'] is None
    assert venv.leftovers() == ['lock'] and not gate.closed


def test_nothing_newer_changes_nothing(venv):
    venv.index = {'yt-dlp': OLD, 'yt-dlp-ejs': '0.3.1'}
    before = venv.files()
    assert jobs.run_job('ytdlp_upgrade')['status'] == 'current'
    assert schedule()['last_summary'] == 'already up to date (2026.01.05)'
    assert venv.files() == before and len(venv.calls) == 1


def test_an_installed_nightly_is_not_downgraded(venv):
    venv.install('yt-dlp', '2026.2.10.1.dev0')
    assert up.run()['status'] == 'current'


def test_a_solver_that_fell_behind_is_brought_along(venv, inst):
    venv.index['yt-dlp'] = OLD
    outcome = up.run()
    assert outcome['message'] == 'updated 2026.01.05, with yt-dlp-ejs 0.3.1 -> 0.9.0'
    assert inst.installed('yt-dlp-ejs') == '0.9.0' and up.status()['last_update'] is None


def test_without_the_solver_none_is_installed(venv, inst):
    import shutil
    shutil.rmtree(venv.site / 'yt_dlp_ejs')
    shutil.rmtree(venv.site / 'yt_dlp_ejs-0.3.1.dist-info')
    assert up.run()['status'] == 'updated' and inst.installed('yt-dlp-ejs') is None


def test_a_version_that_does_not_work_is_rolled_back_to_the_byte(venv):
    venv.wrong['2026.02.09'] = PLUGIN
    before = venv.files()
    outcome = jobs.run_job('ytdlp_upgrade')
    assert outcome['status'] == 'rolled_back'
    assert venv.files() == before
    assert schedule()['last_status'] == 'error'
    assert schedule()['last_summary'] == ("went back to 2026.01.05: 2026.02.09 doesn't work here, "
                                          "DownLee's speed limit no longer reaches it")
    assert up.status()['skipped']['version'] == '2026.02.09'
    assert venv.leftovers() == ['lock'] and not gate.closed


def test_a_rolled_back_version_is_left_alone_until_a_newer_one(venv, inst):
    venv.wrong['2026.02.09'] = PLUGIN
    up.run()
    venv.calls.clear()
    outcome = jobs.run_job('ytdlp_upgrade')
    assert outcome['status'] == 'skipped' and len(venv.calls) == 1       # only looked
    assert schedule()['last_status'] == 'ok'
    venv.index['yt-dlp'] = NEWER
    assert up.run()['status'] == 'updated' and inst.running_version() == '2026.03.01'
    assert up.status()['skipped'] is None


def test_a_rolled_back_version_can_be_asked_for_again(venv):
    venv.wrong['2026.02.09'] = PLUGIN
    up.run()
    venv.wrong.clear()
    assert up.run(retry_skipped=True)['status'] == 'updated'


def test_what_the_old_version_failed_too_is_not_held_against_the_new_one(venv):
    venv.wrong = {'2026.01.05': {'theme': "theme songs don't work"}, '2026.02.09': {'theme': "theme songs don't work"}}
    outcome = up.run()
    assert outcome['status'] == 'updated' and "as before, theme songs don't work" in outcome['message']


def test_a_failed_installation_goes_back_but_is_tried_again(venv):
    before = venv.files()

    def half_done():
        (venv.site / 'yt_dlp' / '__init__.py').unlink()
        raise up.PipFailed('No space left on device')
    venv.on_install = half_done
    outcome = up.run()
    assert outcome['status'] == 'rolled_back' and 'No space left' in outcome['message']
    assert venv.files() == before and up.status()['skipped'] is None


def test_checks_that_crash_do_not_leave_the_new_version_in(venv, monkeypatch):
    real = up.check
    monkeypatch.setattr(up, 'check', lambda i, v=None: real(i, v) if not v else 1 / 0)
    before = venv.files()
    assert up.run()['status'] == 'rolled_back' and venv.files() == before and not gate.closed


def test_a_rollback_that_fails_says_so_and_the_next_run_repairs_it(venv, monkeypatch, inst):
    venv.wrong['2026.02.09'] = PLUGIN
    venv.on_install = lambda: venv.command.write_text('#!/bin/sh\nexit 1\n')
    real = up.Installation.restore

    def broken(self):
        raise OSError(5, 'Input/output error')
    monkeypatch.setattr(up.Installation, 'restore', broken)
    outcome = jobs.run_job('ytdlp_upgrade')
    assert outcome['status'] == 'rollback_failed'
    assert 'going back to 2026.01.05 failed too' in schedule()['last_summary']
    assert schedule()['last_status'] == 'error' and 'journal.json' in venv.leftovers()

    # Its backup still unusable: installed anew, though that version is on the
    # skip list - anything beats a yt-dlp that doesn't start
    venv.on_install = None
    venv.wrong.clear()
    outcome = up.run()
    assert outcome['status'] == 'updated' and inst.running_version() == '2026.02.09'
    assert "installed 2026.02.09 anew" in outcome['message']
    monkeypatch.setattr(up.Installation, 'restore', real)


def test_a_broken_ytdlp_that_stays_broken(venv):
    venv.command.write_text('#!/bin/sh\nexit 1\n')
    venv.on_install = lambda: venv.command.write_text('#!/bin/sh\nexit 1\n')
    outcome = up.run()
    assert outcome['status'] == 'failed' and "2026.02.09 didn't help" in outcome['message']


def test_no_internet_is_no_alarm_and_comes_back_later(venv):
    venv.online = False
    now = datetime.now()
    assert jobs.run_job('ytdlp_upgrade')['status'] == 'offline'
    entry = schedule()
    assert entry['last_status'] == 'ok' and "couldn't reach" in entry['last_summary']
    assert datetime.fromisoformat(entry['retry_at']) >= now + timedelta(seconds=up.RETRY_SECONDS)


def test_a_missing_virtualenv_is_a_plain_failure(db, ytdlp_env):
    outcome = up.run()
    assert outcome['status'] == 'failed' and 'nothing changed' in outcome['message']


# --- running downloads --------------------------------------------------------------------

def test_a_download_that_goes_on_for_hours_postpones_it(venv):
    before = venv.files()
    with gate.use():
        outcome = jobs.run_job('ytdlp_upgrade')
        assert not gate.closed
    assert outcome['status'] == 'postponed' and venv.files() == before
    assert schedule()['last_status'] == 'ok' and schedule()['retry_at']
    assert venv.leftovers() == ['lock']


def test_it_goes_ahead_when_the_download_ends(venv, monkeypatch):
    monkeypatch.setattr(up, 'WAIT_SECONDS', 10)
    seen = {}
    gate._try_enter()

    def finish():
        # The download ends once the update waits for it, however long the
        # preparing took; the deadline only keeps a broken update from hanging.
        deadline = time.monotonic() + 30
        while up.status()['phase'] != 'waiting' and time.monotonic() < deadline:
            time.sleep(0.02)
        seen.update(up.status())
        gate.leave()
    download = threading.Thread(target=finish, daemon=True)
    download.start()
    assert up.run()['status'] == 'updated'
    download.join(5)
    assert (seen['running'], seen['phase'], seen['waiting_for'], seen['target']) == (True, 'waiting', 1, '2026.02.09')


# --- interrupted ------------------------------------------------------------------------------

class PowerCut(BaseException):
    pass


@pytest.fixture
def cut_off(venv):
    """An update cut off after pip had half replaced the package."""
    before = venv.files()

    def cut():
        for p in (venv.site / 'yt_dlp-2026.2.9.dist-info').iterdir():
            p.unlink()                                   # RECORD comes last
        os.rename(venv.site / 'yt_dlp_ejs', venv.site / '~t_dlp_ejs')
        raise PowerCut()
    venv.on_install = cut
    with pytest.raises(PowerCut):
        up.run()
    venv.on_install = None
    assert 'journal.json' in venv.leftovers() and venv.files() != before
    return before


def test_a_restart_undoes_a_half_done_update(venv, cut_off):
    assert up.recover() is True
    assert venv.files() == cut_off and venv.leftovers() == ['lock']
    assert up.status()['last']['status'] == 'interrupted'
    assert 'went back to 2026.01.05' in up.status()['last']['message']
    assert up.recover() is False


def test_undoing_it_can_itself_be_interrupted(venv, cut_off, monkeypatch):
    import shutil
    real = shutil.copytree

    def cut(*a, **k):
        raise PowerCut()
    monkeypatch.setattr(shutil, 'copytree', cut)
    with pytest.raises(PowerCut):
        up.recover()
    monkeypatch.setattr(shutil, 'copytree', real)
    assert up.recover() is True and venv.files() == cut_off


def test_a_run_undoes_it_too_when_the_start_could_not(venv, cut_off):
    assert up.run()['status'] == 'updated'


def test_recover_never_raises(venv, cut_off, monkeypatch):
    monkeypatch.setattr(up.Installation, 'restore', lambda self: 1 / 0)
    assert up.recover() is False


def test_a_backup_without_a_journal_was_never_needed(venv, inst):
    inst.backup.mkdir(parents=True)
    (inst.backup / 'half').write_text('x')
    before = venv.files()
    assert up.recover() is False and venv.files() == before
    up.run()
    assert venv.leftovers() == ['lock']


# --- one at a time ------------------------------------------------------------------------------

def test_two_at_once_are_refused(venv, ytdlp_env, monkeypatch):
    entered, go_on = threading.Event(), threading.Event()
    real = up._update

    def slow(*a):
        entered.set()
        go_on.wait(5)
        return real(*a)
    monkeypatch.setattr(up, '_update', slow)
    assert ytdlp_env.real_start() is True
    assert entered.wait(5) and up.running()
    assert ytdlp_env.real_start() is False
    with pytest.raises(RuntimeError, match='already'):
        up.run()
    go_on.set()
    up._thread.join(10)
    assert not up.running() and schedule()['last_status'] == 'ok'


def test_another_process_updating_it_is_respected(venv, inst):
    with inst.lock():
        outcome = up.run()
    assert outcome['status'] == 'failed' and 'another process' in outcome['message']


# --- pip ------------------------------------------------------------------------------------------

@pytest.fixture
def pip(tmp_path, ytdlp_env, monkeypatch):
    """The real `_pip`, with a script for the virtualenv's python."""
    monkeypatch.setattr(up.Installation, '_pip', ytdlp_env.real_pip)
    bin_ = tmp_path / 'v' / 'bin'
    bin_.mkdir(parents=True)

    def answer(script):
        (bin_ / 'python').write_text('#!/bin/sh\n' + script)
        (bin_ / 'python').chmod(0o755)
        return up.Installation(bin_ / 'yt-dlp')
    return answer


@pytest.mark.parametrize('stderr', [
    'ERROR: Could not find a version that satisfies the requirement yt-dlp (from versions: none)',
    'WARNING: Retrying after connection broken by NewConnectionError',
    'ReadTimeoutError: Read timed out.',
])
def test_no_answer_from_the_index_is_told_from_a_failure(pip, stderr):
    with pytest.raises(up.Unreachable):
        pip(f"echo '{stderr}' >&2; exit 1").newest()


def test_a_pip_failure_keeps_its_reason_without_logins(pip):
    inst = pip("echo 'ERROR: no wheel at https://me:hunter2@host/x' >&2; echo '[notice] upgrade pip' >&2; exit 1")
    with pytest.raises(up.PipFailed) as e:
        inst.newest()
    assert str(e.value) == 'no wheel at https://host'
    with pytest.raises(up.PipFailed, match='made no sense'):
        pip('echo hello').newest()
    with pytest.raises(up.Unreachable):
        pip("echo '{\"install\": []}'").newest()
    with pytest.raises(up.PipFailed, match='too long'):
        pip('exec /bin/sleep 5')._pip('x', timeout=0.1)
    os.unlink(inst.python)
    with pytest.raises(up.PipFailed, match='could not run'):
        inst.newest()


def test_a_pip_that_outlives_downlee_keeps_the_lock(pip):
    inst = pip('(/bin/sleep 0.7) >/dev/null 2>&1 &')
    with inst.lock():
        inst._pip('install')
    with pytest.raises(RuntimeError, match='another process'):
        with inst.lock():
            pass
    with inst.lock(wait=10):
        pass


# --- the job and its routes ------------------------------------------------------------------------

def test_it_is_on_out_of_the_box_weekly_at_night(db):
    entry = schedule()
    assert (entry['enabled'], entry['time'], entry['days']) == (True, '05:00', [6])


def test_a_schedule_nobody_chose_gets_the_new_default_and_a_chosen_one_stays(db):
    # Saving any job used to write every job's defaults
    db.set_setting(jobs.SETTINGS_KEY, json.dumps({'ytdlp_upgrade': {
        'enabled': False, 'time': '03:00', 'days': jobs.ALL_DAYS, 'armed_at': None,
        'last_run': '2026-01-01T10:00:00', 'last_status': 'ok', 'last_summary': 'x'}}))
    assert schedule()['enabled'] is True and schedule()['last_summary'] == 'x'
    jobs.save_schedule('ytdlp_upgrade', enabled=False, at='03:00', days=jobs.ALL_DAYS)
    jobs.save_schedule('check_files', enabled=True)
    assert schedule()['enabled'] is False


def test_the_scheduler_only_starts_it_and_goes_on(db, ytdlp_env, monkeypatch):
    ran = []
    monkeypatch.setitem(jobs.JOBS['theme_sync'], 'run', lambda: ran.append(1) or {})
    sunday = datetime(2026, 9, 20, 5, 1)
    jobs.JobScheduler().tick(now=sunday)
    assert ytdlp_env.starts == [{}] and ran == [1]
    monkeypatch.setitem(jobs.JOBS['ytdlp_upgrade'], 'running', lambda: True)
    jobs.JobScheduler().tick(now=sunday)
    assert ytdlp_env.starts == [{}]
    monkeypatch.setitem(jobs.JOBS['ytdlp_upgrade'], 'running', lambda: False)
    jobs._record('ytdlp_upgrade', sunday, 'ok', 'done')
    jobs.JobScheduler().tick(now=sunday)
    jobs.JobScheduler().tick(now=sunday + timedelta(days=1))
    assert ytdlp_env.starts == [{}]


def test_a_retry_runs_on_any_day_until_it_is_done_or_switched_off(db):
    monday = datetime(2026, 9, 21, 8, 0)
    jobs._record('ytdlp_upgrade', monday, 'ok', 'postponed', retry_at=monday + timedelta(hours=3))
    entry = schedule()
    assert jobs.next_run(entry, monday) == monday + timedelta(hours=3)
    assert not jobs._is_due(entry, monday + timedelta(hours=2))
    assert jobs._is_due(entry, monday + timedelta(hours=3))
    assert jobs.next_run(entry, monday + timedelta(hours=4)) == datetime(2026, 9, 27, 5, 0)
    assert jobs.save_schedule('ytdlp_upgrade', enabled=False)['retry_at'] is None
    jobs._record('ytdlp_upgrade', monday, 'ok', 'postponed', retry_at=monday)
    assert not jobs._is_due(schedule(), monday + timedelta(hours=3))
    jobs._record('ytdlp_upgrade', monday, 'ok', 'done')
    assert schedule()['retry_at'] is None


def test_the_routes(client, auth, ytdlp_env):
    body = client.post('/api/jobs/ytdlp-upgrade', headers=auth).get_json()
    assert body['started'] is True and body['running'] is False and body['last'] is None
    client.post('/api/jobs/ytdlp-upgrade', headers=auth, json={'retry_skipped': True})
    assert ytdlp_env.starts == [{'retry_skipped': False}, {'retry_skipped': True}]
    up._remember({'status': 'current', 'message': 'fine', 'from': '1', 'to': '1'})
    assert client.get('/api/jobs/ytdlp-update', headers=auth).get_json()['last']['message'] == 'fine'
    assert client.get('/api/jobs/ytdlp-update').status_code == 401


# --- the checks, against a stand-in for yt-dlp ----------------------------------------------------------

STAND_IN = """#!{python}
import glob, json, os, sys, types, urllib.request
broken = {broken!r}
args = sys.argv[1:]
if args == ['--version']:
    print('2026.02.09'); sys.exit(broken == 'start')
if broken and broken in args:
    sys.exit(f'yt-dlp: error: no such option: {{broken}}')

class FileDownloader:
    params = {{'ratelimit': None}}
    def slow_down(self, start, now, count): pass
if broken == 'slow_down':
    del FileDownloader.slow_down
for name in ('yt_dlp', 'yt_dlp.downloader', 'yt_dlp.downloader.common'):
    sys.modules[name] = types.ModuleType(name)
sys.modules['yt_dlp.downloader.common'].FileDownloader = FileDownloader
if broken != 'plugins':
    for root in os.environ.get('PYTHONPATH', '').split(os.pathsep):
        for f in glob.glob(root + '/yt_dlp_plugins/postprocessor/*.py'):
            try:
                exec(compile(open(f).read(), f, 'exec'), {{'__name__': 'plugin'}})
            except Exception as e:
                print('plugin failed', e)

url = args[-1]
assert args[args.index('--proxy') + 1] == '' and url.startswith('http://127.0.0.1:')
data = urllib.request.urlopen(url).read()
if '--dump-json' in args:
    print(json.dumps({{'title': 'test'}} if broken != 'json' else {{}})); sys.exit()
out = args[args.index('-o') + 1]
if '--parse-metadata' in args:
    made = out.replace('%(format_id)s', '0').replace('%(ext)s', 'mp3')
    open(made, 'wb').write(data[:100])
    print('DOWNLEE_AUDIO\t' + made); sys.exit()
if '-x' in args:
    open(out.replace('%(ext)s', 'mp3'), 'wb').write(data[:100])
    print('DOWNLEE_THEME\ttest\t' + url + '\t2\tNA\ttest'); sys.exit(101)
for n in range(1, 4):
    if broken != 'slow_down': FileDownloader().slow_down(1.0, None, n * 1000)
print('[download]  50.0% of 10.00MiB at 1.00MiB/s ETA 00:05' if broken != 'progress' else '50 percent')
open(out.replace('%(ext)s', 'wav'), 'wb').write(data if broken != 'data' else data[:9])
"""


@pytest.fixture
def stand_in(tmp_path):
    def make(broken=None):
        path = tmp_path / 'c' / 'bin' / 'yt-dlp'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(STAND_IN.format(python=sys.executable, broken=broken))
        path.chmod(0o755)
        return up.Installation(path)
    return make


def test_a_working_ytdlp_passes(stand_in):
    assert up.check(stand_in(), '2026.2.9') == {}


@pytest.mark.parametrize('broken, wrong', [
    ('start', {'start': "it doesn't start"}),
    ('plugins', {'download': "DownLee's speed limit no longer reaches it"}),
    ('slow_down', {'download': "DownLee's speed limit no longer reaches it"}),
    ('progress', {'download': "its progress can't be read"}),
    ('data', {'download': 'a test download failed'}),
    ('--retry-sleep', {'download': 'no such option: --retry-sleep', 'audio': 'no such option: --retry-sleep'}),
    ('--embed-metadata', {'audio': 'no such option: --embed-metadata'}),
    ('--audio-quality', {'theme': 'no such option: --audio-quality', 'audio': 'no such option: --audio-quality'}),
    ('--flat-playlist', {'search': 'no such option: --flat-playlist'}),
    ('--no-download', {'link': 'no such option: --no-download'}),
    ('json', {'link': "it can't look up a link", 'search': "theme searches don't work"}),
])
def test_what_no_longer_works_is_found(stand_in, broken, wrong):
    got = up.check(stand_in(broken))
    assert set(got) == set(wrong)
    for key, text in wrong.items():
        assert text in got[key]


def test_the_wrong_version_answering_is_a_failure(stand_in):
    assert 'still says' in up.check(stand_in(), '2026.3.1')['start']


def test_a_check_that_fails_once_gets_a_second_chance(stand_in, monkeypatch):
    calls = []

    def flaky(self):
        calls.append(1)
        if len(calls) == 1:
            raise up.subprocess.TimeoutExpired('yt-dlp', 90)
    monkeypatch.setattr(up._Checks, 'theme', flaky)
    assert up.check(stand_in()) == {} and len(calls) == 2
    monkeypatch.setattr(up._Checks, 'theme', lambda self: 1 / 0)
    assert 'the theme check failed' in up.check(stand_in())['theme']
