import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, fireEvent, waitFor, within } from '@testing-library/react';
import { Routes, Route, useLocation } from 'react-router-dom';
import * as api from '../api';
import { renderWithClient } from '../test/queryWrapper';
import { captureToasts } from '../test/toasts';
import { stubReload } from '../test/http';
import { SettingsPage } from './SettingsPage';

vi.mock('../api', async (orig) => ({
  ...(await orig<typeof api>()),
  fetchCookies: vi.fn(), saveCookies: vi.fn(), getYtdlpVersion: vi.fn(), fetchYtdlpUpdate: vi.fn(), syncThumbnails: vi.fn(),
  checkFiles: vi.fn(), fetchJobSchedules: vi.fn(), updatePassword: vi.fn(), clearToken: vi.fn(),
  fetchHiddenSettingsTabs: vi.fn(), saveHiddenSettingsTabs: vi.fn(),
}));

const layout = vi.hoisted(() => ({ refreshDownloads: vi.fn(), showSecured: true }));
vi.mock('../components/Layout', () => ({ useLayoutContext: () => layout }));

// Every tab's panel is its own component with its own tests; here each is a
// stub, so what is under test is the page: which tab the URL opens, the
// panels it owns (password, cookies, jobs), and what it hands the children.
vi.mock('../components/VpsSettings', () => ({ VpsSettings: () => <div data-testid="panel-vps" /> }));
vi.mock('../components/SourcesSettings', () => ({
  SourcesSettings: ({ onChange }: { onChange?: () => void }) => <button data-testid="panel-sources" onClick={onChange}>sources</button>,
}));
vi.mock('../components/TelegramSettings', () => ({ TelegramSettings: () => <div data-testid="panel-telegram" /> }));
vi.mock('../components/QueriesSettings', () => ({ QueriesSettings: () => <div data-testid="panel-queries" /> }));
vi.mock('../components/UsersSettings', () => ({ UsersSettings: () => <div data-testid="panel-users" /> }));
vi.mock('../components/RenameRulesSettings', () => ({ RenameRulesSettings: () => <div data-testid="panel-renaming" /> }));
vi.mock('../components/SpeedTestSettings', () => ({ SpeedTestSettings: () => <div data-testid="panel-network" /> }));
vi.mock('../components/MediaServersSettings', () => ({ MediaServersSettings: () => <div data-testid="panel-media-servers" /> }));
vi.mock('../components/SpeedLimitSettings', () => ({ SpeedLimitSettings: () => <div data-testid="panel-speed" /> }));
vi.mock('../components/StatusSettings', () => ({
  StatusSettings: ({ tabs }: { tabs: { id: string }[] }) => <div data-testid="panel-status">{tabs.map(t => t.id).join(' ')}</div>,
}));
vi.mock('../components/LowDiskSettings', () => ({ LowDiskSettings: () => <div data-testid="panel-low-disk" /> }));
vi.mock('../components/VrSettings', () => ({ VrSettings: () => <div data-testid="panel-vr" /> }));
vi.mock('../components/FolderSettings', () => ({ FolderSettings: () => <div data-testid="panel-folders" /> }));
vi.mock('../components/AudioSettings', () => ({ AudioSettings: () => <div data-testid="panel-audio" /> }));
vi.mock('../components/DuplicateFinder', () => ({ DuplicateFinder: () => <div data-testid="panel-storage" /> }));
vi.mock('../components/SessionsSettings', () => ({
  SessionsSettings: ({ onSignedOut }: { onSignedOut: () => void }) => <button data-testid="panel-sessions" onClick={onSignedOut}>sign out everywhere</button>,
}));
vi.mock('../components/JobSchedule', () => ({
  JobSchedule: ({ jobId, schedule, tz }: { jobId: string; schedule?: api.JobSchedule; tz: string | null }) => (
    <div data-testid={`job-${jobId}`}>{schedule?.time ?? 'none'}|{tz ?? 'no-tz'}</div>
  ),
  JobOption: ({ jobId, option, label }: { jobId: string; option: string; label: string }) => (
    <div data-testid={`option-${jobId}-${option}`}>{label}</div>
  ),
}));

