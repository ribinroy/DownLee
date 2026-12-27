import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { screen, fireEvent, waitFor, act } from '@testing-library/react';
import { useLocation } from 'react-router-dom';
import * as api from '../api';
import { useLayoutContext, type LayoutContext } from '../components/Layout';
import { renderWithClient } from '../test/queryWrapper';
import { makeDownload, makeQueueState } from '../test/fixtures';
import { captureToasts } from '../test/toasts';
import { DownloadsPage } from './DownloadsPage';
import type { Download } from '../types';

// The page with its real rows and dialogs, driven by key presses alone.

vi.mock('../components/Layout', () => ({ useLayoutContext: vi.fn() }));
vi.mock('../api', () => ({
  checkVideoFile: vi.fn(), getVideoStreamUrl: vi.fn((id: number) => `/stream/${id}`),
  getThumbUrl: vi.fn((id: number, name: string) => `/thumbs/${id}/${name}`), ensureMediaToken: vi.fn(),
  fetchQueue: vi.fn(), startQueuedNow: vi.fn(), setStartAt: vi.fn(), fetchRenameInfo: vi.fn(), renameDownload: vi.fn(),
  fetchHiddenSettingsTabs: vi.fn(), upgradeYtdlp: vi.fn(),
}));
vi.mock('react-time-ago', () => ({ default: () => <time>ago</time> }));
vi.mock('../components/VideoPlayer', () => ({ VideoPlayer: ({ title }: { title: string }) => <button>playing {title}</button> }));

const LocationProbe = () => { const l = useLocation(); return <output data-testid="location">{l.pathname}{l.search}</output>; };

const row = (id: number, over: Partial<Download> = {}) =>
  makeDownload({ id, message_id: `m${id}`, file: `f${id}.mkv`, status: 'done', downloaded_from: 'youtube.com', ...over });

let ctx: LayoutContext;
const makeContext = (over: Partial<LayoutContext>): LayoutContext => ({
  downloads: [], totalResults: 0, loading: false, loadingMore: false, hasMore: false, error: null,
  search: '', setSearch: vi.fn(), debouncedSearch: '',
  sortBy: 'created_at', setSortBy: vi.fn(), sortOrder: 'desc', setSortOrder: vi.fn(),
  authors: [], selectedAuthor: '', setSelectedAuthor: vi.fn(), filter: 'all', setFilter: vi.fn(),
  loadMore: vi.fn(), onRetry: vi.fn(), onStop: vi.fn(), onPause: vi.fn(), onResume: vi.fn(), onDelete: vi.fn(),
  showSecured: false, refreshDownloads: vi.fn(), vpsReady: false, downloadsScroll: { current: 0 }, downloadsRow: { current: null },
  ...over,
});
const ui = () => <><DownloadsPage /><button>outside</button><LocationProbe /></>;
const renderPage = (downloads: Download[], over: Partial<LayoutContext> = {}) => {
  ctx = makeContext({ downloads, ...over });
  vi.mocked(useLayoutContext).mockImplementation(() => ctx);
  const utils = renderWithClient(ui(), { router: true });
  const update = (next: Partial<LayoutContext>) => { ctx = { ...ctx, ...next }; utils.rerender(ui()); };
  return { ...utils, update };
};

const key = (k: string, init: KeyboardEventInit = {}) =>
  fireEvent.keyDown(document.activeElement ?? document.body, { key: k, ...init });
const keys = (...ks: string[]) => ks.forEach(k => key(k));
const search = () => screen.getByPlaceholderText('Search...');
const highlighted = () => document.querySelector('[aria-current="true"]')?.getAttribute('data-download-id') ?? null;
const rowEl = (id: number) => document.querySelector<HTMLElement>(`[data-download-id="${id}"]`)!;

let toasts: ReturnType<typeof captureToasts>;
beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.fetchQueue).mockResolvedValue(makeQueueState());
  vi.mocked(api.fetchHiddenSettingsTabs).mockResolvedValue([]);
  vi.mocked(api.ensureMediaToken).mockResolvedValue('t');
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {});
  vi.spyOn(window, 'scrollBy').mockImplementation(() => {});
  toasts = captureToasts();
});
afterEach(() => toasts.stop());

