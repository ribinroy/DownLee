import { authFetch } from './index';
import type { FileOpResult } from './files';

// Duplicate finder transport (backend/duplicates.py). The scan and its
// results live on the server, so any page or device sees the same ones.

export type DuplicatePhase = 'walking' | 'comparing' | 'hashing' | 'done' | 'cancelled' | 'failed';

export interface DuplicateScan {
  id: string;
  phase: DuplicatePhase;
  running: boolean;
  folders: string[];
  min_size: number;
  current: string | null;
  seen_files: number;
  seen_dirs: number;
  /** Files read in this phase (comparing, hashing). */
  done_files: number;
  total_files: number;
  /** Bytes hashed in full, of all that need it. */
  done_bytes: number;
  total_bytes: number;
  speed: number | null;
  eta: number | null;
  /** Confirmed groups so far; null when the scan saw more than this view may. */
  found: number | null;
  skipped: { unreadable: number; changed: number; recent: number; busy: number };
  error: string | null;
  started_at: number;
  finished_at: number | null;
}

export interface DuplicateStatus {
  scan: DuplicateScan | null;
  /** DownLee's own destination folders - what a scan covers unless changed. */
  defaults: { path: string; sources: string[] }[];
  default_min_size: number;
  readonly: boolean;
}

export interface DuplicateCopy {
  path: string;
  name: string;
  folder: string;
  modified: string | null;
  /** Other names of the same file (hard links) the scan came across. */
  links: string[];
  link_count: number;
  /** False for a hard-linked file: deleting one name frees nothing. */
  deletable: boolean;
}

/** Files whose whole content was hashed and is the same. */
export interface DuplicateGroup {
  id: string;
  size: number;
  reclaimable: number;
  copies: DuplicateCopy[];
}

export interface DuplicateResults {
  scan_id: string;
  groups: DuplicateGroup[];
  total: number;
  files: number;
  reclaimable: number;
}

export interface DuplicateDeleteResponse {
  results: FileOpResult[];
  errors: FileOpResult[];
  bytes: number;
  /** 0 for a move to the trash. */
  freed: number;
}

async function call<T>(path: string, body?: unknown): Promise<T> {
  const res = await authFetch(`/api/duplicates${path}`, body === undefined ? {} : {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error((data as { error?: string }).error || `Request failed (${res.status})`);
  return data as T;
}

export const fetchDuplicateStatus = (includeHidden: boolean) =>
  call<DuplicateStatus>(`?include_hidden=${includeHidden}`);

export const startDuplicateScan = (folders: string[], minSize: number, includeHidden: boolean) =>
  call<{ id: string }>('/scan', { folders, min_size: minSize, include_hidden: includeHidden });

export const cancelDuplicateScan = () => call<{ cancelled: boolean }>('/cancel', {});

export const fetchDuplicateResults = (
  { includeHidden, search, offset, limit }: { includeHidden: boolean; search: string; offset: number; limit: number },
) => call<DuplicateResults>(
  `/results?${new URLSearchParams({ include_hidden: String(includeHidden), search, offset: String(offset), limit: String(limit) })}`);

export const deleteDuplicates = (
  { scanId, paths, permanent, includeHidden }: { scanId: string; paths: string[]; permanent: boolean; includeHidden: boolean },
) => call<DuplicateDeleteResponse>('/delete', { scan_id: scanId, paths, permanent, include_hidden: includeHidden });
