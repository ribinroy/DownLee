import { authFetch } from './index';

// The Status page (backend/status.py): does everything DownLee needs work?
// Times are unix seconds by the server's clock; compare them with `now`.

export type StatusState = 'ok' | 'problem' | 'not_set_up' | 'off' | 'unknown';
export type StatusGroup = 'connections' | 'system' | 'workers';

export interface StatusItem {
  id: string;
  group: StatusGroup;
  label: string;
  state: StatusState;
  /** A plain sentence: how it is, or what is wrong. */
  message: string;
  detail: string | null;
  /** Kept after it recovers. */
  last_error: { at: number; message: string } | null;
  /** When it was last checked - for a worker, when it last ran. */
  checked_at: number | null;
  /** The settings tab that fixes it, where there is one. */
  tab: string | null;
  /** A check is running; what is shown is the outcome before it. */
  checking: boolean;
}

export interface SystemStatus {
  now: number;
  items: StatusItem[];
}

const TIMEOUT_MS = 20_000;

async function call(path: string, includeHidden: boolean, method: 'GET' | 'POST'): Promise<SystemStatus> {
  let res: Response;
  try {
    res = await authFetch(`${path}${includeHidden ? '?include_hidden=1' : ''}`, {
      method, signal: AbortSignal.timeout(TIMEOUT_MS),
    });
  } catch {
    throw new Error("DownLee doesn't answer. It may be restarting, or this device is offline.");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error((data as { error?: string }).error || `DownLee answered with an error (${res.status}).`);
  return data as SystemStatus;
}

export const fetchStatus = (includeHidden: boolean) => call('/api/status', includeHidden, 'GET');

/** Check everything again now, however fresh the last result is. */
export const checkStatus = (includeHidden: boolean) => call('/api/status/check', includeHidden, 'POST');