function LocationProbe() {
  const loc = useLocation();
  return <output data-testid="location">{loc.pathname}</output>;
}
const renderAt = (path: string) => renderWithClient(
  <>
    <Routes>
      <Route path="/settings" element={<SettingsPage />} />
      <Route path="/settings/:tab" element={<SettingsPage />} />
    </Routes>
    <LocationProbe />
  </>,
  { router: true, initialEntries: [path] },
);
const nav = () => within(screen.getByRole('navigation'));
// A group's own buttons can share a tab's name ("Telegram"); only tabs have a tooltip
const tabButtons = () => nav().getAllByRole('button').filter(b => b.title);
const tabButton = (label: string) => tabButtons().find(b => b.textContent!.startsWith(label))!;
const current = () => nav().getAllByRole('button').find(b => b.getAttribute('aria-current') === 'page')?.textContent;
const passwordFields = () => document.querySelectorAll<HTMLInputElement>('form input[type="password"]');

beforeEach(() => {
  vi.resetAllMocks();
  layout.showSecured = true;
  vi.mocked(api.fetchHiddenSettingsTabs).mockResolvedValue([]);
  vi.mocked(api.fetchCookies).mockResolvedValue('# cookies');
  vi.mocked(api.getYtdlpVersion).mockResolvedValue({ version: '2026.01.01' });
  vi.mocked(api.fetchYtdlpUpdate).mockResolvedValue({
    running: false, phase: null, target: null, waiting_for: 0, last: null, last_update: null, skipped: null,
  });
  vi.mocked(api.fetchJobSchedules).mockResolvedValue({ tz: 'Europe/Berlin', schedules: {
    ytdlp_upgrade: { enabled: true, time: '04:00', days: [0], last_run: null, last_status: null, last_summary: null, next_run: null },
  } } as unknown as api.JobSchedulesResponse);
});

describe('SettingsPage - tab routing', () => {
  it('opens the tab named in the URL and marks it current', () => {
    renderAt('/settings/vps');
    expect(screen.getByTestId('panel-vps')).toBeInTheDocument();
    expect(current()).toContain('VPS Connection');
    // The VPS panel draws its own title row
    expect(screen.queryByRole('heading', { level: 2, name: 'VPS Connection' })).toBeNull();
    expect(passwordFields()).toHaveLength(0);
  });

  it('falls back to the password tab with no tab, or an unknown one', () => {
    const { unmount } = renderAt('/settings');
    expect(passwordFields()).toHaveLength(3);
    expect(current()).toContain('Password');
    expect(screen.getByRole('heading', { level: 2, name: 'Password' })).toBeInTheDocument();
    unmount();
    renderAt('/settings/bogus');
    expect(passwordFields()).toHaveLength(3);
    expect(current()).toContain('Password');
  });

  it('every sidebar entry navigates to its own URL and swaps the panel', { timeout: 20_000 }, async () => {
    renderAt('/settings');
    const expectTab = (label: string, tab: string, testId: string) => {
      fireEvent.click(tabButton(label));
      expect(screen.getByTestId('location')).toHaveTextContent(`/settings/${tab}`);
      expect(screen.getByTestId(testId)).toBeInTheDocument();
      expect(current()).toContain(label);
    };
    expectTab('Status', 'status', 'panel-status');
    expectTab('Sources', 'sources', 'panel-sources');
    expectTab('Movies & themes', 'folders', 'panel-folders');
    expectTab('Audio', 'audio', 'panel-audio');
    expectTab('Renaming', 'renaming', 'panel-renaming');
    expectTab('Telegram', 'telegram', 'panel-telegram');
    expectTab('Queries', 'queries', 'panel-queries');
    expectTab('Users', 'users', 'panel-users');
    expectTab('VR headset', 'vr', 'panel-vr');
    expectTab('Media servers', 'media-servers', 'panel-media-servers');
    expectTab('Network', 'network', 'panel-network');
    expectTab('Storage', 'storage', 'panel-storage');
    expect(screen.getByTestId('panel-low-disk')).toBeInTheDocument();
    expectTab('Speed limits', 'speed', 'panel-speed');
    fireEvent.click(nav().getByRole('button', { name: /^Cookies/ }));
    expect(screen.getByTestId('location')).toHaveTextContent('/settings/cookies');
    expect(await screen.findByRole('button', { name: 'Save Cookies' })).toBeInTheDocument();
  });

  it('tells the Status panel which tabs it may link to', async () => {
    layout.showSecured = false;
    vi.mocked(api.fetchHiddenSettingsTabs).mockResolvedValue(['vps']);
    renderAt('/settings/status');
    const panel = await screen.findByTestId('panel-status');
    expect(panel).toHaveTextContent('telegram');
    expect(panel).not.toHaveTextContent('vps');
    expect(panel).not.toHaveTextContent('visibility');
  });

  it('hands the Sources panel the shared downloads refresh', () => {
    renderAt('/settings/sources');
    fireEvent.click(screen.getByTestId('panel-sources'));
    expect(layout.refreshDownloads).toHaveBeenCalledTimes(1);
  });
});

