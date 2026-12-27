import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, fireEvent, waitFor } from '@testing-library/react';
import * as api from '../api';
import { renderWithClient } from '../test/queryWrapper';
import { makeDownload, makeQueueState } from '../test/fixtures';
import { captureToasts } from '../test/toasts';
import { toLocalInput } from '../utils/startAt';
import { StartAtModal } from './StartAtModal';

vi.mock('../api', () => ({ fetchQueue: vi.fn(), setStartAt: vi.fn() }));

const download = makeDownload({ message_id: 'w1', status: 'waiting', file: 'first.mkv' });
const inTwoDays = () => { const d = new Date(Date.now() + 48 * 3600_000); d.setSeconds(0, 0); return d; };
const show = (startAt: string | null = null) => {
  const onClose = vi.fn();
  renderWithClient(<StartAtModal download={download} startAt={startAt} onClose={onClose} />);
  return onClose;
};

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.setStartAt).mockResolvedValue(makeQueueState());
});

describe('StartAtModal', () => {
  it('saves a quick choice as UTC and closes', async () => {
    const onClose = show();
    expect(screen.queryByRole('button', { name: 'Clear time' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'In 1 hour' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    const [id, at] = vi.mocked(api.setStartAt).mock.calls[0];
    expect(id).toBe('w1');
    expect(at).toMatch(/Z$/);
    expect(Math.abs(Date.parse(at!) - Date.now() - 3600_000)).toBeLessThan(5000);
  });

  it('opens on the time it has, and can change or remove it', async () => {
    const at = inTwoDays();
    const onClose = show(at.toISOString());
    const field = screen.getByLabelText('Start date and time');
    expect(field).toHaveValue(toLocalInput(at));
    const later = new Date(at.getTime() + 3600_000);
    fireEvent.change(field, { target: { value: toLocalInput(later) } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.setStartAt).toHaveBeenCalledWith('w1', later.toISOString()));
    fireEvent.click(screen.getByRole('button', { name: 'Clear time' }));
    await waitFor(() => expect(api.setStartAt).toHaveBeenLastCalledWith('w1', null));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });

  it('refuses a time that has passed', () => {
    show(inTwoDays().toISOString());
    fireEvent.change(screen.getByLabelText('Start date and time'), { target: { value: '2020-01-01T10:00' } });
    expect(screen.getByRole('alert')).toHaveTextContent('already passed');
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
  });

  it('stays open and says why when it has started meanwhile', async () => {
    const toasts = captureToasts();
    vi.mocked(api.setStartAt).mockRejectedValue(new Error('It is downloading, not waiting'));
    const onClose = show();
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(toasts.toasts[0]).toMatchObject({ type: 'error', message: 'It is downloading, not waiting' }));
    toasts.stop();
    expect(onClose).not.toHaveBeenCalled();
  });

  it('keeps Escape and backdrop clicks from the dialog under it', () => {
    const under = vi.fn();
    document.addEventListener('keydown', under);
    const onClose = vi.fn();
    renderWithClient(<div onClick={under}><StartAtModal download={download} startAt={null} onClose={onClose} /></div>);
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
    fireEvent.click(screen.getByRole('dialog').parentElement!);
    expect(onClose).toHaveBeenCalledTimes(2);
    expect(under).not.toHaveBeenCalled();
    document.removeEventListener('keydown', under);
  });
});
