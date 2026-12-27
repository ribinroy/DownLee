import { describe, it, expect, afterEach, beforeEach, vi } from 'vitest';
import { fetchMediaServers, saveMediaServer, deleteMediaServer, testMediaServer, refreshMediaServer } from './mediaServers';
import { API_BASE, setToken } from './index';
import { jsonResponse, textResponse, stubFetch, sentRequest } from '../test/http';

const url = (path = '') => `${API_BASE}/api/settings/media-servers${path}`;

beforeEach(() => { localStorage.clear(); setToken('access'); });
afterEach(() => vi.unstubAllGlobals());

describe('media servers API', () => {
  it('unwraps the list', async () => {
    const fetchMock = stubFetch(jsonResponse({ servers: [{ kind: 'plex' }] }));
    await expect(fetchMediaServers()).resolves.toEqual([{ kind: 'plex' }]);
    expect(sentRequest(fetchMock)).toMatchObject({ url: url(), method: 'GET' });
  });

  it.each([
    ['save', () => saveMediaServer('plex', { enabled: false }), 'PUT', '/plex', { enabled: false }],
    ['delete', () => deleteMediaServer('jellyfin'), 'DELETE', '/jellyfin', undefined],
    ['test', () => testMediaServer('jellyfin', { url: 'u', token: 't' }), 'POST', '/jellyfin/test', { url: 'u', token: 't' }],
    ['refresh', () => refreshMediaServer('plex'), 'POST', '/plex/refresh', undefined],
  ])('%s', async (_name, call, method, path, body) => {
    const fetchMock = stubFetch(jsonResponse({ ok: 1 }));
    await expect(call()).resolves.toEqual({ ok: 1 });
    const req = sentRequest(fetchMock);
    expect(req).toMatchObject({ url: url(path), method });
    expect(req.body).toEqual(body);
    expect(req.headers.Authorization).toBe('Bearer access');
  });

  it('throws the reason, or the status when there is none', async () => {
    stubFetch(jsonResponse({ error: 'Enter the API key' }, 400));
    await expect(saveMediaServer('jellyfin', {})).rejects.toThrow('Enter the API key');
    stubFetch(textResponse('', 502));
    await expect(fetchMediaServers()).rejects.toThrow('Request failed (502)');
  });
});
