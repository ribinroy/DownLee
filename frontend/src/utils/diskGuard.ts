import type { DiskHoldEvent, GuardedDisk } from '../api/diskGuard';
import type { ToastData } from '../components/Toast';
import { formatBytes } from './format';

const GB = 1024 ** 3;

/** Bytes as the GB figure an input shows: at most two decimals, no padding. */
export const toGb = (bytes: number) => String(Math.round((bytes / GB) * 100) / 100);

/** What was typed, in bytes; null when it isn't a usable amount. */
export function fromGb(text: string): number | null {
  const value = Number(text.trim().replace(',', '.'));
  return text.trim() === '' || !Number.isFinite(value) || value < 0 ? null : Math.round(value * GB);
}

export type DiskTone = 'ok' | 'held' | 'off' | 'unknown';

/** A disk's state in a few words, and the colour it gets. */
export function diskState(disk: GuardedDisk, enabled: boolean): { tone: DiskTone; label: string } {
  if (!disk.readable) return { tone: 'unknown', label: "Can't be read" };
  if (!enabled || disk.min_free === 0) return { tone: 'off', label: 'Not protected' };
  const held = `${disk.holding} on hold`;
  if (disk.low) return { tone: 'held', label: disk.holding ? `Low · ${held}` : 'Low' };
  if (disk.holding) return { tone: 'held', label: `Not enough room · ${held}` };
  return { tone: 'ok', label: 'OK' };
}

/** The one notification for a disk going into or out of hold. */
export function diskHoldToast(event: DiskHoldEvent): Omit<ToastData, 'id'> {
  const free = `${formatBytes(event.free)} free`;
  if (!event.held) {
    return { type: 'success', title: 'Disk has room again', message: `${event.disk}: ${free}. Its downloads carry on.`, duration: 6000 };
  }
  return event.low
    ? {
      type: 'warning', title: 'Low disk space', duration: 8000,
      message: `${event.disk}: ${free}, keeping ${formatBytes(event.min_free)}. Its downloads wait.`,
    }
    : {
      type: 'warning', title: 'Not enough room on a disk', duration: 8000,
      message: `${event.disk}: ${free}. ${event.count} download${event.count === 1 ? ' waits' : 's wait'}.`,
    };
}

export interface DiskForecast {
  total: number;
  free: number;
  /** Free space once everything queued is done; negative = it doesn't fit. */
  after: number;
  unsized: number;
  usedPct: number;
  queuePct: number;
  /** `tight`: fits, but eats into the minimum kept free. */
  tone: 'ok' | 'tight' | 'full';
}

/** What the queue does to a disk (the header's "to download" panel). */
export function diskForecast(disk: GuardedDisk): DiskForecast {
  const total = disk.total ?? 0;
  const free = disk.free ?? 0;
  const after = free - disk.queue_bytes;
  const pct = (bytes: number) => (total > 0 ? Math.min(100, Math.max(0, (bytes / total) * 100)) : 0);
  const usedPct = pct(total - free);
  return {
    total, free, after, unsized: disk.queue_unsized, usedPct,
    queuePct: Math.min(100 - usedPct, pct(disk.queue_bytes)),
    tone: after < 0 ? 'full' : after < disk.min_free ? 'tight' : 'ok',
  };
}