describe('downloads list by keyboard - moving', () => {
  it('nothing is highlighted until a key is used; Down leaves the search box for the list', () => {
    renderPage([row(1), row(2)]);
    expect(search()).toHaveFocus();
    expect(highlighted()).toBeNull();
    key('ArrowDown');
    expect(highlighted()).toBe('1');
    expect(rowEl(1)).toHaveFocus();
    expect(rowEl(1)).toHaveAccessibleName('f1.mkv, done');
  });

  it('J/K and the arrows move and stop at the ends, held down too', () => {
    renderPage([row(1), row(2), row(3)]);
    keys('ArrowDown', 'j', 'ArrowDown');
    expect(highlighted()).toBe('3');
    key('j', { repeat: true });
    expect(highlighted()).toBe('3');
    key('k', { repeat: true });
    key('ArrowUp');
    key('ArrowUp');
    expect(highlighted()).toBe('1');
  });

  it('typing in the search box is only typing; Esc leaves it', () => {
    renderPage([row(1, { status: 'failed' })]);
    keys('j', 'r', '?', 'Delete');
    expect(highlighted()).toBeNull();
    expect(screen.queryByRole('dialog')).toBeNull();
    key('Escape', { isComposing: true });
    expect(search()).toHaveFocus();
    key('Escape');
    expect(document.body).toHaveFocus();
    key('r');   // no row yet
    expect(ctx.onRetry).not.toHaveBeenCalled();
  });

  it('/ goes to the search box, Esc back to the row it was pressed on', () => {
    renderPage([row(1), row(2)]);
    keys('ArrowDown', 'j', '/');
    expect(search()).toHaveFocus();
    expect(highlighted()).toBeNull();
    key('Escape');
    expect(highlighted()).toBe('2');
  });

  it('asks for the next page near the end', () => {
    renderPage(Array.from({ length: 8 }, (_, i) => row(i + 1)));
    keys('ArrowDown', 'j', 'j');
    expect(ctx.loadMore).not.toHaveBeenCalled();
    key('j');
    expect(ctx.loadMore).toHaveBeenCalled();
  });

  it('Esc and a mouse press put the highlight away', () => {
    renderPage([row(1), row(2)]);
    keys('ArrowDown', 'Escape');
    expect(highlighted()).toBeNull();
    key('j');
    expect(highlighted()).toBe('1');
    fireEvent.pointerDown(document.body);
    expect(highlighted()).toBeNull();
    act(() => rowEl(2).focus());   // a click on a row focuses it, no more
    expect(highlighted()).toBeNull();
  });

  it('Tab reaches one row, and focus elsewhere ends it', () => {
    renderPage([row(1), row(2)]);
    expect(document.querySelectorAll('[role="listitem"][tabindex="0"]')).toHaveLength(1);
    key('Tab');
    act(() => rowEl(1).focus());
    expect(highlighted()).toBe('1');
    act(() => screen.getByText('outside').focus());
    expect(highlighted()).toBeNull();
  });

  it('comes back to the row it was left on, in the same list only', () => {
    const downloadsRow: LayoutContext['downloadsRow'] = { current: null };
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({ top: 100, bottom: 200, left: 0, right: 10, width: 10, height: 100 } as DOMRect);
    const first = renderPage([row(1), row(2), row(3)], { downloadsRow });
    keys('ArrowDown', 'j');
    first.unmount();
    const second = renderPage([row(1), row(2), row(3)], { downloadsRow });
    key('ArrowDown');
    expect(highlighted()).toBe('2');
    second.unmount();
    renderPage([row(1), row(2), row(3)], { downloadsRow, debouncedSearch: 'f' });
    key('ArrowDown');
    expect(highlighted()).toBe('1');
  });
});

describe('downloads list by keyboard - a list that changes', () => {
  it('stays on its download when others arrive above it', () => {
    const { update } = renderPage([row(1), row(2)]);
    keys('ArrowDown', 'j');
    update({ downloads: [row(9), row(1), row(2, { progress: 50 })] });
    expect(highlighted()).toBe('2');
    expect(rowEl(2)).toHaveFocus();
  });

  it('goes to the next one when its download is gone, and to the first in a new search', () => {
    const { update } = renderPage([row(1), row(2), row(3)]);
    keys('ArrowDown', 'j');
    update({ downloads: [row(1), row(3)] });
    expect(highlighted()).toBe('3');
    expect(rowEl(3)).toHaveFocus();
    update({ downloads: [], loading: true, debouncedSearch: 'x' });
    update({ downloads: [row(7), row(8)], loading: false });
    expect(highlighted()).toBe('7');
  });
});

