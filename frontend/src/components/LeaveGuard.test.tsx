import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { useMutation } from '@tanstack/react-query';
import { setToken, clearToken } from '../api';
import * as files from '../api/files';
import { qk } from '../api/queryKeys';
import { deferred } from '../test/fixtures';
import { renderWithClient } from '../test/queryWrapper';
import { LeaveGuard } from './LeaveGuard';

vi.mock('../api/files', async (orig) => ({ ...(await orig<typeof files>()), fetchTransfers: vi.fn() }));

const transfers = (...statuses: string[]) => ({ transfers: statuses.map((status, i) => ({ id: `j${i}`, status })) as files.FileTransfer[] });

/** Try to close the tab: true when the browser would ask first. */
function closing() {
  const e = new Event('beforeunload', { cancelable: true });
  window.dispatchEvent(e);
  return e.defaultPrevented;
}

beforeEach(() => {
  setToken('t');
  vi.mocked(files.fetchTransfers).mockResolvedValue(transfers());
});

describe('LeaveGuard', () => {
  it.each(['preparing', 'running', 'paused'])('asks while a copy is %s', async status => {
    vi.mocked(files.fetchTransfers).mockResolvedValue(transfers('done', status));
    renderWithClient(<LeaveGuard />);
    await waitFor(() => expect(closing()).toBe(true));
  });

  it('lets the tab close with nothing running, and once the copy is done', async () => {
    vi.mocked(files.fetchTransfers).mockResolvedValue(transfers('running'));
    const { client } = renderWithClient(<LeaveGuard />);
    await waitFor(() => expect(closing()).toBe(true));
    act(() => { client.setQueryData(qk.fileTransfers(), transfers('done', 'failed', 'cancelled', 'partial')); });
    await waitFor(() => expect(closing()).toBe(false));
  });

  it('asks while something is being sent from any page, until it is through', async () => {
    const sent = deferred<void>();
    const Sender = () => { const m = useMutation({ mutationFn: () => sent.promise }); return <button onClick={() => m.mutate()}>send</button>; };
    renderWithClient(<><LeaveGuard /><Sender /></>);
    expect(closing()).toBe(false);
    fireEvent.click(screen.getByText('send'));
    await waitFor(() => expect(closing()).toBe(true));
    await act(async () => { sent.resolve(); });
    await waitFor(() => expect(closing()).toBe(false));
  });

  it('never holds up the reload to the login page, and stops listening when it goes', async () => {
    vi.mocked(files.fetchTransfers).mockResolvedValue(transfers('running'));
    const { unmount } = renderWithClient(<LeaveGuard />);
    await waitFor(() => expect(closing()).toBe(true));
    clearToken();
    expect(closing()).toBe(false);
    setToken('t');
    unmount();
    expect(closing()).toBe(false);
  });
});
