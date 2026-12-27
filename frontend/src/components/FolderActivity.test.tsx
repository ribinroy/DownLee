import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { screen, fireEvent, waitFor, within } from '@testing-library/react';
import * as api from '../api';
import { renderWithClient } from '../test/queryWrapper';
import { FolderActivity } from './FolderActivity';

vi.mock('../api', async (orig) => ({
  ...(await orig<typeof api>()),
  fetchFolderActivity: vi.fn(), refetchTheme: vi.fn(), fetchThemeHistory: vi.fn(), searchThemes: vi.fn(), stopFolderJobs: vi.fn(),
}));

const now = Date.now() / 1000;
const iso = (secondsAgo: number) => new Date((now - secondsAgo) * 1000).toISOString();

const saved: api.ThemeRecord = {
  id: 3, download_id: 12, movie_dir: '/mnt/To6/Interstellar.2014', query: 'Interstellar 2014 theme song',
  status: 'done', forced: false, replaced: false, size: 4_000_000, error: null, clip_start: 154, clip_from: 'most_replayed',
  video: { id: 'kpz', title: 'Interstellar Main Theme', url: 'https://www.youtube.com/watch?v=kpz', channel: 'Aura', duration: 244 },
  download: { id: 12, file: 'Interstellar.2014.mkv', status: 'done', downloaded_from: 'vps', deleted: false },
  started_at: iso(316), finished_at: iso(300),
};
const missed: api.ThemeRecord = {
  ...saved, id: 2, download_id: null, download: null, movie_dir: '/mnt/To6/Obscure', status: 'not_found',
  video: null, size: null, query: 'Obscure movie theme song', error: 'ERROR: nothing', forced: true,
};

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.fetchThemeHistory).mockResolvedValue({ items: [saved, missed], total: 2 });
  vi.mocked(api.searchThemes).mockResolvedValue({ path: saved.movie_dir, query: 'q', results: [] });
});

afterEach(() => { vi.useRealTimers(); });

