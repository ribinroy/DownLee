"""rTorrent backend (XML-RPC), the third client beside Transmission and
qBittorrent.

rTorrent itself only speaks XML-RPC over SCGI; a seedbox exposes it over HTTP
through the web server - an `/RPC2` mount, or ruTorrent's `plugins/rpc/rpc.php`
proxy - behind the same basic auth as ruTorrent. The configured URL is that
endpoint; a bare ruTorrent URL (`.../rutorrent/`) is pointed at the rpc plugin
(`normalize_rtorrent_url`). Stdlib `xmlrpc.client` only - no new dependency.

What rTorrent does not have, and how the shared shape copes:

  * **No temp (incomplete) folder.** Data is written straight into the
    torrent's directory; `incomplete_dir` is ignored and applying a session is
    a no-op. DownLee only pulls a finished torrent, so nothing half-written is
    ever fetched.
  * **No force-start** (no queue to jump): `force-start` is a plain start, and
    `force_start` is reported as None ("can't tell"), as for Transmission.
  * **No renames.** A torrent's name comes from its metadata and files can't be
    renamed over RPC; `rtorrent_rename` refuses with a reason.
  * **No delete-with-data.** `d.erase` drops the torrent only; with
    `delete_data` the data is removed over the VPS's SFTP connection, which
    DownLee already has.
  * **Status is flags, not a label.** state / active / complete / hashing are
    folded into the shared labels in `_status()`.
  * **Hashes are upper-case** in rTorrent; the shared shape uses lower-case
    (as both other clients do), so they are lowered on the way out and raised
    on the way in.
"""
import base64
import logging
import posixpath
import socket
import xmlrpc.client

logger = logging.getLogger(__name__)

TIMEOUT = 20

# Fields fetched per torrent by d.multicall2, in order. The first block is in
# every rTorrent since 0.9.0; the timestamps (and ruTorrent's addtime custom
# field) are asked for too, but a build without them faults the whole call, so
# the list retries with CORE_FIELDS alone (see _multicall).
CORE_FIELDS = [
    "d.hash=", "d.name=", "d.size_bytes=", "d.completed_bytes=",
    "d.down.rate=", "d.up.rate=", "d.state=", "d.is_active=", "d.complete=",
    "d.hashing=", "d.is_multi_file=", "d.directory=", "d.message=",
    "d.peers_connected=", "d.peers_complete=", "d.peers_accounted=",
]
EXTRA_FIELDS = ["d.timestamp.finished=", "d.timestamp.started=", "d.custom=addtime"]

# f.priority: 0 off, 1 normal, 2 high
_PRIORITY = {0: "skip", 1: "normal", 2: "high"}
_PRIORITY_CODE = {name: code for code, name in _PRIORITY.items()}

# Endpoints known to lack the extra fields, so the list doesn't fault twice per poll.
_core_only = set()


def normalize_rtorrent_url(url: str) -> str:
    """A ruTorrent web UI URL -> its XML-RPC proxy; anything else (an `/RPC2`
    mount, the rpc.php itself) is kept as given."""
    url = (url or "").strip().rstrip("/")
    if url.lower().endswith("/rutorrent"):
        return url + "/plugins/rpc/rpc.php"
    return url


class _Transport(xmlrpc.client.SafeTransport):
    """Basic auth from the config (never from the URL, where a password with
    a '@' or ':' would have to be escaped) plus a timeout. Subclasses the
    https transport; `_plain` makes it speak http."""

    def __init__(self, auth_header, plain, timeout):
        super().__init__()
        self._auth_header = auth_header
        self._plain = plain
        self._timeout = timeout

    def make_connection(self, host):
        if self._plain:
            conn = xmlrpc.client.Transport.make_connection(self, host)
        else:
            conn = super().make_connection(host)
        conn.timeout = self._timeout
        return conn

    def send_headers(self, connection, headers):
        if self._auth_header:
            connection.putheader("Authorization", self._auth_header)
        super().send_headers(connection, headers)


def _proxy(cfg):
    url = (cfg or {}).get("url") or ""
    if not url.startswith(("http://", "https://")):
        raise ValueError("rTorrent URL must start with http:// or https://")
    user, password = cfg.get("username") or "", cfg.get("password") or ""
    auth = None
    if user or password:
        auth = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
    transport = _Transport(auth, url.startswith("http://"), TIMEOUT)
    return xmlrpc.client.ServerProxy(url, transport=transport, allow_none=True)


