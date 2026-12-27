import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { FILE_CLIPBOARD_KEY as KEY, clearFileClipboardIf, getFileClipboard, setFileClipboard, useFileClipboard } from './fileClipboard';

/** What another tab's write looks like from here. */
function otherTab(value: string | null, key: string | null = KEY) {
  if (value === null) localStorage.removeItem(KEY); else localStorage.setItem(KEY, value);
  window.dispatchEvent(new StorageEvent('storage', { key, newValue: value }));
}
const CLIP = { paths: ['/a/Movies'], move: false };

beforeEach(() => setFileClipboard(null));

describe('fileClipboard', () => {
  it('stores what was copied, for the other tabs and a reload, and removes it when cleared', async () => {
    setFileClipboard(CLIP);
    expect(JSON.parse(localStorage.getItem(KEY)!)).toEqual(CLIP);
    vi.resetModules();
    expect((await import('./fileClipboard')).getFileClipboard()).toEqual(CLIP);
    setFileClipboard(null);
    expect(localStorage.getItem(KEY)).toBeNull();
  });

  it('follows a copy and a clear made in another tab', () => {
    const { result } = renderHook(() => useFileClipboard());
    act(() => otherTab(JSON.stringify({ paths: ['/b'], move: true })));
    expect(result.current).toEqual({ paths: ['/b'], move: true });
    act(() => otherTab(null));
    expect(result.current).toBeNull();
    act(() => setFileClipboard(CLIP));
    act(() => otherTab(null, null)); // localStorage.clear()
    expect(result.current).toBeNull();
  });

  it('ignores other keys, and anything that is not a clipboard', () => {
    setFileClipboard(CLIP);
    window.dispatchEvent(new StorageEvent('storage', { key: 'auth_token', newValue: 'x' }));
    expect(getFileClipboard()).toBe(CLIP);
    for (const bad of ['{not json', '"text"', '{"paths":[]}', '{"paths":[1]}', '{"move":true}']) {
      otherTab(bad);
      expect(getFileClipboard()).toBeNull();
    }
  });

  it('a finished move clears only what it moved', () => {
    const moved = { paths: ['/a'], move: true };
    setFileClipboard(moved);
    otherTab(JSON.stringify(CLIP));
    clearFileClipboardIf(moved);
    expect(getFileClipboard()).toEqual(CLIP);
    clearFileClipboardIf(getFileClipboard()!);
    expect(getFileClipboard()).toBeNull();
  });

  it('still works in this tab when it cannot be stored, leaving no older one behind', () => {
    setFileClipboard({ paths: ['/old'], move: false });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('quota'); });
    setFileClipboard(CLIP);
    expect(getFileClipboard()).toBe(CLIP);
    expect(localStorage.getItem(KEY)).toBeNull();
  });
});
