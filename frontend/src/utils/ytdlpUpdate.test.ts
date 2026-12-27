import { describe, it, expect } from 'vitest';
import type { YtdlpUpdate } from '../api';
import { updateProgress, updateToast } from './ytdlpUpdate';

const state = (over: Partial<YtdlpUpdate>): YtdlpUpdate => ({
  running: true, phase: null, target: '2026.02.09', waiting_for: 0, last: null, last_update: null, skipped: null, ...over,
});

describe('updateProgress', () => {
  it.each([
    [{ phase: 'checking', target: null }, 'Looking for a new version…'],
    [{ phase: null }, 'Looking for a new version…'],
    [{ phase: 'preparing' }, 'Getting 2026.02.09 ready…'],
    [{ phase: 'waiting', waiting_for: 1 }, '2026.02.09 is ready. Waiting for a running yt-dlp task to finish…'],
    [{ phase: 'waiting', waiting_for: 3 }, '2026.02.09 is ready. Waiting for 3 running yt-dlp tasks to finish…'],
    [{ phase: 'waiting', waiting_for: 0 }, '2026.02.09 is ready…'],
    [{ phase: 'installing' }, 'Installing 2026.02.09…'],
    [{ phase: 'verifying', target: null }, 'Testing the new version…'],
    [{ phase: 'rolling_back' }, "2026.02.09 doesn't work, going back…"],
  ] as [Partial<YtdlpUpdate>, string][])('%o', (over, line) => {
    expect(updateProgress(state(over))).toBe(line);
  });
});

describe('updateToast', () => {
  const last = (status: NonNullable<YtdlpUpdate['last']>['status']) =>
    updateToast({ status, message: 'went back', from: null, to: null, at: '' });

  it('only what went wrong is an error; waiting and being offline are not', () => {
    expect(last('updated')).toMatchObject({ type: 'success', title: 'yt-dlp updated', message: 'Went back' });
    expect(last('current').type).toBe('success');
    for (const s of ['skipped', 'postponed', 'offline'] as const) expect(last(s)).toMatchObject({ type: 'info', title: 'yt-dlp not updated' });
    expect(last('rolled_back')).toMatchObject({ type: 'error', title: 'yt-dlp update rolled back' });
    for (const s of ['rollback_failed', 'failed', 'interrupted'] as const) expect(last(s)).toMatchObject({ type: 'error', title: 'yt-dlp update failed' });
  });
});
