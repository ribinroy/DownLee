import { authFetch } from './index';

/** A time window on some weekdays with a limit of its own. */
export interface SpeedRule {
  id: string;
  enabled: boolean;
  /** 'HH:MM', server local time. An end at or before the start is the next day. */
  start: string;
  end: string;
  /** Monday = 0; the day the window starts on. */
  days: number[];
  /** Bytes per second; null = full speed. */
  limit: number | null;
}

export interface SpeedLimits {
  /** The overall limit in bytes per second; null = unlimited. */
  limit: number | null;
  /** In order of precedence: the first enabled one covering now wins. */
  rules: SpeedRule[];
  min_limit: number;
  max_limit: number;
  /** The server's clock, ISO with its UTC offset, and its timezone's name. */
  now: string;
  tz: string | null;
  /** In force now; rule_id null = the overall limit. */
  current: { limit: number | null; rule_id: string | null };
  /** When the limit in force next changes, and to what; null = never. */
  next: { at: string; limit: number | null; rule_id: string | null } | null;
}

export type SpeedLimitsUpdate = Partial<Pick<SpeedLimits, 'limit' | 'rules'>>;

async function parse(response: Response, fallback: string): Promise<SpeedLimits> {
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.error || fallback);
  return body;
}

export async function fetchSpeedLimits(): Promise<SpeedLimits> {
  return parse(await authFetch('/api/settings/speed-limits'), 'Failed to load the speed limits');
}

/** `rules` replaces the whole list; whatever is left out stays as it is. */
export async function saveSpeedLimits(update: SpeedLimitsUpdate): Promise<SpeedLimits> {
  return parse(await authFetch('/api/settings/speed-limits', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(update),
  }), 'Failed to save the speed limits');
}
