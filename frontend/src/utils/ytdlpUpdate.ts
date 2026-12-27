import type { YtdlpUpdate } from '../api';
import type { ToastData } from '../components/Toast';

/** What a running update is doing, in one line. */
export function updateProgress(update: YtdlpUpdate): string {
  const version = update.target ?? 'the new version';
  switch (update.phase) {
    case 'preparing': return `Getting ${version} ready…`;
    case 'waiting':
      return update.waiting_for > 0
        ? `${version} is ready. Waiting for ${update.waiting_for === 1 ? 'a running yt-dlp task' : `${update.waiting_for} running yt-dlp tasks`} to finish…`
        : `${version} is ready…`;
    case 'installing': return `Installing ${version}…`;
    case 'verifying': return `Testing ${version}…`;
    case 'rolling_back': return `${version} doesn't work, going back…`;
    default: return 'Looking for a new version…';
  }
}

const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

/** The toast for a finished update. */
export function updateToast(last: NonNullable<YtdlpUpdate['last']>): Omit<ToastData, 'id'> {
  const message = capital(last.message);
  switch (last.status) {
    case 'updated': return { type: 'success', title: 'yt-dlp updated', message };
    case 'current': return { type: 'success', title: 'yt-dlp', message };
    case 'rolled_back': return { type: 'error', title: 'yt-dlp update rolled back', message, duration: 7000 };
    case 'skipped': case 'postponed': case 'offline':
      return { type: 'info', title: 'yt-dlp not updated', message, duration: 7000 };
    default: return { type: 'error', title: 'yt-dlp update failed', message, duration: 7000 };
  }
}
