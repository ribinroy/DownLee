import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, fireEvent, waitFor, within } from '@testing-library/react';
import * as api from '../api/mediaServers';
import { qk } from '../api/queryKeys';
import { renderWithClient } from '../test/queryWrapper';
import { captureToasts } from '../test/toasts';
import { MediaServersSettings } from './MediaServersSettings';

vi.mock('../api/mediaServers', () => ({
  fetchMediaServers: vi.fn(), saveMediaServer: vi.fn(), deleteMediaServer: vi.fn(),
  testMediaServer: vi.fn(), refreshMediaServer: vi.fn(),
}));

const blank = (kind: api.MediaServerKind): api.MediaServer => ({
  kind, configured: false, url: '', has_token: false, enabled: false,
  full_scan_fallback: true, path_mappings: [], last: null, pending: 0,
});
const saved: api.MediaServer = {
  ...blank('jellyfin'), configured: true, url: 'http://box:8096', has_token: true, enabled: true,
};
const ok: api.MediaServerOutcome = { at: '2026-12-01T10:00:00Z', status: 'ok', message: '1 path refreshed', scope: 'paths' };

async function show(jellyfin: api.MediaServer = blank('jellyfin')) {
  vi.mocked(api.fetchMediaServers).mockResolvedValue([jellyfin, blank('plex')]);
  const view = renderWithClient(<MediaServersSettings />);
  return { ...view, card: within(await screen.findByRole('region', { name: 'Jellyfin' })) };
}
const type = (el: HTMLElement, value: string) => fireEvent.change(el, { target: { value } });

beforeEach(() => { vi.resetAllMocks(); });

