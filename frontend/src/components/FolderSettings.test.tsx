import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, fireEvent, waitFor } from '@testing-library/react';
import * as api from '../api';
import { renderWithClient } from '../test/queryWrapper';
import { captureToasts } from '../test/toasts';
import { FolderSettings } from './FolderSettings';

vi.mock('../api', async (orig) => ({
  ...(await orig<typeof api>()),
  fetchFolderOptions: vi.fn(), saveFolderOptions: vi.fn(), previewOrganizeFolder: vi.fn(), syncThemes: vi.fn(), browseLocal: vi.fn(),
}));
vi.mock('./Layout', () => ({ useLayoutContext: () => ({ showSecured: false }) }));
vi.mock('./FolderActivity', () => ({ FolderActivity: () => <div data-testid="activity" /> }));

const off = { movie_folders: false, theme_song: false, include_existing: false };
const to6: api.DestinationFolder = { path: '/mnt/To6', sources: ['vps', 'transmission'], exists: true,
  options: { ...off, movie_folders: true, theme_song: true } };
const base: api.DestinationFolder = { path: '/mnt/base', sources: [], exists: false, options: off };

const switches = () => screen.getAllByRole('switch');

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.fetchFolderOptions).mockResolvedValue({ folders: [to6, base] });
  vi.mocked(api.saveFolderOptions).mockImplementation(async (path, changes) => ({
    path, options: { ...off, movie_folders: true, ...changes }, organizing: !!changes.include_existing }));
});

describe('FolderSettings', () => {
  it('any folder can be added with the folder picker; it starts with movie folders on', async () => {
    const toasts = captureToasts();
    vi.mocked(api.browseLocal).mockResolvedValue({
      path: '/mnt', parent: '/', entries: [{ name: 'Films', path: '/mnt/Films', is_dir: true }],
    } as unknown as Awaited<ReturnType<typeof api.browseLocal>>);
    renderWithClient(<FolderSettings />, { router: true });
    fireEvent.click(await screen.findByRole('button', { name: /Add a folder/ }));
    expect(await screen.findByText('Add a movie folder')).toBeInTheDocument();
    fireEvent.click(await screen.findByRole('button', { name: 'Films' }));
    fireEvent.click(screen.getByRole('button', { name: 'Use this folder' }));
    await waitFor(() => expect(api.saveFolderOptions).toHaveBeenCalledWith('/mnt/Films', { movie_folders: true }));
    await waitFor(() => expect(toasts.titles()).toContain('Folder added'));
    toasts.stop();
  });


  it('Sync themes fetches the missing ones of a folder with themes on', async () => {
    const toasts = captureToasts();
    vi.mocked(api.syncThemes).mockResolvedValueOnce({ themes: ['/mnt/To6/A', '/mnt/To6/B'], started: 2, current: null, queued: [], recent: [] })
      .mockResolvedValueOnce({ themes: [], started: 0, current: null, queued: [], recent: [] });
    renderWithClient(<FolderSettings />, { router: true });
    const buttons = await screen.findAllByRole('button', { name: /Sync themes/ });
    expect(buttons).toHaveLength(1);                      // base has themes off and is missing
    fireEvent.click(buttons[0]);
    await waitFor(() => expect(api.syncThemes).toHaveBeenCalledWith('/mnt/To6'));
    await waitFor(() => expect(toasts.titles()).toContain('Fetching 2 themes'));
    fireEvent.click(buttons[0]);
    await waitFor(() => expect(toasts.titles()).toContain('Every movie has its theme'));
    toasts.stop();
  });


  it('has a Folders view and an Activity view, kept in the URL', async () => {
    renderWithClient(<FolderSettings />, { router: true, initialEntries: ['/settings/folders?view=activity'] });
    expect(screen.getByTestId('activity')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Activity' })).toHaveAttribute('aria-selected', 'true');
    fireEvent.click(screen.getByRole('tab', { name: 'Folders' }));
    expect(await screen.findByText('/mnt/To6')).toBeInTheDocument();
    expect(screen.queryByTestId('activity')).toBeNull();
    fireEvent.click(screen.getByRole('tab', { name: 'Activity' }));
    expect(screen.getByTestId('activity')).toBeInTheDocument();
  });

  it('lists each folder with what points at it and its switches', async () => {
    renderWithClient(<FolderSettings />, { router: true });
    expect(await screen.findByText('/mnt/To6')).toBeInTheDocument();
    expect(screen.getByText('vps, transmission')).toBeInTheDocument();
    expect(screen.getByText(/Added by hand · folder not found/)).toBeInTheDocument();
    const [movie, theme, existing, baseMovie, baseTheme] = switches();
    expect(movie).toHaveAttribute('aria-checked', 'true');
    expect(theme).toHaveAttribute('aria-checked', 'true');
    expect(existing).toHaveAttribute('aria-checked', 'false');
    expect(existing).not.toBeDisabled();
    expect(baseMovie).toHaveAttribute('aria-checked', 'false');
    expect(baseTheme).toBeDisabled();                       // a theme needs a movie folder
  });

  it('a switch saves that option for that folder', async () => {
    renderWithClient(<FolderSettings />, { router: true });
    await screen.findByText('/mnt/base');
    fireEvent.click(switches()[3]);
    await waitFor(() => expect(api.saveFolderOptions).toHaveBeenCalledWith('/mnt/base', { movie_folders: true }));
  });

  it('existing files are only switched on after the preview is confirmed', async () => {
    vi.mocked(api.previewOrganizeFolder).mockResolvedValue({
      dry_run: true, moved: [{ from: '/mnt/To6/A.mkv', to: '/mnt/To6/A/A.mkv' }], skipped: [], themes: ['/mnt/To6/A'] });
    renderWithClient(<FolderSettings />, { router: true });
    await screen.findByText('/mnt/To6');
    fireEvent.click(switches()[2]);
    expect(await screen.findByText(/1 movie will be moved into a folder of its own/)).toBeInTheDocument();
    expect(api.saveFolderOptions).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Organise' }));
    await waitFor(() => expect(api.saveFolderOptions).toHaveBeenCalledWith('/mnt/To6', { include_existing: true }));
  });

  it('switching existing files off needs no preview', async () => {
    vi.mocked(api.fetchFolderOptions).mockResolvedValue({
      folders: [{ ...to6, options: { ...to6.options, include_existing: true } }, base] });
    vi.mocked(api.previewOrganizeFolder).mockResolvedValue({ dry_run: true, moved: [], skipped: [], themes: [] });
    renderWithClient(<FolderSettings />, { router: true });
    await screen.findByText('/mnt/To6');
    fireEvent.click(switches()[2]);
    await waitFor(() => expect(api.saveFolderOptions).toHaveBeenCalledWith('/mnt/To6', { include_existing: false }));
    expect(api.previewOrganizeFolder).not.toHaveBeenCalled();
  });

  it('says so when there are no folders', async () => {
    vi.mocked(api.fetchFolderOptions).mockResolvedValue({ folders: [] });
    renderWithClient(<FolderSettings />, { router: true });
    expect(await screen.findByText(/No destination folders yet/)).toBeInTheDocument();
  });
});
