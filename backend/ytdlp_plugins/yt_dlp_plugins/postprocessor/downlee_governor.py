"""Loaded *inside* the yt-dlp process (see backend/ytdlp_governor.py).

yt-dlp's own --limit-rate is fixed at launch and knows nothing of the other
downloads. This replaces the one method where it is applied - slow_down(),
called after every block has been written to disk - with a request to DownLee's
shared limiter over an inherited socket.

A yt-dlp plugin is just a module on the plugin path; it defines no
postprocessor, being imported is the point. Standard library only: it may run
under another Python than DownLee's.

Protocol, one byte per message towards us: `1` a limit is in force, `0` none
is, `G` the bytes just reported are paid for. We send `hello\\n` once, then
`<bytes>\\n` per block while a limit is in force.
"""
import os
import socket
import threading


def _attach():
    fd = os.environ.pop('DOWNLEE_GOVERNOR_FD', None)
    launch_rate = os.environ.pop('DOWNLEE_LAUNCH_RATE', None)
    if not fd:
        return
    from yt_dlp.downloader.common import FileDownloader

    original = FileDownloader.slow_down
    channel = socket.socket(fileno=int(fd))
    channel.set_inheritable(False)  # not for ffmpeg or node
    lock = threading.Lock()       # -N downloads fragments in several threads
    counted = threading.local()   # per thread: (stream start, bytes reported)
    state = {'limited': False, 'alive': True}

    def handle(data):
        """Apply state messages; True if a grant was among them."""
        if not data:
            raise ConnectionError('DownLee is gone')
        for byte in data:
            if byte in b'01':
                state['limited'] = byte == ord('1')
        return b'G' in data

    def poll():
        try:
            handle(channel.recv(64, socket.MSG_DONTWAIT))
        except BlockingIOError:
            pass

    def slow_down(self, start_time, now, byte_counter):
        if state['alive']:
            # byte_counter is a running total for the current stream, which
            # starts over (with a new start_time) on a retry or next fragment
            stream, seen = getattr(counted, 'last', (None, 0))
            if stream != start_time or byte_counter < seen:
                seen = 0
            counted.last = (start_time, byte_counter)
            try:
                with lock:
                    poll()
                    if state['limited'] and byte_counter > seen:
                        channel.sendall(b'%d\n' % (byte_counter - seen))
                        while not handle(channel.recv(64)):
                            pass
            except OSError:
                state['alive'] = False
            # The --limit-rate DownLee passed is only a fallback for when this
            # plugin doesn't load; any other rate is the user's own config.
            if state['alive'] and launch_rate and self.params.get('ratelimit') == float(launch_rate):
                return None
        return original(self, start_time, now, byte_counter)

    channel.sendall(b'hello\n')
    FileDownloader.slow_down = slow_down


_attach()