describe('MediaServersSettings', () => {
  it('shows a card per server; an unconfigured one has only the form', async () => {
    const { card } = await show();
    expect(screen.getByRole('region', { name: 'Plex' })).toBeInTheDocument();
    expect(card.queryByRole('switch')).toBeNull();
    expect(card.queryByRole('button', { name: 'Refresh now' })).toBeNull();
    expect(card.getByRole('button', { name: 'Save' })).toBeDisabled();
    expect(card.getByRole('button', { name: 'Test connection' })).toBeDisabled();
  });

  it('saves address, key and mapping, then forgets the typed key', async () => {
    const { toasts } = captureToasts();
    const { card } = await show();
    type(card.getByLabelText('Address'), ' http://box:8096 ');
    type(card.getByLabelText('API key'), 'k1');
    fireEvent.click(card.getByRole('button', { name: 'Add a mapping' }));
    type(card.getByLabelText('DownLee folder 1'), '/mnt/m');
    type(card.getByLabelText('Jellyfin folder 1'), '/data');
    vi.mocked(api.saveMediaServer).mockResolvedValue({ ...saved, path_mappings: [{ from: '/mnt/m', to: '/data' }] });
    fireEvent.click(card.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.saveMediaServer).toHaveBeenCalledWith('jellyfin', {
      url: 'http://box:8096', token: 'k1', full_scan_fallback: true, path_mappings: [{ from: '/mnt/m', to: '/data' }],
    }));
    expect(await card.findByRole('switch')).toHaveAttribute('aria-checked', 'true');
    expect(card.getByLabelText('API key')).toHaveValue('');
    expect(card.getByLabelText('API key')).toHaveAttribute('type', 'password');
    expect(toasts.map(t => t.title)).toEqual(['Jellyfin saved']);
  });

  it('a blank key is left out, so the stored one stays; mappings can be removed', async () => {
    const { card } = await show({ ...saved, path_mappings: [{ from: '/a', to: '/b' }] });
    fireEvent.click(card.getByRole('button', { name: 'Remove mapping 1' }));
    fireEvent.click(card.getByRole('checkbox'));
    vi.mocked(api.saveMediaServer).mockResolvedValue(saved);
    fireEvent.click(card.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.saveMediaServer).toHaveBeenCalledWith('jellyfin', {
      url: 'http://box:8096', full_scan_fallback: false, path_mappings: [],
    }));
  });

  it('a failed save is a toast and keeps the form', async () => {
    const { toasts } = captureToasts();
    const { card } = await show(saved);
    type(card.getByLabelText('Address'), 'http://new');
    vi.mocked(api.saveMediaServer).mockRejectedValue(new Error('Enter the API key again for a new address'));
    fireEvent.click(card.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(toasts[0]).toMatchObject({
      type: 'error', title: 'Could not save Jellyfin', message: 'Enter the API key again for a new address',
    }));
    expect(card.getByLabelText('Address')).toHaveValue('http://new');
  });

  it('the switch saves on its own and leaves typed text alone', async () => {
    const { card } = await show(saved);
    type(card.getByLabelText('Address'), 'http://typing');
    vi.mocked(api.saveMediaServer).mockResolvedValue({ ...saved, enabled: false });
    fireEvent.click(card.getByRole('switch'));
    await waitFor(() => expect(card.getByRole('switch')).toHaveAttribute('aria-checked', 'false'));
    expect(api.saveMediaServer).toHaveBeenCalledWith('jellyfin', { enabled: false });
    expect(card.getByLabelText('Address')).toHaveValue('http://typing');
  });

  it('a poll updates the outcome without touching the form', async () => {
    const { card, client } = await show(saved);
    expect(card.getByText('Not refreshed yet')).toBeInTheDocument();
    type(card.getByLabelText('Address'), 'http://typing');
    client.setQueryData(qk.mediaServers(), [{ ...saved, last: ok, pending: 2 }, blank('plex')]);
    expect(await card.findByText('1 path refreshed')).toBeInTheDocument();
    expect(card.getByText('OK')).toBeInTheDocument();
    expect(card.getByText('2 changes waiting for the next refresh')).toBeInTheDocument();
    expect(card.getByLabelText('Address')).toHaveValue('http://typing');
  });

  it('tests the form and shows the result beside the button, until the form changes', async () => {
    const { card } = await show(saved);
    vi.mocked(api.testMediaServer).mockResolvedValue({
      success: true, name: 'den', version: '10.11.0', libraries: [{ name: 'Movies', paths: ['/media/movies'] }],
    });
    fireEvent.click(card.getByRole('button', { name: 'Test connection' }));
    expect(await card.findByText('Connected to den (10.11.0)')).toBeInTheDocument();
    expect(api.testMediaServer).toHaveBeenCalledWith('jellyfin', { url: 'http://box:8096' });
    expect(card.getByText('/media/movies')).toBeInTheDocument();
    type(card.getByLabelText('API key'), 'other');
    await waitFor(() => expect(card.queryByText(/^Connected/)).toBeNull());

    vi.mocked(api.testMediaServer).mockResolvedValue({ success: false, error: 'It rejected the API key' });
    fireEvent.click(card.getByRole('button', { name: 'Test connection' }));
    expect(await card.findByText('It rejected the API key')).toBeInTheDocument();
    vi.mocked(api.testMediaServer).mockRejectedValue(new Error('Request failed (500)'));
    fireEvent.click(card.getByRole('button', { name: 'Test connection' }));
    expect(await card.findByText('Request failed (500)')).toBeInTheDocument();
  });

  it('Refresh now reports how it went', async () => {
    const { toasts } = captureToasts();
    const { card } = await show(saved);
    vi.mocked(api.refreshMediaServer).mockResolvedValue({ ...saved, last: { ...ok, message: 'Full library scan started' } });
    fireEvent.click(card.getByRole('button', { name: 'Refresh now' }));
    expect(await card.findByText('Full library scan started')).toBeInTheDocument();
    vi.mocked(api.refreshMediaServer).mockResolvedValue({ ...saved, last: { ...ok, status: 'error', message: 'Connection refused' } });
    fireEvent.click(card.getByRole('button', { name: 'Refresh now' }));
    expect(await card.findByText('Failed')).toBeInTheDocument();
    await waitFor(() => expect(toasts.map(t => [t.type, t.title])).toEqual([
      ['success', 'Jellyfin is refreshing'], ['error', 'Could not refresh Jellyfin']]));
  });

  it('removing asks first and empties the form', async () => {
    const { card } = await show(saved);
    vi.mocked(api.deleteMediaServer).mockResolvedValue(blank('jellyfin'));
    fireEvent.click(card.getByRole('button', { name: 'Remove' }));
    expect(api.deleteMediaServer).not.toHaveBeenCalled();
    const dialog = screen.getByRole('heading', { name: 'Remove Jellyfin?' }).closest('.bg-slate-800') as HTMLElement;
    fireEvent.click(within(dialog).getByRole('button', { name: 'Remove' }));
    await waitFor(() => expect(card.getByLabelText('Address')).toHaveValue(''));
    expect(api.deleteMediaServer).toHaveBeenCalledWith('jellyfin');
  });

  it('a failed load is a toast and says so in place', async () => {
    const { toasts } = captureToasts();
    vi.mocked(api.fetchMediaServers).mockRejectedValue(new Error('boom'));
    renderWithClient(<MediaServersSettings />);
    expect(await screen.findByText("Couldn't load the media servers.")).toBeInTheDocument();
    expect(toasts[0]).toMatchObject({ type: 'error', message: 'boom' });
  });
});
