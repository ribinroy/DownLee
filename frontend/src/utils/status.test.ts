import { describe, it, expect } from 'vitest';
import type { StatusItem } from '../api/status';
import { statusHeadline, statusPollDelay, statusSections, timeAgo } from './status';

const item = (over: Partial<StatusItem> = {}): StatusItem => ({
  id: 'x', group: 'connections', label: 'X', state: 'ok', message: 'Fine.', detail: null,
  last_error: null, checked_at: null, tab: null, checking: false, ...over,
});

describe('statusPollDelay', () => {
  it('is quick only while a check runs', () => {
    expect(statusPollDelay(undefined)).toBe(30_000);
    expect(statusPollDelay({ now: 0, items: [item()] })).toBe(30_000);
    expect(statusPollDelay({ now: 0, items: [item(), item({ checking: true })] })).toBe(1000);
  });
});

describe('statusSections', () => {
  it('puts problems first and what is not in use last, without empty sections', () => {
    const sections = statusSections([
      item({ id: 'a', state: 'not_set_up' }), item({ id: 'b' }), item({ id: 'c', state: 'problem' }),
      item({ id: 'd', group: 'workers', state: 'off' }), item({ id: 'e', group: 'workers', state: 'unknown' }),
    ]);
    expect(sections.map(s => [s.id, s.items.map(i => i.id).join('')])).toEqual([
      ['problems', 'c'], ['connections', 'ba'], ['workers', 'ed'],
    ]);
  });
});

describe('statusHeadline', () => {
  const title = (...items: StatusItem[]) => statusHeadline(items).title;
  it('answers whether everything works', () => {
    expect(statusHeadline([item(), item({ state: 'not_set_up' }), item({ state: 'off' })]))
      .toEqual({ tone: 'ok', title: 'Everything works' });
    expect(statusHeadline([item({ state: 'problem' })])).toEqual({ tone: 'problem', title: '1 problem' });
    expect(title(item({ state: 'problem' }), item({ state: 'problem' }), item({ state: 'unknown', checking: true }))).toBe('2 problems');
    expect(title(item({ state: 'unknown', checking: true }))).toBe('Checking…');
    // A result being refreshed still counts, and what can't be told isn't "works"
    expect(title(item({ checking: true }))).toBe('Everything works');
    expect(title(item({ state: 'unknown' }), item())).toBe('No problems found, 1 not known yet');
  });
});

describe('timeAgo', () => {
  it.each([
    [0, 'just now'], [-5, 'just now'], [44, 'just now'], [45, '1 min ago'], [3500, '58 min ago'],
    [3590, '1 h ago'], [7200, '2 h ago'], [90_000, 'yesterday'], [300_000, '3 days ago'],
  ])('%i seconds -> %s', (seconds, text) => {
    expect(timeAgo(1_000_000 - seconds, 1_000_000)).toBe(text);
  });
});
