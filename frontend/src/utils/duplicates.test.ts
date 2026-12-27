import { describe, it, expect } from 'vitest';
import type { DuplicateCopy, DuplicateGroup, DuplicateScan } from '../api/duplicates';
import { isLastKept, plural, preselect, scanPercent, selectionOf, skippedText, toggleCopy } from './duplicates';

const copy = (path: string, modified: string | null = '2026-01-01T00:00:00Z', over: Partial<DuplicateCopy> = {}): DuplicateCopy => ({
  path, name: path.split('/').pop()!, folder: path.slice(0, path.lastIndexOf('/')), modified, links: [], link_count: 1, deletable: true, ...over });
const group = (id: string, copies: DuplicateCopy[], size = 100): DuplicateGroup => ({ id, size, reclaimable: size * (copies.length - 1), copies });
const scan = (over: Partial<DuplicateScan>) => ({
  phase: 'hashing', done_files: 0, total_files: 0, done_bytes: 0, total_bytes: 0,
  skipped: { unreadable: 0, changed: 0, recent: 0, busy: 0 }, ...over } as DuplicateScan);

const old = copy('/a/old', '2020-01-01T00:00:00Z');
const mid = copy('/b/mid', '2022-01-01T00:00:00Z');
const young = copy('/ab/new', '2024-01-01T00:00:00Z');
const g = group('g', [mid, young, old]);

describe('preselect', () => {
  it('keeps the oldest or the newest and ticks the rest', () => {
    expect([...preselect([g], { keep: 'oldest' })].sort()).toEqual(['/ab/new', '/b/mid']);
    expect([...preselect([g], { keep: 'newest' })].sort()).toEqual(['/a/old', '/b/mid']);
  });

  it('keeps everything in the folder - by whole names, not by prefix', () => {
    expect([...preselect([g], { keep: 'folder', path: '/a' })].sort()).toEqual(['/ab/new', '/b/mid']);
    expect(preselect([group('x', [copy('/a/1'), copy('/a/s/2'), copy('/b/3')])], { keep: 'folder', path: '/a/' })).toEqual(new Set(['/b/3']));
    expect(preselect([g], { keep: 'folder', path: '/' }).size).toBe(0);
  });

  it('leaves a group alone when nothing of it is in the folder', () => {
    expect(preselect([g], { keep: 'folder', path: '/elsewhere' }).size).toBe(0);
  });

  it('never ticks every copy, nor a hard-linked one', () => {
    const linked = copy('/z/linked', '2025-01-01T00:00:00Z', { deletable: false, link_count: 2 });
    const groups = [g, group('same', [copy('/1'), copy('/2')]), group('l', [old, linked]), group('n', [copy('/3', null), copy('/4', null)])];
    for (const rule of [{ keep: 'oldest' }, { keep: 'newest' }, { keep: 'folder', path: '/a' }] as const) {
      const out = preselect(groups, rule);
      for (const x of groups) expect(x.copies.some(c => !out.has(c.path))).toBe(true);
      expect(out.has('/z/linked')).toBe(false);
    }
  });
});

describe('toggleCopy', () => {
  it('ticks and unticks, but not the last copy left', () => {
    let s = toggleCopy(g, mid, new Set());
    s = toggleCopy(g, old, s);
    expect(isLastKept(g, young, s)).toBe(true);
    expect(toggleCopy(g, young, s)).toEqual(s);
    expect(toggleCopy(g, old, s)).toEqual(new Set(['/b/mid']));
  });

  it('refuses a hard-linked copy', () => {
    const linked = copy('/l', null, { deletable: false });
    expect(toggleCopy(group('l', [linked, old]), linked, new Set()).size).toBe(0);
  });
});

describe('summaries', () => {
  it('counts only what is shown', () => {
    expect(selectionOf([g], new Set(['/a/old', '/not/shown']))).toEqual({ paths: ['/a/old'], bytes: 100, groups: 1 });
  });

  it('progress is unknown while listing, by files while comparing, by bytes while hashing', () => {
    expect(scanPercent(scan({ phase: 'walking' }))).toBeNull();
    expect(scanPercent(scan({ phase: 'comparing', done_files: 1, total_files: 4 }))).toBe(25);
    expect(scanPercent(scan({ done_bytes: 1, total_bytes: 2 }))).toBe(50);
    expect(scanPercent(scan({}))).toBeNull();
  });

  it('names what was left out', () => {
    expect(skippedText(scan({}))).toBe('');
    expect(skippedText(scan({ skipped: { unreadable: 3, busy: 1, recent: 0, changed: 2 } })))
      .toBe('3 unreadable, 1 still downloading, 2 changed during the scan');
    expect([plural(1, 'copy', 'copies'), plural(1200, 'file')]).toEqual(['1 copy', '1,200 files']);
  });
});
