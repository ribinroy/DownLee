import { describe, it, expect } from 'vitest';
import type { SpeedLimits, SpeedRule } from '../api/speedLimits';
import {
  describeDays, describeReason, describeWhen, describeWindow, formatLimit, moveRule, parseMBps,
  refetchDelay, serverTime, toMBps,
} from './speedLimits';

const MB = 1024 * 1024;
const rule = (over: Partial<SpeedRule> = {}): SpeedRule => ({
  id: 'a', enabled: true, start: '08:00', end: '18:00', days: [0, 1, 2, 3, 4], limit: 2 * MB, ...over,
});
const state = (over: Partial<SpeedLimits> = {}): SpeedLimits => ({
  limit: null, rules: [], min_limit: 50 * 1024, max_limit: 10240 * MB, now: '2026-06-01T12:00:00+02:00', tz: 'CEST',
  current: { limit: null, rule_id: null }, next: null, ...over,
});

describe('MB/s', () => {
  it('shows round numbers without decimals and small ones with them', () => {
    expect(toMBps(2 * MB)).toBe('2');
    expect(toMBps(0.5 * MB)).toBe('0.5');
    expect(formatLimit(2.25 * MB)).toBe('2.25 MB/s');
    expect(formatLimit(null)).toBe('Unlimited');
  });

  it('parses what people type, a decimal comma included', () => {
    const parse = (t: string) => parseMBps(t, 50 * 1024, 10240 * MB);
    expect(parse(' 2 ')).toEqual({ limit: 2 * MB });
    expect(parse('1,5')).toEqual({ limit: 1.5 * MB });
    expect(parse('0.05')).toHaveProperty('limit');
    for (const bad of ['', 'fast', '1.2.3']) expect(parse(bad)).toEqual({ error: 'Enter a number' });
    for (const low of ['0', '-1', '0.01']) expect(parse(low)).toEqual({ error: 'At least 0.05 MB/s' });
    expect(parse('99999')).toEqual({ error: 'At most 10240 MB/s' });
  });
});

describe('describing rules', () => {
  it('names the days', () => {
    expect(describeDays([0, 1, 2, 3, 4, 5, 6])).toBe('Every day');
    expect(describeDays([4, 0, 1, 2, 3])).toBe('Mon-Fri');
    expect(describeDays([5, 6])).toBe('Sat, Sun');
    expect(describeDays([0, 2, 4])).toBe('Mon, Wed, Fri');
  });

  it('names the window, past midnight and full days included', () => {
    expect(describeWindow(rule())).toBe('08:00-18:00');
    expect(describeWindow({ start: '22:00', end: '06:00' })).toBe('22:00-06:00 (next day)');
    expect(describeWindow({ start: '00:00', end: '00:00' })).toBe('All day');
    expect(describeWindow({ start: '09:00', end: '09:00' })).toBe('24 hours from 09:00');
  });

  it('says why the limit is what it is', () => {
    expect(describeReason(state())).toBe('No limit is set');
    expect(describeReason(state({ limit: MB }))).toBe('The overall limit');
    expect(describeReason(state({ limit: MB, rules: [rule({ enabled: false })] }))).toBe('The overall limit');
    expect(describeReason(state({ rules: [rule()] }))).toBe('The overall limit - no rule covers this moment');
    expect(describeReason(state({ rules: [rule(), rule({ id: 'b' })], current: { limit: MB, rule_id: 'b' } })))
      .toBe('Rule 2: 08:00-18:00, Mon-Fri');
  });
});

describe('when', () => {
  const now = '2026-06-01T23:30:00+02:00'; // a Monday
  it('uses the server\'s own calendar and clock', () => {
    expect(serverTime(now)).toBe('23:30');
    expect(describeWhen('2026-06-01T23:45:00+02:00', now)).toBe('today at 23:45');
    expect(describeWhen('2026-06-02T00:15:00+02:00', now)).toBe('tomorrow at 00:15');
    expect(describeWhen('2026-06-07T08:00:00+02:00', now)).toBe('Sunday at 08:00');
    expect(describeWhen('2026-06-08T08:00:00+02:00', now)).toBe('next Monday at 08:00');
  });

  it('asks again right after a change is due, else every 30 s', () => {
    expect(refetchDelay(undefined)).toBe(30_000);
    expect(refetchDelay(state())).toBe(30_000);
    const next = (at: string) => refetchDelay({ now, next: { at, limit: null, rule_id: null } });
    expect(next('2026-06-01T23:30:10+02:00')).toBe(11_000);
    expect(next('2026-06-02T08:00:00+02:00')).toBe(30_000);
    expect(next('2026-06-01T23:29:00+02:00')).toBe(1000);
  });
});

it('moves a rule within the order of precedence', () => {
  const rules = [rule({ id: 'a' }), rule({ id: 'b' }), rule({ id: 'c' })];
  const ids = (list: SpeedRule[]) => list.map(r => r.id).join('');
  expect(ids(moveRule(rules, 2, -1))).toBe('acb');
  expect(ids(moveRule(rules, 0, 1))).toBe('bac');
  expect(ids(moveRule(rules, 0, -1))).toBe('abc');
  expect(ids(rules)).toBe('abc');
});
