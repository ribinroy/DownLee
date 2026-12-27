import { describe, it, expect, afterEach, beforeEach, vi } from 'vitest';
import { getSeekPreviewUrl, hasSeekPreviews, requestSeekPreviews } from './seekPreviews';
import { API_BASE, setToken } from './index';
import { jsonResponse, textResponse, tokenExpiringIn, stubFetch, sentRequest } from '../test/http';

const answer = { state: 'working', version: 'abc', duration: 600, interval: 60, frames: [{ n: 0, at: 30 }] };
beforeEach(() => { localStorage.clear(); setToken('access'); });
afterEach(() => vi.unstubAllGlobals());

describe('seek previews transport', () => {
  it('asks for a download or a path, with the playback position', async () => {
    let mock = stubFetch(jsonResponse(answer));
    await expect(requestSeekPreviews({ downloadId: 7 }, 12)).resolves.toEqual(answer);
    expect(sentRequest(mock)).toMatchObject({ url: `${API_BASE}/api/video/seek-previews/7`, method: 'POST', body: { at: 12 } });
    mock = stubFetch(jsonResponse(answer));
    await requestSeekPreviews({ path: '/m/a.mkv' }, 3);
    expect(sentRequest(mock)).toMatchObject({ url: `${API_BASE}/api/files/seek-previews`, body: { path: '/m/a.mkv', at: 3 } });
  });
  it('throws the reason or a default', async () => {
    stubFetch(jsonResponse({ error: 'Not a video' }, 400));
    await expect(requestSeekPreviews({ downloadId: 7 }, 0)).rejects.toThrow('Not a video');
    stubFetch(textResponse('', 502));
    await expect(requestSeekPreviews({ downloadId: 7 }, 0)).rejects.toThrow('Failed to load seek previews');
  });
  it('builds image URLs with the media token and the content version', () => {
    const token = tokenExpiringIn(3600);
    localStorage.setItem('media_token', token);
    expect(getSeekPreviewUrl({ downloadId: 7 }, 2, 'abc')).toBe(`${API_BASE}/api/video/seek-preview/7?n=2&v=abc&token=${token}`);
    expect(getSeekPreviewUrl({ path: '/m/a b.mkv' }, 0, 'abc')).toBe(`${API_BASE}/api/files/seek-preview?path=%2Fm%2Fa%20b.mkv&n=0&v=abc&token=${token}`);
  });
  it('there are none for the VPS drive', () => {
    expect(hasSeekPreviews({ downloadId: 1 })).toBe(true);
    expect(hasSeekPreviews({ path: '/a' })).toBe(true);
    expect(hasSeekPreviews({ path: 'vps:/a' })).toBe(false);
    expect(hasSeekPreviews(undefined)).toBe(false);
  });
});
