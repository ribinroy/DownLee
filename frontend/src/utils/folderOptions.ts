import type { FolderJob, OrganizePlan, ThemeRecord } from '../api';

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** What "also the files already there" would do, in one sentence or two -
 *  the confirm dialog's message before anything is moved. */
export function organizeSummary(plan: OrganizePlan): string {
  const parts: string[] = [];
  if (plan.moved.length) parts.push(`${plural(plan.moved.length, 'movie', 'movies')} will be moved into a folder of its own`);
  if (plan.themes.length) parts.push(`${plural(plan.themes.length, 'folder', 'folders')} will get a theme song`);
  let text = parts.length ? `${parts.join(', and ')}.` : 'Nothing to organise right now.';
  if (plan.skipped.length) {
    const reasons = [...new Set(plan.skipped.map(s => s.reason))];
    text += ` ${plural(plan.skipped.length, 'file is', 'files are')} left alone (${reasons.join(', ')}).`;
  }
  return `${text} From now on this also runs whenever a download into this folder starts or ends.`;
}


export type JobTone = 'ok' | 'muted' | 'warn' | 'error' | 'running';

/** One line for a worker job: what it did, how it went. */
export function describeJob(job: FolderJob): { label: string; tone: JobTone } {
  if (job.status === undefined) return { label: job.started_at ? 'Running' : 'Waiting', tone: job.started_at ? 'running' : 'muted' };
  if (job.status === 'error') return { label: 'Error', tone: 'error' };
  if (job.kind === 'organize') {
    const parts = [`${job.moved ?? 0} moved`];
    if (job.skipped) parts.push(`${job.skipped} left alone`);
    if (job.themes) parts.push(`${job.themes} theme${job.themes === 1 ? '' : 's'} queued`);
    return { label: `Organised: ${parts.join(', ')}`, tone: 'ok' };
  }
  switch (job.status) {
    case 'done': return { label: job.replaced ? 'Theme replaced' : 'Theme saved', tone: 'ok' };
    case 'exists': return { label: 'Already had a theme', tone: 'muted' };
    case 'not_found': return { label: 'No video found', tone: 'warn' };
    case 'failed': return { label: 'yt-dlp failed', tone: 'error' };
    case 'recent_failure': return { label: 'Skipped - nothing found recently', tone: 'muted' };
    case 'no_title': return { label: 'No title in the name', tone: 'warn' };
    case 'cancelled': return { label: 'Stopped', tone: 'muted' };
    default: return { label: job.status, tone: 'muted' };
  }
}

/** Seconds as m:ss (h:mm:ss past an hour). */
export function clockTime(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return '';
  const s = Math.round(seconds);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = String(s % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
}

/** "just now" / "5 min ago" / "3 h ago" / a date, from unix seconds. */
export function ago(unixSeconds: number | undefined, now = Date.now()): string {
  if (!unixSeconds) return '';
  const diff = Math.max(0, now / 1000 - unixSeconds);
  if (diff < 45) return 'just now';
  if (diff < 3600) return `${Math.round(diff / 60)} min ago`;
  if (diff < 86400) return `${Math.round(diff / 3600)} h ago`;
  return new Date(unixSeconds * 1000).toLocaleDateString();
}

/** The last part of a path - a movie folder's name. */
export function baseName(path: string): string {
  const parts = path.replace(/\/+$/, '').split('/');
  return parts[parts.length - 1] || path;
}

/** A theme_downloads row's outcome, for the history table and the badge. */
export function describeTheme(record: Pick<ThemeRecord, 'status' | 'replaced'>): { label: string; tone: JobTone } {
  if (record.status === 'running') return { label: 'Fetching…', tone: 'running' };
  return describeJob({ id: 0, kind: 'theme', target: '', queued_at: 0, status: record.status, replaced: record.replaced });
}

/** The downloads list, searched for one download - a history row's link. */
export function downloadLink(file: string): string {
  return `/?q=${encodeURIComponent(file)}`;
}

export type BadgeState = 'done' | 'running' | 'missing' | 'none';

/** What the downloads list's ♪ says for a download, or null when it isn't
 *  a movie with (or due) a theme: a movie in a folder of its own, or any
 *  download a theme was fetched for (a folder pull). */
export function themeBadge(d: { subfolder?: string | null; theme?: Pick<ThemeRecord, 'status'> | null; status?: string }):
  { state: BadgeState; label: string } | null {
  const t = d.theme;
  if (t?.status === 'done') return { state: 'done', label: 'Theme' };
  if (t?.status === 'running') return { state: 'running', label: 'Theme…' };
  // A stopped fetch is no verdict on the movie: it reads as "no theme yet"
  if (t && t.status !== 'cancelled') return { state: 'missing', label: 'No theme' };
  if (t) return { state: 'none', label: 'No theme' };
  if (d.subfolder && d.status === 'done') return { state: 'none', label: 'No theme' };
  return null;
}

/** "from 2:34 · most replayed" / "from 0:00" - where a saved theme starts. */
export function describeClip(r: { clip_start?: number | null; clip_from?: string | null }): string | null {
  if (r.clip_start == null || !r.clip_from) return null;
  const at = `${Math.floor(r.clip_start / 60)}:${String(Math.floor(r.clip_start % 60)).padStart(2, '0')}`;
  return r.clip_from === 'most_replayed' ? `from ${at} · most replayed` : `from ${at}`;
}
