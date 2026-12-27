import { describe, it, expect, afterEach, vi } from 'vitest';
import { jsonResponse, sentRequest, stubFetch, textResponse } from '../test/http';
import { cancelDuplicateScan, deleteDuplicates, fetchDuplicateResults, fetchDuplicateStatus, startDuplicateScan } from './duplicates';

afterEach(() => vi.unstubAllGlobals());

describe('duplicates transport', () => {
  it('asks for the status and results with the view it is for', async () => {
    const f = stubFetch(jsonResponse({}));
    await fetchDuplicateStatus(true);
    await fetchDuplicateResults({ includeHidden: false, search: 'a & b', offset: 30, limit: 10 });
    expect(sentRequest(f, 0).url).toMatch(/\/api\/duplicates\?include_hidden=true$/);
    expect(sentRequest(f, 1).url).toMatch(/\/results\?include_hidden=false&search=a\+%26\+b&offset=30&limit=10$/);
  });

  it('posts the scan, the stop and the delete', async () => {
    const f = stubFetch(jsonResponse({}));
    await startDuplicateScan(['/a'], 5, true);
    await cancelDuplicateScan();
    await deleteDuplicates({ scanId: 's', paths: ['/a/x'], permanent: false, includeHidden: false });
    expect(sentRequest(f, 0)).toMatchObject({ method: 'POST', body: { folders: ['/a'], min_size: 5, include_hidden: true } });
    expect(sentRequest(f, 1).url).toMatch(/\/cancel$/);
    expect(sentRequest(f, 2)).toMatchObject({ method: 'POST', body: { scan_id: 's', paths: ['/a/x'], permanent: false, include_hidden: false } });
  });

  it("throws the server's reason, or the status", async () => {
    stubFetch(jsonResponse({ error: 'A scan is already running' }, 409));
    await expect(startDuplicateScan([], 1, false)).rejects.toThrow('A scan is already running');
    stubFetch(textResponse('oops', 502));
    await expect(fetchDuplicateStatus(false)).rejects.toThrow('Request failed (502)');
  });
});
