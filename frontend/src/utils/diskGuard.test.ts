import { describe, it, expect } from 'vitest';
import type { DiskHoldEvent, GuardedDisk } from '../api/diskGuard';
import { diskHoldToast, diskState, fromGb, toGb } from './diskGuard';

const GB = 1024 ** 3;
const disk = (over: Partial<GuardedDisk> = {}): GuardedDisk => ({
  path: '/mnt/a', readable: true, total: 100 * GB, free: 50 * GB, sources: [], override: null,
  min_free: 10 * GB, resume_at: 11 * GB, low: false, running: 0, to_come: 0, holding: 0, ...over,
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
