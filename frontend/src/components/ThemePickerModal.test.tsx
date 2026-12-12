import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, fireEvent, waitFor } from '@testing-library/react';
import * as api from '../api';
import { renderWithClient } from '../test/queryWrapper';
import { captureToasts } from '../test/toasts';
import { ThemePickerModal } from './ThemePickerModal';
import { ThemeBadge } from './ThemeBadge';
import type { Download } from '../types';

vi.mock('../api', async (orig) => ({
  ...(await orig<typeof api>()),
  searchThemes: vi.fn(), refetchTheme: vi.fn(),
}));

const results: api.ThemeCandidate[] = [
  { id: 'a1', title: 'Main Theme', url: 'https://y/a1', duration: 244, channel: 'Studio' },
  { id: 'b2', title: 'Suite', url: 'https://y/b2', duration: null, channel: null },
];
const current = {
  id: 1, download_id: 5, download: null, movie_dir: '/m/Dune', query: 'q', status: 'done', forced: false, replaced: false,
  video: { id: 'a1', title: 'Main Theme', url: 'https://y/a1', channel: 'Studio', duration: 244 },
  size: 1, error: null, started_at: null, finished_at: '2026-12-12T10:00:00Z',
};

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.searchThemes).mockResolvedValue({ path: '/m/Dune', query: 'Dune 2021 theme song', results });
  vi.mocked(api.refetchTheme).mockResolvedValue({ started: true, path: '/m/Dune', current: null, queued: [], recent: [] });
});

describe('ThemePickerModal', () => {
  it('searches on open and takes a picked result', async () => {
    const onClose = vi.fn();
    const toasts = captureToasts();
    renderWithClient(<ThemePickerModal target={{ download_id: 5 }} title="Dune" current={current} onClose={onClose} />);
    expect(await screen.findByText('Suite')).toBeInTheDocument();
    expect(api.searchThemes).toHaveBeenCalledWith({ download_id: 5 }, undefined);
    expect(screen.getByLabelText('Search YouTube')).toHaveValue('Dune 2021 theme song');
    expect(screen.getByText(/current theme/)).toBeInTheDocument();
    const uses = screen.getAllByRole('button', { name: 'Use' });
    expect(uses[0]).toBeDisabled();                          // already the theme
    fireEvent.click(uses[1]);
    await waitFor(() => expect(api.refetchTheme).toHaveBeenCalledWith({ download_id: 5 }, 'https://y/b2'));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(toasts.titles()).toContain('Fetching the chosen theme');
    toasts.stop();
  });

  it('searches again with other words, takes a pasted link or the next result', async () => {
    renderWithClient(<ThemePickerModal target={{ path: '/m/Dune' }} title="Dune" onClose={vi.fn()} />);
    await screen.findByText('Suite');
    expect(screen.getByText('No theme yet')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Search YouTube'), { target: { value: 'dune paul dream' } });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    await waitFor(() => expect(api.searchThemes).toHaveBeenLastCalledWith({ path: '/m/Dune' }, 'dune paul dream'));

    const useLink = screen.getByRole('button', { name: 'Use link' });
    fireEvent.change(screen.getByLabelText('Theme link'), { target: { value: 'not a link' } });
    expect(useLink).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Theme link'), { target: { value: 'https://soundcloud.com/x' } });
    fireEvent.click(useLink);
    await waitFor(() => expect(api.refetchTheme).toHaveBeenCalledWith({ path: '/m/Dune' }, 'https://soundcloud.com/x'));
    fireEvent.click(screen.getByRole('button', { name: /next search result/ }));
    await waitFor(() => expect(api.refetchTheme).toHaveBeenLastCalledWith({ path: '/m/Dune' }, undefined));
  });

  it('says so when nothing turns up, stays open if one is already waiting, closes on Escape', async () => {
    vi.mocked(api.searchThemes).mockResolvedValue({ path: '/m/X', query: 'x', results: [] });
    vi.mocked(api.refetchTheme).mockResolvedValue({ started: false, path: '/m/X', current: null, queued: [], recent: [] });
    const onClose = vi.fn();
    const toasts = captureToasts();
    renderWithClient(<ThemePickerModal target={{ path: '/m/X' }} title="X" onClose={onClose} />);
    expect(await screen.findByText(/No results/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /next search result/ }));
    await waitFor(() => expect(toasts.titles()).toContain('A theme fetch is already waiting'));
    toasts.stop();
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalled();
  });
});

describe('ThemeBadge', () => {
  const movie = { id: 5, file: 'Dune.mkv', subfolder: 'Dune', status: 'done' } as Download;

  it('nothing for a download that is not a movie in its own folder', () => {
    const { container } = renderWithClient(<ThemeBadge download={{ ...movie, subfolder: null }} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('names the theme and opens the picker', async () => {
    renderWithClient(<ThemeBadge download={{ ...movie, theme: current }} />);
    const badge = screen.getByRole('button', { name: /Theme: Main Theme/ });
    expect(badge).toHaveTextContent('Theme');
    fireEvent.click(badge);
    expect(await screen.findByRole('dialog', { name: 'Theme for Dune' })).toBeInTheDocument();
    expect(api.searchThemes).toHaveBeenCalledWith({ download_id: 5 }, undefined);
  });

  it('running, missing and none read differently; compact drops the label', () => {
    const { rerender } = renderWithClient(<ThemeBadge download={{ ...movie, theme: { ...current, status: 'running' } }} />);
    expect(screen.getByRole('button', { name: 'Fetching the theme song…' })).toBeInTheDocument();
    rerender(<ThemeBadge download={{ ...movie, theme: { ...current, status: 'not_found' } }} />);
    expect(screen.getByRole('button', { name: /No theme song found/ })).toBeInTheDocument();
    rerender(<ThemeBadge download={movie} compact />);
    const none = screen.getByRole('button', { name: /No theme song yet/ });
    expect(none).toHaveTextContent('');
  });
});
