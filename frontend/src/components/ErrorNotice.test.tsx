import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { screen, fireEvent, waitFor } from '@testing-library/react';
import { useLocation } from 'react-router-dom';
import * as api from '../api';
import { renderWithClient } from '../test/queryWrapper';
import { announceUpdate } from '../lib/announceUpdate';
import { captureToasts } from '../test/toasts';
import { ErrorNotice } from './ErrorNotice';
import type { ErrorInfo } from '../types';

vi.mock('../api', () => ({ fetchHiddenSettingsTabs: vi.fn(), upgradeYtdlp: vi.fn(), fetchYtdlpUpdate: vi.fn() }));

const RAW = "ERROR: [youtube] abc: Sign in to confirm you're not a bot.";
const info = (action: ErrorInfo['action']): ErrorInfo => ({ code: 'x', title: 'What happened', hint: 'What to do.', action });
const cookies = info({ kind: 'settings', tab: 'cookies', label: 'Update cookies' });
const upgrade = info({ kind: 'upgrade_ytdlp', label: 'Upgrade yt-dlp' });

const Where = () => <output data-testid="at">{useLocation().pathname}</output>;
const show = (props: Partial<React.ComponentProps<typeof ErrorNotice>> = {}) =>
  renderWithClient(<><ErrorNotice error={RAW} unlocked={false} {...props} /><Where /></>, { router: true });

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.fetchHiddenSettingsTabs).mockResolvedValue([]);
});
afterEach(() => vi.unstubAllGlobals());

