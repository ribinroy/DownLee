import { describe, it, expect } from 'vitest';
import type { DiskHoldEvent, GuardedDisk } from '../api/diskGuard';
import { diskHoldToast, diskState, fromGb, toGb, diskForecast } from './diskGuard';

const GB = 1024 ** 3;
const disk = (over: Partial<GuardedDisk> = {}): GuardedDisk => ({
  path: '/mnt/a', readable: true, total: 100 * GB, free: 50 * GB, sources: [], override: null,
  min_free: 10 * GB, resume_at: 11 * GB, low: false, running: 0, to_come: 0, holding: 0, queue_bytes: 0, queue_unsized: 0, ...over,
});

describe('GB figures', () => {
  it('round-trips without padding', () => {
    expect(toGb(10 * GB)).toBe('10');
    expect(toGb(2.5 * GB)).toBe('2.5');
    expect(fromGb(' 2.5 ')).toBe(2.5 * GB);
    expect(fromGb('2,5')).toBe(2.5 * GB);
    expect(fromGb('0')).toBe(0);
  });
  it('refuses what is not an amount', () => {
    for (const text of ['', '  ', '-1', 'ten', 'Infinity']) expect(fromGb(text)).toBeNull();
  });
});

describe('diskState', () => {
  it.each([
    [disk(), true, 'ok', 'OK'],
    [disk({ low: true }), true, 'held', 'Low'],
    [disk({ low: true, holding: 2 }), true, 'held', 'Low · 2 on hold'],
    [disk({ holding: 1 }), true, 'held', 'Not enough room · 1 on hold'],
    [disk({ min_free: 0 }), true, 'off', 'Not protected'],
    [disk(), false, 'off', 'Not protected'],
    [disk({ readable: false }), true, 'unknown', "Can't be read"],
  ] as const)('%#', (d, enabled, tone, label) => {
    expect(diskState(d, enabled)).toEqual({ tone, label });
  });
});

describe('diskHoldToast', () => {
  const event = (over: Partial<DiskHoldEvent> = {}): DiskHoldEvent =>
    ({ disk: '/mnt/a', held: true, low: true, count: 3, free: 9 * GB, min_free: 10 * GB, ...over });
  it('says which disk and why', () => {
    expect(diskHoldToast(event())).toMatchObject({ type: 'warning', title: 'Low disk space', message: expect.stringContaining('/mnt/a: 9.00 GB free, keeping 10.00 GB') });
    expect(diskHoldToast(event({ low: false }))).toMatchObject({ title: 'Not enough room on a disk', message: expect.stringContaining('3 downloads wait') });
    expect(diskHoldToast(event({ low: false, count: 1 })).message).toContain('1 download waits');
    expect(diskHoldToast(event({ held: false }))).toMatchObject({ type: 'success', title: 'Disk has room again' });
  });
});

describe('diskForecast', () => {
  it('takes the whole queue off the free space', () => {
    const f = diskForecast(disk({ total: 1000 * GB, free: 400 * GB, queue_bytes: 100 * GB, queue_unsized: 2 }));
    expect(f).toMatchObject({ after: 300 * GB, usedPct: 60, queuePct: 10, unsized: 2, tone: 'ok' });
  });

  it('is tight when it eats into the minimum, full when it does not fit', () => {
    expect(diskForecast(disk({ total: 100 * GB, free: 20 * GB, queue_bytes: 15 * GB })).tone).toBe('tight');
    const full = diskForecast(disk({ total: 100 * GB, free: 20 * GB, queue_bytes: 50 * GB }));
    expect(full).toMatchObject({ after: -30 * GB, tone: 'full', queuePct: 20 });   // the bar stops at the end
  });

  it('survives a disk with no figures', () => {
    expect(diskForecast(disk({ total: null, free: null }))).toMatchObject({ usedPct: 0, queuePct: 0 });
  });
});
