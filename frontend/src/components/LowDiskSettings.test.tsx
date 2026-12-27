import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { screen, fireEvent, waitFor, within } from '@testing-library/react';
import * as api from '../api/diskGuard';
import { renderWithClient } from '../test/queryWrapper';
import { captureToasts } from '../test/toasts';
import { LowDiskSettings } from './LowDiskSettings';

vi.mock('../api/diskGuard', () => ({ fetchDiskGuard: vi.fn(), saveDiskGuard: vi.fn() }));
const layout = { showSecured: false };
vi.mock('./Layout', () => ({ useLayoutContext: () => layout }));

const GB = 1024 ** 3;
const disk = (over: Partial<api.GuardedDisk> = {}): api.GuardedDisk => ({
  path: '/mnt/a', readable: true, total: 100 * GB, free: 50 * GB, sources: ['telegram'], override: null,
  min_free: 10 * GB, resume_at: 11 * GB, low: false, running: 0, to_come: 0, holding: 0, queue_bytes: 0, queue_unsized: 0, ...over,
});
const state = (over: Partial<api.DiskGuardState> = {}): api.DiskGuardState => ({
  enabled: true, min_free: 10 * GB, default_min_free: 10 * GB, disks: [disk()], ...over,
});

let toasts: ReturnType<typeof captureToasts>;
beforeEach(() => {
  vi.resetAllMocks();
  layout.showSecured = false;
  toasts = captureToasts();
});
afterEach(() => { toasts.stop(); });

const show = async (s: api.DiskGuardState) => {
  vi.mocked(api.fetchDiskGuard).mockResolvedValue(s);
  vi.mocked(api.saveDiskGuard).mockResolvedValue(s);
  renderWithClient(<LowDiskSettings />);
  await screen.findByRole('switch', { name: 'Low-disk protection' });
};
const card = (path: string) => within(screen.getByRole('listitem', { name: path }));
const type = (input: HTMLElement, value: string) => {
  fireEvent.change(input, { target: { value } });
  fireEvent.blur(input);
};

describe('LowDiskSettings', () => {
  it('shows each disk: space, what lands there, and what it holds', async () => {
    await show(state({ disks: [
      disk({ running: 2, to_come: 5 * GB }),
      disk({ path: '/mnt/b', free: 9 * GB, low: true, holding: 3, sources: [] }),
      disk({ path: '/mnt/gone', readable: false, total: null, free: null, override: 5 * GB }),
    ] }));
    expect(card('/mnt/a').getByText('OK')).toBeInTheDocument();
    expect(card('/mnt/a').getByText('50.00 GB free of 100.00 GB · 2 downloading, 5.00 GB to come')).toBeInTheDocument();
    expect(card('/mnt/a').getByText('telegram')).toBeInTheDocument();
    expect(card('/mnt/b').getByText('Low · 3 on hold')).toBeInTheDocument();
    expect(card('/mnt/b').getByText(/starts again at 11.00 GB/)).toBeInTheDocument();
    expect(card('/mnt/gone').getByText("Can't be read")).toBeInTheDocument();
  });

  it('switches off, and changes the default', async () => {
    await show(state());
    fireEvent.click(screen.getByRole('switch'));
    await waitFor(() => expect(api.saveDiskGuard).toHaveBeenCalledWith({ enabled: false }, false));
    type(screen.getByRole('textbox', { name: 'Keep free on every disk (GB)' }), '25');
    await waitFor(() => expect(api.saveDiskGuard).toHaveBeenCalledWith({ min_free: 25 * GB }, false));
  });

  it("sets a disk's own minimum and drops it again", async () => {
    await show(state({ disks: [disk(), disk({ path: '/mnt/b', override: 50 * GB, min_free: 50 * GB })] }));
    expect(card('/mnt/a').queryByRole('button', { name: /use default/i })).toBeNull();
    type(card('/mnt/a').getByRole('textbox'), '2.5');
    await waitFor(() => expect(api.saveDiskGuard).toHaveBeenCalledWith({ disks: { '/mnt/a': 2.5 * GB } }, false));
    fireEvent.click(card('/mnt/b').getByRole('button', { name: /use default/i }));
    await waitFor(() => expect(api.saveDiskGuard).toHaveBeenCalledWith({ disks: { '/mnt/b': null } }, false));
  });

  it('puts back what is not a size, and saves nothing for an unchanged or abandoned edit', async () => {
    await show(state());
    const input = card('/mnt/a').getByRole('textbox');
    type(input, 'lots');
    expect(input).toHaveValue('10');
    expect(toasts.titles()).toEqual(['Not a size']);
    type(input, '10');
    fireEvent.change(input, { target: { value: '99' } });
    fireEvent.keyDown(input, { key: 'Escape' });
    fireEvent.blur(input);
    expect(input).toHaveValue('10');
    expect(api.saveDiskGuard).not.toHaveBeenCalled();
  });

  it('a refused save is a toast', async () => {
    await show(state());
    vi.mocked(api.saveDiskGuard).mockRejectedValue(new Error('out of range'));
    fireEvent.click(screen.getByRole('switch'));
    await waitFor(() => expect(toasts.toasts[0]).toMatchObject({ title: "Couldn't save", message: 'out of range' }));
  });

  it('says so when the disks cannot be loaded; asks for secured ones once unlocked', async () => {
    layout.showSecured = true;
    vi.mocked(api.fetchDiskGuard).mockRejectedValue(new Error('down'));
    renderWithClient(<LowDiskSettings />);
    expect(await screen.findByText("Couldn't load the disks.")).toBeInTheDocument();
    expect(api.fetchDiskGuard).toHaveBeenCalledWith(true);
    expect(toasts.titles()).toEqual(["Couldn't load the disks"]);
  });
});
