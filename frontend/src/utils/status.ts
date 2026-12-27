import type { StatusGroup, StatusItem, StatusState, SystemStatus } from '../api/status';

export const STATE_LABEL: Record<StatusState, string> = {
  ok: 'Working', problem: 'Problem', not_set_up: 'Not set up', off: 'Switched off', unknown: 'Unknown',
};

const GROUPS: { id: StatusGroup; label: string }[] = [
  { id: 'connections', label: 'Connections' },
  { id: 'system', label: 'On this server' },
  { id: 'workers', label: 'Background workers' },
];

export function statusPollDelay(status: SystemStatus | undefined): number {
  return status?.items.some(i => i.checking) ? 1000 : 30_000;
}

/** Problems first, in a section of their own; the rest by group, what isn't
 *  in use at the end of each. Empty sections are left out. */
export function statusSections(items: StatusItem[]): { id: string; label: string; items: StatusItem[] }[] {
  const idle = (i: StatusItem) => (i.state === 'not_set_up' || i.state === 'off' ? 1 : 0);
  return [
    { id: 'problems', label: 'Needs attention', items: items.filter(i => i.state === 'problem') },
    ...GROUPS.map(g => ({
      ...g,
      items: items.filter(i => i.group === g.id && i.state !== 'problem').sort((a, b) => idle(a) - idle(b)),
    })),
  ].filter(s => s.items.length > 0);
}

export interface StatusHeadline {
  tone: 'ok' | 'problem' | 'unknown';
  title: string;
}

/** The one line that answers the page's question. */
export function statusHeadline(items: StatusItem[]): StatusHeadline {
  const problems = items.filter(i => i.state === 'problem').length;
  if (problems) return { tone: 'problem', title: problems === 1 ? '1 problem' : `${problems} problems` };
  if (items.some(i => i.checking && i.state === 'unknown')) return { tone: 'unknown', title: 'Checking…' };
  const unknown = items.filter(i => i.state === 'unknown').length;
  // Not "everything works" while something couldn't be told
  if (unknown) return { tone: 'ok', title: `No problems found, ${unknown} not known yet` };
  return { tone: 'ok', title: 'Everything works' };
}

/** "5 min ago", both by the server's clock. */
export function timeAgo(at: number, now: number): string {
  const seconds = Math.max(0, now - at);
  if (seconds < 45) return 'just now';
  if (seconds < 3570) return `${Math.max(1, Math.round(seconds / 60))} min ago`;
  if (seconds < 86_400) return `${Math.round(seconds / 3600)} h ago`;
  const days = Math.round(seconds / 86_400);
  return days === 1 ? 'yesterday' : `${days} days ago`;
}
