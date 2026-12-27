import { describe, it, expect } from 'vitest';
import { offeredActions, whyNot } from './downloadActions';
import type { Download } from '../types';
import type { RowAction } from './listKeys';

const d = (status: Download['status'], downloaded_from = 'youtube.com') => ({ status, downloaded_from });

describe('offeredActions', () => {
  it('restarts what failed or stopped, except a stopped Telegram download', () => {
    expect(offeredActions(d('failed')).restart).toBe('retry');
    expect(offeredActions(d('stopped')).restart).toBe('retry');
    expect(offeredActions(d('failed', 'telegram')).restart).toBe('retry');
    expect(offeredActions(d('stopped', 'telegram')).restart).toBeNull();
    expect(offeredActions(d('paused', 'telegram')).restart).toBe('resume');
    expect(offeredActions(d('paused', 'vps')).restart).toBe('resume');
    expect(offeredActions(d('done')).restart).toBeNull();
  });

  it('stops by what it is doing: leave the queue, pause, or ask first', () => {
    expect(offeredActions(d('waiting', 'telegram')).stop).toBe('leave');
    expect(offeredActions(d('downloading', 'vps')).stop).toBe('pause');
    expect(offeredActions(d('downloading', 'telegram')).stop).toBe('confirm');
    expect(offeredActions(d('paused', 'vps')).stop).toBe('confirm');
    expect(offeredActions(d('failed')).stop).toBeNull();
  });

  it('only a finished one can be opened or renamed', () => {
    expect(offeredActions(d('done'))).toMatchObject({ view: true, rename: true });
    expect(offeredActions(d('downloading'))).toMatchObject({ view: false, rename: false });
  });
});

describe('whyNot', () => {
  it('has a reason exactly when the button is missing', () => {
    for (const status of ['downloading', 'waiting', 'done', 'failed', 'stopped', 'paused'] as const) {
      for (const from of ['telegram', 'vps', 'youtube.com']) {
        const row = d(status, from);
        const o = offeredActions(row);
        const there: Record<RowAction, boolean> = {
          play: o.view, folder: o.view, rename: o.rename, retry: !!o.restart, stop: !!o.stop, delete: true,
        };
        for (const action of Object.keys(there) as RowAction[]) expect(whyNot(row, action) === null).toBe(there[action]);
      }
    }
  });

  it('points a stopped Telegram download at the queue', () => {
    expect(whyNot(d('stopped', 'telegram'), 'retry')?.message).toMatch(/Resume all/);
  });
});
