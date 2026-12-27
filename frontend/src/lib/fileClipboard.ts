import { useSyncExternalStore } from 'react';

// The file explorer's clipboard, shared by every tab of this browser: copy in
// one, paste in another. Kept in localStorage, whose 'storage' event tells the
// other tabs. Only paths are stored - the server does the copying.

export interface FileClipboard { paths: string[]; move: boolean }

export const FILE_CLIPBOARD_KEY = 'downlee:file-clipboard';

function read(): FileClipboard | null {
  try {
    const v = JSON.parse(localStorage.getItem(FILE_CLIPBOARD_KEY) ?? 'null');
    if (!v || !Array.isArray(v.paths) || !v.paths.length) return null;
    if (!v.paths.every((p: unknown) => typeof p === 'string')) return null;
    return { paths: v.paths, move: v.move === true };
  } catch {
    return null;
  }
}

let current = read();
const listeners = new Set<() => void>();

function publish(next: FileClipboard | null) {
  current = next;
  listeners.forEach(l => l());
}

// Fires only for changes made by other tabs. A null key is localStorage.clear().
window.addEventListener('storage', e => {
  if (e.key === FILE_CLIPBOARD_KEY || e.key === null) publish(read());
});

export const getFileClipboard = () => current;

export function setFileClipboard(next: FileClipboard | null) {
  try {
    // Removed first: if the new one doesn't fit, no tab keeps offering the old.
    localStorage.removeItem(FILE_CLIPBOARD_KEY);
    if (next) localStorage.setItem(FILE_CLIPBOARD_KEY, JSON.stringify(next));
  } catch { /* storage full or blocked: it still works within this tab */ }
  publish(next);
}

/** Clear it once `used` has been moved - unless something else was copied
 *  meanwhile, here or in another tab. */
export function clearFileClipboardIf(used: FileClipboard) {
  if (current === used) setFileClipboard(null);
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export const useFileClipboard = () => useSyncExternalStore(subscribe, getFileClipboard);
