"""Keeps yt-dlp processes and an update of yt-dlp apart.

yt-dlp loads its modules as it needs them, so replacing the package under a
running process breaks it halfway. Everything that starts yt-dlp - downloads,
link checks, theme fetches and searches, version checks - goes through `gate`:
any number may be inside at once, and an update (backend/ytdlp_update.py)
closes it only at a moment when nobody is.

Waiting for that moment holds nobody back: new processes keep starting until
the gate actually closes, and it stays closed only while files are swapped and
checked. A leaf module, so that anything can import it.
"""
import asyncio
import threading
from contextlib import contextmanager


class Updating(OSError):
    """yt-dlp stayed closed for longer than the caller wanted to wait. An
    OSError: to a caller it is one more way yt-dlp couldn't be started."""

    def __init__(self):
        super().__init__('yt-dlp is being updated. Try again in a minute')


class Gate:
    def __init__(self):
        self._changed = threading.Condition()
        self._inside = 0
        self._closed = False

    @property
    def closed(self):
        return self._closed

    @property
    def inside(self):
        """How many yt-dlp processes are running."""
        return self._inside

    # --- the processes ---

    def _try_enter(self):
        with self._changed:
            if self._closed:
                return False
            self._inside += 1
            return True

    def leave(self):
        with self._changed:
            self._inside -= 1
            self._changed.notify_all()

    @contextmanager
    def use(self, wait=60):
        """Around a yt-dlp run on a thread. Raises Updating after `wait` s."""
        with self._changed:
            if not self._changed.wait_for(lambda: not self._closed, wait):
                raise Updating()
            self._inside += 1
        try:
            yield
        finally:
            self.leave()

    async def enter(self):
        """The same for the event loop, with no deadline: a download can wait
        out an update. Pair it with `leave()` once the process has ended."""
        while not self._try_enter():
            await asyncio.sleep(0.25)

    # --- the update ---

    def close(self, wait):
        """Close it as soon as nobody is inside. False if that didn't happen
        within `wait` seconds."""
        with self._changed:
            if not self._changed.wait_for(lambda: not self._inside, wait):
                return False
            self._closed = True
            return True

    def open(self):
        with self._changed:
            self._closed = False
            self._changed.notify_all()


gate = Gate()