describe('FolderActivity', () => {
  it('shows what runs now, what waits and folders organised', async () => {
    vi.mocked(api.fetchFolderActivity).mockResolvedValue({
      current: { id: 5, kind: 'theme', target: '/mnt/To6/Dune', queued_at: now - 5, started_at: now - 3 },
      queued: [
        { id: 6, kind: 'theme', target: '/mnt/To6/Alien', force: true, queued_at: now },
        { id: 7, kind: 'theme', target: '/mnt/To6/Heat', url: 'https://y/h', queued_at: now },
      ],
      recent: [{ id: 1, kind: 'organize', target: '/mnt/To6', queued_at: now - 300, started_at: now - 300,
                 finished_at: now - 299, status: 'done', moved: 2, skipped: 0, themes: 2 }],
    });
    renderWithClient(<FolderActivity />, { router: true });
    // Theme jobs are rows of the table; the Now card only counts them
    expect(await screen.findByText('1 fetching · 2 waiting - listed at the top of Theme songs')).toBeInTheDocument();
    expect(screen.getByText('Organised: 2 moved, 2 themes queued')).toBeInTheDocument();
    const alien = (await screen.findByText('Alien')).closest('tr')!;
    expect(within(alien).getByText('Waiting · #1')).toBeInTheDocument();
    expect(within(alien).getByText('by hand')).toBeInTheDocument();
    const heat = screen.getByText('Heat').closest('tr')!;
    expect(within(heat).getByText('Waiting · #2')).toBeInTheDocument();
    expect(within(heat).getByRole('link', { name: 'https://y/h' })).toBeInTheDocument();
    // Waiting rows come before the history
    const rows = screen.getAllByRole('row').slice(1);
    expect(rows[0]).toBe(alien);
    expect(rows[1]).toBe(heat);
    await waitFor(() => expect(api.fetchThemeHistory).toHaveBeenCalled());
  });

  it('lists every theme with its song, result and download', async () => {
    vi.mocked(api.fetchFolderActivity).mockResolvedValue({ current: null, queued: [], recent: [] });
    renderWithClient(<FolderActivity />, { router: true });
    expect(await screen.findByText('Nothing running.')).toBeInTheDocument();
    const row = (await screen.findByText('Interstellar.2014')).closest('tr')!;
    // Song and download are drawn twice - in their own column (wide screens)
    // and folded under the movie (narrow ones); CSS shows one
    const songs = within(row).getAllByRole('link', { name: /Interstellar Main Theme/ });
    expect(songs).toHaveLength(2);
    songs.forEach(a => expect(a).toHaveAttribute('href', 'https://www.youtube.com/watch?v=kpz'));
    expect(within(row).getAllByText(/Aura · 4:04 · 3.81 MB/)).toHaveLength(2);
    expect(within(row).getAllByText('from 2:34 · most replayed')).toHaveLength(2);
    expect(within(row).getByText('Theme saved')).toBeInTheDocument();
    expect(within(row).getByText('took 0:16')).toBeInTheDocument();
    expect(within(row).getAllByText(/5 min ago/)).toHaveLength(2);
    within(row).getAllByRole('link', { name: /#12 Interstellar.2014.mkv/ })
      .forEach(a => expect(a).toHaveAttribute('href', '/?q=Interstellar.2014.mkv'));
    expect(within(row).getByRole('link', { name: 'Open folder' })).toHaveAttribute('href', '/files?path=%2Fmnt%2FTo6%2FInterstellar.2014');

    const miss = screen.getByText('Obscure').closest('tr')!;
    expect(within(miss).getByText('No video found')).toBeInTheDocument();
    expect(within(miss).queryByText(/most replayed/)).toBeNull();          // only a saved theme says where it starts
    expect(within(miss).getByText('by hand')).toBeInTheDocument();
    expect(within(miss).getByText('ERROR: nothing')).toBeInTheDocument();
    expect(within(miss).getAllByText('“Obscure movie theme song”')).toHaveLength(2);
    expect(screen.getByText('(2)')).toBeInTheDocument();
  });

  it('filters, searches and pages the history', async () => {
    vi.mocked(api.fetchFolderActivity).mockResolvedValue({ current: null, queued: [], recent: [] });
    vi.mocked(api.fetchThemeHistory).mockResolvedValue({ items: [saved], total: 60 });
    renderWithClient(<FolderActivity />, { router: true });
    fireEvent.click(await screen.findByRole('button', { name: 'Show more (59 older)' }));
    await waitFor(() => expect(api.fetchThemeHistory).toHaveBeenCalledWith({ limit: 100, status: '', search: '' }));
    fireEvent.click(screen.getByRole('button', { name: 'Not found' }));
    await waitFor(() => expect(api.fetchThemeHistory).toHaveBeenCalledWith({ limit: 50, status: 'failed', search: '' }));
    fireEvent.change(screen.getByLabelText('Search theme history'), { target: { value: 'dune' } });
    await waitFor(() => expect(api.fetchThemeHistory).toHaveBeenCalledWith({ limit: 50, status: 'failed', search: 'dune' }));
  });

  it('a row can take the next result or open the picker', async () => {
    vi.mocked(api.fetchFolderActivity).mockResolvedValue({ current: null, queued: [], recent: [] });
    vi.mocked(api.refetchTheme).mockResolvedValue({ started: true, path: saved.movie_dir, current: null, recent: [],
      queued: [{ id: 9, kind: 'theme', target: saved.movie_dir, force: true, queued_at: now }] });
    renderWithClient(<FolderActivity />, { router: true });
    fireEvent.click(await screen.findByRole('button', { name: 'Fetch the next theme for Interstellar.2014' }));
    await waitFor(() => expect(api.refetchTheme).toHaveBeenCalledWith({ path: saved.movie_dir }, undefined));
    expect(await screen.findByText('Waiting · #1')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Pick a different theme for Interstellar.2014' }));
    expect(await screen.findByRole('dialog', { name: 'Theme for Interstellar.2014' })).toBeInTheDocument();
    await waitFor(() => expect(api.searchThemes).toHaveBeenCalledWith({ download_id: 12 }, undefined));
  });

  it('Stop drops what waits and stops what runs; hidden when idle', async () => {
    vi.mocked(api.fetchFolderActivity).mockResolvedValue({
      current: { id: 5, kind: 'theme', target: '/mnt/To6/Dune', queued_at: now - 5, started_at: now - 3 },
      queued: [{ id: 6, kind: 'theme', target: '/mnt/To6/Alien', queued_at: now }], recent: [],
    });
    vi.mocked(api.stopFolderJobs).mockResolvedValue({ cancelled: 1, stopped: true, current: null, queued: [], recent: [] });
    renderWithClient(<FolderActivity />, { router: true });
    fireEvent.click(await screen.findByRole('button', { name: 'Stop all (2)' }));
    await waitFor(() => expect(api.stopFolderJobs).toHaveBeenCalled());
    expect(await screen.findByText('Nothing running.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Stop/ })).toBeNull();
  });

  it('lists every job running at once', async () => {
    // The fixtures are relative to `now`, taken when this file loaded; the
    // live timer reads the clock, so pin Date there (timers stay real, so
    // findBy still polls) or the elapsed time depends on how slow the run is.
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(now * 1000);
    const dune = { id: 5, kind: 'theme' as const, target: '/mnt/To6/Dune', queued_at: now - 5, started_at: now - 3 };
    const heat = { id: 7, kind: 'theme' as const, target: '/mnt/To6/Heat', queued_at: now - 5, started_at: now - 1 };
    vi.mocked(api.fetchFolderActivity).mockResolvedValue({ current: dune, running: [dune, heat], queued: [], recent: [] });
    vi.mocked(api.fetchThemeHistory).mockResolvedValue({ total: 3, items: [
      { ...saved, id: 8, status: 'running', video: null, size: null, finished_at: null, started_at: iso(16) },
      saved, missed] });
    renderWithClient(<FolderActivity />, { router: true });
    expect(await screen.findByText(/2 fetching - listed/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Stop all (2)' })).toBeInTheDocument();
    // A running fetch is a history row with a live timer in its Status
    const rows = screen.getAllByRole('row').slice(1);
    expect(within(rows[0]).getByText('Fetching 0:16')).toBeInTheDocument();
    expect(within(rows[0]).queryByText(/took/)).toBeNull();
    expect(within(rows[0]).queryByRole('button', { name: /Play the theme/ })).toBeNull();
  });

  it('waiting rows follow the filter and the search', async () => {
    vi.mocked(api.fetchFolderActivity).mockResolvedValue({ current: null, recent: [],
      queued: [{ id: 6, kind: 'theme', target: '/mnt/To6/Alien', queued_at: now }] });
    renderWithClient(<FolderActivity />, { router: true });
    expect(await screen.findByText('Waiting · #1')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Saved' }));
    await waitFor(() => expect(screen.queryByText('Waiting · #1')).toBeNull());
    fireEvent.click(screen.getByRole('button', { name: 'In progress' }));
    expect(await screen.findByText('Waiting · #1')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Search theme history'), { target: { value: 'dune' } });
    await waitFor(() => expect(screen.queryByText('Waiting · #1')).toBeNull());
  });

  it('a saved theme has a play button', async () => {
    vi.mocked(api.fetchFolderActivity).mockResolvedValue({ current: null, queued: [], recent: [] });
    renderWithClient(<FolderActivity />, { router: true });
    const row = (await screen.findByText('Interstellar.2014')).closest('tr')!;
    expect(within(row).getByRole('button', { name: 'Play the theme of Interstellar.2014' })).toBeInTheDocument();
    expect(within(row).getByText('took 0:16')).toBeInTheDocument();              // in the Status column
    const miss = screen.getByText('Obscure').closest('tr')!;
    expect(within(miss).queryByRole('button', { name: /Play the theme/ })).toBeNull();
  });

  it('empty history', async () => {
    vi.mocked(api.fetchFolderActivity).mockResolvedValue({ current: null, queued: [], recent: [] });
    vi.mocked(api.fetchThemeHistory).mockResolvedValue({ items: [], total: 0 });
    renderWithClient(<FolderActivity />, { router: true });
    expect(await screen.findByText('No theme fetched yet.')).toBeInTheDocument();
  });
});
