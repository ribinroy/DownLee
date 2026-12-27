import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { useLayoutContext, type LayoutContext } from '../components/Layout';
import { makeDownload } from '../test/fixtures';
import { captureToasts } from '../test/toasts';
import { DownloadsPage } from './DownloadsPage';
import type { Download } from '../types';

vi.mock('../components/Layout', () => ({ useLayoutContext: vi.fn() }));
vi.mock('../components/DownloadItem', () => ({
  DownloadItem: ({ download, onRetry, onStop }: { download: Download; onRetry: (id: number) => void; onStop: (id: string) => void }) => (
    <div data-testid="item"><span>{download.file}</span><button onClick={() => onRetry(download.id)}>retry-{download.id}</button><button onClick={() => onStop(download.message_id!)}>stop-{download.id}</button></div>
  ),
}));
function LocationProbe() {
  const loc = useLocation();
  return <output data-testid="location" data-search={loc.search}>{loc.pathname}</output>;
}

const makeContext = (over: Partial<LayoutContext> = {}): LayoutContext => ({
  downloads: [], totalResults: 0, loading: false, loadingMore: false, hasMore: false, error: null,
  search: '', setSearch: vi.fn(), debouncedSearch: '',
  sortBy: 'created_at', setSortBy: vi.fn(), sortOrder: 'desc', setSortOrder: vi.fn(),
  authors: [], selectedAuthor: '', setSelectedAuthor: vi.fn(),
  filter: 'all', setFilter: vi.fn(),
  loadMore: vi.fn(), onRetry: vi.fn(), onStop: vi.fn(), onPause: vi.fn(), onResume: vi.fn(), onDelete: vi.fn(),
  showSecured: false, refreshDownloads: vi.fn(), vpsReady: false, downloadsScroll: { current: 0 }, downloadsRow: { current: null },
  ...over,
});

const renderPage = (over: Partial<LayoutContext> = {}, url = '/') => {
  const ctx = makeContext(over);
  vi.mocked(useLayoutContext).mockReturnValue(ctx);
  const utils = render(<MemoryRouter initialEntries={[url]}><DownloadsPage /><LocationProbe /></MemoryRouter>);
  return { ...utils, ctx };
};

beforeEach(() => { vi.clearAllMocks(); });

describe('DownloadsPage - list states', () => {
  it('focuses the search box and shows the empty state', () => {
    renderPage();
    expect(screen.getByPlaceholderText('Search...')).toHaveFocus();
    expect(screen.getByText('No downloads yet')).toBeInTheDocument();
    expect(screen.queryByTestId('item')).toBeNull();
  });

  it('shows a spinner while loading, and the on-disk empty state under that filter', () => {
    const { rerender } = renderPage({ loading: true });
    expect(screen.getByText('Loading downloads...')).toBeInTheDocument();
    vi.mocked(useLayoutContext).mockReturnValue(makeContext({ filter: 'on_disk' }));
    rerender(<MemoryRouter><DownloadsPage /></MemoryRouter>);
    expect(screen.getByText('Nothing on disk')).toBeInTheDocument();
  });

  it('renders one item per download, wired to the context handlers, plus a spinner while loading more', () => {
    const { ctx } = renderPage({
      downloads: [makeDownload({ id: 1, file: 'a.mkv' }), makeDownload({ id: 2, message_id: 'm2', file: 'b.mkv' })],
      loadingMore: true,
    });
    expect(screen.getAllByTestId('item')).toHaveLength(2);
    fireEvent.click(screen.getByText('retry-2'));
    expect(ctx.onRetry).toHaveBeenCalledWith(2);
    fireEvent.click(screen.getByText('stop-1'));
    expect(ctx.onStop).toHaveBeenCalledWith('m1');
    expect(document.querySelector('.animate-spin')).not.toBeNull();
  });

  it('toasts when the list could not be loaded', async () => {
    const captured = captureToasts();
    try {
      renderPage({ error: 'Failed to fetch downloads' });
      await vi.waitFor(() => expect(captured.titles()).toEqual(["Couldn't load downloads"]));
    } finally { captured.stop(); }
  });
});

