import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { screen, fireEvent, waitFor, within } from '@testing-library/react';
import * as api from '../api/status';
import { renderWithClient } from '../test/queryWrapper';
import { captureToasts } from '../test/toasts';
import { StatusSettings } from './StatusSettings';

vi.mock('../api/status', () => ({ fetchStatus: vi.fn(), checkStatus: vi.fn() }));
const layout = { showSecured: false };
vi.mock('./Layout', () => ({ useLayoutContext: () => layout }));

const NOW = 1_000_000;
const item = (over: Partial<api.StatusItem> = {}): api.StatusItem => ({
  id: 'vps', group: 'connections', label: 'VPS', state: 'ok', message: 'Connected.', detail: null,
  last_error: null, checked_at: NOW - 120, tab: 'vps', checking: false, ...over,
});
const status = (...items: api.StatusItem[]): api.SystemStatus => ({ now: NOW, items });
const TABS = [{ id: 'vps', label: 'VPS Connection' }, { id: 'telegram', label: 'Telegram' }];

let toasts: ReturnType<typeof captureToasts>;
beforeEach(() => {
  vi.resetAllMocks();
  layout.showSecured = false;
  toasts = captureToasts();
});
afterEach(() => { toasts.stop(); });

const show = (tabs = TABS) => renderWithClient(<StatusSettings tabs={tabs} />, { router: true });
const row = async (name: string) => within(await screen.findByRole('listitem', { name }));

describe('StatusSettings', () => {
  it('shows a problem on top, in words, with the tab that fixes it', async () => {
    vi.mocked(api.fetchStatus).mockResolvedValue(status(
      item({ id: 'telegram', label: 'Telegram', tab: 'telegram' }),
      item({ state: 'problem', message: 'It rejected the username or password.', last_error: { at: NOW, message: 'It rejected the username or password.' } }),
    ));
    show();
    const vps = await row('VPS');
    expect(screen.getByRole('status')).toHaveTextContent('1 problem');
    expect(within(screen.getByRole('region', { name: 'Needs attention' })).getByRole('listitem', { name: 'VPS' })).toBeInTheDocument();
    expect(vps.getByText('It rejected the username or password.')).toBeInTheDocument();
    expect(vps.queryByText(/Last error/)).toBeNull();                // it would only repeat the message
    expect(vps.getByText('Checked 2 min ago')).toBeInTheDocument();
    expect(vps.getByRole('link', { name: /Open VPS Connection/ })).toHaveAttribute('href', '/settings/vps');
    expect((await row('Telegram')).queryByRole('link')).toBeNull();
  });

  it('never links to a settings tab that is not shown', async () => {
    vi.mocked(api.fetchStatus).mockResolvedValue(status(item({ state: 'problem', message: 'Down.' })));
    show([]);
    expect((await row('VPS')).queryByRole('link')).toBeNull();
  });

  it('tells working, not set up and switched off apart, and keeps an old error', async () => {
    vi.mocked(api.fetchStatus).mockResolvedValue(status(
      item({ state: 'not_set_up', message: 'No VPS is set up.', checked_at: null }),
      item({ id: 'q', group: 'workers', label: 'Download queue', tab: null, message: 'Starts downloads.', detail: 'v1',
        last_error: { at: NOW - 7200, message: 'database is locked' } }),
      item({ id: 'w', group: 'workers', label: 'Watcher', state: 'off', message: 'Off.', checked_at: null }),
    ));
    show();
    const vps = await row('VPS');
    expect(screen.getByRole('status')).toHaveTextContent('Everything works');
    expect(vps.getByText('Not set up')).toBeInTheDocument();
    expect(vps.getByRole('link', { name: /Set up in VPS Connection/ })).toBeInTheDocument();
    const queue = await row('Download queue');
    expect(queue.getByText('Starts downloads. v1')).toBeInTheDocument();
    expect(queue.getByText('Last error, 2 h ago: database is locked')).toBeInTheDocument();
    expect(queue.getByText('Last ran 2 min ago')).toBeInTheDocument();
    expect((await row('Watcher')).getByText('Switched off')).toBeInTheDocument();
  });

  it('checks again on request, and reports when that fails', async () => {
    vi.mocked(api.fetchStatus).mockResolvedValue(status(item()));
    vi.mocked(api.checkStatus).mockResolvedValueOnce(status(item({ state: 'problem', message: 'Down.' })))
      .mockRejectedValueOnce(new Error('offline'));
    show();
    await row('VPS');
    fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
    expect(await screen.findByText('Down.')).toBeInTheDocument();
    expect(api.checkStatus).toHaveBeenCalledWith(false);
    fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
    await waitFor(() => expect(toasts.titles()).toEqual(["Couldn't check again"]));
    expect(screen.getByText('Down.')).toBeInTheDocument();
  });

  it('asks again by itself while a check is running', async () => {
    vi.mocked(api.fetchStatus)
      .mockResolvedValueOnce(status(item({ state: 'unknown', message: 'Checking…', checking: true, checked_at: null })))
      .mockResolvedValue(status(item()));
    show();
    expect((await row('VPS')).getByLabelText('Checking')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Check again' })).toBeDisabled();
    expect(await screen.findByText('Connected.', undefined, { timeout: 3000 })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Check again' })).toBeEnabled();
  });

  it('says why there is nothing to show, and can try again', async () => {
    vi.mocked(api.fetchStatus).mockRejectedValue(new Error("its database doesn't answer"));
    show();
    expect(await screen.findByText("its database doesn't answer")).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent("Couldn't load the status");
    vi.mocked(api.checkStatus).mockResolvedValue(status(item()));
    fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
    await row('VPS');
  });

  it('includes hidden things once unlocked', async () => {
    layout.showSecured = true;
    vi.mocked(api.fetchStatus).mockResolvedValue(status(item()));
    show();
    await row('VPS');
    expect(api.fetchStatus).toHaveBeenCalledWith(true);
  });
});