def _call(cfg, method, *args):
    """One XML-RPC call, every failure as a ValueError with a reason a person
    can act on (the routes turn ValueError into a 4xx/5xx with that text)."""
    try:
        return getattr(_proxy(cfg), method)(*args)
    except xmlrpc.client.Fault as e:
        raise ValueError(f"rTorrent: {e.faultString}") from e
    except xmlrpc.client.ProtocolError as e:
        if e.errcode == 401:
            raise ValueError("rTorrent rejected the username or password") from e
        if e.errcode == 404:
            raise ValueError("No rTorrent RPC endpoint at that URL (try the /RPC2 "
                             "or ruTorrent plugins/rpc/rpc.php address)") from e
        raise ValueError(f"rTorrent HTTP error {e.errcode}") from e
    except xmlrpc.client.ResponseError as e:
        raise ValueError("That URL did not answer as an rTorrent XML-RPC endpoint") from e
    except (OSError, socket.timeout) as e:
        raise ValueError(f"Could not reach rTorrent: {e}") from e


def _h(torrent_hash):
    return (torrent_hash or "").upper()


def _multicall(cfg):
    """Every torrent as a dict keyed by field name (without the '=')."""
    url = cfg.get("url")
    fields = CORE_FIELDS if url in _core_only else CORE_FIELDS + EXTRA_FIELDS
    try:
        rows = _call(cfg, "d.multicall2", "", "main", *fields)
    except ValueError:
        if fields is CORE_FIELDS:
            raise
        # An older rTorrent without the timestamp commands faults the whole
        # multicall; fall back to the fields every build has.
        rows = _call(cfg, "d.multicall2", "", "main", *CORE_FIELDS)
        _core_only.add(url)
        fields = CORE_FIELDS
    names = [f.rstrip("=").replace("d.custom=", "custom.") for f in fields]
    return [dict(zip(names, row)) for row in rows or []]


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def _status(t):
    complete = bool(_int(t.get("d.complete")))
    if _int(t.get("d.hashing")):
        return "checking"
    # state 0 = closed/stopped; started but inactive = paused. Both read as
    # stopped - or completed when the data is all there (see the Transmission
    # normalizer: a finished torrent that is not seeding is done, not paused).
    if not _int(t.get("d.state")) or not _int(t.get("d.is_active")):
        return "completed" if complete else "stopped"
    return "seeding" if complete else "downloading"


def _paths(t):
    """(download_dir, content_path). For a multi-file torrent `d.directory`
    is the torrent's own folder; for a single file, the folder holding it."""
    directory = (t.get("d.directory") or "").rstrip("/")
    name = t.get("d.name") or ""
    if _int(t.get("d.is_multi_file")):
        return posixpath.dirname(directory) or directory, directory or None
    return directory, posixpath.join(directory, name) if directory and name else None


def _normalize(t):
    size = _int(t.get("d.size_bytes"))
    done = _int(t.get("d.completed_bytes"))
    rate_down = _int(t.get("d.down.rate"))
    download_dir, content_path = _paths(t)
    percent = round(done / size * 100, 1) if size else 0.0
    eta = (size - done) // rate_down if rate_down and size > done else None
    status = _status(t)
    finished = _int(t.get("d.timestamp.finished"))
    added = _int(t.get("custom.addtime")) or _int(t.get("d.timestamp.started"))
    seeds = _int(t.get("d.peers_complete"))
    return {
        "id": 0,  # no numeric id; everything keys on hash
        "name": t.get("d.name"),
        "hash": (t.get("d.hash") or "").lower(),
        "status": status,
        "percent_done": percent,
        "rate_download": rate_down,
        "rate_upload": _int(t.get("d.up.rate")),
        "total_size": size,
        "eta": eta,
        "download_dir": download_dir,
        "content_path": content_path,
        # d.message carries tracker chatter too ("Timeout was reached"); only
        # surface it while the torrent isn't running normally.
        "error": (t.get("d.message") or None) if status in ("stopped", "checking") else None,
        "added_date": added,
        # 0 = not finished or unknown; only trusted once complete
        "done_date": finished if percent >= 100 else 0,
        "peers_connected": _int(t.get("d.peers_connected")),
        "seeds_connected": seeds,
        "leeches_connected": max(_int(t.get("d.peers_accounted")) - seeds, 0),
        "force_start": None,
        "seeds_total": None,
        "leeches_total": None,
    }


