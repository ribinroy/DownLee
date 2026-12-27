import { API_BASE, authFetch, getMediaToken } from './index';
import type { SubtitleSource } from './subtitles';

export interface SeekPreviews {
  /** working/waiting: ask again; done: nothing more to come; none: this file has no previews. */
  state: 'working' | 'waiting' | 'done' | 'none';
  version: string | null;
  duration: number | null;
  /** Seconds between pictures - the server's choice, it depends on the length. */
  interval: number | null;
  frames: { n: number; at: number }[];
}

/** Previews are only made for files on the home server, not the VPS drive. */
export const hasSeekPreviews = (source: SubtitleSource | null | undefined): source is SubtitleSource =>
  !!source && !('path' in source && source.path.startsWith('vps:'));

/** Ask for a video's seek previews, nearest `at` first. Each call also says "still watching". */
export async function requestSeekPreviews(source: SubtitleSource, at: number): Promise<SeekPreviews> {
  const response = await authFetch(
    'downloadId' in source ? `/api/video/seek-previews/${source.downloadId}` : '/api/files/seek-previews', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify('downloadId' in source ? { at } : { path: source.path, at }),
    });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error((data as { error?: string }).error || 'Failed to load seek previews');
  return data as SeekPreviews;
}

// An <img> can't send a header, hence the media token. `v` changes with the
// file's content, so a replaced file never shows a cached old picture.
export function getSeekPreviewUrl(source: SubtitleSource, n: number, version: string): string {
  const rest = `n=${n}&v=${version}&token=${getMediaToken() ?? ''}`;
  return 'downloadId' in source
    ? `${API_BASE}/api/video/seek-preview/${source.downloadId}?${rest}`
    : `${API_BASE}/api/files/seek-preview?path=${encodeURIComponent(source.path)}&${rest}`;
}
