"""yt-dlp's share of the speed limit: the plugin inside the process and the
governor talking to it. A tiny stand-in for the yt_dlp package runs the real
plugin in a real child process; the last tests use the real yt-dlp against a
local HTTP server, where it is installed."""
import asyncio
import http.server
import os
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from backend import bandwidth as bw
from backend.ytdlp_governor import PLUGIN_ROOT, YtdlpGovernor
from tests.test_ytdlp_handler import dl, record, sock  # noqa: F401 - fixtures

MB = 1024 * 1024
PLUGIN = PLUGIN_ROOT / 'yt_dlp_plugins' / 'postprocessor' / 'downlee_governor.py'


class Till:
    """A limiter that records payments; `open` lets them through."""

    def __init__(self, limit):
        self.limit, self.paid, self.open = limit, [], True

    def current(self):
        return self.limit

    async def acquire_async(self, size, key=None):
        self.paid.append((key, size))
        while not self.open and self.limit is not None:
            await asyncio.sleep(0.01)


@pytest.fixture
def child(tmp_path):
    """Run `body` in a process where the plugin patched a stub FileDownloader.
    `block(start, total)` is what yt-dlp does after each block written."""
    pkg = tmp_path / 'yt_dlp' / 'downloader'
    pkg.mkdir(parents=True)
    (tmp_path / 'yt_dlp' / '__init__.py').touch()
    (pkg / '__init__.py').touch()
    (pkg / 'common.py').write_text(textwrap.dedent('''
        class FileDownloader:
            def __init__(self, params): self.params = params
            def slow_down(self, start, now, count): print('original', count, flush=True)
    '''))

    def make(governor, body, ratelimit=None):
        script = tmp_path / 'run.py'
        script.write_text(textwrap.dedent(f'''
            import runpy, sys, time
            sys.path.insert(0, {str(tmp_path)!r})
            runpy.run_path({str(PLUGIN)!r})
            from yt_dlp.downloader.common import FileDownloader
            fd = FileDownloader({{'ratelimit': {ratelimit!r}}})
            def block(start, count):
                fd.slow_down(start, None, count); print('block', count, flush=True)
        ''') + textwrap.dedent(body))
        return asyncio.create_subprocess_exec(
            sys.executable, str(script), stdout=asyncio.subprocess.PIPE, **governor.spawn_kwargs())
    return make


def play(limiter, child, body, during=None, **kw):
    """The whole life of one process; returns its output lines."""
    async def go():
        governor = YtdlpGovernor('m1', limiter=limiter)
        proc = await child(governor, body, **kw)
        governor.start()
        try:
            if during:
                await during(governor, proc)
            out, _ = await asyncio.wait_for(proc.communicate(), 20)
        finally:
            await governor.close()
        assert proc.returncode == 0
        return governor, out.decode().split('\n')[:-1]
    return asyncio.run(go())


def test_each_block_is_paid_for_before_the_next(child):
    till = Till(MB)
    governor, out = play(till, child, '''
        block(1.0, 100); block(1.0, 250)
        block(2.0, 80)              # the next fragment counts from zero
        block(2.0, 80)              # nothing new
        block(2.0, 30)              # started over
    ''')
    assert governor.attached
    assert till.paid == [('m1', 100), ('m1', 150), ('m1', 80), ('m1', 30)]
    assert 'original 100' in out  # a rate from the user's own config still runs


def test_without_a_limit_nothing_is_reported(child):
    till = Till(None)
    governor, out = play(till, child, 'block(1.0, 100); block(1.0, 200)')
    assert governor.attached and governor.args == [] and governor.speed() is None
    assert till.paid == [] and out == ['original 100', 'block 100', 'original 200', 'block 200']


def test_it_waits_for_the_grant_and_a_lifted_limit_frees_it(child):
    till = Till(MB)
    till.open = False

    async def during(governor, proc):
        while not till.paid:
            await asyncio.sleep(0.01)
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(proc.stdout.readline(), 0.2)  # held
        till.limit = None
    _, out = play(till, child, 'block(1.0, 100)', during)
    assert out[-1] == 'block 100'


def test_a_limit_switched_on_later_reaches_a_running_process(child, monkeypatch):
    monkeypatch.setattr('backend.ytdlp_governor.POLL_SECONDS', 0.01)
    till = Till(None)

    async def during(governor, proc):
        await proc.stdout.readline()
        till.limit = MB
    play(till, child, '''
        for i in range(1, 500):
            block(1.0, i); time.sleep(0.01)
            if i > 100: break
    ''', during)
    assert till.paid and all(size == 1 for _k, size in till.paid)


def test_the_launch_rate_is_only_a_fallback(child):
    governor, out = play(Till(MB), child, 'block(1.0, 10)', ratelimit=MB)
    assert governor.args == ['--limit-rate', str(MB)]
    assert out == ['block 10']  # the plugin is in charge: not applied twice
    _, out = play(Till(MB), child, 'block(1.0, 10)', ratelimit=5000)
    assert out == ['original 10', 'block 10']


