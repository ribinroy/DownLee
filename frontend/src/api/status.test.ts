import { describe, it, expect, afterEach, vi } from 'vitest';
import { jsonResponse, sentRequest, stubFetch, textResponse } from '../test/http';
import { checkStatus, fetchStatus } from './status';

afterEach(() => { vi.unstubAllGlobals(); });

describe('status transport', () => {
  it('reads with a GET and checks again with a POST, hidden things only when unlocked', async () => {
    const fetch = stubFetch(jsonResponse({ now: 1, items: [] }));
    await fetchStatus(false);
    await checkStatus(true);
    expect(sentRequest(fetch, 0)).toMatchObject({ method: 'GET', url: expect.stringMatching(/\/api\/status$/) });
    expect(sentRequest(fetch, 1)).toMatchObject({
      method: 'POST', url: expect.stringMatching(/\/api\/status\/check\?include_hidden=1$/),
    });
  });

  it('says in plain words why there is no answer', async () => {
    stubFetch(jsonResponse({ error: "its database doesn't answer" }, 503), textResponse('oops', 502), new Error('Failed to fetch'));
    await expect(fetchStatus(false)).rejects.toThrow("its database doesn't answer");
    await expect(fetchStatus(false)).rejects.toThrow('answered with an error (502)');
    await expect(fetchStatus(false)).rejects.toThrow("DownLee doesn't answer");
  });
});
