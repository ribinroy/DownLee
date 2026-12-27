import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, fireEvent } from '@testing-library/react';
import { fetchDiskGuard, type GuardedDisk } from '../api/diskGuard';
import { makeStats } from '../test/fixtures';
import { renderWithClient } from '../test/queryWrapper';
import { ToDownloadPill } from './ToDownloadPill';

vi.mock('../api/diskGuard', () => ({ fetchDiskGuard: vi.fn(), saveDiskGuard: vi.fn() }));

const GB = 1024 ** 3;
const disk = (over: Partial<GuardedDisk>): GuardedDisk => ({
  path: '/mnt/a', readable: true, total: 1000 * GB, free: 400 * GB, sources: [], override: null, min_free: 10 * GB,
  resume_at: 11 * GB, low: false, running: 0, to_come: 0, holding: 0, queue_bytes: 0, queue_unsized: 0, ...over,
});
const stats = makeStats({ remaining_bytes: 100 * GB, running_bytes: 100 * GB, running_count: 1 });
const button = () => screen.getByRole('button', { name: /^To download/ });

beforeEach(() => {
  vi.mocked(fetchDiskGuard).mockReset().mockResolvedValue({
    enabled: true, min_free: 10 * GB, default_min_free: 10 * GB,
    disks: [
      disk({ queue_bytes: 100 * GB, queue_unsized: 1 }),
      disk({ path: '/', free: 20 * GB, queue_bytes: 50 * GB }),
      disk({ path: '/mnt/unplugged', readable: false, total: null, free: null }),
    ],
  });
});

describe('ToDownloadPill', () => {
  it('reads no disk until it is opened, then shows free now and after per disk', async () => {
    renderWithClient(<ToDownloadPill stats={stats} showSecured={false} />);
    expect(button()).toHaveTextContent('100.00 GB');
    expect(fetchDiskGuard).not.toHaveBeenCalled();
    fireEvent.click(button());
    expect(await screen.findByText('/mnt/a')).toBeInTheDocument();
    expect(fetchDiskGuard).toHaveBeenCalledWith(false);
    expect(screen.getByText('400.00 GB free now')).toBeInTheDocument();
    expect(screen.getByText('300.00 GB after')).toBeInTheDocument();
    expect(screen.getByText('plus 1 of unknown size')).toBeInTheDocument();
    expect(screen.getByText('System disk')).toBeInTheDocument();
    expect(screen.getByText('30.00 GB short')).toBeInTheDocument();
    expect(screen.queryByText('/mnt/unplugged')).toBeNull();
  });

  it('says when downloads are put off to a set time', async () => {
    renderWithClient(<ToDownloadPill stats={makeStats({ ...stats, scheduled_count: 2, scheduled_bytes: 5 * GB })} showSecured={false} />);
    expect(button()).toHaveAccessibleName(/2 scheduled for later: 5\.00 GB/);
    expect(button()).toHaveTextContent('100.00 GB2');
    fireEvent.click(button());
    expect(screen.getByText('The space below counts those too')).toBeInTheDocument();
  });

  it('a tap toggles it, a tap elsewhere or Escape closes it', () => {
    renderWithClient(<ToDownloadPill stats={stats} showSecured={false} />);
    fireEvent.click(button());
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    fireEvent.click(button());
    expect(screen.queryByRole('dialog')).toBeNull();
    fireEvent.click(button());
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole('dialog')).toBeNull();
    fireEvent.click(button());
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('says so when the disks cannot be read', async () => {
    vi.mocked(fetchDiskGuard).mockRejectedValue(new Error('nope'));
    renderWithClient(<ToDownloadPill stats={stats} showSecured={false} />);
    fireEvent.click(button());
    expect(await screen.findByText("Couldn't read the disks")).toBeInTheDocument();
  });
});
