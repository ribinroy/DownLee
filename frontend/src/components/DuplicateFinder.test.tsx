import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { screen, fireEvent, waitFor, within } from '@testing-library/react';
import * as api from '../api';
import * as dup from '../api/duplicates';
import { renderWithClient } from '../test/queryWrapper';
import { captureToasts } from '../test/toasts';
import { DuplicateFinder } from './DuplicateFinder';

vi.mock('../api', async (orig) => ({ ...(await orig<typeof api>()), browseLocal: vi.fn() }));
vi.mock('../api/duplicates', () => ({
  fetchDuplicateStatus: vi.fn(), startDuplicateScan: vi.fn(), cancelDuplicateScan: vi.fn(),
  fetchDuplicateResults: vi.fn(), deleteDuplicates: vi.fn(),
}));
const layout = vi.hoisted(() => ({ showSecured: false }));
vi.mock('./Layout', () => ({ useLayoutContext: () => layout }));

const MB = 1024 * 1024;
const scan = (over: Partial<dup.DuplicateScan> = {}): dup.DuplicateScan => ({
  id: 's1', phase: 'done', running: false, folders: ['/mnt/a'], min_size: 50 * MB, current: null,
  seen_files: 10, seen_dirs: 2, done_files: 0, total_files: 0, done_bytes: 0, total_bytes: 0, speed: null, eta: null,
  found: 1, skipped: { unreadable: 0, changed: 0, recent: 0, busy: 0 }, error: null, started_at: 1, finished_at: 2, ...over });
const status = (over: Partial<dup.DuplicateStatus> = {}): dup.DuplicateStatus => ({
  scan: null, defaults: [{ path: '/mnt/a', sources: ['vps'] }, { path: '/mnt/b', sources: ['telegram'] }],
  default_min_size: 50 * MB, readonly: false, ...over });
const copy = (path: string, year: number, over: Partial<dup.DuplicateCopy> = {}): dup.DuplicateCopy => ({
  path, name: path.split('/').pop()!, folder: path.slice(0, path.lastIndexOf('/')),
  modified: `${year}-01-01T00:00:00Z`, links: [], link_count: 1, deletable: true, ...over });
const film: dup.DuplicateGroup = { id: 'g1', size: 700 * MB, reclaimable: 1400 * MB,
  copies: [copy('/mnt/a/old.mkv', 2020), copy('/mnt/b/new.mkv', 2024), copy('/mnt/b/mid.mkv', 2022)] };
const results = (groups: dup.DuplicateGroup[], over: Partial<dup.DuplicateResults> = {}): dup.DuplicateResults => ({
  scan_id: 's1', groups, total: groups.length, files: 3, reclaimable: 1400 * MB, ...over });

const open = () => renderWithClient(<DuplicateFinder />, { router: true });
const box = (path: string) => screen.getByRole('checkbox', { name: `Delete ${path}` });
const bar = () => within(screen.getByTestId('duplicate-selection'));

let toasts: ReturnType<typeof captureToasts>;
beforeEach(() => {
  vi.resetAllMocks();
  layout.showSecured = false;
  toasts = captureToasts();
  vi.mocked(dup.fetchDuplicateStatus).mockResolvedValue(status({ scan: scan() }));
  vi.mocked(dup.fetchDuplicateResults).mockResolvedValue(results([film]));
});
afterEach(() => toasts.stop());

