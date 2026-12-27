import { describe, it, expect, afterEach, vi } from 'vitest';
import { jsonResponse, sentRequest, stubFetch, textResponse } from '../test/http';
import { fetchDiskGuard, saveDiskGuard } from './diskGuard';

afterEach(() => { vi.unstubAllGlobals(); });

describe('disk guard transport', () => {
  it('asks for hidden destinations only when told to', async () => {
    const fetch = stubFetch(jsonResponse({ disks: [] }));
    await fetchDiskGuard(false);
    await fetchDiskGuard(true);
    expect(sentRequest(fetch, 0).url).toMatch(/\/api\/settings\/disk-guard$/);
    expect(sentRequest(fetch, 1).url).toMatch(/\/api\/settings\/disk-guard\?include_hidden=1$/);
  });
  it('saves with a PUT and surfaces the reason of a refusal', async () => {
    const fetch = stubFetch(jsonResponse({ error: 'out of range' }, 400), textResponse('oops', 502));
    await expect(saveDiskGuard({ disks: { '/mnt/a': null } }, false)).rejects.toThrow('out of range');
    expect(sentRequest(fetch)).toMatchObject({ method: 'PUT', body: { disks: { '/mnt/a': null } } });
    await expect(saveDiskGuard({}, false)).rejects.toThrow('Request failed (502)');
  });
});
