import type { SpeedLimits, SpeedRule } from '../api/speedLimits';

const MB = 1024 * 1024;
const REFETCH_MS = 30_000;

// Monday first, matching the backend (Monday = 0)
export const WEEKDAYS = [
  { value: 0, short: 'M', abbr: 'Mon', label: 'Monday' },
  { value: 1, short: 'T', abbr: 'Tue', label: 'Tuesday' },
  { value: 2, short: 'W', abbr: 'Wed', label: 'Wednesday' },
  { value: 3, short: 'T', abbr: 'Thu', label: 'Thursday' },
  { value: 4, short: 'F', abbr: 'Fri', label: 'Friday' },
  { value: 5, short: 'S', abbr: 'Sat', label: 'Saturday' },
  { value: 6, short: 'S', abbr: 'Sun', label: 'Sunday' },
];

/** Bytes/s as the number typed into an MB/s field. */
export function toMBps(limit: number): string {
  return String(Number((limit / MB).toFixed(2)));
}

export function formatLimit(limit: number | null): string {
  return limit === null ? 'Unlimited' : `${toMBps(limit)} MB/s`;
}

/** What was typed into an MB/s field, as bytes/s - or why it can't be used. */
export function parseMBps(text: string, min: number, max: number): { limit: number } | { error: string } {
  const value = Number(text.trim().replace(',', '.'));
  if (!text.trim() || !Number.isFinite(value)) return { error: 'Enter a number' };
  const limit = Math.round(value * MB);
  // 0.05 MB/s is a little over the server's 50 KB/s floor, so it passes
  if (limit < min) return { error: 'At least 0.05 MB/s' };
  if (limit > max) return { error: `At most ${toMBps(max)} MB/s` };
  return { limit };
}

/** 'Every day', 'Mon-Fri', 'Sat, Sun' ... */
export function describeDays(days: readonly number[]): string {
  if (days.length === 7) return 'Every day';
  const sorted = [...days].sort((a, b) => a - b);
  const name = (d: number) => WEEKDAYS[d].abbr;
  const run = sorted.length > 2 && sorted[sorted.length - 1] - sorted[0] === sorted.length - 1;
  return run ? `${name(sorted[0])}-${name(sorted[sorted.length - 1])}` : sorted.map(name).join(', ');
}

/** '22:00-06:00 (next day)', 'All day' ... */
export function describeWindow({ start, end }: Pick<SpeedRule, 'start' | 'end'>): string {
  if (start === end) return start === '00:00' ? 'All day' : `24 hours from ${start}`;
  return `${start}-${end}${end < start ? ' (next day)' : ''}`;
}

/** Why the limit in force is what it is. */
export function describeReason(data: SpeedLimits): string {
  const index = data.rules.findIndex(r => r.id === data.current.rule_id);
  if (index >= 0) {
    const rule = data.rules[index];
    return `Rule ${index + 1}: ${describeWindow(rule)}, ${describeDays(rule.days)}`;
  }
  if (data.rules.some(r => r.enabled)) return 'The overall limit - no rule covers this moment';
  return data.limit === null ? 'No limit is set' : 'The overall limit';
}

/** The server's wall clock out of its ISO timestamp, whatever this browser's
 *  own timezone is. */
export const serverTime = (iso: string) => iso.slice(11, 16);

/** 'today at 18:00', 'tomorrow at 08:00', 'Monday at 08:00' - server time. */
export function describeWhen(at: string, now: string): string {
  const day = (iso: string) => Date.parse(`${iso.slice(0, 10)}T00:00:00Z`);
  const days = Math.round((day(at) - day(now)) / 86_400_000);
  const weekday = WEEKDAYS[(new Date(day(at)).getUTCDay() + 6) % 7].label;
  const name = days === 0 ? 'today' : days === 1 ? 'tomorrow' : days < 7 ? weekday : `next ${weekday}`;
  return `${name} at ${serverTime(at)}`;
}

/** How long until the state is worth fetching again. */
export function refetchDelay(data: Pick<SpeedLimits, 'now' | 'next'> | undefined): number {
  if (!data?.next) return REFETCH_MS;
  const due = Date.parse(data.next.at) - Date.parse(data.now) + 1000;
  return Math.min(Math.max(due, 1000), REFETCH_MS);
}

/** Move one rule up (-1) or down (1) the order of precedence. */
export function moveRule(rules: readonly SpeedRule[], index: number, by: -1 | 1): SpeedRule[] {
  const next = [...rules];
  const target = index + by;
  if (target < 0 || target >= next.length) return next;
  [next[index], next[target]] = [next[target], next[index]];
  return next;
}