describe('ErrorNotice - what it says', () => {
  it('leads with the plain words and keeps the original under Details', () => {
    show({ info: cookies });
    expect(screen.getByText('What happened')).toBeInTheDocument();
    expect(screen.getByText('What to do.')).toBeInTheDocument();
    expect(screen.queryByText(RAW)).toBeNull();
    const details = screen.getByRole('button', { name: 'Details' });
    expect(details).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(details);
    expect(details).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText(RAW)).toBeInTheDocument();
  });

  it('an error nobody recognised is shown as it is, with nothing added', () => {
    show({ info: null });
    expect(screen.getByText(RAW)).toBeInTheDocument();
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('a long unrecognised one is cut, whole under Details and shown once', () => {
    const long = 'odd '.repeat(60).trim();
    show({ error: long });
    expect(screen.getByText(long)).toHaveClass('line-clamp-2');
    fireEvent.click(screen.getByRole('button', { name: 'Details' }));
    expect(screen.getAllByText(long)).toHaveLength(1);
    expect(screen.getByText(long).tagName).toBe('PRE');
  });

  it('an attempt that is over gets a note, no advice and no button', async () => {
    show({ info: info({ kind: 'retry', label: 'Retry' }), past: true, onRetry: vi.fn() });
    expect(screen.getByText('An earlier attempt failed: What happened')).toBeInTheDocument();
    expect(screen.queryByText('What to do.')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
  });
});

describe('ErrorNotice - copying', () => {
  const openAndCopy = () => {
    show({ info: cookies });
    fireEvent.click(screen.getByRole('button', { name: 'Details' }));
    fireEvent.click(screen.getByRole('button', { name: 'Copy' }));
  };

  it('uses the clipboard where there is one', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    openAndCopy();
    expect(await screen.findByText('Copied')).toBeInTheDocument();
    expect(writeText).toHaveBeenCalledWith(RAW);
  });

  it('works over plain http too, and says when it could not', async () => {
    vi.stubGlobal('navigator', { ...navigator, clipboard: undefined });
    let copied = '';
    document.execCommand = vi.fn(() => { copied = (document.activeElement as HTMLTextAreaElement).value; return true; });
    openAndCopy();
    expect(await screen.findByText('Copied')).toBeInTheDocument();
    expect(copied).toBe(RAW);
    expect(document.querySelector('textarea')).toBeNull();

    const toasts = captureToasts();
    vi.mocked(document.execCommand).mockReturnValue(false);
    fireEvent.click(screen.getByRole('button', { name: 'Copied' }));
    await waitFor(() => expect(toasts.titles()).toEqual(['Copy failed']));
    toasts.stop();
  });
});

describe('ErrorNotice - the button', () => {
  it('opens the settings tab that fixes it', async () => {
    const onLeave = vi.fn();
    show({ info: cookies, onLeave });
    fireEvent.click(await screen.findByRole('button', { name: 'Update cookies' }));
    expect(onLeave).toHaveBeenCalled();
    expect(screen.getByTestId('at')).toHaveTextContent('/settings/cookies');
  });

  it('is left out while that tab is hidden, or until that is known', async () => {
    vi.mocked(api.fetchHiddenSettingsTabs).mockResolvedValue(['cookies']);
    show({ info: cookies });
    expect(screen.queryByRole('button', { name: 'Update cookies' })).toBeNull();
    await waitFor(() => expect(api.fetchHiddenSettingsTabs).toHaveBeenCalled());
    await new Promise(r => setTimeout(r, 20));
    expect(screen.queryByRole('button', { name: 'Update cookies' })).toBeNull();
    expect(screen.getByText('What to do.')).toBeInTheDocument();
  });

  it('comes back with the secured view unlocked', async () => {
    vi.mocked(api.fetchHiddenSettingsTabs).mockResolvedValue(['cookies']);
    show({ info: cookies, unlocked: true });
    expect(await screen.findByRole('button', { name: 'Update cookies' })).toBeInTheDocument();
  });

  it('offers retry and another quality only where they exist', () => {
    const onRetry = vi.fn();
    const { unmount } = show({ info: info({ kind: 'retry', label: 'Retry' }), onRetry, retryLabel: 'Check again' });
    fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
    expect(onRetry).toHaveBeenCalledOnce();
    unmount();
    show({ info: info({ kind: 'quality', label: 'Choose another quality' }) });
    expect(screen.queryByRole('button', { name: 'Choose another quality' })).toBeNull();
  });

  it('starts the yt-dlp update, follows it, and says how it went once', async () => {
    const toasts = captureToasts();
    const state = (over: Partial<api.YtdlpUpdate>): api.YtdlpUpdate => ({
      running: false, phase: null, target: null, waiting_for: 0, last: null, last_update: null, skipped: null, ...over,
    });
    const last = { status: 'updated' as const, message: 'updated 1 -> 2', from: '1', to: '2', at: 'today' };
    vi.mocked(api.upgradeYtdlp).mockResolvedValue({ ...state({ running: true, phase: 'checking' }), started: true });
    vi.mocked(api.fetchYtdlpUpdate).mockResolvedValue(state({ last }));
    show({ info: upgrade });
    expect(api.fetchYtdlpUpdate).not.toHaveBeenCalled();   // a failed row doesn't poll
    fireEvent.click(await screen.findByRole('button', { name: 'Upgrade yt-dlp' }));
    await waitFor(() => expect(toasts.titles()).toEqual(['Updating yt-dlp', 'yt-dlp updated']), { timeout: 4000 });
    expect(await screen.findByRole('button', { name: 'Upgrade yt-dlp' })).toBeEnabled();
    announceUpdate(last);
    expect(toasts.titles()).toHaveLength(2);

    vi.mocked(api.upgradeYtdlp).mockRejectedValue(new Error('no answer'));
    fireEvent.click(screen.getByRole('button', { name: 'Upgrade yt-dlp' }));
    await waitFor(() => expect(toasts.titles().at(-1)).toBe("Couldn't start the yt-dlp update"));
    toasts.stop();
  });

  it('the upgrade is as hidden as the Jobs tab it belongs to', async () => {
    vi.mocked(api.fetchHiddenSettingsTabs).mockResolvedValue(['jobs']);
    show({ info: upgrade });
    await new Promise(r => setTimeout(r, 20));
    expect(screen.queryByRole('button', { name: 'Upgrade yt-dlp' })).toBeNull();
  });
});
