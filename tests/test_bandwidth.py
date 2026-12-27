"""The shared download speed limit: the schedule, the bucket, how the handlers
pay into it, and the settings route. Time is faked throughout - a simulation
advances one clock through every waiter's sleeps, so an hour of transfers runs
in milliseconds and always comes out the same."""
import asyncio
import heapq
import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from backend import bandwidth as bw
from backend import netwatch, telegram_handler, vps_handler
from tests.test_netwatch import running

KB, MB = 1024, 1024 * 1024
MONDAY = datetime(2026, 6, 1)  # a Monday


def at(day, hhmm):
    """Weekday (0 = Monday) + time, in the week of MONDAY."""
    return MONDAY.replace(day=1 + day, hour=int(hhmm[:2]), minute=int(hhmm[3:]))


def rule(start, end, days=range(7), limit=MB, id='r', enabled=True):
    return {'id': id, 'enabled': enabled, 'start': start, 'end': end, 'days': list(days), 'limit': limit}


def config(limit=None, *rules):
    return {'limit': limit, 'rules': list(rules)}


class Sim:
    """A limiter on a fake clock. Each download is a closed loop - receive a
    chunk instantly, pay for it, repeat - so the limiter alone sets the pace."""

    def __init__(self, cfg, start=MONDAY):
        self.t = 0.0
        self.now = start
        self.limiter = bw.SpeedLimiter(clock=lambda: self.t, now=lambda: self.now, load=lambda: cfg)
        self.got = {}
        self.heap = []
        self.longest = 0

    def add(self, name, chunk):
        self.got[name] = 0
        heapq.heappush(self.heap, (self.t, len(self.got), name, self._loop(name, chunk)))

    def _loop(self, name, chunk):
        while True:
            self.got[name] += chunk
            yield from self.limiter._pay(chunk, name)

    def run(self, seconds):
        end = self.t + seconds
        while self.heap[0][0] <= end:
            when, order, name, loop = heapq.heappop(self.heap)
            self.t = max(self.t, when)
            wait = next(loop)
            self.longest = max(self.longest, wait)
            heapq.heappush(self.heap, (self.t + wait, order, name, loop))
        self.t = end

    def rate(self, seconds):
        before = dict(self.got)
        self.run(seconds)
        return {k: (v - before[k]) / seconds for k, v in self.got.items()}


# --- schedule ----------------------------------------------------------------

def test_a_window_covers_its_start_and_not_its_end():
    cfg = config(None, rule('08:00', '18:00', [0, 2]))
    assert bw.limit_at(cfg, at(0, '07:59')) is None
    assert bw.limit_at(cfg, at(0, '08:00')) == MB
    assert bw.limit_at(cfg, at(0, '17:59').replace(second=59)) == MB
    assert bw.limit_at(cfg, at(0, '18:00')) is None
    assert bw.limit_at(cfg, at(1, '12:00')) is None  # Tuesday isn't in it


def test_a_window_over_midnight_belongs_to_the_day_it_starts():
    cfg = config(MB, rule('22:00', '06:00', [6], limit=None))  # Sunday night
    assert bw.rule_at(cfg, at(6, '23:00')) and bw.rule_at(cfg, at(0, '05:59'))
    assert not bw.rule_at(cfg, at(6, '05:00'))  # that is Saturday's night
    assert not bw.rule_at(cfg, at(0, '06:00')) and not bw.rule_at(cfg, at(0, '23:00'))


def test_the_same_start_and_end_is_a_full_day():
    cfg = config(None, rule('09:00', '09:00', [0]))
    assert [bool(bw.rule_at(cfg, t)) for t in (at(0, '08:59'), at(0, '09:00'), at(1, '08:59'), at(1, '09:00'))] \
        == [False, True, True, False]


def test_the_first_matching_rule_wins_whatever_its_limit():
    full = rule('12:00', '13:00', limit=None, id='lunch')
    slow = rule('08:00', '18:00', limit=2 * MB, id='day')
    assert bw.rule_at(config(MB, full, slow), at(0, '12:30'))['id'] == 'lunch'
    assert bw.rule_at(config(MB, slow, full), at(0, '12:30'))['id'] == 'day'
    assert bw.rule_at(config(MB, {**full, 'enabled': False}, slow), at(0, '12:30'))['id'] == 'day'
    # unlimited by a rule is a decision, not "no rule": it beats the base
    assert bw.limit_at(config(MB, full), at(0, '12:30')) is None


