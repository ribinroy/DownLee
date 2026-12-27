import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act } from '@testing-library/react';
import * as api from '../api/seekPreviews';
import { renderHookWithClient } from '../test/queryWrapper';
import { useSeekPreviews } from './useSeekPreviews';

vi.mock('../api/seekPreviews', async (orig) => ({ ...(await orig<typeof api>()), requestSeekPreviews: vi.fn() }));

const images: { src: string; onload: () => void }[] = [];
const reply = (state: api.SeekPreviews['state'], ns: number[]): api.SeekPreviews => ({
  state, version: 'v1', duration: 600, interval: 60, frames: ns.map(n => ({ n, at: n * 60 + 30 })),
});
// The few extra ms let React Query's own zero-delay notifications through
const tick = (ms = 0) => act(async () => { await vi.advanceTimersByTimeAsync(ms + 5); });

beforeEach(() => {
  vi.useFakeTimers();
  images.length = 0;
  vi.stubGlobal('Image', class { src = ''; onload = () => {}; constructor() { images.push(this); } });
  vi.mocked(api.requestSeekPreviews).mockReset();
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

const source = { path: '/m/a.mkv' };

describe('useSeekPreviews', () => {
  it('asks nothing before the video has started, nor for a VPS file', async () => {
    renderHookWithClient(() => useSeekPreviews(source, false, () => 0));
    renderHookWithClient(() => useSeekPreviews({ path: 'vps:/x.mkv' }, true, () => 0));
    renderHookWithClient(() => useSeekPreviews(undefined, true, () => 0));
    await tick(5000);
    expect(api.requestSeekPreviews).not.toHaveBeenCalled();
  });

  it('polls with the current position until done, and reports a picture once it has loaded', async () => {
    let at = 5;
    vi.mocked(api.requestSeekPreviews)
      .mockResolvedValueOnce(reply('working', []))
      .mockResolvedValueOnce(reply('working', [0]))
      .mockResolvedValue(reply('done', [0, 1]));
    const { result } = renderHookWithClient(() => useSeekPreviews(source, true, () => at));
    await tick();
    expect(api.requestSeekPreviews).toHaveBeenLastCalledWith(source, 5);
    at = 300;
    await tick(2000);
    expect(api.requestSeekPreviews).toHaveBeenLastCalledWith(source, 300);
    expect(images).toHaveLength(1);
    expect(result.current).toEqual({ frames: [], interval: 60 });
    await act(async () => images[0].onload());
    expect(result.current.frames).toEqual([{ at: 30, url: images[0].src }]);
    expect(images[0].src).toContain('n=0&v=v1');
    await tick(2000);
    expect(images).toHaveLength(2);         // each picture is fetched once
    await tick(60_000);
    expect(api.requestSeekPreviews).toHaveBeenCalledTimes(3);
  });

  it('stops when the player closes, waits longer for a file still arriving, gives up on "none"', async () => {
    vi.mocked(api.requestSeekPreviews).mockResolvedValue(reply('working', []));
    const { unmount } = renderHookWithClient(() => useSeekPreviews(source, true, () => 0));
    await tick(2000);
    const calls = vi.mocked(api.requestSeekPreviews).mock.calls.length;
    unmount();
    await tick(20_000);
    expect(api.requestSeekPreviews).toHaveBeenCalledTimes(calls);

    vi.mocked(api.requestSeekPreviews).mockReset().mockResolvedValueOnce(reply('waiting', [])).mockResolvedValue(reply('none', []));
    renderHookWithClient(() => useSeekPreviews(source, true, () => 0));
    await tick(9000);
    expect(api.requestSeekPreviews).toHaveBeenCalledTimes(1);
    await tick(60_000);
    expect(api.requestSeekPreviews).toHaveBeenCalledTimes(2);
  });

  it('survives a failed poll, but not endless ones', async () => {
    vi.mocked(api.requestSeekPreviews).mockRejectedValue(new Error('x'));
    const { result } = renderHookWithClient(() => useSeekPreviews(source, true, () => 0));
    await tick(120_000);
    expect(api.requestSeekPreviews).toHaveBeenCalledTimes(5);
    expect(result.current).toEqual({ frames: [], interval: 0 });
  });
});
