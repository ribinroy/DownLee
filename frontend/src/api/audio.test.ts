import { describe, it, expect, afterEach, vi } from 'vitest';
import { jsonResponse, sentRequest, stubFetch, textResponse } from '../test/http';
import { fetchAudioSettings, saveAudioSettings } from './audio';

afterEach(() => { vi.unstubAllGlobals(); });

describe('audio settings transport', () => {
  it('reads, saves with a PUT, and surfaces the reason of a refusal', async () => {
    const fetch = stubFetch(jsonResponse({ folder: '/m' }), jsonResponse({ error: '/etc belongs to the operating system' }, 400),
      textResponse('oops', 502));
    expect(await fetchAudioSettings()).toEqual({ folder: '/m' });
    expect(sentRequest(fetch, 0).url).toMatch(/\/api\/settings\/audio$/);
    await expect(saveAudioSettings({ folder: '/etc' })).rejects.toThrow('/etc belongs to the operating system');
    expect(sentRequest(fetch, 1)).toMatchObject({ method: 'PUT', body: { folder: '/etc' } });
    await expect(saveAudioSettings({})).rejects.toThrow('Request failed (502)');
  });
});