describe('SettingsPage - groups', () => {
  const heading = (name: string) => nav().getAllByRole('button', { name }).find(b => b.hasAttribute('aria-expanded'))!;
  const chip = (name: string) => nav().getAllByRole('button', { name }).find(b => b.hasAttribute('aria-pressed'))!;

  it('has every tab under a heading', () => {
    renderAt('/settings');
    expect(tabButtons()).toHaveLength(18);
  });

  it("keeps the current tab's group open; the others open and close by hand", () => {
    renderAt('/settings/vps');
    expect(heading('Server')).toHaveAttribute('aria-expanded', 'true');
    expect(heading('Library')).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(heading('Server'));
    expect(heading('Server')).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(heading('Library'));
    expect(heading('Library')).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByTestId('location')).toHaveTextContent('/settings/vps');
    fireEvent.click(heading('Library'));
    expect(heading('Library')).toHaveAttribute('aria-expanded', 'false');
  });

  it('on a phone, a group goes to its first tab, and the current one stays put', () => {
    renderAt('/settings/network');
    fireEvent.click(chip('Server'));
    expect(screen.getByTestId('location')).toHaveTextContent('/settings/network');
    fireEvent.click(chip('Library'));
    expect(screen.getByTestId('location')).toHaveTextContent('/settings/folders');
    expect(chip('Library')).toHaveAttribute('aria-pressed', 'true');
  });
});

describe('SettingsPage - password', () => {
  const fill = (current: string, next: string, confirm: string) => {
    const [c, n, k] = passwordFields();
    fireEvent.change(c, { target: { value: current } });
    fireEvent.change(n, { target: { value: next } });
    fireEvent.change(k, { target: { value: confirm } });
  };

  it('refuses a mismatch or a short password before asking the server', async () => {
    const capture = captureToasts();
    renderAt('/settings/password');
    fill('old', 'longenough1', 'different');
    fireEvent.click(screen.getByRole('button', { name: 'Update Password' }));
    await waitFor(() => expect(capture.toasts.map(t => t.message)).toContain('New passwords do not match'));
    fill('old', 'short', 'short');
    fireEvent.click(screen.getByRole('button', { name: 'Update Password' }));
    await waitFor(() => expect(capture.toasts.map(t => t.message)).toContain('Password must be at least 8 characters'));
    expect(api.updatePassword).not.toHaveBeenCalled();
    expect(capture.titles().every(t => t === "Couldn't change the password")).toBe(true);
    capture.stop();
  });

  it('changes the password, clears the form and toasts', async () => {
    vi.mocked(api.updatePassword).mockResolvedValue(undefined);
    const capture = captureToasts();
    renderAt('/settings/password');
    fill('old', 'longenough1', 'longenough1');
    fireEvent.click(screen.getByRole('button', { name: 'Update Password' }));
    await waitFor(() => expect(api.updatePassword).toHaveBeenCalledWith('old', 'longenough1'));
    await waitFor(() => expect(capture.titles()).toContain('Password updated'));
    expect([...passwordFields()].map(f => f.value)).toEqual(['', '', '']);
    capture.stop();
  });

  it('a refused change reports the server\'s reason', async () => {
    vi.mocked(api.updatePassword).mockRejectedValue(new Error('Current password is wrong'));
    const capture = captureToasts();
    renderAt('/settings/password');
    fill('old', 'longenough1', 'longenough1');
    fireEvent.click(screen.getByRole('button', { name: 'Update Password' }));
    await waitFor(() => expect(capture.toasts.map(t => t.message)).toContain('Current password is wrong'));
    capture.stop();
  });

  it('signing out everywhere clears the token and reloads', () => {
    const { reload, restore } = stubReload();
    renderAt('/settings/password');
    fireEvent.click(screen.getByTestId('panel-sessions'));
    expect(api.clearToken).toHaveBeenCalledTimes(1);
    expect(reload).toHaveBeenCalledTimes(1);
    restore();
  });
});

