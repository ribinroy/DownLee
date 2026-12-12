import type { OrganizePlan } from '../api';

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** What "also the files already there" would do, in one sentence or two -
 *  the confirm dialog's message before anything is moved. */
export function organizeSummary(plan: OrganizePlan): string {
  const parts: string[] = [];
  if (plan.moved.length) parts.push(`${plural(plan.moved.length, 'movie', 'movies')} will be moved into a folder of its own`);
  if (plan.themes.length) parts.push(`${plural(plan.themes.length, 'folder', 'folders')} will get a theme song`);
  let text = parts.length ? `${parts.join(', and ')}.` : 'Nothing to organise right now.';
  if (plan.skipped.length) {
    const reasons = [...new Set(plan.skipped.map(s => s.reason))];
    text += ` ${plural(plan.skipped.length, 'file is', 'files are')} left alone (${reasons.join(', ')}).`;
  }
  return `${text} From now on this also runs whenever a download into this folder starts or ends.`;
}