def test_the_next_change_is_of_the_limit_not_of_the_rule():
    cfg = config(None, rule('08:00', '12:00', id='a'), rule('12:00', '18:00', id='b'))
    assert bw.next_change(cfg, at(0, '09:00')) == (at(0, '18:00'), None)
    when, by = bw.next_change(cfg, at(0, '18:00'))
    assert when == at(1, '08:00') and by['id'] == 'a'
    # once a week, asked right after it ended
    when, _ = bw.next_change(config(None, rule('08:00', '09:00', [0])), at(0, '09:00'))
    assert when == datetime(2026, 6, 8, 8, 0)


def test_no_next_change_when_nothing_ever_differs():
    assert bw.next_change(config(MB), at(0, '09:00')) is None
    assert bw.next_change(config(None, rule('08:00', '09:00', enabled=False)), at(0, '07:00')) is None
    assert bw.next_change(config(MB, rule('08:00', '09:00', limit=MB)), at(0, '07:00')) is None


# --- the bucket: does the total hold? ----------------------------------------

@pytest.mark.parametrize('limit', [bw.MIN_LIMIT, 2 * MB, 100 * MB])
def test_the_total_holds_across_downloads_and_is_shared_evenly(limit):
    sim = Sim(config(limit))
    for name, chunk in (('telegram', 512 * KB), ('sftp', 128 * KB), ('ytdlp', 4 * MB), ('ytdlp2', 1000)):
        sim.add(name, chunk)
    seconds = 200 if limit < MB else 20
    sim.run(seconds)
    rates = sim.rate(seconds)
    # what is written ahead of paying is at most one chunk each
    slack = 4.7 * MB / seconds
    assert abs(sum(rates.values()) - limit) <= slack + limit * 0.05
    if limit == 2 * MB:
        # different chunk sizes, equal shares
        assert rates['telegram'] == pytest.approx(rates['sftp'], rel=0.15)


def test_one_download_alone_gets_the_whole_limit():
    sim = Sim(config(2 * MB))
    sim.add('a', 512 * KB)
    assert sim.rate(60)['a'] == pytest.approx(2 * MB, rel=0.02)


def test_an_idle_spell_does_not_buy_a_long_burst():
    sim = Sim(config(MB))
    sim.limiter.current()
    sim.t += 3600
    sim.add('a', 128 * KB)
    sim.run(10)
    assert sim.got['a'] <= 10 * MB + MB * bw.BURST_SECONDS + 2 * bw.SLICE


def test_a_changed_limit_reaches_a_waiting_download_at_once():
    cfg = config(bw.MIN_LIMIT)
    sim = Sim(cfg)
    sim.add('a', 4 * MB)  # over a minute's worth at this rate
    sim.run(2)
    assert sim.got['a'] == 4 * MB
    sim.limiter.set_config(config(8 * MB))
    assert sim.rate(10)['a'] == pytest.approx(8 * MB, rel=0.1)
    sim.limiter.set_config(config(MB))
    sim.run(1)
    assert sim.rate(20)['a'] == pytest.approx(MB, rel=0.2)


def test_waits_come_in_short_slices():
    sim = Sim(config(bw.MIN_LIMIT))
    sim.add('a', 4 * MB)
    sim.run(30)
    assert 0 < sim.longest <= bw.MAX_WAIT


def test_a_schedule_boundary_applies_without_anyone_saving():
    sim = Sim(config(2 * MB, rule('22:00', '06:00', limit=8 * MB)), start=at(0, '21:59'))
    sim.add('a', 128 * KB)
    assert sim.rate(10)['a'] == pytest.approx(2 * MB, rel=0.1)
    sim.now = at(0, '22:00')
    sim.run(1)
    assert sim.rate(10)['a'] == pytest.approx(8 * MB, rel=0.1)