describe('SettingsPage - cookies', () => {
  it('loads the cookies only on its tab, into an editable box, and saves them', async () => {
    vi.mocked(api.saveCookies).mockResolvedValue({ status: 'ok' });
    const capture = captureToasts();
    renderAt('/settings/password');
    expect(api.fetchCookies).not.toHaveBeenCalled();
    fireEvent.click(nav().getByRole('button', { name: /^Cookies/ }));
    const box = await screen.findByRole('textbox');
    await waitFor(() => expect(box).toHaveValue('# cookies'));
    fireEvent.change(box, { target: { value: '# edited' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save Cookies' }));
    await waitFor(() => expect(api.saveCookies).toHaveBeenCalledWith('# edited'));
    await waitFor(() => expect(capture.titles()).toContain('Cookies saved'));
    capture.stop();
  });

  it('a refused save, or one that throws, is a toast', async () => {
    vi.mocked(api.saveCookies).mockResolvedValueOnce({ error: 'not a cookie file' }).mockRejectedValueOnce(new Error('x'));
    const capture = captureToasts();
    renderAt('/settings/cookies');
    await screen.findByRole('textbox');
    fireEvent.click(screen.getByRole('button', { name: 'Save Cookies' }));
    await waitFor(() => expect(capture.toasts.map(t => t.message)).toContain('not a cookie file'));
    fireEvent.click(screen.getByRole('button', { name: 'Save Cookies' }));
    await waitFor(() => expect(capture.toasts.map(t => t.message)).toContain('Failed to save cookies'));
    capture.stop();
  });
});

describe('SettingsPage - jobs', () => {
  it('shows the yt-dlp version and each job\'s schedule with the server\'s timezone', async () => {
    renderAt('/settings/jobs');
    expect(screen.getByText('Checking version...')).toBeInTheDocument();
    expect(await screen.findByText('Current version: 2026.01.01')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId('job-ytdlp_upgrade')).toHaveTextContent('04:00|Europe/Berlin'));
    expect(screen.getByTestId('job-sync_thumbnails')).toHaveTextContent('none|Europe/Berlin');
    expect(screen.getByTestId('job-check_files')).toHaveTextContent('none|Europe/Berlin');
  });

  it('the thumbnail sync reports its stats inline, or that everything was in sync', async () => {
    const result = (over: Partial<api.SyncThumbnailsResult>): api.SyncThumbnailsResult => ({
      generated: 0, skipped: 0, orphan_deleted: 0, db_count_fixed: 0, meta_extracted: 0, failed: 0, no_duration: 0, not_video: 0,
      explorer_pruned: 0, explorer_kept: 0, explorer_freed: 0, ...over,
    } as api.SyncThumbnailsResult);
    vi.mocked(api.syncThumbnails)
      .mockResolvedValueOnce(result({ generated: 3, skipped: 10, orphan_deleted: 1, db_count_fixed: 2, meta_extracted: 4, failed: 1, no_duration: 1, not_video: 2, explorer_pruned: 5, explorer_freed: 2 * 1024 ** 2, seek_previews_deleted: 24, seek_previews_freed: 3 * 1024 ** 2 }))
      .mockResolvedValueOnce(result({ skipped: 10 }))
      .mockRejectedValueOnce(new Error('x'));
    const capture = captureToasts();
    renderAt('/settings/jobs');
    const run = await screen.findByRole('button', { name: 'Run Sync' });
    expect(screen.getByTestId('option-sync_thumbnails-after_download'))
      .toHaveTextContent('Take screenshots after each download');
    fireEvent.click(run);
    expect(await screen.findByText('Sync complete')).toBeInTheDocument();
    expect(screen.getByText('Generated: 3')).toBeInTheDocument();
    expect(screen.getByText('Already had thumbs: 10')).toBeInTheDocument();
    expect(screen.getByText('Orphans deleted: 1')).toBeInTheDocument();
    expect(screen.getByText('DB counts fixed: 2')).toBeInTheDocument();
    expect(screen.getByText('Meta extracted: 4')).toBeInTheDocument();
    expect(screen.getByText('Failed: 1')).toBeInTheDocument();
    expect(screen.getByText('No duration: 1')).toBeInTheDocument();
    expect(screen.getByText('Not video: 2')).toBeInTheDocument();
    expect(screen.getByText('Explorer thumbs pruned: 5 (2.00 MB)')).toBeInTheDocument();
    expect(screen.getByText('Seek previews cleared: 24 (3.00 MB)')).toBeInTheDocument();
    fireEvent.click(run);
    expect(await screen.findByText('Everything is already in sync.')).toBeInTheDocument();
    fireEvent.click(run);
    await waitFor(() => expect(capture.toasts.map(t => t.message)).toContain('Failed to run thumbnail sync'));
    capture.stop();
  });

  it('the file check toasts a summary and refreshes the downloads', async () => {
    vi.mocked(api.checkFiles)
      .mockResolvedValueOnce({ checked: 10, present: 8, missing: 2, marked_missing: 2, restored: 1 })
      .mockResolvedValueOnce({ checked: 10, present: 10, missing: 0, marked_missing: 0, restored: 0 })
      .mockRejectedValueOnce(new Error('disk unreadable'));
    const capture = captureToasts();
    const { client } = renderAt('/settings/jobs');
    const invalidate = vi.spyOn(client, 'invalidateQueries');
    const run = await screen.findByRole('button', { name: 'Run Check' });
    fireEvent.click(run);
    await waitFor(() => expect(capture.titles()).toContain('Files checked'));
    expect(capture.toasts.at(-1)?.message).toBe('8 of 10 on disk · 2 marked missing, 1 found again');
    await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: ['downloads'] }));
    fireEvent.click(run);
    await waitFor(() => expect(capture.toasts.at(-1)?.message).toBe('10 of 10 on disk · no changes'));
    fireEvent.click(run);
    await waitFor(() => expect(capture.titles()).toContain('File check failed'));
    expect(capture.toasts.at(-1)?.message).toBe('disk unreadable');
    capture.stop();
  });
});

