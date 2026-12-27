"""Duplicate finder: what counts as a duplicate, and - above all - what the
server refuses to delete. Everything runs on files in tmp_path; `run()` scans
in the calling thread."""
import os
import threading
import time

import pytest

from backend import duplicates as dup
from backend import file_transfers
from backend import files as fs

BIG = 300 * 1024      # past head + tail, so the middle is only seen by the full hash


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(dup, '_scan', None)
    monkeypatch.setattr(dup, '_deleting', False)
    monkeypatch.setattr(dup, 'SETTLE_SECONDS', 0)
    monkeypatch.setattr(dup, '_download_paths', lambda: set())
    monkeypatch.setattr(fs, 'BASE_DIR', tmp_path / 'app')
    monkeypatch.setattr(fs, '_read_mounts', lambda: [('/dev/a', '/', 'ext4')])
    file_transfers.clear()
    yield
    file_transfers.clear()


@pytest.fixture
def lib(tmp_path):
    root = tmp_path / 'lib'
    root.mkdir()
    return root


def put(path, content=b'a' * BIG, mtime=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    if mtime:
        os.utime(path, (mtime, mtime))
    return path


def run(*folders, min_size=1, **kw):
    scan = dup.Scan(dup.check_folders([str(f) for f in folders]), min_size, **kw)
    scan.run()
    assert scan.error is None
    dup._scan = scan
    return scan


def found(scan, **kw):
    return [sorted(c['path'] for c in g['copies']) for g in scan.results(**kw)['groups']]


def remove(scan, *paths, **kw):
    return dup.delete(scan.id, [str(p) for p in paths], **kw)


# --- what is a duplicate ----------------------------------------------------

def test_identical_files_are_grouped_across_folders(lib):
    a, b = put(lib / 'x' / 'a.mkv'), put(lib / 'y' / 'b.mkv')
    put(lib / 'other.mkv', b'b' * BIG)
    put(lib / 'short.mkv', b'a' * 10)
    scan = run(lib)
    assert found(scan) == [[str(a), str(b)]]
    assert scan.phase == 'done' and not scan.running
    assert scan.results()['reclaimable'] == BIG


def test_same_head_and_tail_but_another_middle_is_no_duplicate(lib):
    middle = bytearray(b'a' * BIG)
    middle[BIG // 2] = 0
    a, b = put(lib / 'a'), put(lib / 'b', bytes(middle))
    pair = [dup.Copy(str(p), os.lstat(p)) for p in (a, b)]
    assert dup.quick_digest(pair[0]) == dup.quick_digest(pair[1])
    assert found(run(lib)) == []


@pytest.mark.parametrize('size', [1, dup.EDGE - 1, dup.EDGE, dup.EDGE + 1, 2 * dup.EDGE, 2 * dup.EDGE + 1])
def test_sizes_around_the_edges(lib, size):
    put(lib / 'a', b'x' * size), put(lib / 'b', b'x' * size)
    put(lib / 'c', b'x' * (size - 1) + b'y')
    assert found(run(lib)) == [[str(lib / 'a'), str(lib / 'b')]]


def test_empty_and_small_files_are_left_out(lib):
    put(lib / 'a', b''), put(lib / 'b', b'')
    put(lib / 'c', b'x' * 99), put(lib / 'd', b'x' * 99)
    assert found(run(lib, min_size=0)) == [[str(lib / 'c'), str(lib / 'd')]]
    assert found(run(lib, min_size=100)) == []


def test_hard_links_are_one_copy(lib):
    a = put(lib / 'a')
    os.link(a, lib / 'b')
    assert found(run(lib)) == []


def test_a_hard_linked_copy_can_stay_but_frees_nothing(lib):
    a = put(lib / 'a')
    os.link(a, lib / 'a2')
    c = put(lib / 'c')
    scan = run(lib)
    group = scan.results()['groups'][0]
    linked = next(x for x in group['copies'] if x['path'] == str(a))
    assert linked['links'] == [str(lib / 'a2')] and not linked['deletable']
    assert group['reclaimable'] == BIG
    out = remove(scan, a, permanent=True)
    assert 'hard links' in out['errors'][0]['error'] and a.exists()
    assert remove(scan, c, permanent=True)['freed'] == BIG
    assert a.exists() and not c.exists()


def test_symlinks_are_not_followed(lib, tmp_path):
    a = put(lib / 'a')
    os.symlink(a, lib / 'link')
    put(tmp_path / 'outside' / 'b')
    os.symlink(tmp_path / 'outside', lib / 'dir')
    os.symlink(lib, lib / 'loop')
    assert found(run(lib)) == []


def test_overlapping_folders_count_a_file_once(lib):
    put(lib / 'sub' / 'a')
    scan = run(lib, lib / 'sub', lib)
    assert scan.seen_files == 1 and found(scan) == []


def test_one_file_under_two_names_with_one_link_is_a_bind_mount(lib):
    """What a bind-mounted file looks like: same inode, link count 1."""
    a = put(lib / 'a')
    scan = dup.Scan([str(lib)], 1)
    by_id, by_size = {}, {}
    for name in (str(a), '/elsewhere/a'):
        scan._consider(name, os.lstat(a), False, set(), dup._Mounts(), by_id, by_size)
    assert [c.paths for c in by_size[BIG]] == [[str(a)]]


@pytest.mark.parametrize('name', ['.downlee-trash', '.Trash-1000', '.thumbs', '$RECYCLE.BIN', 'lost+found'])
def test_trash_and_hidden_folders_are_skipped(lib, name):
    put(lib / 'a'), put(lib / name / 'b')
    assert found(run(lib)) == []


def test_the_thumbnail_folder_is_skipped_whatever_its_name(lib, monkeypatch):
    monkeypatch.setattr(dup, 'SCREENSHOTS_DIR', lib / 'shots')
    put(lib / 'a'), put(lib / 'shots' / 'b')
    assert found(run(lib)) == []


@pytest.mark.parametrize('name', ['b.mkv.part', 'b.!qB', '.b.mkv'])
def test_partial_files_are_skipped(lib, name):
    put(lib / 'a'), put(lib / name)
    assert found(run(lib)) == []


def test_files_of_unfinished_downloads_are_skipped(lib):
    put(lib / 'a'), put(lib / 'b'), put(lib / 'Show' / 'c')
    scan = run(lib, busy=lambda: {str(lib / 'b'), str(lib / 'Show')})
    assert found(scan) == [] and scan.skipped['busy'] == 2


def test_recently_changed_files_are_skipped_even_with_an_old_mtime(lib, monkeypatch):
    monkeypatch.setattr(dup, 'SETTLE_SECONDS', 60)
    put(lib / 'a', mtime=1_000_000), put(lib / 'b', mtime=1_000_000)     # ctime is now
    scan = run(lib)
    assert found(scan) == [] and scan.skipped['recent'] == 2


@pytest.mark.skipif(os.geteuid() == 0, reason='root reads everything')
def test_unreadable_files_and_folders_are_counted_not_fatal(lib):
    a, b, c = put(lib / 'a'), put(lib / 'b'), put(lib / 'c')
    locked = put(lib / 'locked' / 'd').parent
    c.chmod(0), locked.chmod(0)
    try:
        scan = run(lib)
    finally:
        locked.chmod(0o755)
    assert found(scan) == [[str(a), str(b)]]
    assert scan.skipped['unreadable'] == 2


def test_a_file_that_vanishes_or_changes_mid_scan_is_dropped(lib, monkeypatch):
    a, b, c, d = (put(lib / n) for n in 'abcd')
    real = dup.Scan._walk

    def walk(self):
        out = real(self)
        c.unlink()
        d.write_bytes(b'z' * BIG)
        os.utime(d, (5, 5))
        return out
    monkeypatch.setattr(dup.Scan, '_walk', walk)
    scan = run(lib)
    assert found(scan) == [[str(a), str(b)]] and scan.skipped['changed'] == 2


def test_a_file_written_while_it_is_hashed_is_dropped(lib, monkeypatch):
    monkeypatch.setattr(dup, 'CHUNK', 1000)
    a = put(lib / 'a')
    for touch in (lambda *_: os.utime(a, (9, 9)), lambda *_: os.truncate(a, 1500)):
        copy = dup.Copy(str(a), os.lstat(a))
        with pytest.raises(dup._Changed):
            dup.full_digest(copy, touch)


def test_the_scan_thread_alone_gets_low_priority():
    seen = {}

    def body():
        dup._lower_priority()
        seen['nice'] = os.getpriority(os.PRIO_PROCESS, threading.get_native_id())
        libc = dup.ctypes.CDLL(None)
        if dup.platform.machine() == 'x86_64':
            seen['io_class'] = libc.syscall(252, 1, 0) >> 13
    before = os.getpriority(os.PRIO_PROCESS, threading.get_native_id())
    t = threading.Thread(target=body)
    t.start(), t.join()
    assert seen['nice'] == 19 and seen.get('io_class', 3) == 3
    assert os.getpriority(os.PRIO_PROCESS, threading.get_native_id()) == before


def test_groups_are_sorted_by_what_they_free(lib):
    for n in 'ab':
        put(lib / f'big{n}', b'1' * 5000)
    for n in 'abcdef':
        put(lib / f'many{n}', b'2' * 2000)
    res = run(lib).results()
    assert [g['reclaimable'] for g in res['groups']] == [10000, 5000]
    assert res['total'] == 2 and res['files'] == 8 and res['reclaimable'] == 15000


def test_search_and_paging(lib):
    for i in range(5):
        put(lib / f'm{i}' / 'one', bytes([i]) * (1000 + i)), put(lib / f'm{i}' / 'two', bytes([i]) * (1000 + i))
    scan = run(lib)
    page = scan.results(offset=3, limit=2)
    assert len(page['groups']) == 2 and page['total'] == 5
    res = scan.results(search='M3 two')
    assert res['total'] == 1 and len(res['groups'][0]['copies']) == 2
    assert res['reclaimable'] == 1003


# --- where it may look ------------------------------------------------------

def test_folder_choice_is_checked(lib, monkeypatch):
    f = put(lib / 'file')
    trash = lib / '.downlee-trash'
    trash.mkdir()
    monkeypatch.setattr(fs, '_read_mounts', lambda: [('/dev/a', '/', 'ext4'), ('nas:/x', str(lib / 'nas'), 'nfs4')])
    (lib / 'nas').mkdir()
    for bad in ([], None, 'x', [str(f)], [str(trash)], ['/usr/lib'], ['vps:/home'], ['relative'],
                [str(lib / 'gone')], [str(lib / 'nas')], [3]):
        with pytest.raises(fs.FsError):
            dup.check_folders(bad)
    os.symlink(lib, lib.parent / 'alias')
    assert dup.check_folders([str(lib), str(lib.parent / 'alias')]) == [str(lib)]


@pytest.mark.parametrize('fstype', ['nfs', 'cifs', 'fuse.sshfs', 'fuse.mergerfs', 'overlay'])
def test_network_and_combined_mounts_inside_a_folder_are_skipped(lib, monkeypatch, fstype):
    put(lib / 'a'), put(lib / 'mnt' / 'b')
    monkeypatch.setattr(fs, '_read_mounts', lambda: [('/dev/a', '/', 'ext4'), ('x', str(lib / 'mnt'), fstype)])
    assert found(run(lib)) == []


def test_a_second_mount_of_a_fat_disk_is_skipped(lib, monkeypatch):
    put(lib / 'one' / 'a'), put(lib / 'two' / 'a')
    monkeypatch.setattr(fs, '_read_mounts', lambda: [
        ('/dev/b', str(lib / 'one'), 'exfat'), ('/dev/b', str(lib / 'two'), 'exfat')])
    assert found(run(lib)) == []


# --- cancel, one at a time --------------------------------------------------

def test_cancel_keeps_the_groups_already_confirmed(lib, monkeypatch):
    for n in 'ab':
        put(lib / f'big{n}', b'1' * 9000), put(lib / f'small{n}', b'2' * 1000)
    scan = dup.Scan([str(lib)], 1)
    real = dup.full_digest

    def digest(copy, on_chunk=None):
        if copy.size == 1000:
            scan.cancel()
        return real(copy, on_chunk)
    monkeypatch.setattr(dup, 'full_digest', digest)
    scan.run()
    assert scan.phase == 'cancelled'
    assert found(scan) == [[str(lib / 'biga'), str(lib / 'bigb')]]


def test_only_one_scan_runs_and_it_goes_on_in_the_background(lib, monkeypatch):
    put(lib / 'a'), put(lib / 'b')
    gate, inside = threading.Event(), threading.Event()
    real = dup.Scan._walk

    def walk(self):
        inside.set()
        assert gate.wait(5)
        return real(self)
    monkeypatch.setattr(dup.Scan, '_walk', walk)
    scan = dup.start([str(lib)], 1)
    assert inside.wait(5) and scan.status()['running']
    with pytest.raises(dup.Busy):
        dup.start([str(lib)], 1)
    with pytest.raises(dup.Busy):
        remove(scan, lib / 'a')
    gate.set()
    deadline = time.time() + 5
    while scan.running and time.time() < deadline:
        time.sleep(0.01)
    assert scan.phase == 'done' and len(scan.groups) == 1
    assert dup.cancel() is False


def test_a_crash_ends_the_scan_as_failed(lib):
    def boom():
        raise RuntimeError('db gone')
    scan = dup.Scan([str(lib)], 1, busy=boom)
    scan.run()
    assert scan.phase == 'failed' and scan.error == 'db gone' and not scan.running


# --- deleting: what must be refused -----------------------------------------

@pytest.fixture
def pair(lib):
    a, b = put(lib / 'a', mtime=1_000), put(lib / 'b', mtime=2_000)
    return a, b, run(lib)


def test_trash_is_the_default_and_frees_nothing(pair, tmp_path):
    a, b, scan = pair
    out = remove(scan, b)
    assert out['results'] == [{'path': str(b), 'trashed': True}] and out['errors'] == []
    assert out['bytes'] == BIG and out['freed'] == 0
    assert a.exists() and not b.exists()
    assert [p.read_bytes() for p in (tmp_path / 'app' / '.trash').iterdir()] == [a.read_bytes()]
    assert found(scan) == []                       # one copy left is no group


def test_every_copy_selected_is_refused(pair):
    a, b, scan = pair
    out = remove(scan, a, b, permanent=True)
    assert len(out['errors']) == 2 and not out['results']
    assert a.exists() and b.exists()


def test_the_last_copy_is_safe_across_requests(pair):
    a, b, scan = pair
    remove(scan, a, permanent=True)
    out = remove(scan, b, permanent=True)
    assert out['errors'] and b.exists()


def test_a_repeated_path_does_not_fool_the_count(pair):
    a, b, scan = pair
    out = remove(scan, b, b, permanent=True)
    assert len(out['results']) == 1 and a.exists()


@pytest.mark.parametrize('change', ['size', 'mtime', 'inode', 'gone', 'symlink'])
@pytest.mark.parametrize('which', ['target', 'survivor'])
def test_a_changed_target_or_survivor_stops_the_delete(pair, change, which):
    a, b, scan = pair
    victim = b if which == 'target' else a
    st = victim.stat()
    if change == 'size':
        victim.write_bytes(b'a' * (BIG + 1))
        os.utime(victim, ns=(st.st_atime_ns, st.st_mtime_ns))
    elif change == 'mtime':
        os.utime(victim, (3_000, 3_000))
    elif change == 'inode':
        fresh = put(victim.with_name('fresh'))
        os.utime(fresh, ns=(st.st_atime_ns, st.st_mtime_ns))
        os.replace(fresh, victim)
    elif change == 'gone':
        victim.unlink()
    else:
        victim.unlink()
        os.symlink(a if victim is b else b, victim)
    out = remove(scan, b, permanent=True)
    assert out['results'] == [] and len(out['errors']) == 1
    assert (a if victim is b else b).exists()
    if which == 'survivor':
        assert b.exists()


def test_another_intact_copy_can_be_the_survivor(lib):
    a, b, c = (put(lib / n) for n in 'abc')
    scan = run(lib)
    a.unlink()
    assert remove(scan, b, permanent=True)['results']
    out = remove(scan, c, permanent=True)
    assert out['errors'] and c.exists()


def test_a_stale_target_leaves_the_results_and_is_no_survivor(lib):
    a, b, c = (put(lib / n) for n in 'abc')
    scan = run(lib)
    os.utime(b, (5, 5))
    remove(scan, b)
    assert found(scan) == [[str(a), str(c)]]


def test_a_parent_folder_swapped_for_a_link_is_refused(lib):
    a, b = put(lib / 'x' / 'f'), put(lib / 'y' / 'f')
    scan = run(lib)
    os.rename(lib / 'y', lib / 'moved')
    os.symlink(lib / 'x', lib / 'y')
    out = remove(scan, b, permanent=True)
    assert out['errors'] and a.exists() and (lib / 'moved' / 'f').exists()


def test_a_name_the_explorer_would_trim_never_hits_its_neighbour(lib):
    a, spaced = put(lib / 'a'), put(lib / 'a ')
    scan = run(lib)
    out = remove(scan, spaced, permanent=True)
    assert out['errors'] and a.exists() and spaced.exists()


def test_only_reported_paths_are_taken(pair, lib):
    a, b, scan = pair
    other = put(lib / 'other', b'q' * 50)
    out = remove(scan, other, lib, permanent=True)
    assert [e['error'] for e in out['errors']] == ['Not in the scan results'] * 2
    assert other.exists() and b.exists()


def test_a_hard_link_made_after_the_scan_is_noticed(pair, lib):
    a, b, scan = pair
    os.link(b, lib / 'b2')
    assert 'hard links' in remove(scan, b, permanent=True)['errors'][0]['error']
    assert b.exists()


def test_a_file_a_move_is_reading_is_neither_deleted_nor_relied_on(pair, monkeypatch):
    """A cross-disk move deletes its source when it is done: with the source as
    'the copy that stays', deleting the target would lose both."""
    a, b, scan = pair
    monkeypatch.setattr(file_transfers, 'list_jobs', lambda: [{'status': 'paused', 'paths': [str(a)]}])
    assert remove(scan, b, permanent=True)['errors'] and b.exists()
    assert 'in use' in remove(scan, a, permanent=True)['errors'][0]['error'] and a.exists()
    monkeypatch.setattr(file_transfers, 'list_jobs', lambda: [{'status': 'done', 'paths': [str(a)]}])
    assert remove(scan, b, permanent=True)['results']


def test_a_download_writing_to_it_again_is_refused(pair, monkeypatch):
    a, b, scan = pair
    monkeypatch.setattr(dup, '_download_paths', lambda: {str(b)})
    assert 'in use' in remove(scan, b)['errors'][0]['error'] and b.exists()


def test_readonly_out_of_date_and_empty_requests(pair, monkeypatch):
    a, b, scan = pair
    for sid, paths in (('nope', [str(b)]), (None, [str(b)]), (scan.id, []), (scan.id, 'x'), (scan.id, [1])):
        with pytest.raises(fs.FsError):
            dup.delete(sid, paths)
    monkeypatch.setattr(dup, '_deleting', True)
    with pytest.raises(dup.Busy):
        remove(scan, b)
    monkeypatch.setattr(dup, '_deleting', False)
    monkeypatch.setattr(fs, 'EXPLORER_READONLY', True)
    with pytest.raises(fs.FsError) as e:
        remove(scan, b)
    assert e.value.status == 403 and b.exists()


def test_the_explorers_guards_and_errors_apply(pair, monkeypatch, lib):
    a, b, scan = pair
    monkeypatch.setattr(fs, 'PROTECTED_ROOTS', (str(lib),))
    out = remove(scan, b)
    assert 'operating system' in out['errors'][0]['error'] and b.exists()
    assert found(scan) == [[str(a), str(b)]]       # still there to retry


def test_fat_disks_are_compared_by_content_when_the_inode_moved(lib, monkeypatch):
    monkeypatch.setattr(fs, '_read_mounts', lambda: [('/dev/b', str(lib), 'exfat')])
    a, b = put(lib / 'a', mtime=1_000), put(lib / 'b', mtime=1_000)
    scan = run(lib)
    fresh = put(lib / 'fresh', mtime=1_000)
    os.replace(fresh, b)
    assert remove(scan, b, permanent=True)['results']

    c = put(lib / 'c', mtime=1_000)
    scan = run(lib)
    fresh = put(lib / 'fresh', b'b' * BIG, mtime=1_000)
    os.replace(fresh, c)
    assert remove(scan, c, permanent=True)['errors'] and c.exists()


# --- the hidden rule --------------------------------------------------------

def test_the_nearest_destination_decides_what_is_hidden(lib):
    vis = dup.Visibility({str(lib): True, str(lib / 'pub'): False, str(lib / 'pub' / 's'): True},
                         [str(lib / 'pub' / 'one.mkv')])
    assert vis.hidden(str(lib / 'x'))
    assert not vis.hidden(str(lib / 'pub' / 'x'))
    assert vis.hidden(str(lib / 'pub' / 's' / 'x'))
    assert vis.hidden(str(lib / 'pub' / 'one.mkv'))
    assert not vis.hidden(str(lib.parent))


def test_a_locked_scan_never_reads_secured_files(lib):
    put(lib / 'a'), put(lib / 'sec' / 'b'), put(lib / 'sec' / 'pub' / 'c')
    vis = dup.Visibility({str(lib / 'sec'): True, str(lib / 'sec' / 'pub'): False})
    assert found(run(lib, visibility=vis)) == [[str(lib / 'a'), str(lib / 'sec' / 'pub' / 'c')]]


def test_a_locked_view_drops_hidden_copies_and_cannot_delete_them(lib):
    a, b, s = put(lib / 'a'), put(lib / 'b'), put(lib / 'sec' / 's')
    put(lib / 'c', b'2' * BIG), put(lib / 'sec' / 'c', b'2' * BIG)
    vis = dup.Visibility({str(lib / 'sec'): True})
    scan = run(lib, include_hidden=True, visibility=vis)
    assert len(found(scan, include_hidden=True)) == 2
    assert found(scan, visibility=vis) == [[str(a), str(b)]]
    status = scan.status(False, vis)
    assert status['found'] is None and status['current'] is None
    # The hidden third copy doesn't make deleting both visible ones all right
    assert len(remove(scan, a, b, visibility=vis)['errors']) == 2
    assert remove(scan, s, visibility=vis)['errors'][0]['error'] == 'Not in the scan results'
    assert a.exists() and b.exists() and s.exists()
    assert remove(scan, s, include_hidden=True, permanent=True)['results']


def test_a_secured_folder_under_another_name_stays_hidden(lib, monkeypatch):
    """A bind mount: the path says nothing, the folder's identity does."""
    put(lib / 'bind' / 'a'), put(lib / 'b')
    vis = dup.Visibility({str(lib / 'gone'): True})
    st = os.stat(lib / 'bind')
    vis._ids = {(st.st_dev, st.st_ino)}
    assert found(run(lib, visibility=vis)) == []
    scan = run(lib, include_hidden=True, visibility=vis)
    assert found(scan, visibility=vis) == [] and len(found(scan, include_hidden=True)) == 1


# --- routes -----------------------------------------------------------------

@pytest.fixture
def api(client, db, auth, monkeypatch, tmp_path):
    from backend.web_app.routes import duplicates as routes
    monkeypatch.setattr(routes, 'DOWNLOAD_DIR', tmp_path / 'dl')
    (tmp_path / 'dl').mkdir()

    def call(method, path, **kw):
        return getattr(client, method)('/api/duplicates' + path, headers=auth, **kw)
    return call


def wait_done():
    deadline = time.time() + 5
    while dup.current().running and time.time() < deadline:
        time.sleep(0.01)
    assert not dup.current().running


def test_routes_need_a_login(client, db):
    assert client.get('/api/duplicates').status_code == 401
    assert client.post('/api/duplicates/delete', json={}).status_code == 401


def test_scan_results_delete_over_http(api, lib):
    a, b = put(lib / 'a'), put(lib / 'b')
    first = api('get', '').get_json()
    assert first['scan'] is None and first['default_min_size'] == dup.DEFAULT_MIN_SIZE
    assert first['defaults'][0]['sources'] == ['Downloads'] and first['readonly'] is False
    assert api('get', '/results').status_code == 404
    res = api('post', '/scan', json={'folders': [str(lib)], 'min_size': 1})
    assert res.status_code == 202
    wait_done()
    scan = api('get', '').get_json()['scan']
    assert scan['phase'] == 'done' and scan['found'] == 1 and scan['folders'] == [str(lib)]
    body = api('get', '/results?limit=10').get_json()
    assert body['total'] == 1 and body['scan_id'] == res.get_json()['id']
    out = api('post', '/delete', json={'scan_id': body['scan_id'], 'paths': [str(b)]}).get_json()
    assert out['results'][0]['trashed'] is True and a.exists() and not b.exists()
    assert api('post', '/delete', json={'scan_id': 'old', 'paths': [str(a)]}).status_code == 409
    assert api('post', '/cancel').get_json() == {'cancelled': False}
    assert api('get', '/results?limit=x').status_code == 400


def test_permanent_has_to_be_a_real_true(api, lib, tmp_path):
    put(lib / 'a'), put(lib / 'b')
    scan = run(lib)
    api('post', '/delete', json={'scan_id': scan.id, 'paths': [str(lib / 'b')], 'permanent': 'no'})
    assert len(list((tmp_path / 'app' / '.trash').iterdir())) == 1


@pytest.mark.parametrize('body', [{}, {'folders': []}, {'folders': ['/usr']}, {'folders': ['/tmp'], 'min_size': 0},
                                  {'folders': ['/tmp'], 'min_size': 'x'}, {'folders': ['/tmp'], 'min_size': True}])
def test_bad_scan_requests(api, body):
    assert api('post', '/scan', json=body).status_code == 400
    assert dup.current() is None


def test_secured_sources_follow_the_hidden_rule(api, db, lib, monkeypatch, tmp_path):
    from backend import config
    monkeypatch.setattr(config, 'DOWNLOAD_DIR', tmp_path / 'dl')
    db.add_download_type_map('plain.com', folder=str(lib))
    db.add_download_type_map('secret.com', is_secured=True, folder=str(lib / 'sec'))
    # A secured source without a folder: its file sits among everyone else's
    db.add_download_type_map('loose.com', is_secured=True)
    put(lib / 'a'), put(lib / 'b'), put(lib / 'sec' / 'c')
    loose = put(tmp_path / 'dl' / 'loose.mkv')
    db.add_download(file='loose.mkv', status='done', message_id='m1', downloaded_from='loose.com')

    def paths(q):
        return {d['path'] for d in api('get', q).get_json()['defaults']}
    assert str(lib / 'sec') not in paths('') and str(lib / 'sec') in paths('?include_hidden=true')

    folders = [str(lib), str(tmp_path / 'dl')]
    api('post', '/scan', json={'folders': folders, 'min_size': 1, 'include_hidden': True})
    wait_done()
    full = api('get', '/results?include_hidden=true').get_json()
    assert len(full['groups'][0]['copies']) == 4
    locked = api('get', '/results').get_json()
    assert [c['path'] for c in locked['groups'][0]['copies']] == [str(lib / 'a'), str(lib / 'b')]
    out = api('post', '/delete', json={'scan_id': full['scan_id'], 'paths': [str(loose)]}).get_json()
    assert out['errors'] and loose.exists()

    api('post', '/scan', json={'folders': folders, 'min_size': 1})
    wait_done()
    assert len(api('get', '/results?include_hidden=true').get_json()['groups'][0]['copies']) == 2


def test_unfinished_downloads_come_from_the_database(db, tmp_path, monkeypatch):
    monkeypatch.undo()
    import backend.database as database
    monkeypatch.setattr(database, 'db_manager', db)
    db.add_download(file='half.mkv', status='stopped', message_id='m2', downloaded_from='telegram')
    db.add_download(file='whole.mkv', status='done', message_id='m3', downloaded_from='telegram')
    names = {os.path.basename(p) for p in dup.busy_paths()}
    assert 'half.mkv' in names and 'whole.mkv' not in names
