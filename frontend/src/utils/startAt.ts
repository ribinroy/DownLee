/** "Download later": the choices offered, and how a start time is written.
 *  Times are the browser's own; the server is sent UTC. */

export type StartKind = 'now' | 'hour' | 'night' | 'custom';

export interface StartChoice {
  kind: StartKind;
  /** What the date-time field holds (local, `YYYY-MM-DDTHH:MM`). */
  custom: string;
}

export const START_NOW: StartChoice = { kind: 'now', custom: '' };

const MINUTE = 60_000;
const DAY = 24 * 60 * MINUTE;
const pad = (n: number) => String(n).padStart(2, '0');
const clock = (d: Date) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
const nextNight = (now: Date) => {
  const night = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 2);
  if (night <= now) night.setDate(night.getDate() + 1);
  return night;
};

export const START_LABEL: Record<StartKind, string> = {
  now: 'Now', hour: 'In 1 hour', night: 'Tonight 02:00', custom: 'Other…',
};

export const toLocalInput = (d: Date) =>
  `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${clock(d)}`;

/** What the date-time field starts on: the next full hour. */
export function defaultCustom(now = new Date()): string {
  const d = new Date(now.getTime() + 60 * MINUTE);
  d.setMinutes(0, 0, 0);
  return toLocalInput(d);
}

/** The moment a choice means, or null for "now" (and for an empty field). */
export function startTime(choice: StartChoice, now = new Date()): Date | null {
  if (choice.kind === 'hour') return new Date(now.getTime() + 60 * MINUTE);
  if (choice.kind === 'night') return nextNight(now);
  if (choice.kind === 'custom') {
    const d = new Date(choice.custom);
    return Number.isNaN(d.getTime()) ? null : d;
  }
  return null;
}

/** Why a choice can't be used, or null. The server checks again. */
export function startProblem(choice: StartChoice, now = new Date()): string | null {
  if (choice.kind !== 'custom') return null;
  const d = startTime(choice, now);
  if (!d) return 'Pick a date and time';
  // The field has no seconds: the current minute still counts as now
  if (d.getTime() <= now.getTime() - MINUTE) return 'That time has already passed';
  if (d.getTime() > now.getTime() + 365 * DAY) return 'At most a year ahead';
  return null;
}

/** "02:00" today or tonight, "Tue 14:00" this week, "3 Jan 14:00" beyond. No
 *  "tomorrow": the text has to stay true on a page left open past midnight. */
export function formatStartAt(iso: string, now = new Date()): string {
  const d = new Date(iso);
  const dayStart = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((dayStart(d) - dayStart(now)) / DAY);
  if (days <= 0 || (days === 1 && d.getHours() < 6 && now.getHours() >= 6)) return clock(d);
  if (days < 7) return `${d.toLocaleDateString('en-GB', { weekday: 'short' })} ${clock(d)}`;
  const year = d.getFullYear() === now.getFullYear() ? '' : ` ${d.getFullYear()}`;
  return `${d.getDate()} ${d.toLocaleDateString('en-GB', { month: 'short' })}${year} ${clock(d)}`;
}

/** The whole date, for tooltips and hints: "Mon 28 Dec 2026, 02:00". */
export function fullStartAt(at: string | Date): string {
  const d = new Date(at);
  const part = (o: Intl.DateTimeFormatOptions) => d.toLocaleDateString('en-GB', o);
  return `${part({ weekday: 'short' })} ${d.getDate()} ${part({ month: 'short' })} ${d.getFullYear()}, ${clock(d)}`;
}