describe('SettingsPage - hidden tabs', () => {
  it('while locked, leaves hidden tabs and the Visibility tab out of the sidebar', async () => {
    layout.showSecured = false;
    vi.mocked(api.fetchHiddenSettingsTabs).mockResolvedValue(['vps', 'cookies']);
    renderAt('/settings/password');
    await waitFor(() => expect(nav().queryAllByRole('button').length).toBeGreaterThan(0));
    const labels = nav().getAllByRole('button').map(b => b.textContent);
    expect(labels.some(l => l?.includes('Password'))).toBe(true);
    expect(labels.some(l => l?.includes('VPS Connection'))).toBe(false);
    expect(labels.some(l => l?.includes('Cookies'))).toBe(false);
    expect(labels.some(l => l?.includes('Visibility'))).toBe(false);
  });

  it("sends a hidden tab's URL to the first tab still shown, never drawing its panel", async () => {
    layout.showSecured = false;
    vi.mocked(api.fetchHiddenSettingsTabs).mockResolvedValue(['vps', 'password']);
    renderAt('/settings/vps');
    expect(screen.queryByTestId('panel-vps')).toBeNull();
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/settings/status'));
    expect(await screen.findByTestId('panel-status')).toBeInTheDocument();   // one render after the URL
    expect(screen.queryByTestId('panel-vps')).toBeNull();
  });

  it('shows no tab at all while locked and the hidden list is still loading', () => {
    layout.showSecured = false;
    vi.mocked(api.fetchHiddenSettingsTabs).mockReturnValue(new Promise(() => {}));
    renderAt('/settings/vps');
    expect(nav().queryAllByRole('button')).toHaveLength(0);
    expect(screen.queryByTestId('panel-vps')).toBeNull();
    expect(screen.getByText('Loading…')).toBeInTheDocument();
  });

  it('unlocked, shows hidden tabs and the Visibility tab, which lists every other tab', async () => {
    vi.mocked(api.fetchHiddenSettingsTabs).mockResolvedValue(['vps']);
    renderAt('/settings/visibility');
    expect(current()).toContain('Visibility');
    expect(nav().getAllByRole('button').some(b => b.textContent?.includes('VPS Connection'))).toBe(true);
    const switches = await screen.findAllByRole('switch');
    expect(switches).toHaveLength(17);
    expect(screen.getByRole('switch', { name: 'Hide VPS Connection unless unlocked' })).toHaveAttribute('aria-checked', 'true');
    expect(screen.queryByRole('switch', { name: /Visibility/ })).toBeNull();
  });

  it('says so when every tab is hidden', async () => {
    layout.showSecured = false;
    vi.mocked(api.fetchHiddenSettingsTabs).mockResolvedValue(
      ['password', 'status', 'sources', 'folders', 'audio', 'renaming', 'cookies', 'telegram', 'queries', 'users', 'vps', 'vr', 'media-servers', 'jobs', 'network', 'speed', 'storage']);
    renderAt('/settings');
    expect(await screen.findByText('No settings to show.')).toBeInTheDocument();
  });
});