# ---------------------------------------------------------------------------
# The backend functions the dispatchers in torrent.py call
# ---------------------------------------------------------------------------

def rtorrent_test(cfg):
    version = _call(cfg, "system.client_version")
    return f"Connected to rTorrent {version or 'unknown version'}"


def rtorrent_list(cfg):
    return [_normalize(t) for t in _multicall(cfg)]


def rtorrent_get(cfg, torrent_hash):
    want = _h(torrent_hash)
    for t in _multicall(cfg):
        if (t.get("d.hash") or "").upper() == want:
            return _normalize(t)
    return None


def rtorrent_default_dir(cfg):
    return (_call(cfg, "directory.default") or "").rstrip("/")


def _load_commands(download_dir):
    if not download_dir:
        return []
    # rTorrent command syntax: quote the value so spaces survive
    escaped = download_dir.replace("\\", "\\\\").replace('"', '\\"')
    return [f'd.directory.set="{escaped}"']


def _exists(cfg, torrent_hash):
    try:
        _call(cfg, "d.name", _h(torrent_hash))
        return True
    except ValueError:
        return False


def rtorrent_add_magnet(cfg, magnet, download_dir=None, paused=False):
    from backend.web_app.qbittorrent import magnet_btih
    info_hash = magnet_btih(magnet)
    duplicate = bool(info_hash) and _exists(cfg, info_hash)
    method = "load.normal" if paused else "load.start"
    _call(cfg, method, "", magnet, *_load_commands(download_dir))
    return {"name": None, "hash": info_hash, "duplicate": duplicate}


def rtorrent_add_file(cfg, torrent_bytes, download_dir=None, paused=False):
    from backend.web_app.qbittorrent import torrent_file_info
    info_hash, name = torrent_file_info(torrent_bytes)
    duplicate = bool(info_hash) and _exists(cfg, info_hash)
    method = "load.raw" if paused else "load.raw_start"
    _call(cfg, method, "", xmlrpc.client.Binary(torrent_bytes), *_load_commands(download_dir))
    return {"name": name, "hash": info_hash, "duplicate": duplicate}


def _each(cfg, calls):
    """Run [(method, args...)] in one system.multicall. A failed entry comes
    back as a fault dict instead of raising; the first one is raised so the
    caller still hears about it, after the rest have run."""
    if not calls:
        return
    results = _call(cfg, "system.multicall",
                    [{"methodName": c[0], "params": list(c[1:])} for c in calls])
    for res in results or []:
        if isinstance(res, dict) and "faultString" in res:
            raise ValueError(f"rTorrent: {res['faultString']}")


def _delete_remote(path):
    from backend.web_app.base import get_web_app
    web = get_web_app()
    downloader = getattr(web, "vps_downloader", None) if web else None
    if downloader is None:
        raise ValueError("Deleting rTorrent data needs the VPS connection")
    downloader.delete_remote(path)


def rtorrent_control(cfg, action, hashes, delete_data=False):
    """start | force-start | stop | remove | verify, by hash."""
    hs = [_h(h) for h in hashes]
    if action in ("start", "force-start"):
        # d.start opens and starts a closed torrent; d.resume un-pauses an
        # open one. Either may be the no-op for a given torrent.
        _each(cfg, [c for h in hs for c in (("d.open", h), ("d.start", h), ("d.resume", h))])
    elif action == "stop":
        _each(cfg, [c for h in hs for c in (("d.stop", h), ("d.close", h))])
    elif action == "verify":
        _each(cfg, [c for h in hs for c in (("d.check_hash", h), ("d.start", h))])
    elif action == "remove":
        paths = []
        if delete_data:
            # Where the data is, before the torrent (and rTorrent's memory of
            # where it lives) is gone.
            by_hash = {t["hash"]: t for t in rtorrent_list(cfg)}
            for h in hs:
                t = by_hash.get(h.lower())
                if t and t.get("content_path"):
                    paths.append(t["content_path"])
        _each(cfg, [c for h in hs for c in (("d.stop", h), ("d.close", h), ("d.erase", h))])
        for p in paths:
            _delete_remote(p)
    else:
        raise ValueError(f"Unknown action: {action}")


