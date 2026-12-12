import { describe, it, expect } from 'vitest';
import { organizeSummary, describeJob, clockTime, ago, baseName, describeTheme, downloadLink, themeBadge, describeClip } from './folderOptions';
import type { FolderJob } from '../api';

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

const job = (over: Partial<FolderJob>): FolderJob => ({ id: 1, kind: 'theme', target: '/m/Dune', queued_at: 1, ...over });

describe('describeJob', () => {
  it('names each theme outcome with a tone', () => {
    expect(describeJob(job({}))).toEqual({ label: 'Waiting', tone: 'muted' });
    expect(describeJob(job({ started_at: 2 }))).toEqual({ label: 'Running', tone: 'running' });
    expect(describeJob(job({ status: 'done' }))).toEqual({ label: 'Theme saved', tone: 'ok' });
    expect(describeJob(job({ status: 'done', replaced: true })).label).toBe('Theme replaced');
    expect(describeJob(job({ status: 'exists' })).tone).toBe('muted');
    expect(describeJob(job({ status: 'not_found' }))).toEqual({ label: 'No video found', tone: 'warn' });
    expect(describeJob(job({ status: 'failed' })).tone).toBe('error');
    expect(describeJob(job({ status: 'recent_failure' })).label).toMatch(/nothing found recently/);
    expect(describeJob(job({ status: 'no_title' })).tone).toBe('warn');
    expect(describeJob(job({ status: 'error' }))).toEqual({ label: 'Error', tone: 'error' });
    expect(describeJob(job({ status: 'weird' }))).toEqual({ label: 'weird', tone: 'muted' });
  });

  it('sums up an organise run', () => {
    expect(describeJob(job({ kind: 'organize', status: 'done', moved: 2, skipped: 1, themes: 1 })).label)
      .toBe('Organised: 2 moved, 1 left alone, 1 theme queued');
    expect(describeJob(job({ kind: 'organize', status: 'done', themes: 3 })).label).toBe('Organised: 0 moved, 3 themes queued');
  });
});

describe('time and names', () => {
  it('clockTime', () => {
    expect(clockTime(244)).toBe('4:04');
    expect(clockTime(3725)).toBe('1:02:05');
    expect(clockTime(null)).toBe('');
    expect(clockTime(-1)).toBe('');
  });

  it('ago', () => {
    const now = 1_000_000 * 1000;
    expect(ago(undefined, now)).toBe('');
    expect(ago(1_000_000 - 10, now)).toBe('just now');
    expect(ago(1_000_000 - 300, now)).toBe('5 min ago');
    expect(ago(1_000_000 - 7200, now)).toBe('2 h ago');
    expect(ago(1_000_000 - 200_000, now)).toBe(new Date((1_000_000 - 200_000) * 1000).toLocaleDateString());
  });

  it('baseName', () => {
    expect(baseName('/mnt/To6/Dune/')).toBe('Dune');
    expect(baseName('/')).toBe('/');
  });
});

describe('theme rows and the badge', () => {
  it('describeTheme', () => {
    expect(describeTheme({ status: 'running', replaced: false })).toEqual({ label: 'Fetching…', tone: 'running' });
    expect(describeTheme({ status: 'done', replaced: true }).label).toBe('Theme replaced');
    expect(describeTheme({ status: 'not_found', replaced: false }).tone).toBe('warn');
    expect(describeTheme({ status: 'cancelled', replaced: false })).toEqual({ label: 'Stopped', tone: 'muted' });
  });

  it('downloadLink', () => {
    expect(downloadLink('A & B.mkv')).toBe('/?q=A%20%26%20B.mkv');
  });

  it('themeBadge', () => {
    expect(themeBadge({ theme: { status: 'done' } })).toEqual({ state: 'done', label: 'Theme' });
    expect(themeBadge({ theme: { status: 'running' } })!.state).toBe('running');
    expect(themeBadge({ theme: { status: 'not_found' } })!.state).toBe('missing');
    expect(themeBadge({ subfolder: 'A', status: 'done' })!.state).toBe('none');
    expect(themeBadge({ subfolder: 'A', status: 'downloading' })).toBeNull();
    expect(themeBadge({})).toBeNull();
    expect(themeBadge({ theme: { status: 'cancelled' } })!.state).toBe('none');
  });
});

describe('describeClip', () => {
  it('says where the theme starts and why', () => {
    expect(describeClip({ clip_start: 154, clip_from: 'most_replayed' })).toBe('from 2:34 · most replayed');
    expect(describeClip({ clip_start: 0, clip_from: 'start' })).toBe('from 0:00');
    expect(describeClip({ clip_start: null, clip_from: null })).toBeNull();
    expect(describeClip({})).toBeNull();
  });
});
