import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, screen, fireEvent, waitFor } from '@testing-library/react';
import * as api from '../api';
import { qk } from '../api/queryKeys';
import { renderWithClient } from '../test/queryWrapper';
import { captureToasts } from '../test/toasts';
import { YtdlpUpdateCard } from './YtdlpUpdateCard';

vi.mock('../api', async (orig) => ({
  ...(await orig<typeof api>()),
  getYtdlpVersion: vi.fn(), fetchYtdlpUpdate: vi.fn(), upgradeYtdlp: vi.fn(),
}));

const idle: api.YtdlpUpdate = {
  running: false, phase: null, target: null, waiting_for: 0, last: null, last_update: null, skipped: null,
};
const show = () => renderWithClient(<YtdlpUpdateCard schedule={undefined} tz="CET" />);
const button = () => screen.getByRole('button', { name: /^Upgrad/ });
let toasts: ReturnType<typeof captureToasts>;

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.getYtdlpVersion).mockResolvedValue({ version: '2026.01.05' });
  vi.mocked(api.fetchYtdlpUpdate).mockResolvedValue(idle);
  toasts = captureToasts();
});
afterEach(() => toasts.stop());

describe('YtdlpUpdateCard', () => {
  it('shows the installed version and when it last changed', async () => {
    vi.mocked(api.fetchYtdlpUpdate).mockResolvedValue({
      ...idle, last_update: { from: '2025.12.01', to: '2026.01.05', at: '2026-01-06T05:00:10' },
    });
    show();
    expect(await screen.findByText('Current version: 2026.01.05')).toBeInTheDocument();
    expect(await screen.findByText(/Last updated .*2026 from 2025\.12\.01/)).toBeInTheDocument();
  });

  it('says so when yt-dlp does not start', async () => {
    vi.mocked(api.getYtdlpVersion).mockResolvedValue({ version: '' });
    show();
    expect(await screen.findByText(/doesn't start. Upgrading may repair it/)).toBeInTheDocument();
  });

  it('starts an update, follows it, and toasts how it went', async () => {
    vi.mocked(api.upgradeYtdlp).mockResolvedValue({ ...idle, started: true, running: true, phase: 'checking' });
    const { client } = show();
    await screen.findByText('Current version: 2026.01.05');
    const invalidate = vi.spyOn(client, 'invalidateQueries');
    fireEvent.click(button());
    expect(await screen.findByText('Looking for a new version…')).toBeInTheDocument();
    expect(api.upgradeYtdlp).toHaveBeenCalledWith(false);
    expect(button()).toBeDisabled();

    act(() => client.setQueryData(qk.ytdlpUpdate(), { ...idle, running: true, phase: 'waiting', target: '2026.02.09', waiting_for: 2 }));
    expect(await screen.findByText(/Waiting for 2 running yt-dlp tasks/)).toBeInTheDocument();
    expect(toasts.toasts).toHaveLength(0);

    act(() => client.setQueryData(qk.ytdlpUpdate(), {
      ...idle, last: { status: 'updated', message: 'updated 2026.01.05 -> 2026.02.09', from: '2026.01.05', to: '2026.02.09', at: 'x' },
    }));
    await waitFor(() => expect(toasts.titles()).toEqual(['yt-dlp updated']));
    expect(invalidate).toHaveBeenCalledWith({ queryKey: qk.ytdlpVersion() });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: qk.jobSchedules() });
    expect(button()).toBeEnabled();
  });

  it('an outcome from before the page opened is not toasted', async () => {
    vi.mocked(api.fetchYtdlpUpdate).mockResolvedValue({ ...idle, last: { status: 'failed', message: 'x', from: null, to: null, at: 'x' } });
    show();
    await screen.findByText('Current version: 2026.01.05');
    expect(toasts.toasts).toHaveLength(0);
  });

  it('names a version that was rolled back, and can try it again', async () => {
    vi.mocked(api.fetchYtdlpUpdate).mockResolvedValue({
      ...idle, skipped: { version: '2026.02.09', reason: "it doesn't start", at: 'x' },
    });
    vi.mocked(api.upgradeYtdlp).mockRejectedValue(new Error('busy'));
    show();
    expect(await screen.findByText(/2026\.02\.09 doesn't work here: it doesn't start/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Try 2026.02.09 again' }));
    await waitFor(() => expect(toasts.toasts[0]).toMatchObject({ title: "Couldn't start the update", message: 'busy' }));
    expect(api.upgradeYtdlp).toHaveBeenCalledWith(true);
  });
});
