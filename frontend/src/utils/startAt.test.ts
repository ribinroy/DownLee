import { describe, it, expect } from 'vitest';
import { defaultCustom, formatStartAt, fullStartAt, startProblem, startTime, toLocalInput } from './startAt';

// Local times throughout, so the suite passes in any time zone
const at = (day: number, h: number, m = 0, month = 11, year = 2026) => new Date(year, month, day, h, m);
const NOW = at(27, 22, 12);  // a Sunday

describe('startTime', () => {
  it('resolves the quick choices against the moment they are used', () => {
    expect(startTime({ kind: 'now', custom: '' }, NOW)).toBeNull();
    expect(startTime({ kind: 'hour', custom: '' }, NOW)).toEqual(at(27, 23, 12));
    expect(startTime({ kind: 'night', custom: '' }, NOW)).toEqual(at(28, 2));
  });

  it('means the coming 02:00, also after midnight', () => {
    expect(startTime({ kind: 'night', custom: '' }, at(28, 0, 30))).toEqual(at(28, 2));
    expect(startTime({ kind: 'night', custom: '' }, at(28, 2))).toEqual(at(29, 2));
  });

  it('reads the field as local time and round-trips it', () => {
    expect(startTime({ kind: 'custom', custom: '2026-12-30T07:05' }, NOW)).toEqual(at(30, 7, 5));
    expect(toLocalInput(at(3, 7, 5, 0))).toBe('2026-01-03T07:05');
    expect(startTime({ kind: 'custom', custom: '' }, NOW)).toBeNull();
  });

  it('starts the field on the next full hour', () => {
    expect(defaultCustom(NOW)).toBe('2026-12-27T23:00');
  });
});

describe('startProblem', () => {
  const custom = (d: Date) => ({ kind: 'custom' as const, custom: toLocalInput(d) });
  it('refuses the past, an empty field and more than a year ahead', () => {
    expect(startProblem(custom(at(27, 22, 11)), NOW)).toMatch(/passed/);
    expect(startProblem({ kind: 'custom', custom: '' }, NOW)).toMatch(/Pick/);
    expect(startProblem(custom(at(28, 0, 0, 11, 2027)), NOW)).toMatch(/year/);
  });
  it('takes the running minute as now, and never doubts a quick choice', () => {
    expect(startProblem(custom(NOW), new Date(NOW.getTime() + 40_000))).toBeNull();
    expect(startProblem({ kind: 'night', custom: '' }, NOW)).toBeNull();
  });
});

describe('formatStartAt', () => {
  const say = (d: Date, now = NOW) => formatStartAt(d.toISOString(), now);
  it('is just the time today and tonight', () => {
    expect(say(at(27, 23, 5))).toBe('23:05');
    expect(say(at(28, 2))).toBe('02:00');
  });
  it('names the day when the time alone would mislead', () => {
    expect(say(at(28, 14))).toBe('Mon 14:00');
    expect(say(at(28, 2), at(27, 1))).toBe('Mon 02:00');  // not tonight: 02:00 today is still ahead
    expect(say(at(2, 9, 0, 0, 2027))).toBe('Sat 09:00');
    expect(say(at(3, 9, 0, 0, 2027))).toBe('3 Jan 2027 09:00');
    expect(say(at(27, 9), at(1, 9))).toBe('27 Dec 09:00');
  });
  it('writes the whole date for hints', () => {
    expect(fullStartAt(at(28, 2))).toBe('Mon 28 Dec 2026, 02:00');
  });
});