describe('DownloadsPage - search, filter and sort', () => {
  it('typing searches; the result count and clear button appear once the search is applied', () => {
    const { ctx } = renderPage({ search: 'fi', debouncedSearch: 'fi', totalResults: 3 });
    fireEvent.change(screen.getByPlaceholderText('Search...'), { target: { value: 'film' } });
    expect(ctx.setSearch).toHaveBeenCalledWith('film');
    expect(screen.getByText('3 results')).toBeInTheDocument();
    fireEvent.click(screen.getByText('3 results').nextElementSibling!);
    expect(ctx.setSearch).toHaveBeenCalledWith('');
  });

  it('says "1 result" in the singular and hides the count with no search', () => {
    const { rerender } = renderPage({ debouncedSearch: 'x', totalResults: 1 });
    expect(screen.getByText('1 result')).toBeInTheDocument();
    vi.mocked(useLayoutContext).mockReturnValue(makeContext({ totalResults: 5 }));
    rerender(<MemoryRouter><DownloadsPage /></MemoryRouter>);
    expect(screen.queryByText(/result/)).toBeNull();
  });

  it('the filter, sort and order selects (phone and desktop) drive the context', () => {
    const { ctx } = renderPage();
    const shows = screen.getAllByTitle('Show') as HTMLSelectElement[];
    expect(shows).toHaveLength(2);
    fireEvent.change(shows[0], { target: { value: 'on_disk' } });
    fireEvent.change(shows[1], { target: { value: 'on_disk' } });
    expect(ctx.setFilter).toHaveBeenCalledTimes(2);
    expect(ctx.setFilter).toHaveBeenCalledWith('on_disk');
    const selects = screen.getAllByRole('combobox') as HTMLSelectElement[];
    expect(selects).toHaveLength(6);   // show, sort, order x2 - no author select with no authors
    const sortBy = selects.filter(s => s.value === 'created_at');
    expect(sortBy).toHaveLength(2);
    fireEvent.change(sortBy[1], { target: { value: 'status' } });
    expect(ctx.setSortBy).toHaveBeenCalledWith('status');
    const order = selects.filter(s => s.value === 'desc');
    fireEvent.change(order[0], { target: { value: 'asc' } });
    expect(ctx.setSortOrder).toHaveBeenCalledWith('asc');
  });

  it('offers an author filter once there is more than one, labelled without the id', () => {
    const { ctx, rerender } = renderPage({ authors: ['alice:123', 'bob'] });
    const selects = screen.getAllByRole('combobox') as HTMLSelectElement[];
    expect(selects).toHaveLength(8);
    const authors = selects.filter(s => s.value === '' && s.options.length === 3);
    expect(authors).toHaveLength(2);
    expect(Array.from(authors[0].options).map(o => o.textContent)).toEqual(['All authors', 'alice', 'bob']);
    fireEvent.change(authors[0], { target: { value: 'alice:123' } });
    expect(ctx.setSelectedAuthor).toHaveBeenCalledWith('alice:123');
    vi.mocked(useLayoutContext).mockReturnValue(makeContext({ authors: ['only'] }));
    rerender(<MemoryRouter><DownloadsPage /></MemoryRouter>);
    expect(screen.getAllByRole('combobox')).toHaveLength(6);
  });
});

describe('DownloadsPage - infinite scroll', () => {
  afterEach(() => {
    Object.defineProperty(document.documentElement, 'scrollHeight', { configurable: true, value: 0 });
  });

  it('asks for more when scrolled near the bottom', () => {
    const { ctx } = renderPage();
    Object.defineProperty(document.documentElement, 'scrollHeight', { configurable: true, value: 3000 });
    Object.defineProperty(window, 'innerHeight', { configurable: true, writable: true, value: 800 });
    Object.defineProperty(window, 'scrollY', { configurable: true, writable: true, value: 100 });
    fireEvent.scroll(window);
    expect(ctx.loadMore).not.toHaveBeenCalled();
    window.scrollY = 1950;   // 3000 - 1950 - 800 = 250 < 300
    fireEvent.scroll(window);
    expect(ctx.loadMore).toHaveBeenCalledTimes(1);
  });
});

describe('DownloadsPage - a link to one download', () => {
  it('/?q= searches for it and drops the parameter', () => {
    const { ctx } = renderPage({}, '/?q=Dune.2021.mkv');
    expect(ctx.setSearch).toHaveBeenCalledWith('Dune.2021.mkv');
    expect(screen.getByTestId('location')).toHaveAttribute('data-search', '');
  });

  it('without it, the search is left alone', () => {
    const { ctx } = renderPage();
    expect(ctx.setSearch).not.toHaveBeenCalled();
  });
});

describe('DownloadsPage - scroll position', () => {
  const setScrollY = (value: number) =>
    Object.defineProperty(window, 'scrollY', { configurable: true, writable: true, value });
  let scrollTo: ReturnType<typeof vi.spyOn>;
  beforeEach(() => {
    setScrollY(0);
    scrollTo = vi.spyOn(window, 'scrollTo').mockImplementation((...args: unknown[]) => { setScrollY(args[1] as number); });
  });
  afterEach(() => { scrollTo.mockRestore(); setScrollY(0); });

  it('remembers where the list was left and returns there, search focus included', () => {
    const downloadsScroll = { current: 0 };
    const focus = vi.spyOn(HTMLElement.prototype, 'focus');
    const first = renderPage({ downloadsScroll });
    expect(window.scrollY).toBe(0);
    setScrollY(1400);
    first.unmount();
    expect(downloadsScroll.current).toBe(1400);
    setScrollY(0);   // the other page is short
    renderPage({ downloadsScroll });
    expect(window.scrollY).toBe(1400);
    // Focusing the box must not scroll back up to it
    expect(focus).toHaveBeenLastCalledWith({ preventScroll: true });
    focus.mockRestore();
  });

  it('a ?q= link is a new search and starts at the top', () => {
    setScrollY(300);
    renderPage({ downloadsScroll: { current: 1400 } }, '/?q=Dune');
    expect(window.scrollY).toBe(0);
  });
});
