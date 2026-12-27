"""
yt-dlp download handler for URL-based downloads
"""
import asyncio
import subprocess
import json
import re
import os
import signal
import time
import logging
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse
from backend.config import DOWNLOAD_DIR
from backend.database import get_db, generate_uuid
from backend.web_app import get_socketio
from backend import audio as audio_only
from backend import errors, metrics
from backend.file_meta import poll_and_extract_meta, is_video_file
from backend.utils import ytdlp_tool_args
from backend.bandwidth import limiter
from backend.ytdlp_gate import gate
from backend.ytdlp_governor import YtdlpGovernor

logger = logging.getLogger(__name__)

# yt-dlp fetches video and audio apart, as `Title.f137.mp4` + `Title.f140.m4a`,
# and joins them at the end. The marker belongs to the part, not the title.
FORMAT_PART = re.compile(r'\.f(?:\d{2,}|(?:hls|dash|http)-\w)[\w-]*(?=\.\w+$)')

# How yt-dlp says why it gave up, plus the one warning that explains an error
# which follows it: saved cookies that the site no longer accepts.
_REASON = re.compile(r'^(?:ERROR: |yt-dlp: error: |WARNING: .*account cookies are no longer valid)')


def failure_reason(lines):
    """The lines of yt-dlp's output that say why it failed, or ''."""
    found = [line.strip() for line in lines if _REASON.match(line.strip())]
    return '\n'.join(dict.fromkeys(found))[:4000]