def test_a_download_that_gives_up_leaves_the_line():
    sim = Sim(config(MB))
    first = sim.limiter._pay(MB, 'gone')
    next(first)
    first.close()
    assert not sim.limiter._bucket._line
    sim.add('b', 128 * KB)
    assert sim.rate(10)['b'] == pytest.approx(MB, rel=0.2)


# --- the limiter as the handlers call it -------------------------------------

def test_without_a_limit_nothing_sleeps_or_queues():
    slept = []
    limiter = bw.SpeedLimiter(load=lambda: config(None), sleep=slept.append)
    for _ in range(100):
        limiter.acquire(100 * MB, key='a')
    asyncio.run(limiter.acquire_async(100 * MB, key='a'))
    assert slept == [] and limiter.quiet_for('a') is None


def test_the_settings_are_read_once_not_per_chunk():
    loads = []
    t = [0.0]
    limiter = bw.SpeedLimiter(clock=lambda: t[0], load=lambda: loads.append(1) or config(None))
    for _ in range(50):
        t[0] += 1
        limiter.acquire(1)
    assert len(loads) == 1


def test_unreadable_settings_mean_unlimited_and_are_retried():
    t, answers = [0.0], [RuntimeError('db down'), config(MB)]

    def load():
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    limiter = bw.SpeedLimiter(clock=lambda: t[0], load=load)
    assert limiter.current() is None and limiter.current() is None
    t[0] += bw.LOAD_RETRY_SECONDS + 1
    assert limiter.current() == MB


def test_a_thread_can_be_stopped_while_held_back():
    t = [0.0]
    limiter = bw.SpeedLimiter(clock=lambda: t[0], load=lambda: config(bw.MIN_LIMIT),
                              sleep=lambda s: t.__setitem__(0, t[0] + s))

    class Stop(Exception):
        pass

    def check():
        if t[0] >= 1:
            raise Stop()
    with pytest.raises(Stop):
        limiter.acquire(64 * MB, key='a', check=check)
    assert t[0] < 1 + bw.MAX_WAIT * 2
    assert not limiter._bucket._line and limiter._activity['a'][0] == 0


def test_waiting_on_an_event_loop_never_blocks_it_and_can_be_cancelled():
    async def go():
        limiter = bw.SpeedLimiter(load=lambda: config(bw.MIN_LIMIT))
        task = asyncio.create_task(limiter.acquire_async(64 * MB, key='a'))
        turns = 0
        for _ in range(20):  # the loop keeps running while it waits
            await asyncio.sleep(0)
            turns += 1
        assert turns == 20 and not task.done() and limiter.quiet_for('a') == 0
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not limiter._bucket._line
    asyncio.run(go())


# --- settings + route --------------------------------------------------------

URL = '/api/settings/speed-limits'


def test_the_route_needs_a_login(client):
    assert client.get(URL).status_code == 401
    assert client.put(URL, json={'limit': MB}).status_code == 401


def test_the_default_is_unlimited(client, auth):
    body = client.get(URL, headers=auth).get_json()
    assert body['limit'] is None and body['rules'] == []
    assert body['current'] == {'limit': None, 'rule_id': None} and body['next'] is None
    assert body['tz'] and body['min_limit'] == bw.MIN_LIMIT


def test_a_save_is_kept_and_applies_to_running_downloads(client, auth, db):
    assert bw.limiter.current() is None
    body = client.put(URL, headers=auth, json={'limit': 2 * MB}).get_json()
    assert body['current']['limit'] == 2 * MB
    assert bw.limiter.current() == 2 * MB  # no wait for a refresh
    always = rule('00:00', '00:00', limit=None)
    del always['id']
    body = client.put(URL, headers=auth, json={'rules': [always]}).get_json()
    assert body['limit'] == 2 * MB  # left alone
    assert body['rules'][0]['id'] and body['current'] == {'limit': None, 'rule_id': body['rules'][0]['id']}
    assert bw.limiter.current() is None
    bw.limiter.reset()  # a restart
    assert client.get(URL, headers=auth).get_json()['rules'] == body['rules']


