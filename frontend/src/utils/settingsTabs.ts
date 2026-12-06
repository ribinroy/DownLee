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