describe('DuplicateFinder - scanning', () => {
  it("starts on DownLee's folders and scans the ones left ticked", async () => {
    vi.mocked(dup.fetchDuplicateStatus).mockResolvedValue(status());
    vi.mocked(dup.startDuplicateScan).mockResolvedValue({ id: 's1' });
    open();
    fireEvent.click(await screen.findByRole('checkbox', { name: /\/mnt\/b/ }));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: String(100 * MB) } });
    fireEvent.click(screen.getByRole('button', { name: 'Find duplicates' }));
    await waitFor(() => expect(dup.startDuplicateScan).toHaveBeenCalledWith(['/mnt/a'], 100 * MB, false));
    expect(dup.fetchDuplicateResults).not.toHaveBeenCalled();
  });

  it('takes any folder from the picker, and needs at least one', async () => {
    vi.mocked(dup.fetchDuplicateStatus).mockResolvedValue(status({ defaults: [] }));
    vi.mocked(dup.startDuplicateScan).mockRejectedValue(new Error('A scan is already running'));
    vi.mocked(api.browseLocal).mockResolvedValue({
      path: '/mnt', parent: '/', entries: [{ name: 'Films', path: '/mnt/Films', is_dir: true }],
    } as unknown as Awaited<ReturnType<typeof api.browseLocal>>);
    open();
    expect(await screen.findByRole('button', { name: 'Find duplicates' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Add a folder' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Films' }));
    fireEvent.click(screen.getByRole('button', { name: /Add 1 selected/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Find duplicates' }));
    await waitFor(() => expect(dup.startDuplicateScan).toHaveBeenCalledWith(['/mnt/Films'], 50 * MB, false));
    await waitFor(() => expect(toasts.toasts.at(-1)?.message).toBe('A scan is already running'));
  });

  it('shows a running scan found on load, stops it, and announces the end', async () => {
    vi.mocked(dup.fetchDuplicateStatus).mockResolvedValue(status({ scan: scan({
      phase: 'hashing', running: true, done_bytes: 25 * MB, total_bytes: 100 * MB, speed: 5 * MB, eta: 15, current: '/mnt/a/x', finished_at: null }) }));
    vi.mocked(dup.cancelDuplicateScan).mockImplementation(async () => {
      vi.mocked(dup.fetchDuplicateStatus).mockResolvedValue(status({ scan: scan({ phase: 'cancelled' }) }));
      return { cancelled: true };
    });
    open();
    expect(await screen.findByRole('progressbar')).toHaveAttribute('aria-valuenow', '25');
    expect(screen.getByText(/25\.00 MB of 100\.00 MB · 5\.00 MB\/s · 15s left · 1 group so far/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Scan again/ })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    expect(await screen.findByText(/stopped early/)).toBeInTheDocument();
    await waitFor(() => expect(toasts.titles()).toContain('Scan stopped'));
  });

  it('says why the last scan failed', async () => {
    vi.mocked(dup.fetchDuplicateStatus).mockResolvedValue(status({ scan: scan({ phase: 'failed', error: 'db gone' }) }));
    open();
    expect(await screen.findByText('The last scan failed: db gone')).toBeInTheDocument();
    expect(dup.fetchDuplicateResults).not.toHaveBeenCalled();
  });
});

describe('DuplicateFinder - results', () => {
  it('lists the copies with a link into the explorer, nothing ticked', async () => {
    open();
    expect(await screen.findByText(/1\.37 GB could be freed · 1 group, 3 files/)).toBeInTheDocument();
    expect(box('/mnt/a/old.mkv')).not.toBeChecked();
    expect(screen.getByRole('link', { name: 'Open /mnt/a/old.mkv in the file explorer' }))
      .toHaveAttribute('href', '/files?path=%2Fmnt%2Fa&select=%2Fmnt%2Fa%2Fold.mkv');
    expect(screen.getByTestId('duplicate-selection')).toHaveAttribute('inert');
    expect(dup.deleteDuplicates).not.toHaveBeenCalled();
  });

  it('the last copy of a group cannot be ticked', async () => {
    open();
    await screen.findByText('old.mkv');
    fireEvent.click(box('/mnt/a/old.mkv'));
    fireEvent.click(box('/mnt/b/new.mkv'));
    expect(box('/mnt/b/mid.mkv')).toBeDisabled();
    fireEvent.click(box('/mnt/a/old.mkv'));
    expect(box('/mnt/b/mid.mkv')).toBeEnabled();
  });

  it('a hard-linked copy cannot be ticked, and says why', async () => {
    vi.mocked(dup.fetchDuplicateResults).mockResolvedValue(results([{ ...film,
      copies: [copy('/l', 2020, { deletable: false, link_count: 2, links: ['/l2'] }), copy('/m', 2021)] }]));
    open();
    expect(await screen.findByText(/2 hard links/)).toBeInTheDocument();
    expect(box('/l')).toBeDisabled();
  });

  it('"all but the oldest" only ticks; the trash needs a confirm and frees nothing yet', async () => {
    vi.mocked(dup.deleteDuplicates).mockResolvedValue({
      results: [{ path: '/mnt/b/new.mkv', trashed: true }],
      errors: [{ path: '/mnt/b/mid.mkv', error: 'Not deleted: it has changed since the scan' }], bytes: 700 * MB, freed: 0 });
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'the oldest' }));
    expect(box('/mnt/a/old.mkv')).not.toBeChecked();
    expect(box('/mnt/b/new.mkv')).toBeChecked();
    expect(dup.deleteDuplicates).not.toHaveBeenCalled();
    fireEvent.click(bar().getByRole('button', { name: 'Delete…' }));
    expect(screen.getByText(/still take up space until the trash is emptied/)).toBeInTheDocument();
    expect(dup.deleteDuplicates).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Move to trash' }));
    await waitFor(() => expect(dup.deleteDuplicates).toHaveBeenCalled());
    expect(vi.mocked(dup.deleteDuplicates).mock.calls[0][0]).toEqual({
      scanId: 's1', paths: ['/mnt/b/new.mkv', '/mnt/b/mid.mkv'], permanent: false, includeHidden: false });
    await waitFor(() => expect(toasts.titles()).toEqual(['Moved to trash', '1 file not deleted']));
    expect(toasts.toasts[0].message).toMatch(/once the trash is emptied/);
    expect(toasts.toasts[1].message).toBe('mid.mkv: Not deleted: it has changed since the scan');
    expect(box('/mnt/b/new.mkv')).not.toBeChecked();
  });

  it('permanent is a separate button, and cancelling deletes nothing', async () => {
    vi.mocked(dup.deleteDuplicates).mockResolvedValue({ results: [{ path: '/mnt/a/old.mkv' }], errors: [], bytes: 700 * MB, freed: 700 * MB });
    open();
    await screen.findByText('old.mkv');
    fireEvent.click(box('/mnt/a/old.mkv'));
    fireEvent.click(bar().getByRole('button', { name: 'Delete…' }));
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(dup.deleteDuplicates).not.toHaveBeenCalled();
    fireEvent.click(bar().getByRole('button', { name: 'Delete…' }));
    fireEvent.click(screen.getByRole('button', { name: 'Delete permanently' }));
    await waitFor(() => expect(vi.mocked(dup.deleteDuplicates).mock.calls[0]?.[0].permanent).toBe(true));
    await waitFor(() => expect(toasts.toasts[0]?.message).toBe('1 file · 700.00 MB freed'));
  });

  it('keeps the copies of a picked folder', async () => {
    vi.mocked(api.browseLocal).mockResolvedValue({
      path: '/mnt', parent: '/', entries: [{ name: 'b', path: '/mnt/b', is_dir: true }],
    } as unknown as Awaited<ReturnType<typeof api.browseLocal>>);
    open();
    fireEvent.click(await screen.findByRole('button', { name: /those in a folder/ }));
    fireEvent.click(await screen.findByRole('button', { name: 'b' }));
    fireEvent.click(screen.getByRole('button', { name: 'Use this folder' }));
    expect(box('/mnt/a/old.mkv')).toBeChecked();
    expect(box('/mnt/b/new.mkv')).not.toBeChecked();
  });

  it('a filter asks the server and drops the selection', async () => {
    open();
    await screen.findByText('old.mkv');
    fireEvent.click(box('/mnt/a/old.mkv'));
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'film' } });
    await waitFor(() => expect(dup.fetchDuplicateResults).toHaveBeenLastCalledWith({ includeHidden: false, search: 'film', offset: 0, limit: 30 }));
    await screen.findByText('old.mkv');
    expect(box('/mnt/a/old.mkv')).not.toBeChecked();
  });

  it('loads more groups on request', async () => {
    const second = { ...film, id: 'g2', copies: [copy('/x/1', 2020), copy('/x/2', 2021)] };
    vi.mocked(dup.fetchDuplicateResults).mockImplementation(async ({ offset }) => results(offset ? [second] : [film], { total: 2 }));
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Show more (1 of 2)' }));
    await waitFor(() => expect(box('/x/1')).toBeInTheDocument());
    expect(screen.queryByRole('button', { name: /Show more/ })).toBeNull();
  });

  it('in read-only mode nothing can be ticked', async () => {
    vi.mocked(dup.fetchDuplicateStatus).mockResolvedValue(status({ scan: scan(), readonly: true }));
    open();
    await screen.findByText('old.mkv');
    expect(box('/mnt/a/old.mkv')).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'the oldest' })).toBeNull();
  });

  it('asks with the secured view when it is unlocked', async () => {
    layout.showSecured = true;
    open();
    await screen.findByText('old.mkv');
    expect(dup.fetchDuplicateStatus).toHaveBeenCalledWith(true);
    expect(vi.mocked(dup.fetchDuplicateResults).mock.calls[0][0].includeHidden).toBe(true);
  });
});
