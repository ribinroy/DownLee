"""The gate between yt-dlp processes and an update of yt-dlp."""
import asyncio
import subprocess
import threading

import pytest

from backend.ytdlp_gate import Gate, Updating, gate


def test_it_closes_only_once_nobody_is_inside():
    g = Gate()
    g._try_enter()
    assert g.close(0.01) is False and not g.closed
    with g.use():                      # waiting to close held nobody back
        assert g.inside == 2
    threading.Timer(0.05, g.leave).start()
    assert g.close(5) is True and g.closed and g.inside == 0


def test_a_closed_gate_holds_a_thread_until_it_opens():
    g = Gate()
    assert g.close(0)
    with pytest.raises(Updating, match='being updated'):
        with g.use(0.01):
            pass
    threading.Timer(0.05, g.open).start()
    with g.use(5):
        assert g.inside == 1
    assert g.inside == 0


def test_a_failing_run_leaves_too():
    g = Gate()
    with pytest.raises(ValueError):
        with g.use():
            raise ValueError
    assert g.inside == 0


def test_a_download_waits_it_out_and_can_be_stopped_meanwhile():
    g = Gate()
    g.close(0)

    async def go():
        waiting = asyncio.create_task(g.enter())
        stopped = asyncio.create_task(g.enter())
        await asyncio.sleep(0.02)
        assert not waiting.done()
        stopped.cancel()
        g.open()
        await asyncio.wait_for(waiting, 5)
        assert g.inside == 1
    asyncio.run(go())


# --- everything that starts yt-dlp goes through it -------------------------------

def test_a_link_check_says_that_ytdlp_is_being_updated(monkeypatch):
    from backend.ytdlp_handler import YtdlpDownloader
    monkeypatch.setattr(subprocess, 'run', lambda *a, **k: pytest.fail('started during an update'))
    real = gate.use
    monkeypatch.setattr(gate, 'use', lambda wait=60: real(0.01))
    gate.close(0)
    answer = YtdlpDownloader({}).check_url('https://x.com/1')
    assert answer == {'supported': False, 'error': 'yt-dlp is being updated. Try again in a minute'}


def test_themes_and_searches_wait_too(monkeypatch, tmp_path):
    from backend import movie_folders
    monkeypatch.setattr(movie_folders, '_run', lambda *a: pytest.fail('started during an update'))
    monkeypatch.setattr(movie_folders, 'THEME_GATE_WAIT', 0.01)
    real = gate.use
    monkeypatch.setattr(gate, 'use', lambda wait=0.01: real(wait))
    gate.close(0)
    detail = {}
    assert movie_folders.fetch_theme(tmp_path / 'Heat 1995', detail=detail) == 'failed'
    assert 'being updated' in detail['error']
    with pytest.raises(ValueError, match='being updated'):
        movie_folders.search_themes('heat')


def test_a_running_check_counts(monkeypatch):
    from backend.ytdlp_handler import YtdlpDownloader
    seen = []

    def run(*a, **k):
        seen.append(gate.inside)
        raise subprocess.TimeoutExpired('yt-dlp', 60)
    monkeypatch.setattr(subprocess, 'run', run)
    YtdlpDownloader({}).check_url('https://x.com/1')
    assert seen == [1] and gate.inside == 0


def test_a_process_that_outlives_its_download_counts_until_it_ends():
    from backend.ytdlp_handler import YtdlpDownloader

    class Proc:
        returncode = None
        pid = 1

        def __init__(self):
            self.ended = asyncio.Event()

        async def wait(self):
            await self.ended.wait()

    async def go():
        dl, proc = YtdlpDownloader({}), Proc()
        await gate.enter()
        dl._leave_when_ended(proc)
        await asyncio.sleep(0.01)
        assert gate.inside == 1
        proc.ended.set()
        await asyncio.sleep(0.01)
        assert gate.inside == 0 and not dl._leaving
    asyncio.run(go())


def test_the_status_page_does_not_call_an_update_a_problem(app, db):
    from backend import status
    gate.close(0)
    item = next(i for i in status.snapshot(app)['items'] if i['id'] == 'ytdlp')
    assert (item['state'], item['message']) == ('ok', 'Being updated.')
