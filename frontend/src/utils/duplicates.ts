import type { DuplicateCopy, DuplicateGroup, DuplicateScan } from '../api/duplicates';

// Which copies are ticked for deletion. These rules only shape the selection;
// the server checks everything again before a file goes.

export type KeepRule = { keep: 'oldest' } | { keep: 'newest' } | { keep: 'folder'; path: string };

const time = (c: DuplicateCopy) => (c.modified ? Date.parse(c.modified) : 0);

const isInside = (path: string, folder: string) =>
  path.startsWith(folder.endsWith('/') ? folder : `${folder}/`);

/** What a rule ticks: every deletable copy but the one(s) to keep. A group
 *  the rule has nothing to keep in is left alone. */
export function preselect(groups: DuplicateGroup[], rule: KeepRule): Set<string> {
  const out = new Set<string>();
  for (const group of groups) {
    let keep: DuplicateCopy[];
    if (rule.keep === 'folder') {
      keep = group.copies.filter(c => isInside(c.path, rule.path));
    } else {
      const sign = rule.keep === 'oldest' ? 1 : -1;
      keep = [...group.copies].sort((a, b) => sign * (time(a) - time(b))).slice(0, 1);
    }
    if (!keep.length) continue;
    for (const copy of group.copies) {
      if (copy.deletable && !keep.includes(copy)) out.add(copy.path);
    }
  }
  return out;
}

/** The one copy left unticked can't be ticked: something has to stay. */
export const isLastKept = (group: DuplicateGroup, copy: DuplicateCopy, selected: ReadonlySet<string>) =>
  !selected.has(copy.path) && group.copies.every(c => c === copy || selected.has(c.path));

export function toggleCopy(group: DuplicateGroup, copy: DuplicateCopy, selected: ReadonlySet<string>): Set<string> {
  const next = new Set(selected);
  if (next.delete(copy.path)) return next;
  if (copy.deletable && !isLastKept(group, copy, selected)) next.add(copy.path);
  return next;
}

/** The ticked copies among the groups on screen - never one that isn't shown. */
export function selectionOf(groups: DuplicateGroup[], selected: ReadonlySet<string>) {
  const paths: string[] = [];
  let bytes = 0;
  let inGroups = 0;
  for (const group of groups) {
    const picked = group.copies.filter(c => selected.has(c.path));
    if (!picked.length) continue;
    inGroups += 1;
    bytes += picked.length * group.size;
    paths.push(...picked.map(c => c.path));
  }
  return { paths, bytes, groups: inGroups };
}

export const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString('en-US')} ${n === 1 ? one : many}`;

/** 0-100, or null while the total isn't known yet. */
export function scanPercent(scan: DuplicateScan): number | null {
  if (scan.phase === 'comparing' && scan.total_files) return (scan.done_files / scan.total_files) * 100;
  if (scan.phase === 'hashing' && scan.total_bytes) return Math.min(100, (scan.done_bytes / scan.total_bytes) * 100);
  return null;
}

/** "3 unreadable, 1 still downloading" - what the scan left out, or ''. */
export function skippedText({ skipped }: DuplicateScan): string {
  return [
    skipped.unreadable && `${skipped.unreadable} unreadable`,
    skipped.busy && `${skipped.busy} still downloading`,
    skipped.recent && `${skipped.recent} changed in the last minutes`,
    skipped.changed && `${skipped.changed} changed during the scan`,
  ].filter(Boolean).join(', ');
}