@pytest.mark.parametrize('payload', [
    None, [], {'speed': 1}, {'limit': 0}, {'limit': True}, {'limit': '2'}, {'limit': 1},
    {'limit': bw.MAX_LIMIT + 1}, {'rules': 'x'}, {'rules': ['x']},
    {'rules': [rule('08:00', '25:00')]}, {'rules': [rule(800, '09:00')]},
    {'rules': [rule('08:00', '09:00', days=[])]}, {'rules': [rule('08:00', '09:00', days=[7])]},
    {'rules': [rule('08:00', '09:00', days=[True])]}, {'rules': [rule('08:00', '09:00', enabled='yes')]},
    {'rules': [{k: v for k, v in rule('08:00', '09:00').items() if k != 'limit'}]},
    {'rules': [rule('08:00', '09:00'), rule('09:00', '10:00')]},  # one id twice
    {'rules': [rule('08:00', '09:00', id=str(i)) for i in range(bw.MAX_RULES + 1)]},
])
def test_bad_settings_are_refused_with_a_reason(client, auth, payload):
    res = client.put(URL, headers=auth, json=payload)
    assert res.status_code == 400 and res.get_json()['error']
    assert client.get(URL, headers=auth).get_json()['limit'] is None


def test_describe_says_when_and_to_what_it_changes():
    out = bw.describe(config(None, rule('08:00', '18:00', limit=2 * MB)), at(0, '20:00'))
    assert out['current'] == {'limit': None, 'rule_id': None}
    assert out['next']['at'].startswith('2026-06-02T08:00:00')
    assert out['next']['limit'] == 2 * MB and out['next']['rule_id'] == 'r'


def test_a_corrupt_setting_reads_as_unlimited(db):
    for broken in ('{', '[]', json.dumps({'limit': -5})):
        db.set_setting(bw.SETTINGS_KEY, broken)
        assert bw.load_config() == {'limit': None, 'rules': []}


# --- the handlers pay --------------------------------------------------------

def test_sftp_pays_for_every_byte_after_writing_it(tmp_path, monkeypatch):
    from tests.test_vps_handler_more import ReadableSFTP, TREE
    monkeypatch.setattr(vps_handler, 'TRANSFER_CHUNK', 4)
    local, paid = tmp_path / 'ep01.mkv', []

    def throttle(size):
        paid.append(size)
    vps_handler.VpsDownloader({})._transfer_file(
        ReadableSFTP(TREE), '/home6/tester/downloads/Show/ep01.mkv', local, 10, lambda n: None, throttle)
    assert paid == [4, 4, 2] and local.stat().st_size == 10


def test_sftp_asks_for_less_ahead_under_a_limit(monkeypatch):
    assert vps_handler._batch_size() == vps_handler.TRANSFER_BATCH
    for limit, batch in ((bw.MIN_LIMIT, 1), (2 * MB, 8), (1000 * MB, vps_handler.TRANSFER_BATCH)):
        bw.limiter.set_config(config(limit))
        assert vps_handler._batch_size() == batch


def test_a_vps_pull_stops_at_once_while_held_back(db, tmp_path, monkeypatch):
    """Stopped in the middle of a long wait: the bytes stay, nothing more is read."""
    from tests.test_vps_handler_more import Client, ReadableSFTP
    folder = '/home6/tester/downloads'
    size = 40 * vps_handler.TRANSFER_CHUNK
    handler = vps_handler.VpsDownloader({})
    sftp = ReadableSFTP({folder: {'big.mkv': size}})
    monkeypatch.setattr(handler, '_open_sftp', lambda *a, **k: (Client(), sftp))
    t = [0.0]

    def sleep(seconds):
        t[0] += seconds
        handler.cancelled.add('v-1')
    limiter = bw.SpeedLimiter(clock=lambda: t[0], load=lambda: config(bw.MIN_LIMIT), sleep=sleep)
    monkeypatch.setattr(vps_handler, 'limiter', limiter)
    db.add_download(file='big.mkv', status='downloading', downloaded_from='vps', message_id='v-1',
                    url=f'{folder}/big.mkv', dest_base=str(tmp_path))
    handler._download(f'{folder}/big.mkv', 'v-1', str(tmp_path))
    record = db.get_download_by_message_id('v-1')
    assert record['status'] == 'stopped' and t[0] <= bw.MAX_WAIT
    kept = (tmp_path / 'big.mkv').stat().st_size
    assert 0 < kept <= 2 * vps_handler.TRANSFER_CHUNK
    # Lifting the limit, a resume carries on from there
    limiter.set_config(config(None))
    handler._download(f'{folder}/big.mkv', 'v-1', str(tmp_path))
    assert db.get_download_by_message_id('v-1')['status'] == 'done'
    assert (tmp_path / 'big.mkv').stat().st_size == size


