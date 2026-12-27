import { authFetch } from './index';

// Jellyfin / Plex refresh. See backend/media_servers.py. The stored key never
// comes back: has_token says whether there is one.

export type MediaServerKind = 'jellyfin' | 'plex';

export interface PathMapping {
  /** A folder as DownLee sees it. */
  from: string;
  /** The same folder as the media server sees it. */
  to: string;
}

export interface MediaServerOutcome {
  at: string;
  status: 'ok' | 'skipped' | 'retrying' | 'error';
  message: string;
  scope: 'paths' | 'full' | null;
}

export interface MediaServer {
  kind: MediaServerKind;
  configured: boolean;
  url: string;
  has_token: boolean;
  enabled: boolean;
  /** Scan everything when a download is outside the server's libraries. */
  full_scan_fallback: boolean;
  path_mappings: PathMapping[];
  last: MediaServerOutcome | null;
  /** Changes waiting for the next refresh. */
  pending: number;
}

export interface MediaServerChanges {
  url?: string;
  /** Left out: keep the stored one. */
  token?: string;
  enabled?: boolean;
  full_scan_fallback?: boolean;
  path_mappings?: PathMapping[];
}

export type MediaServerTest =
  | { success: true; name: string | null; version: string | null; libraries: { name: string; paths: string[] }[] }
  | { success: false; error: string };

const BASE = '/api/settings/media-servers';

async function call<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const res = await authFetch(path, {
    method,
    ...(body === undefined ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error((data as { error?: string }).error || `Request failed (${res.status})`);
  return data as T;
}

export const fetchMediaServers = () => call<{ servers: MediaServer[] }>(BASE).then(r => r.servers);

export const saveMediaServer = (kind: MediaServerKind, changes: MediaServerChanges) =>
  call<MediaServer>(`${BASE}/${kind}`, 'PUT', changes);

export const deleteMediaServer = (kind: MediaServerKind) => call<MediaServer>(`${BASE}/${kind}`, 'DELETE');

export const testMediaServer = (kind: MediaServerKind, form: { url: string; token?: string }) =>
  call<MediaServerTest>(`${BASE}/${kind}/test`, 'POST', form);

export const refreshMediaServer = (kind: MediaServerKind) =>
  call<MediaServer>(`${BASE}/${kind}/refresh`, 'POST');