def test_the_process_carries_on_when_the_governor_goes(child):
    async def during(governor, proc):
        while not governor.attached:
            await asyncio.sleep(0.01)
        await governor.close()
    _, out = play(Till(MB), child, 'time.sleep(0.3); block(1.0, 10); block(1.0, 20)', during, ratelimit=MB)
    assert out == ['original 10', 'block 10', 'original 20', 'block 20']  # back on the fallback


def test_the_plugin_is_inert_outside_downlee(child, monkeypatch):
    import runpy
    monkeypatch.delenv('DOWNLEE_GOVERNOR_FD', raising=False)
    runpy.run_path(str(PLUGIN))  # no yt_dlp import, no patch, no error


def test_the_launch_environment_keeps_what_was_there(monkeypatch):
    monkeypatch.setenv('PYTHONPATH', '/somewhere')
    monkeypatch.setenv('DOWNLEE_LAUNCH_RATE', '1')

    async def go():
        governor = YtdlpGovernor('m1', limiter=Till(None))
        env = governor.spawn_kwargs()['env']
        await governor.close()  # never started: nothing to wait for
        return env
    env = asyncio.run(go())
    assert env['PYTHONPATH'] == f'{PLUGIN_ROOT}{os.pathsep}/somewhere'
    assert 'DOWNLEE_LAUNCH_RATE' not in env and env['PATH'] == os.environ['PATH']


def test_speed_is_measured_over_the_last_seconds(monkeypatch):
    now = [100.0]
    monkeypatch.setattr('backend.ytdlp_governor.time', type('T', (), {'monotonic': staticmethod(lambda: now[0])}))

    async def go():
        governor = YtdlpGovernor('m1', limiter=Till(MB))
        governor.attached = True
        assert governor.speed() is None
        for _ in range(11):
            governor._paid.append((now[0], 512 * 1024))
            now[0] += 1
        assert governor.speed() == pytest.approx(512 * 4 / 5)
        now[0] += 60
        assert governor.speed() is None  # nothing lately
        await governor.close()
    asyncio.run(go())


# --- the real yt-dlp ----------------------------------------------------------

YTDLP = Path(sys.executable).parent / 'yt-dlp'
real = pytest.mark.skipif(not YTDLP.exists(), reason='yt-dlp is not installed next to this Python')


@pytest.fixture
def server():
    """Serves /<name>.mp4, 6 MB of zeros each, with ranges."""
    size, ranges = 6 * MB, []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_HEAD(self):
            self.do_GET(body=False)

        def do_GET(self, body=True):
            start = 0
            if self.headers.get('Range'):
                start = int(self.headers['Range'].split('=')[1].split('-')[0])
                ranges.append(start)
                self.send_response(206)
                self.send_header('Content-Range', f'bytes {start}-{size - 1}/{size}')
            else:
                self.send_response(200)
            self.send_header('Content-Type', 'video/mp4')
            self.send_header('Content-Length', str(size - start))
            self.end_headers()
            try:
                for _ in range((size - start) // 65536 + 1) if body else ():
                    n = min(65536, size - start)
                    self.wfile.write(b'\0' * n)
                    start += n
            except OSError:
                pass  # stopped by the test

    httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    httpd.url, httpd.size, httpd.ranges = f'http://127.0.0.1:{httpd.server_port}', size, ranges
    yield httpd
    httpd.shutdown()
    httpd.server_close()


@real
def test_real_ytdlp_shares_the_limit_and_resumes_after_a_stop(dl, db, server, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(type(dl), 'YTDLP_PATH', str(YTDLP))
    # yt-dlp must not pick up this machine's own config
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    monkeypatch.setenv('HOME', str(tmp_path))
    db.add_download_type_map(dl.get_domain(server.url), folder=str(tmp_path))
    paid = {}
    real_acquire = bw.limiter.acquire_async

    async def counting(size, key=None):
        await real_acquire(size, key=key)
        paid[key] = paid.get(key, 0) + size
    monkeypatch.setattr(bw.limiter, 'acquire_async', counting)

    async def go():
        bw.update_config({'limit': MB})
        tasks = {}
        for name in ('a', 'b'):
            url = f'{server.url}/{name}.mp4'
            record(db, name, url=url, file=f'{name}.mp4', downloaded_from='127')
            tasks[name] = asyncio.create_task(dl.download(url, name, None, name))
        while len(paid) < 2:
            await asyncio.sleep(0.05)
        since, before = time.monotonic(), sum(paid.values())
        await asyncio.sleep(1.5)
        rate = (sum(paid.values()) - before) / (time.monotonic() - since)
        assert 0.2 * MB < rate < 1.8 * MB  # both together, give or take a block

        tasks['a'].cancel()  # stopped while held back
        await asyncio.wait({tasks['a']}, timeout=5)
        assert db.get_download_by_message_id('a')['status'] == 'stopped'
        partial = (tmp_path / 'a.mp4.part').stat().st_size
        assert 0 < partial < server.size

        bw.update_config({'limit': None})  # b finishes at full speed
        await asyncio.wait_for(tasks['b'], 20)
        await dl.download(f'{server.url}/a.mp4', 'a', None, 'a')
        assert partial in server.ranges
    asyncio.run(go())
    for name in ('a', 'b'):
        assert db.get_download_by_message_id(name)['status'] == 'done'
        assert (tmp_path / f'{name}.mp4').stat().st_size == server.size
