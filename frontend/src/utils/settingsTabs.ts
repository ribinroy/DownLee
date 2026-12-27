/** The tab that manages which tabs are hidden. It is itself only ever shown
 *  while the secured view is unlocked (triple-click the header's Live pill). */
export const VISIBILITY_TAB = 'visibility';

/**
 * Whether a settings tab is in the sidebar.
 *  - unlocked: everything, the visibility tab included
 *  - locked: everything not in `hidden`, and never the visibility tab
 */
export function isSettingsTabVisible(id: string, hidden: readonly string[], unlocked: boolean): boolean {
  if (unlocked) return true;
  if (id === VISIBILITY_TAB) return false;
  return !hidden.includes(id);
}

/** Flip one tab in the hidden list, keeping the rest in their order. */
export function toggleHiddenTab(hidden: readonly string[], id: string): string[] {
  return hidden.includes(id) ? hidden.filter(t => t !== id) : [...hidden, id];
}

export interface SettingsGroup { id: string; label: string; tabs: readonly string[] }

/** The sidebar's headings, and the order of everything in it. A new tab goes in one of these. */
export const SETTINGS_GROUPS: readonly SettingsGroup[] = [
  { id: 'general', label: 'General', tabs: ['password', 'status', VISIBILITY_TAB] },
  { id: 'downloads', label: 'Downloads', tabs: ['sources', 'audio', 'renaming', 'cookies', 'speed'] },
  { id: 'library', label: 'Library', tabs: ['folders', 'media-servers', 'vr'] },
  { id: 'telegram', label: 'Telegram', tabs: ['telegram', 'queries', 'users'] },
  { id: 'server', label: 'Server', tabs: ['vps', 'network'] },
  { id: 'maintenance', label: 'Maintenance', tabs: ['jobs', 'storage'] },
];

/** The tabs to show under their headings; a heading with nothing under it is left out. */
export function groupTabs<T extends { id: string }>(tabs: readonly T[]): { id: string; label: string; tabs: T[] }[] {
  return SETTINGS_GROUPS
    .map(g => ({ id: g.id, label: g.label, tabs: g.tabs.flatMap(id => tabs.filter(t => t.id === id)) }))
    .filter(g => g.tabs.length > 0);
}