def test_the_browser_fallback_pays_too(tmp_path, monkeypatch):
    from backend.browser_downloader import BrowserDownloader
    from tests.test_browser_downloader import FakeAiohttp
    import sys
    stub = FakeAiohttp(chunks=[b'a' * 4, b'b' * 6], content_length=10)
    monkeypatch.setitem(sys.modules, 'aiohttp', stub.module)
    paid = []

    async def throttle(size):
        paid.append(size)

    async def cookies():
        return []
    d = BrowserDownloader(tmp_path)
    d.throttle, d._context = throttle, SimpleNamespace(cookies=cookies)
    out = tmp_path / 'v.mp4'
    res = asyncio.run(d._download_with_cdp(SimpleNamespace(url='https://s'), 'https://cdn/v', str(out)))
    assert res['success'] and paid == [4, 6]
    # aiohttp's 5-minute total would cut a slowed download off
    assert stub.timeouts[0]['total'] is None and stub.timeouts[0]['sock_read']


# --- the network watchdog ----------------------------------------------------

@pytest.fixture
def stalls(db, monkeypatch):
    calls, t = [], [0.0]
    monkeypatch.setattr(netwatch, 'resume_download',
                        lambda d, force=False, **k: calls.append((d['message_id'], force)) or True)
    limiter = bw.SpeedLimiter(clock=lambda: t[0], load=lambda: config(bw.MIN_LIMIT),
                              sleep=lambda s: t.__setitem__(0, t[0] + s))
    monkeypatch.setattr(netwatch, 'limiter', limiter)
    link = SimpleNamespace(up=True)
    watchdog = netwatch.NetworkWatchdog(interval=1, stall_seconds=600, probe=lambda: link.up)
    watchdog.tick(now=1000)
    return SimpleNamespace(calls=calls, t=t, limiter=limiter, link=link, watchdog=watchdog)


def test_a_slow_download_is_not_a_stalled_one(db, stalls):
    """yt-dlp reports tenths of a percent: on a big file the recorded bytes
    stand still for longer than the stall limit while it runs fine."""
    running(db, 'big')
    stalls.watchdog.tick(now=1000)
    for minute in range(1, 31):
        stalls.limiter.acquire(64 * KB, key='id-big')
        stalls.watchdog.tick(now=1000 + minute * 60)
    assert stalls.calls == []


def test_one_that_died_under_a_limit_is_still_caught(db, stalls):
    running(db, 'dead')
    stalls.watchdog.tick(now=1000)
    stalls.limiter.acquire(64 * KB, key='id-dead')
    stalls.t[0] += 601  # nothing received since
    stalls.watchdog.tick(now=1300)
    assert stalls.calls == []
    stalls.watchdog.tick(now=1601)
    assert stalls.calls == [('id-dead', True)]


def test_after_an_outage_a_held_back_download_is_left_alone(db, stalls):
    running(db, 'slow')
    running(db, 'dead')
    stalls.link.up = False
    stalls.watchdog.tick(now=1010)
    stalls.link.up = True
    stalls.watchdog.tick(now=1030)
    stalls.limiter.acquire(64 * KB, key='id-slow')
    stalls.watchdog.tick(now=1030 + netwatch.RECONNECT_GRACE)
    assert stalls.calls == [('id-dead', True)]


def test_a_telegram_id_matches_whether_text_or_number():
    limiter = bw.SpeedLimiter(load=lambda: config(MB))
    limiter.acquire(10, key=42)
    assert limiter.quiet_for('42') is not None and limiter.quiet_for('43') is None


def test_old_signs_of_life_are_dropped():
    t = [0.0]
    limiter = bw.SpeedLimiter(clock=lambda: t[0], load=lambda: config(MB))
    for i in range(201):
        limiter.acquire(1, key=i)
        t[0] += 1
    t[0] += 90000
    limiter.acquire(1, key='new')
    assert list(limiter._activity) == ['new']
