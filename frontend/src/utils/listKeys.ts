// Keyboard shortcuts of the downloads list: which key means what, when the
// page has to leave a key alone, and where the highlight goes. No React here.

/** What a key does to the highlighted row - each one a button of that row. */
export type RowAction = 'play' | 'rename' | 'retry' | 'stop' | 'folder' | 'delete';
export type ListKey = RowAction | 'down' | 'up' | 'search' | 'help' | 'leave';

/** The list `?` shows, in the order it shows it. */
export const SHORTCUTS: { keys: string[]; label: string }[] = [
  { keys: ['↓', 'J'], label: 'Next download' },
  { keys: ['↑', 'K'], label: 'Previous download' },
  { keys: ['Enter'], label: 'Play, or show in Files' },
  { keys: ['O'], label: 'Open its folder' },
  { keys: ['F2'], label: 'Rename' },
  { keys: ['R'], label: 'Retry or resume' },
  { keys: ['S'], label: 'Stop, pause or leave the queue' },
  { keys: ['Delete'], label: 'Delete (asks first)' },
  { keys: ['/'], label: 'Search' },
  { keys: ['Esc'], label: 'Leave the search box or the list' },
  { keys: ['?'], label: 'This list' },
];

const KEYS: Record<string, ListKey> = {
  ArrowDown: 'down', j: 'down', ArrowUp: 'up', k: 'up',
  Enter: 'play', F2: 'rename', r: 'retry', s: 'stop', o: 'folder', Delete: 'delete',
  Escape: 'leave',
};

/** A letter by what it types; on a layout that types no Latin letters
 *  (Cyrillic, Greek, ...) by where it sits on the keyboard. */
function letterOf(e: KeyboardEvent): string {
  if (e.key.length !== 1) return e.key;
  const foreign = /\p{L}/u.test(e.key) && !/\p{Script=Latin}/u.test(e.key);
  const at = foreign ? /^Key([A-Z])$/.exec(e.code) : null;
  return (at ? at[1] : e.key).toLowerCase();
}

/** The shortcut a key press stands for, or null when it isn't one. */
export function listKey(e: KeyboardEvent): ListKey | null {
  // 229: a press the input method is still working on, where isComposing lags
  if (!e.key || e.isComposing || e.keyCode === 229) return null;
  const altGr = e.getModifierState('AltGraph');
  const held = e.ctrlKey || e.metaKey || e.altKey;
  // Told by the character: on most layouts these need Shift, on some AltGr
  // (which Windows reports as Ctrl+Alt)
  if (e.key === '/' || e.key === '?') {
    if (held && !altGr) return null;
    return e.key === '/' ? 'search' : 'help';
  }
  if (held || altGr || e.shiftKey) return null;
  return KEYS[letterOf(e)] ?? null;
}

/** A field that takes keys itself. */
export function isTyping(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  if (!el || !el.tagName) return false;
  return el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' || !!el.isContentEditable;
}

/** Enter belongs to it: a focused button is pressed, a link followed. */
export function takesEnter(target: EventTarget | null): boolean {
  return target instanceof Element && !!target.closest('button, a[href], summary, [role="button"]');
}

/** A menu without a role that should hold the shortcuts back carries this. */
export const BLOCKS_KEYS = 'data-blocks-keys';
const OVERLAY = `[role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"], [${BLOCKS_KEYS}]`;

/** Something is open over the list - whoever opened it: a dialog, the player,
 *  a menu, the queue. Read from the page, so nobody has to report it. */
export const overlayOpen = () => !!document.querySelector(OVERLAY);

/** The row to go to when `id` is no longer listed: the one that followed it,
 *  else the one before. */
export function neighbour(before: number[], after: number[], id: number): number | null {
  const at = before.indexOf(id);
  const listed = new Set(after);
  return before.slice(at + 1).find(i => listed.has(i))
    ?? before.slice(0, Math.max(at, 0)).reverse().find(i => listed.has(i))
    ?? after[0] ?? null;
}

/** How far to scroll so a row lies between `top` and `bottom`. One taller than
 *  that shows its start. */
export function scrollDelta(row: { top: number; bottom: number }, top: number, bottom: number): number {
  if (row.top < top) return row.top - top;
  if (row.bottom > bottom) return Math.min(row.bottom - bottom, row.top - top);
  return 0;
}
