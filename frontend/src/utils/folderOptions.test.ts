import { describe, it, expect } from 'vitest';
import { organizeSummary } from './folderOptions';

const plan = (moved: number, themes: number, skipped: { path: string; reason: string }[] = []) => ({
  dry_run: true as const,
  moved: Array.from({ length: moved }, (_, i) => ({ from: `/a/${i}.mkv`, to: `/a/${i}/${i}.mkv` })),
  themes: Array.from({ length: themes }, (_, i) => `/a/${i}`),
  skipped,
});

describe('organizeSummary', () => {
  it('counts what moves and what gets a theme', () => {
    expect(organizeSummary(plan(1, 1))).toBe(
      '1 movie will be moved into a folder of its own, and 1 folder will get a theme song. '
      + 'From now on this also runs whenever a download into this folder starts or ends.');
    expect(organizeSummary(plan(3, 0))).toMatch(/^3 movies will be moved into a folder of its own\./);
    expect(organizeSummary(plan(0, 2))).toMatch(/^2 folders will get a theme song\./);
  });

  it('says when there is nothing to do, and why files are left alone', () => {
    const text = organizeSummary(plan(0, 0, [
      { path: '/a/x.mkv', reason: 'download in progress' },
      { path: '/a/y.mkv', reason: 'download in progress' },
      { path: '/a/z.mkv', reason: 'already in its folder' },
    ]));
    expect(text).toMatch(/^Nothing to organise right now\. 3 files are left alone \(download in progress, already in its folder\)\./);
    expect(organizeSummary(plan(0, 0, [{ path: '/a/x.mkv', reason: 'r' }]))).toContain('1 file is left alone (r)');
  });
});