class YtdlpDownloader:
    # yt-dlp binary path
    YTDLP_PATH = str(Path(__file__).parent.parent.parent / 'venv' / 'bin' / 'yt-dlp')

    # Browser to extract cookies from for authentication/Cloudflare bypass
    # Options: 'chrome', 'firefox', 'brave', 'edge', 'chromium', 'opera', 'vivaldi', 'safari'
    # Set to None to disable cookie extraction
    COOKIES_FROM_BROWSER = None

    # Path to cookies.txt file (Netscape format) - alternative to browser cookies
    # Export from browser using "Get cookies.txt LOCALLY" extension
    # Set to None to disable
    COOKIES_FILE = str(Path(__file__).parent.parent.parent / 'cookies.txt')

    def __init__(self, download_tasks):
        self.download_tasks = download_tasks
        self.processes = {}  # Track running yt-dlp processes by message_id
        self._groups = set()  # ... those that lead a process group of their own
        self._leaving = set()

    def get_domain(self, url: str) -> str:
        """Extract site name from URL (e.g., youtube.com -> youtube)"""
        try:
            parsed = urlparse(url)
            domain = parsed.netloc
            # Remove www. prefix if present
            if domain.startswith('www.'):
                domain = domain[4:]
            # Extract just the site name (remove TLD)
            # e.g., youtube.com -> youtube, x.com -> x, tiktok.com -> tiktok
            parts = domain.split('.')
            if len(parts) >= 2:
                # Handle special cases like co.uk, com.br etc.
                if parts[-2] in ('co', 'com', 'org', 'net') and len(parts) >= 3:
                    return parts[-3]
                return parts[-2]
            return domain
        except Exception:
            return 'unknown'

    @staticmethod
    def format_selector(format_id: str, height: int | None = None) -> str:
        """yt-dlp's -f for a picked format. The page is read again when the
        download starts - hours after the pick, for a scheduled one - and the id
        may be gone by then: with its height known, the best up to that comes
        next, before falling back to whatever is best."""
        closest = f'bv*[height<={height}]+ba/b[height<={height}]/' if height else ''
        return f'{format_id}+bestaudio/{closest}best/{format_id}'

    @staticmethod
    def _height_of(resolution) -> int | None:
        """1080 from the picker's '1080p'; None for 'best' or nothing."""
        match = re.fullmatch(r'(\d{2,5})p', str(resolution or ''))
        return int(match.group(1)) if match else None

    def _get_cookie_args(self) -> list:
        """Get cookie arguments for yt-dlp command"""
        if self.COOKIES_FROM_BROWSER:
            return ['--cookies-from-browser', self.COOKIES_FROM_BROWSER]
        elif self.COOKIES_FILE and os.path.exists(self.COOKIES_FILE):
            return ['--cookies', self.COOKIES_FILE]
        return []

    # The options themselves, apart from the link and the user's own cookies:
    # an update of yt-dlp tries the new version with exactly these
    # (backend/ytdlp_update.py).

    @staticmethod
    def check_args() -> list:
        return [
            '--dump-json',
            '--no-download',
            '--extractor-args', 'generic:impersonate',  # Cloudflare bypass
            *ytdlp_tool_args(),  # node + ffmpeg by absolute path (the service PATH is venv-only)
        ]

    @staticmethod
    def download_args(output_template: str = None) -> list:
        """Without a template the caller says where it goes (audio.ytdlp_args)."""
        return [
            '--newline',  # Output progress on new lines
            '-c',  # Continue/resume partial downloads
            *(['-o', output_template] if output_template else []),
            '--no-mtime',  # Don't set file modification time
            '--extractor-args', 'generic:impersonate',  # Cloudflare bypass
            *ytdlp_tool_args(),  # node + ffmpeg by absolute path (the service PATH is venv-only)
            # Without a socket timeout a dropped uplink leaves the read
            # blocking on a dead socket: no output, no error, a download
            # that just sits at 47% forever. Fail the read instead and let
            # yt-dlp's own retries ride out a short blip; a longer one
            # exits and the network watchdog picks it back up.
            '--socket-timeout', '30',
            '--retries', '10',
            '--fragment-retries', '10',
            '--retry-sleep', '5',
        ]

    def check_url(self, url: str) -> dict:
        """Check if URL is supported by yt-dlp and get video info with available formats"""
        try:
            cmd = [self.YTDLP_PATH, *self.check_args()]
            cmd.extend(self._get_cookie_args())
            cmd.append(url)

            with gate.use():
                result = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=60
                )

            stderr_msg = result.stderr.strip()
            if stderr_msg:
                print(f"[yt-dlp check] stderr: {stderr_msg[:500]}")

            if result.returncode != 0:
                # yt-dlp's own words, without the warnings printed before them;
                # backend/errors.py puts them plainly for the page
                error = failure_reason(stderr_msg.splitlines()) or stderr_msg[:200]
                return {'supported': False, 'error': error or 'Unknown error'}

            if not result.stdout.strip():
                return {'supported': False, 'error': stderr_msg[:200] if stderr_msg else 'No output from yt-dlp'}

            info = json.loads(result.stdout)

            # Extract available formats
            formats = []
            seen = set()  # Track unique format combinations
            raw_formats = info.get('formats', [])

            for fmt in raw_formats:
                format_id = fmt.get('format_id', '')
                ext = fmt.get('ext', '')
                height = fmt.get('height')
                width = fmt.get('width')
                vcodec = fmt.get('vcodec', 'none')
                acodec = fmt.get('acodec', 'none')
                filesize = fmt.get('filesize') or fmt.get('filesize_approx')
                tbr = fmt.get('tbr')  # Total bitrate

                # Skip formats without video (audio-only) unless it's the only option
                has_video = vcodec and vcodec != 'none'
                has_audio = acodec and acodec != 'none'

                # Create a readable label
                if has_video and height:
                    resolution = f"{height}p"
                    # Create unique key for deduplication
                    key = (height, ext)
                    if key in seen:
                        continue
                    seen.add(key)

                    formats.append({
                        'format_id': format_id,
                        'ext': ext,
                        'resolution': resolution,
                        'height': height,
                        'width': width,
                        'filesize': filesize,
                        'has_audio': has_audio,
                        'tbr': tbr,
                        'label': f"{resolution} ({ext.upper()}){'' if has_audio else ' - no audio'}"
                    })

            # Sort by height (resolution) descending
            formats.sort(key=lambda x: (x.get('height') or 0), reverse=True)

            # If no video formats found, add a default "best" option
            if not formats:
                formats.append({
                    'format_id': 'best',
                    'ext': info.get('ext', 'mp4'),
                    'resolution': 'best',
                    'height': None,
                    'filesize': info.get('filesize') or info.get('filesize_approx'),
                    'has_audio': True,
                    'label': 'Best available'
                })

            # Get the best format (first after sorting)
            best_format_id = formats[0]['format_id'] if formats else 'best'

            # Extract warnings from stderr
            warnings = [line.strip() for line in stderr_msg.splitlines() if line.strip().startswith('WARNING:')]

            resp = {
                'supported': True,
                'title': info.get('title', 'Unknown'),
                'duration': info.get('duration'),
                'filesize': info.get('filesize') or info.get('filesize_approx'),
                'ext': info.get('ext', 'mp4'),
                'uploader': info.get('uploader'),
                'formats': formats,
                'best_format_id': best_format_id,
                # What "audio only" would fetch, or null: it has no sound
                'audio': audio_only.describe(info, self.get_domain(url)),
            }
            if warnings:
                resp['warnings'] = warnings
            return resp
        except subprocess.TimeoutExpired:
            return {'supported': False, 'error': 'Request timed out'}
        except json.JSONDecodeError as e:
            return {'supported': False, 'error': f'Failed to parse video info: {stderr_msg[:200] if stderr_msg else str(e)}'}
        except FileNotFoundError:
            return {'supported': False, 'error': 'yt-dlp is not installed'}
        except Exception as e:
            return {'supported': False, 'error': str(e)}

    def emit_progress(self, message_id: str, progress: float, downloaded_bytes: int,
                      total_bytes: int, speed: float, pending_time: float | None):
        """Emit progress update for a specific download"""
        socketio = get_socketio()
        if socketio:
            socketio.emit('download:progress', {
                'message_id': message_id,
                'progress': progress,
                'downloaded_bytes': downloaded_bytes,
                'total_bytes': total_bytes,
                'speed': speed,
                'pending_time': pending_time
            })
            # Also emit updated stats
            from backend.web_app import get_web_app
            web_app = get_web_app()
            if web_app:
                web_app.emit_stats()

    def emit_status(self, message_id: str, status: str, error: str | None = None):
        """Emit status change for a specific download"""
        socketio = get_socketio()
        if socketio:
            socketio.emit('download:status', errors.status_payload(message_id, status, error, 'ytdlp'))
        if status == 'done':
            from backend.movie_folders import download_event
            download_event(message_id, 'done')

    def emit_new_download(self, download: dict):
        """Emit new download added event"""
        socketio = get_socketio()
        if socketio:
            socketio.emit('download:new', download)
            # Also emit updated stats
            from backend.web_app import get_web_app
            web_app = get_web_app()
            if web_app:
                web_app.emit_stats()

    def parse_progress(self, line: str) -> dict | None:
        """Parse yt-dlp progress output"""
        # Match pattern like: [download]  45.2% of ~  85.48MiB at  831.64KiB/s ETA 01:01 (frag 101/247)
        # Also matches: [download]  45.2% of 150.00MiB at 2.50MiB/s ETA 00:35
        progress_pattern = r'\[download\]\s+(\d+\.?\d*)%\s+of\s+~?\s*(\d+\.?\d*)\s*(Ki?B|Mi?B|Gi?B)\s+at\s+(\d+\.?\d*)\s*(Ki?B|Mi?B|Gi?B)/s\s+ETA\s+(\d+:\d+(?::\d+)?)'
        match = re.search(progress_pattern, line)

        if match:
            progress = float(match.group(1))
            size_value = float(match.group(2))
            size_unit = match.group(3)
            speed_value = float(match.group(4))
            speed_unit = match.group(5)
            eta = match.group(6)

            # Convert to bytes
            unit_multipliers = {'KiB': 1024, 'KB': 1000, 'MiB': 1024**2, 'MB': 1000**2, 'GiB': 1024**3, 'GB': 1000**3}
            total_bytes = int(size_value * unit_multipliers.get(size_unit, 1))
            speed_bytes = speed_value * unit_multipliers.get(speed_unit, 1)
            downloaded_bytes = int(total_bytes * progress / 100)

            # Parse ETA to seconds
            eta_parts = eta.split(':')
            if len(eta_parts) == 2:
                pending_time = int(eta_parts[0]) * 60 + int(eta_parts[1])
            elif len(eta_parts) == 3:
                pending_time = int(eta_parts[0]) * 3600 + int(eta_parts[1]) * 60 + int(eta_parts[2])
            else:
                pending_time = None

            return {
                'progress': progress,
                'downloaded_bytes': downloaded_bytes,
                'total_bytes': total_bytes,
                'speed': speed_bytes / 1024,  # KB/s
                'pending_time': pending_time
            }

        # Check for completion
        if '[download] 100%' in line or 'has already been downloaded' in line:
            return {'progress': 100, 'complete': True}

        return None

    async def _try_browser_fallback(self, url: str, output_dir: Path, message_id: str, db) -> dict:
        """
        Try to download using browser automation when yt-dlp fails.
        This handles Cloudflare-protected sites.
        """
        try:
            from backend.browser_downloader import BrowserDownloader

            print(f"[Browser Fallback] Starting browser download for: {url}")

            def progress_callback(progress, downloaded, total):
                # Update progress in database and emit to frontend
                speed = 0  # Can't easily calculate speed here
                db.update_download_by_message_id(
                    message_id,
                    progress=progress,
                    downloaded_bytes=downloaded,
                    total_bytes=total,
                    speed=speed
                )
                self.emit_progress(message_id, progress, downloaded, total, speed, None)

            downloader = BrowserDownloader(output_dir, progress_callback)
            downloader.throttle = lambda size: limiter.acquire_async(size, key=message_id)
            try:
                result = await downloader.download(url)
                return result
            finally:
                await downloader.close()

        except ImportError as e:
            print(f"[Browser Fallback] Playwright not available: {e}")
            return {'error': 'Browser fallback not available (Playwright not installed)'}
        except Exception as e:
            print(f"[Browser Fallback] Error: {e}")
            import traceback
            traceback.print_exc()
            return {'error': f'Browser fallback failed: {str(e)}'}

    async def download(self, url: str, message_id: str, format_id: str = None, custom_title: str = None):
        """Download video using yt-dlp with progress tracking"""
        import sys
        db = get_db()
        print(f"[yt-dlp] Starting download: {url} (id: {message_id}, format: {format_id})", flush=True)
        sys.stdout.flush()

        # Get the source name and check for custom folder mapping
        source = self.get_domain(url)
        download_start_time = datetime.now()
        final_total_bytes = 0

        # Record download started
        metrics.record_download_started(source)

        # Route to the source's configured folder, falling back to the default
        # Videos folder.
        from backend.utils import resolve_spec, spec_folder
        spec = resolve_spec(source)
        output_dir = spec_folder(spec, DOWNLOAD_DIR / "Videos")
        # A movie in a folder of its own (backend/movie_folders.py), decided
        # when the download was created - a resume lands in the same place.
        record = db.get_download_by_message_id(message_id) or {}
        audio = record.get('audio')
        if audio:
            try:
                output_dir = audio_only.prepare(record)
                if (record.get('progress') or 0) >= audio_only.CONVERTING:
                    db.update_download_by_message_id(message_id, progress=98.9)  # not again yet
            except (audio_only.AudioError, OSError) as e:
                self._fail(message_id, source, str(e), 'audio_folder')
                self.download_tasks.pop(message_id, None)
                return
        elif record.get('subfolder'):
            output_dir = output_dir / record['subfolder']
        output_dir.mkdir(parents=True, exist_ok=True)
        print(f"[yt-dlp] Output folder: {output_dir}")

        # Use custom title if provided, otherwise use yt-dlp's title
        print(f"[yt-dlp] custom_title parameter: {custom_title}")
        if custom_title:
            # Sanitize custom title for filename (remove invalid chars)
            safe_title = re.sub(r'[<>:"/\\|?*]', '', custom_title)
            output_template = str(output_dir / f"{safe_title}.%(ext)s")
            print(f"[yt-dlp] Using custom title, output_template: {output_template}")
        else:
            output_template = str(output_dir / "%(title)s.%(ext)s")
            print(f"[yt-dlp] No custom title, using yt-dlp title")

        governor = None
        converting, produced = False, None
        process = None
        entered = False
        try:
            print(f"[yt-dlp] Output dir: {output_dir}")

            # Build command with optional format selection
            cmd = [self.YTDLP_PATH, *self.download_args(None if audio else output_template)]
            if audio:
                cmd.extend(audio_only.ytdlp_args(audio, output_dir))

            # Add cookies for authentication/Cloudflare bypass
            cmd.extend(self._get_cookie_args())

            # Add format selection if specified
            if format_id and format_id != 'best' and not audio:
                # Request specific format + best audio, or just the format if it has audio
                cmd.extend(['-f', self.format_selector(format_id, record.get('format_height'))])

            # Not while yt-dlp itself is being updated (backend/ytdlp_gate.py)
            await gate.enter()
            entered = True

            # Its share of the download speed limit (backend/ytdlp_governor.py)
            governor = YtdlpGovernor(message_id)
            cmd.extend(governor.args)

            cmd.append(url)

            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                # Stopping it has to stop its ffmpeg too: a conversion can go
                # on for minutes, into the folder a restart works in
                **({'start_new_session': True} if audio else {}),
                **governor.spawn_kwargs()
            )
            if audio:
                self._groups.add(message_id)
            governor.start()
            print(f"[yt-dlp] Process started: PID {process.pid}")

            self.processes[message_id] = process
            last_update = 0
            said = []  # what yt-dlp gives as the reason, if it fails

            async for line in process.stdout:
                line_str = line.decode('utf-8', errors='ignore').strip()

                if not line_str:
                    continue

                # Log all output for debugging
                print(f"[yt-dlp] {line_str}")
                if _REASON.match(line_str):
                    said.append(line_str)

                if audio:
                    if line_str.startswith(audio_only.MARKER):
                        produced = line_str[len(audio_only.MARKER):]
                        continue
                    if not converting and audio_only.is_converting(line_str):
                        converting = True
                        self._show_converting(message_id, final_total_bytes)

                # Parse progress
                progress_info = self.parse_progress(line_str)
                if progress_info and not converting:
                    if audio:  # 99 and up means it is being converted
                        progress_info['progress'] = min(progress_info['progress'], 98.9)
                    now = datetime.now().timestamp()

                    # Track total bytes for metrics
                    if progress_info.get('total_bytes'):
                        final_total_bytes = progress_info['total_bytes']

                    # Throttle updates to once per second. A completion line
                    # carries no bytes to record, but it must still reach the
                    # "already been downloaded" check below - a `continue`
                    # here used to skip it whenever the throttle was open.
                    if now - last_update >= 1 and not progress_info.get('complete'):
                        if not last_update and governor.args and not governor.attached:
                            logger.warning("yt-dlp did not load the speed limit plugin: %s keeps the "
                                           "limit it started with and does not share it", message_id)
                        last_update = now
                        held_to = governor.speed()
                        if held_to:
                            left = progress_info['total_bytes'] - progress_info['downloaded_bytes']
                            progress_info['speed'] = held_to
                            progress_info['pending_time'] = left / 1024 / held_to

                        db.update_download_by_message_id(
                            message_id,
                            progress=progress_info['progress'],
                            downloaded_bytes=progress_info['downloaded_bytes'],
                            total_bytes=progress_info['total_bytes'],
                            speed=progress_info['speed'],
                            pending_time=progress_info.get('pending_time')
                        )

                        self.emit_progress(
                            message_id,
                            progress_info['progress'],
                            progress_info['downloaded_bytes'],
                            progress_info['total_bytes'],
                            progress_info['speed'],
                            progress_info.get('pending_time')
                        )

                if audio:
                    continue  # its name is settled, and these lines are parts of it

                # Check for filename
                if '[download] Destination:' in line_str:
                    filename = line_str.split('[download] Destination:')[-1].strip()
                    filename = os.path.basename(filename)
                    db.update_download_by_message_id(message_id, file=filename)

                # Check for already downloaded
                # (a finished part of a resumed download is not the end of it)
                part = FORMAT_PART.search(line_str.split(' has already been downloaded')[0])
                if 'has already been downloaded' in line_str and not part:
                    db.update_download_by_message_id(
                        message_id,
                        status='done',
                        progress=100,
                        speed=0,
                        pending_time=0
                    )
                    self.emit_status(message_id, 'done')
                    duration = (datetime.now() - download_start_time).total_seconds()
                    metrics.record_download_completed(source, final_total_bytes, duration)
                    return

            await process.wait()
            gate.leave()  # what follows (the browser fallback) isn't yt-dlp
            entered = False
            print(f"[yt-dlp] Process exited with code: {process.returncode}")

            if audio:
                self._finish_audio(record, produced, said, source, download_start_time)
            elif process.returncode == 0:
                db.update_download_by_message_id(
                    message_id,
                    status='done',
                    progress=100,
                    speed=0,
                    pending_time=0
                )
                self.emit_status(message_id, 'done')
                print(f"[yt-dlp] Download completed: {message_id}")
                duration = (datetime.now() - download_start_time).total_seconds()
                metrics.record_download_completed(source, final_total_bytes, duration)
            else:
                # Check if this is a Cloudflare 403 error - try browser fallback
                print(f"[yt-dlp] Download failed, attempting browser fallback for: {url}")
                browser_result = await self._try_browser_fallback(url, output_dir, message_id, db)

                if browser_result.get('success'):
                    # Browser download succeeded
                    filename = os.path.basename(browser_result.get('file_path', ''))
                    db.update_download_by_message_id(
                        message_id,
                        status='done',
                        progress=100,
                        speed=0,
                        pending_time=0,
                        file=filename
                    )
                    self.emit_status(message_id, 'done')
                    print(f"[yt-dlp] Browser fallback succeeded: {message_id}")
                    duration = (datetime.now() - download_start_time).total_seconds()
                    metrics.record_download_completed(source, final_total_bytes, duration)
                else:
                    # Both methods failed
                    # yt-dlp's reason first: the fallback only knows that a
                    # page it opened blindly had no video on it
                    error_msg = browser_result.get('error', 'Download failed (yt-dlp and browser fallback)')
                    ytdlp_error = failure_reason(said)
                    if ytdlp_error:
                        error_msg = f"{ytdlp_error}{errors.FALLBACK_MARK}{error_msg}"
                    db.update_download_by_message_id(
                        message_id,
                        status='failed',
                        speed=0,
                        error=error_msg
                    )
                    self.emit_status(message_id, 'failed', error_msg)
                    print(f"[yt-dlp] Download failed (including browser fallback): {message_id}")
                    metrics.record_download_failed(source, 'ytdlp_and_browser')

        except asyncio.CancelledError:
            print(f"[yt-dlp] Download cancelled: {message_id}")
            # Kill the process if cancelled
            if message_id in self.processes:
                self._signal(message_id, signal.SIGTERM)
                try:
                    await asyncio.wait_for(self.processes[message_id].wait(), timeout=5)
                    if audio:
                        self._signal(message_id, signal.SIGKILL)  # an ffmpeg that outlived it
                except asyncio.TimeoutError:
                    self._signal(message_id, signal.SIGKILL)
            if audio and (db.get_download_by_message_id(message_id) or {}).get('deleted_at'):
                audio_only.discard(record)

            db.update_download_by_message_id(message_id, status='stopped', speed=0)
            self.emit_status(message_id, 'stopped')
            metrics.record_download_stopped(source)
        except Exception as e:
            print(f"[yt-dlp] Download error: {e}")
            import traceback
            traceback.print_exc()
            db.update_download_by_message_id(
                message_id,
                status='failed',
                speed=0,
                error=errors.reason(e)
            )
            self.emit_status(message_id, 'failed', errors.reason(e))
            metrics.record_download_failed(source, 'exception')
        finally:
            if entered:
                self._leave_when_ended(process)
            if governor:
                await governor.close()
            self.processes.pop(message_id, None)
            self._groups.discard(message_id)
            self.download_tasks.pop(message_id, None)

    def _leave_when_ended(self, process):
        """A download that ends early (stopped, or already on disk) can leave
        its process running for another moment, and it counts until it's gone."""
        if process is None or process.returncode is not None:
            gate.leave()
            return

        async def wait():
            try:
                await asyncio.wait_for(process.wait(), 60)
            except asyncio.TimeoutError:
                logger.warning("yt-dlp process %s is still running after its download ended", process.pid)
            finally:
                gate.leave()
        task = asyncio.ensure_future(wait())
        self._leaving.add(task)  # the loop itself only keeps a weak reference
        task.add_done_callback(self._leaving.discard)

    def start_download(self, url: str, loop, format_id: str = None, title: str = None, ext: str = None, filesize: int = None, resolution: str = None, author: str = None, start_at: datetime = None, audio: dict = None) -> dict:
        """Start a new download and return the download info. With `start_at`
        (naive UTC) only the record is made; the queue starts it then. `audio`
        ({format, quality, folder}, from audio.parse_request) fetches only the
        sound."""
        db = get_db()

        # If title/ext not provided, check URL to get info
        if not title:
            check_result = self.check_url(url)
            if not check_result['supported']:
                return {'error': check_result['error']}
            title = check_result.get('title', 'Unknown')
            ext = check_result.get('ext', 'mp4')
            filesize = check_result.get('filesize') or 0

        # Generate UUID for this download
        message_id = generate_uuid()
        domain = self.get_domain(url)

        # Create filename from title (without extension for yt-dlp)
        # yt-dlp will add the extension automatically.
        # Rewrite rules are applied to the full name here, before the -o
        # template is built, so yt-dlp writes the final name itself - the
        # .part file already carries it and nothing needs renaming later.
        from backend.rename import rename_for_download
        from pathlib import Path as _Path
        filename = rename_for_download(f"{title}.{ext or 'mp4'}", domain)
        filename_base = _Path(filename).stem
        # A movie gets a folder of its own when its destination asks for it.
        from backend.movie_folders import movie_subfolder
        from backend.utils import resolve_spec, spec_folder
        subfolder = dest_base = None
        if audio:
            filename = audio_only.file_name(title, audio['format'], domain, audio['folder'])
            dest_base, format_id, resolution = audio['folder'], None, None
        else:
            subfolder = movie_subfolder(spec_folder(resolve_spec(domain), DOWNLOAD_DIR / "Videos"), filename)

        # Add to database - running, or waiting its turn in the download queue
        from backend.download_queue import admit
        new_download, started = admit('ytdlp', lambda status, position: db.add_download(
            file=filename,
            status=status,
            progress=0,
            speed=0,
            error=None,
            downloaded_bytes=0,
            total_bytes=filesize or 0,
            pending_time=None,
            message_id=message_id,
            downloaded_from=domain,
            url=url,
            author=author,
            queue_position=position,
            format_id=format_id,
            subfolder=subfolder,
            start_at=start_at,
            format_height=self._height_of(resolution),
            dest_base=dest_base,
            audio=audio_only.encode(audio) if audio else None,
        ), start_at=start_at, target={'message_id': message_id, 'file': filename, 'downloaded_from': domain, 'url': url,
                   'subfolder': subfolder, 'dest_base': dest_base, 'audio': audio, 'total_bytes': filesize or 0})
        if not start_at:  # else the queue announces it when its time comes
            from backend.movie_folders import download_event
            download_event(message_id, 'start')

        # Emit new download event
        self.emit_new_download(new_download)
        if not started:
            # The queue starts it through resume_download() when a slot frees
            return new_download

        # Start download task
        import sys
        print(f"[yt-dlp] Scheduling download task for {message_id} (format: {format_id})", flush=True)
        sys.stdout.flush()
        future = asyncio.run_coroutine_threadsafe(
            self.download(url, message_id, format_id, filename_base),
            loop
        )

        # Add callback to catch any errors
        def on_done(fut):
            try:
                fut.result()
            except Exception as e:
                print(f"[yt-dlp] Task error: {e}")
                import traceback
                traceback.print_exc()

        future.add_done_callback(on_done)
        self.download_tasks[message_id] = future

        # Start background metadata extraction for video files
        if is_video_file(filename):
            asyncio.run_coroutine_threadsafe(poll_and_extract_meta(message_id), loop)

        return new_download

    def resume_download(self, download, loop, force: bool = False) -> bool:
        """Restart a yt-dlp download, reusing its record (-c resumes the .part).

        With `force` the running process is killed and *waited for* first: its
        task sets the record to 'stopped' and clears the registry on its way
        out, so starting the replacement before it has finished would leave the
        new download untracked and marked stopped."""
        url = download.get('url')
        message_id = download.get('message_id')
        if not url or not message_id or not loop:
            return False

        task = self.download_tasks.get(message_id)
        if task is not None and not task.done():
            if not force:
                return True  # already running, nothing to recover
            self.stop_download(message_id)
            # Waiting on the future itself proves nothing: cancelling a
            # run_coroutine_threadsafe future marks it cancelled at once, while
            # the coroutine is still killing its subprocess. The coroutine
            # deregisters itself last, so that is what we wait for.
            deadline = time.time() + 20
            while self.download_tasks.get(message_id) is task and time.time() < deadline:
                time.sleep(0.2)
            if self.download_tasks.get(message_id) is task:
                logger.warning("yt-dlp download %s did not stop; not restarting it", message_id)
                return False

        # yt-dlp derives the output name from the title, so the stored filename
        # (already carrying any rename rule) is fed back as the title.
        # A part's format marker comes off, or it would be named twice and the
        # bytes on disk never found again.
        filename = FORMAT_PART.sub('', download.get('file') or '')
        custom_title = filename.rsplit('.', 1)[0] if '.' in filename else (filename or None)

        get_db().update_download_by_message_id(
            message_id, status='downloading', speed=0, error=None)
        self.emit_status(message_id, 'downloading')

        future = asyncio.run_coroutine_threadsafe(
            self.download(url, message_id, download.get('format_id'), custom_title), loop)
        self.download_tasks[message_id] = future
        # One that waited in the queue starts here for the first time, so its
        # details and screenshots are still to be made
        if not force and not download.get('file_meta') and is_video_file(filename):
            asyncio.run_coroutine_threadsafe(poll_and_extract_meta(message_id), loop)
        return True

    def _signal(self, message_id, sig):
        """Signal a yt-dlp process, with its ffmpeg where it leads a group."""
        process = self.processes[message_id]
        if message_id in self._groups:
            try:
                os.killpg(process.pid, sig)
            except ProcessLookupError:
                pass  # all gone already
        elif sig == signal.SIGKILL:
            process.kill()
        else:
            process.terminate()

    def _fail(self, message_id, source, error, reason):
        get_db().update_download_by_message_id(message_id, status='failed', speed=0, error=error)
        self.emit_status(message_id, 'failed', error)
        metrics.record_download_failed(source, reason)

    def _show_converting(self, message_id, size):
        """The bytes are in; converting and tagging reports no progress."""
        fields = {'progress': audio_only.CONVERTING, 'speed': 0, 'pending_time': None}
        if size:
            fields.update(downloaded_bytes=size, total_bytes=size)
        row = get_db().update_download_by_message_id(message_id, **fields)
        if row:
            self.emit_progress(message_id, row['progress'], row['downloaded_bytes'], row['total_bytes'], 0, None)

    def _finish_audio(self, record, produced, said, source, started):
        """yt-dlp is done with an audio download: move the file into place, or
        say why there is none. A cover it couldn't use is not a failure."""
        message_id = record['message_id']
        if not produced or not produced.endswith(f".{record['audio']['format']}") or not os.path.isfile(produced):
            reason = audio_only.failure(said)
            if reason == audio_only.NO_SOUND:
                audio_only.discard(record)  # a retry would only find the same
                get_db().update_download_by_message_id(message_id, progress=0, downloaded_bytes=0)
            self._fail(message_id, source, reason, 'ytdlp_audio')
            return
        for error in said:
            logger.warning("audio %s was saved, but: %s", message_id, error)
        name, size = audio_only.finish(record, produced)
        get_db().update_download_by_message_id(
            message_id, file=name, status='done', progress=100, speed=0, pending_time=0,
            downloaded_bytes=size, total_bytes=size, error=None)
        socketio = get_socketio()
        if socketio and name != record['file']:
            socketio.emit('download:renamed', {
                'id': record['id'], 'message_id': message_id, 'file': name,
                'subfolder': None, 'file_deleted': False, 'theme': None})
        # Its size is the song's now, not the stream's it was made from
        self.emit_progress(message_id, 100, size, size, 0, 0)
        self.emit_status(message_id, 'done')
        metrics.record_download_completed(source, size, (datetime.now() - started).total_seconds())

    def stop_download(self, message_id: str):
        """Stop a running download"""
        if message_id in self.processes:
            self._signal(message_id, signal.SIGTERM)

        if message_id in self.download_tasks:
            task = self.download_tasks[message_id]
            if hasattr(task, 'cancel'):
                task.cancel()
