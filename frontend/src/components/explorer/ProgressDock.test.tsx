import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, within, act } from '@testing-library/react';
import type { FileTransfer } from '../../api/files';
import { ProgressDock, deleteTitle, type DeleteOp } from './ProgressDock';

const job = (over: Partial<FileTransfer> = {}): FileTransfer => ({
  id: 'j1', move: false, paths: ['/a/Movies'], dest: '/mnt/hdd/Films', status: 'running',
  total_bytes: 4000, done_bytes: 1000, total_files: 3, done_files: 1, items_total: 1, items_done: 0,
  current_item: '/a/Movies', current_file: null, current_file_size: 0, current_file_done: 0,
  speed: 0, eta: null, started_at: 100, finished_at: null, results: [], errors: [], error: null, acknowledged: false, ...over,
});
const del = (over: Partial<DeleteOp> = {}): DeleteOp => ({
  id: 1, paths: ['/x/a.mkv', '/x/b.srt'], permanent: false, remote: false, startedAt: Date.now(), ...over,
});

afterEach(() => { vi.useRealTimers(); });

describe('deleteTitle', () => {
  it('names one item, counts several, and says trash / permanent / VPS', () => {
    expect(deleteTitle(del())).toBe('Moving 2 items to the trash');
    expect(deleteTitle(del({ paths: ['/x/a.mkv'], permanent: true }))).toBe('Deleting a.mkv');
    expect(deleteTitle(del({ paths: ['vps:/h/far.mkv'], permanent: true, remote: true }))).toBe('Deleting far.mkv on the VPS');
  });
});

describe('ProgressDock', () => {
  it('renders nothing with nothing in flight', () => {
    render(<ProgressDock transfers={[]} deletes={[]} onOpenTransfer={vi.fn()} />);
    expect(screen.queryByTestId('progress-dock')).toBeNull();
  });

  it('a ring per job, filled to its percentage, with the state in the middle; a click opens that job', () => {
    const onOpen = vi.fn();
    render(<ProgressDock onOpenTransfer={onOpen} deletes={[]} transfers={[
      job(), job({ id: 'p', status: 'paused' }), job({ id: 'd', status: 'done', finished_at: 1 }),
      job({ id: 'f', status: 'failed', finished_at: 1 }), job({ id: 'm', move: true, total_bytes: 0, items_total: 4, items_done: 1 }),
    ]} />);
    const rings = within(screen.getByTestId('progress-dock')).getAllByRole('button');
    expect(rings.map(r => r.getAttribute('aria-label'))).toEqual([
      'Copying Movies to Films - 25%', 'Copying Movies to Films - 25%', 'Copied Movies to Films',
      'Copied Movies to Films', 'Moving Movies to Films - 25%',
    ]);
    expect(rings[0]).toHaveTextContent('25%');
    expect(rings[1].querySelector('.text-amber-400')).not.toBeNull();
    expect(rings[2].querySelector('.text-green-400')).not.toBeNull();
    expect(rings[3].querySelector('.text-yellow-400')).not.toBeNull();
    // The progress arc: a quarter done leaves three quarters of the circle dashed off
    const arc = rings[0].querySelectorAll('circle')[1];
    const c = Number(arc.getAttribute('stroke-dasharray'));
    expect(Number(arc.getAttribute('stroke-dashoffset'))).toBeCloseTo(c * 0.75);
    fireEvent.click(rings[4]);
    expect(onOpen).toHaveBeenCalledWith('m');
  });

  it('a delete spins; clicking expands a card with what goes and a running timer, closed by Escape or a click outside', () => {
    vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] });
    vi.setSystemTime(1_000_000);
    render(<div><span>outside</span><ProgressDock transfers={[]} deletes={[del({ startedAt: 1_000_000 - 5000 })]} onOpenTransfer={vi.fn()} /></div>);
    const r = screen.getByRole('button', { name: 'Moving 2 items to the trash' });
    expect(r.querySelector('svg')).toHaveClass('animate-spin');
    expect(r).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(r);
    const card = screen.getByRole('dialog', { name: 'Moving 2 items to the trash' });
    expect(card).toHaveTextContent('Recoverable from the trash folder on this disk · running 0:05');
    expect(within(card).getAllByRole('listitem').map(li => li.textContent)).toEqual(['a.mkv', 'b.srt']);
    act(() => { vi.advanceTimersByTime(2000); });
    expect(card).toHaveTextContent('running 0:07');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    fireEvent.click(r);
    fireEvent.pointerDown(screen.getByText('outside'));
    expect(screen.queryByRole('dialog')).toBeNull();
    fireEvent.click(r);
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('says a permanent and a VPS delete cannot be undone', () => {
    render(<ProgressDock transfers={[]} onOpenTransfer={vi.fn()} deletes={[
      del({ id: 1, permanent: true, paths: ['/x/a'] }), del({ id: 2, permanent: true, remote: true, paths: ['vps:/b'] }),
    ]} />);
    fireEvent.click(screen.getByRole('button', { name: 'Deleting a' }));
    expect(screen.getByRole('dialog')).toHaveTextContent('Permanent ·');
    fireEvent.click(screen.getByRole('button', { name: 'Deleting b on the VPS' }));
    expect(screen.getByRole('dialog')).toHaveTextContent('Permanent - the VPS has no trash');
  });
});