describe('downloads list by keyboard - actions', () => {
  it('R and S do what the row offers', () => {
    renderPage([row(1, { status: 'failed' }), row(2, { status: 'downloading' }), row(3, { status: 'waiting' }), row(4, { status: 'paused', downloaded_from: 'telegram' })]);
    keys('ArrowDown', 'r', 'j', 's', 'j', 's', 'j', 'r');
    expect(ctx.onRetry).toHaveBeenCalledExactlyOnceWith(1);
    expect(vi.mocked(ctx.onStop).mock.calls).toEqual([['m2'], ['m3']]);
    expect(ctx.onResume).toHaveBeenCalledExactlyOnceWith('m4');
  });

  it('S on a Telegram download asks first, like its button', () => {
    renderPage([row(1, { status: 'downloading', downloaded_from: 'telegram' })]);
    keys('ArrowDown', 's');
    expect(screen.getByRole('alertdialog', { name: 'Stop Download?' })).toBeInTheDocument();
    expect(ctx.onStop).not.toHaveBeenCalled();
  });

  it('without a button for it, a key says why - once, however often it is pressed', () => {
    renderPage([row(1)]);
    keys('ArrowDown', 'r', 'r', 's');
    expect(ctx.onRetry).not.toHaveBeenCalled();
    expect(ctx.onStop).not.toHaveBeenCalled();
    expect(toasts.titles().at(-1)).toBe('Nothing to stop');
  });

  it('modifiers and a held key do nothing', () => {
    renderPage([row(1, { status: 'failed' })]);
    key('ArrowDown');
    key('r', { ctrlKey: true });
    key('r', { metaKey: true });
    key('s', { altKey: true });
    key('r', { repeat: true });
    key('Delete', { repeat: true });
    expect(ctx.onRetry).not.toHaveBeenCalled();
    expect(screen.queryByRole('alertdialog')).toBeNull();
  });

  it('Delete asks, blocks the list meanwhile, and hands the focus back', async () => {
    renderPage([row(1), row(2)]);
    keys('ArrowDown', 'Delete');
    expect(screen.getByRole('alertdialog', { name: 'Delete Download?' })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('button', { name: 'Delete' })).toHaveFocus());
    keys('j', 's', 'Delete', '/', '?');
    expect(highlighted()).toBe('1');
    expect(screen.queryByRole('dialog')).toBeNull();
    key('Escape');
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(highlighted()).toBe('1');
    await waitFor(() => expect(rowEl(1)).toHaveFocus());
    expect(ctx.onDelete).not.toHaveBeenCalled();
  });

  it('F2 renames', async () => {
    vi.mocked(api.fetchRenameInfo).mockResolvedValue({ name: 'f1', ext: '.mkv', is_dir: false, folder: null, sidecars: [] } as never);
    renderPage([row(1)]);
    keys('ArrowDown', 'F2');
    expect(await screen.findByLabelText('New name')).toHaveFocus();
  });

  it('Enter plays, with the list blocked until the player is closed', async () => {
    vi.mocked(api.checkVideoFile).mockResolvedValue({ exists: true, kind: 'video', path: '/m/f1.mkv', parent: '/m' });
    renderPage([row(1), row(2)]);
    keys('ArrowDown', 'Enter');
    await screen.findByText('playing f1.mkv');
    keys('j', 'Delete');
    expect(highlighted()).toBe('1');
    expect(screen.queryByRole('alertdialog')).toBeNull();
    key('Escape');
    await waitFor(() => expect(rowEl(1)).toHaveFocus());
  });

  it('O shows a video in its folder; a missing file is said', async () => {
    vi.mocked(api.checkVideoFile).mockResolvedValueOnce({ exists: false });
    renderPage([row(1)]);
    keys('ArrowDown', 'o');
    await waitFor(() => expect(toasts.titles()).toContain('File not found'));
    vi.mocked(api.checkVideoFile).mockResolvedValue({ exists: true, kind: 'video', path: '/m/f1.mkv', parent: '/m' });
    key('o');
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/files?path=%2Fm&select=%2Fm%2Ff1.mkv'));
  });

  it('Enter on a focused button is the button\'s; other keys still act on its row', () => {
    renderPage([row(1, { status: 'failed' })]);
    key('ArrowDown');
    const button = rowEl(1).querySelector('button')!;
    act(() => button.focus());
    const event = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
    act(() => { button.dispatchEvent(event); });
    expect(event.defaultPrevented).toBe(false);
    expect(api.checkVideoFile).not.toHaveBeenCalled();
    expect(button).toHaveFocus();
    key('r');
    expect(ctx.onRetry).toHaveBeenCalledTimes(1);
  });

  it('a dialog somebody else opened blocks them too', () => {
    renderPage([row(1, { status: 'failed' })]);
    key('ArrowDown');
    const other = document.createElement('div');
    other.setAttribute('role', 'dialog');
    document.body.append(other);
    keys('r', 'j', '?');
    expect(ctx.onRetry).not.toHaveBeenCalled();
    other.remove();
    key('r');
    expect(ctx.onRetry).toHaveBeenCalled();
  });
});

describe('downloads list by keyboard - the shortcut list', () => {
  it('? opens and closes it; the focus returns to the row', () => {
    renderPage([row(1)]);
    keys('ArrowDown', '?');
    expect(screen.getByRole('dialog', { name: 'Keyboard shortcuts' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Close' })).toHaveFocus();
    key('?');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(rowEl(1)).toHaveFocus();
  });

  it('opens from its button, and Esc closes it', () => {
    renderPage([row(1)]);
    fireEvent.click(screen.getByRole('button', { name: 'Keyboard shortcuts' }));
    expect(screen.getByText('Previous download')).toBeInTheDocument();
    key('Escape');
    expect(screen.queryByRole('dialog')).toBeNull();
  });
});