def rtorrent_set_location(cfg, hashes, location):
    """rTorrent has no temp dir, so a finished torrent is already where it
    belongs - the Telegram flow's "move out of the temp dir" is a no-op.
    (Re-pointing d.directory would not move any data, only lose track of it.)"""
    logger.debug(f"rTorrent set_location({hashes}, {location}) - nothing to move")


def rtorrent_rename(cfg, torrent_hash, path, new_name):
    raise ValueError("rTorrent can't rename torrents or files over RPC")


def rtorrent_set_file_priority(cfg, torrent_hash, indices, priority):
    h = _h(torrent_hash)
    code = _PRIORITY_CODE[priority]
    _each(cfg, [("f.priority.set", f"{h}:f{i}", code) for i in indices]
          + [("d.update_priorities", h)])


def rtorrent_details(cfg, torrent_hash):
    from backend.web_app.torrent import (
        FILE_PRIORITIES, TORRENT_RENAME_RENAMES_FOLDER, tracker_host, _positive,
    )
    h = _h(torrent_hash)
    raw = next((t for t in _multicall(cfg) if (t.get("d.hash") or "").upper() == h), None)
    if raw is None:
        return None
    row = _normalize(raw)
    multi = bool(_int(raw.get("d.is_multi_file")))
    top = posixpath.basename((raw.get("d.directory") or "").rstrip("/"))
    files = []
    for index, (fpath, size, done_chunks, chunks, prio) in enumerate(_call(
            cfg, "f.multicall", h, "", "f.path=", "f.size_bytes=",
            "f.completed_chunks=", "f.size_chunks=", "f.priority=") or []):
        size, chunks, done_chunks = _int(size), _int(chunks), _int(done_chunks)
        fraction = done_chunks / chunks if chunks else 1.0
        priority = _PRIORITY.get(_int(prio), "normal")
        files.append({
            "index": index,
            # Shared shape: the path includes the torrent's own top folder
            "path": posixpath.join(top, fpath) if multi and top else fpath,
            "size": size,
            "downloaded": min(round(size * fraction), size),
            "percent_done": round(fraction * 100, 1),
            "wanted": priority != "skip",
            "priority": priority,
        })
    trackers = [{
        "host": tracker_host(url),
        "seeds": _positive(_int(seeds)) if seeds is not None else None,
        "leeches": _positive(_int(leeches)) if leeches is not None else None,
        "message": None,
    } for url, seeds, leeches in (_call(
        cfg, "t.multicall", h, "", "t.url=", "t.scrape_complete=", "t.scrape_incomplete=") or [])
        # dht:// is a peer source, not a tracker
        if not str(url).startswith("dht://")]

    def one(method):
        try:
            return _call(cfg, method, h)
        except ValueError:
            return None

    up, down, ratio = one("d.up.total"), one("d.down.total"), one("d.ratio")
    return {
        "torrent": row,
        "files": files,
        "priorities": FILE_PRIORITIES["rtorrent"],
        "rename_renames_folder": TORRENT_RENAME_RENAMES_FOLDER["rtorrent"],
        "info": {
            "ratio": round(_int(ratio) / 1000, 3) if ratio is not None else None,  # per mille
            "uploaded": _int(up),
            "downloaded": _int(down),
            "added_date": row["added_date"] or None,
            "done_date": row["done_date"] or None,
            "comment": None,
            "private": bool(_int(one("d.is_private"))),
            "piece_size": _int(one("d.chunk_size")) or None,
            "piece_count": _int(one("d.size_chunks")) or None,
            "trackers": trackers,
        },
    }


def rtorrent_stats(cfg):
    """rTorrent keeps no all-time counters - these are since it last started."""
    down = _int(_call(cfg, "throttle.global_down.total"))
    up = _int(_call(cfg, "throttle.global_up.total"))
    return {
        "downloaded": down,
        "uploaded": up,
        "session_downloaded": down,
        "session_uploaded": up,
        "ratio": round(up / down, 2) if down else None,
        "free_space": None,
    }

