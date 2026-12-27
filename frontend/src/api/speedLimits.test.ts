import { describe, it, expect, afterEach, beforeEach, vi } from 'vitest';
import { fetchSpeedLimits, saveSpeedLimits } from './speedLimits';
import { API_BASE, setToken } from './index';
import { jsonResponse, textResponse, stubFetch, sentRequest } from '../test/http';

const url = `${API_BASE}/api/settings/speed-limits`;

beforeEach(() => { localStorage.clear(); setToken('access'); });
afterEach(() => vi.unstubAllGlobals());

describe('speed limits transport', () => {
  it('reads and saves', async () => {
    let mock = stubFetch(jsonResponse({ limit: 5 }));
    await expect(fetchSpeedLimits()).resolves.toEqual({ limit: 5 });
    expect(sentRequest(mock)).toMatchObject({ url, method: 'GET' });
    mock = stubFetch(jsonResponse({ limit: null }));
    await expect(saveSpeedLimits({ limit: null })).resolves.toEqual({ limit: null });
    expect(sentRequest(mock)).toMatchObject({ url, method: 'PUT', body: { limit: null } });
  });

  it('throws the server\'s reason, or its own when there is none', async () => {
    stubFetch(jsonResponse({ error: 'At most 20 rules' }, 400));
    await expect(saveSpeedLimits({ rules: [] })).rejects.toThrow('At most 20 rules');
    stubFetch(textResponse('', 502));
    await expect(fetchSpeedLimits()).rejects.toThrow('Failed to load the speed limits');
  });
});
