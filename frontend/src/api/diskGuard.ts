import { authFetch } from './index';

// Low-disk protection (backend/disk_guard.py): the minimum free space kept on
// every disk downloads are written to. All sizes are bytes.

export interface GuardedDisk {
  /** Mount point; what an override is keyed by. */
  path: string;
  /** False when it isn't mounted or doesn't answer - it is not protected then. */
  readable: boolean;
  total: number | null;
  free: number | null;
  /** What downloads here: source names, watched folders, torrent clients. */
  sources: string[];
  /** This disk's own minimum, or null when it follows the default. */
  override: number | null;
  /** The minimum in force; 0 = not protected. */
  min_free: number;
  /** Once low, downloads start again at this much free space. */
  resume_at: number | null;
  low: boolean;
  running: number;
  /** Bytes the running downloads still have to write here. */
  to_come: number;
  /** Waiting downloads held back for this disk's sake. */
  holding: number;
  /** Known bytes the whole queue, running and waiting, still brings here. */
  queue_bytes: number;
  /** Queued downloads whose size isn't known yet, so not in `queue_bytes`. */
  queue_unsized: number;
}

export interface DiskGuardState {
  enabled: boolean;
  min_free: number;
  default_min_free: number;
  disks: GuardedDisk[];
}

export interface DiskGuardChanges {
  enabled?: boolean;
  min_free?: number;
  /** null drops a disk's own minimum. */
  disks?: Record<string, number | null>;
}

/** The `disk:hold` socket event: a disk went into or out of hold. */
export interface DiskHoldEvent {
  disk: string;
  held: boolean;
  low: boolean;
  count: number;
  free: number;
  min_free: number;
}

async function call(includeHidden: boolean, init: RequestInit = {}): Promise<DiskGuardState> {
  const res = await authFetch(`/api/settings/disk-guard${includeHidden ? '?include_hidden=1' : ''}`, init);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error((data as { error?: string }).error || `Request failed (${res.status})`);
  return data as DiskGuardState;
}

export const fetchDiskGuard = (includeHidden: boolean) => call(includeHidden);

export const saveDiskGuard = (changes: DiskGuardChanges, includeHidden: boolean) =>
  call(includeHidden, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(changes),
  });
