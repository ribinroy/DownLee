"""yt-dlp's share of the download speed limit (backend/bandwidth.py).

yt-dlp is a subprocess whose --limit-rate is fixed when it starts. Giving each
one a slice of the total would go stale with every download that starts or
ends, and restarting it to change the rate loses the bytes of any server that
can't resume. So it doesn't get a rate at all: a small plugin inside the
process (backend/ytdlp_plugins) reports each block it has written over an
inherited socket and waits for the answer, which comes once the *shared* bucket
has room. The total holds exactly, a changed limit applies to a running
process, and nothing is ever restarted.

The plugin is loaded on every run, so that a limit switched on later reaches
downloads already going; while there is none it does one non-blocking read per
block. What it can't reach:

- downloads yt-dlp hands to an external program (ffmpeg, for some live streams)
  - no limit applies to those at all;
- a yt-dlp the plugin no longer fits (after an upgrade): `--limit-rate` is
  passed as a fallback when a limit is in force at launch, so that process is
  held to the full limit on its own, but neither shares it nor follows changes.
  `attached` says which it is, and a miss is logged.
"""
import asyncio
import logging
import os
import socket
import time
from collections import deque
from pathlib import Path

from backend import bandwidth

logger = logging.getLogger(__name__)

PLUGIN_ROOT = Path(__file__).resolve().parent / 'ytdlp_plugins'
POLL_SECONDS = 0.5       # how often a process is told whether a limit is on
SPEED_WINDOW = 5.0


class YtdlpGovernor:
    """One per yt-dlp process: `args` and `spawn_kwargs()` go into the launch,
    `start()` follows it, `close()` ends it."""

    def __init__(self, key, limiter=None):
        self.key = key
        self.limiter = limiter or bandwidth.limiter
        self.attached = False
        self._told = None
        self._task = None
        self._paid = deque()  # (when, bytes) over the last SPEED_WINDOW
        self._ours, self._theirs = socket.socketpair()
        self._ours.setblocking(False)
        self._rate = self.limiter.current()
        self._tell()  # already waiting in the socket when the process starts

    @property
    def args(self):
        return ['--limit-rate', str(self._rate)] if self._rate else []

    def spawn_kwargs(self):
        env = dict(os.environ)
        env['PYTHONPATH'] = os.pathsep.join(
            p for p in (str(PLUGIN_ROOT), env.get('PYTHONPATH')) if p)
        env['DOWNLEE_GOVERNOR_FD'] = str(self._theirs.fileno())
        env.pop('DOWNLEE_LAUNCH_RATE', None)
        if self._rate:
            env['DOWNLEE_LAUNCH_RATE'] = str(self._rate)
        return {'env': env, 'pass_fds': (self._theirs.fileno(),)}

    def start(self):
        """After the process is spawned, on its event loop."""
        self._theirs.close()  # so its exit reads as end-of-file here
        self._task = asyncio.create_task(self._run())

    def _tell(self):
        limited = self.limiter.current() is not None
        if limited != self._told:
            self._ours.send(b'1' if limited else b'0')
            self._told = limited

    async def _run(self):
        follow = asyncio.create_task(self._follow())
        try:
            await self._serve()
        except OSError:
            pass  # the process ended; its exit is the handler's business
        except Exception:  # noqa: BLE001
            logger.exception("yt-dlp governor for %s failed", self.key)
        finally:
            follow.cancel()
            self._ours.close()  # yt-dlp sees this and carries on by itself

    async def _follow(self):
        while True:
            try:
                self._tell()
            except OSError:
                return  # gone; _serve notices too
            await asyncio.sleep(POLL_SECONDS)

    async def _serve(self):
        loop = asyncio.get_running_loop()
        buffered = b''
        while True:
            data = await loop.sock_recv(self._ours, 4096)
            if not data:
                raise ConnectionError('yt-dlp closed the channel')
            *lines, buffered = (buffered + data).split(b'\n')
            for line in lines:
                if line == b'hello':
                    self.attached = True
                    continue
                size = int(line)
                await self.limiter.acquire_async(size, key=self.key)
                self._paid.append((time.monotonic(), size))
                await loop.sock_sendall(self._ours, b'G')

    def speed(self):
        """KB/s over the last few seconds while a limit is in force, else None.
        yt-dlp's own figure is an average since the stream began, which takes
        many minutes to reflect a changed limit."""
        if not self.attached or self.limiter.current() is None:
            return None
        now = time.monotonic()
        while self._paid and now - self._paid[0][0] > SPEED_WINDOW:
            self._paid.popleft()
        # The first entry only marks when the window starts: its bytes
        # arrived before it.
        if len(self._paid) < 2:
            return None
        elapsed = now - self._paid[0][0]
        if elapsed < 1:
            return None
        return sum(size for _at, size in list(self._paid)[1:]) / elapsed / 1024

    async def close(self):
        self._theirs.close()
        if self._task:
            self._task.cancel()
            await asyncio.wait({self._task}, timeout=2)
        self._ours.close()
