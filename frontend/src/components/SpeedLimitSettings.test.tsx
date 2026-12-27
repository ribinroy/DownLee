import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { screen, fireEvent, waitFor, within } from '@testing-library/react';
import * as api from '../api/speedLimits';
import type { SpeedLimits, SpeedLimitsUpdate, SpeedRule } from '../api/speedLimits';
import { fetchStats } from '../api';
import { renderWithClient } from '../test/queryWrapper';
import { captureToasts } from '../test/toasts';
import { SpeedLimitSettings } from './SpeedLimitSettings';

vi.mock('../api/speedLimits', () => ({ fetchSpeedLimits: vi.fn(), saveSpeedLimits: vi.fn() }));
vi.mock('../api', async orig => ({ ...(await orig<typeof import('../api')>()), fetchStats: vi.fn() }));

const MB = 1024 * 1024;
const rule = (over: Partial<SpeedRule> = {}): SpeedRule => ({
  id: 'a', enabled: true, start: '08:00', end: '18:00', days: [0, 1, 2, 3, 4], limit: 2 * MB, ...over,
});

// A small server: a save changes what the next answer says.
let server: SpeedLimits;
let toasts: ReturnType<typeof captureToasts>;
beforeEach(() => {
  vi.resetAllMocks();
  server = {
    limit: null, rules: [], min_limit: 50 * 1024, max_limit: 10240 * MB, now: '2026-06-01T12:00:00+02:00', tz: 'CEST',
    current: { limit: null, rule_id: null }, next: null,
  };
  vi.mocked(api.fetchSpeedLimits).mockImplementation(async () => server);
  vi.mocked(api.saveSpeedLimits).mockImplementation(async (update: SpeedLimitsUpdate) => (server = { ...server, ...update }));
  vi.mocked(fetchStats).mockResolvedValue({ total_speed: 1536 } as Awaited<ReturnType<typeof fetchStats>>);
  toasts = captureToasts();
});
afterEach(() => toasts.stop());

const show = async (over: Partial<SpeedLimits> = {}) => {
  server = { ...server, ...over };
  renderWithClient(<SpeedLimitSettings />);
  await screen.findByRole('region', { name: 'In force now' });
};
const status = () => screen.getByRole('region', { name: 'In force now' });
const row = (n: number) => within(screen.getByRole('listitem', { name: `Rule ${n}` }));
const lastSave = () => vi.mocked(api.saveSpeedLimits).mock.lastCall?.[0];

describe('SpeedLimitSettings', () => {
  it('says what is in force, why, until when, and on whose clock', async () => {
    await show({
      rules: [rule()], current: { limit: 2 * MB, rule_id: 'a' },
      next: { at: '2026-06-01T18:00:00+02:00', limit: null, rule_id: null },
    });
    expect(status()).toHaveTextContent('2 MB/s');
    expect(status()).toHaveTextContent('Rule 1: 08:00-18:00, Mon-Fri');
    expect(status()).toHaveTextContent('Changes to Unlimited today at 18:00');
    expect(status()).toHaveTextContent('Server time 12:00 CEST');
    await waitFor(() => expect(status()).toHaveTextContent('downloading at 1.5 MB/s'));
    expect(row(1).getByText('In force')).toBeInTheDocument();
  });

  it('with nothing set: unlimited, no change scheduled, no rules', async () => {
    await show();
    expect(status()).toHaveTextContent('Unlimited');
    expect(status()).toHaveTextContent('No limit is set');
    expect(status()).toHaveTextContent('No change scheduled');
    expect(screen.getByText(/No rules yet/)).toBeInTheDocument();
    expect(screen.queryByLabelText('Overall limit in MB/s')).toBeNull();
  });

  it('switches the overall limit on and off, and saves a number once typed out', async () => {
    await show();
    const toggle = screen.getByRole('checkbox', { name: /Limit the overall speed/ });
    fireEvent.click(toggle);
    await waitFor(() => expect(lastSave()).toEqual({ limit: 5 * MB }));
    const field = await screen.findByLabelText('Overall limit in MB/s');
    fireEvent.change(field, { target: { value: '2' } });
    fireEvent.change(field, { target: { value: '20' } });
    expect(api.saveSpeedLimits).toHaveBeenCalledTimes(1);  // not while typing
    fireEvent.keyDown(field, { key: 'Enter' });
    await waitFor(() => expect(lastSave()).toEqual({ limit: 20 * MB }));
    fireEvent.blur(field);
    expect(api.saveSpeedLimits).toHaveBeenCalledTimes(2);  // nothing new to save
    fireEvent.click(toggle);
    await waitFor(() => expect(lastSave()).toEqual({ limit: null }));
  });

  it('refuses a number it cannot use next to the field, and Escape puts it back', async () => {
    await show({ limit: MB });
    const field = screen.getByLabelText('Overall limit in MB/s');
    fireEvent.change(field, { target: { value: '0' } });
    fireEvent.blur(field);
    expect(screen.getByText('At least 0.05 MB/s')).toBeInTheDocument();
    expect(field).toHaveAttribute('aria-invalid', 'true');
    fireEvent.keyDown(field, { key: 'Escape' });
    expect(field).toHaveValue('1');
    expect(screen.queryByText('At least 0.05 MB/s')).toBeNull();
    expect(api.saveSpeedLimits).not.toHaveBeenCalled();
  });

  it('adds a rule switched off, so nothing slows down before it is set up', async () => {
    await show();
    fireEvent.click(screen.getByRole('button', { name: /Add a rule/ }));
    await waitFor(() => expect(lastSave()?.rules).toHaveLength(1));
    expect(lastSave()?.rules?.[0]).toMatchObject({ enabled: false, start: '08:00', end: '18:00', limit: 5 * MB });
    fireEvent.click(row(1).getByRole('checkbox', { name: 'Rule 1' }));
    await waitFor(() => expect(lastSave()?.rules?.[0].enabled).toBe(true));
  });

  it('edits a rule: times on blur, days, limit and unlimited', async () => {
    await show({ rules: [rule({ days: [0, 1] })] });
    const start = row(1).getByLabelText('Rule 1 start');
    fireEvent.change(start, { target: { value: '02:00' } });
    fireEvent.change(start, { target: { value: '22:00' } });
    expect(api.saveSpeedLimits).not.toHaveBeenCalled();
    fireEvent.blur(start);
    await waitFor(() => expect(lastSave()?.rules?.[0].start).toBe('22:00'));
    expect(row(1).getByText(/22:00-18:00 \(next day\)/)).toBeInTheDocument();

    fireEvent.click(row(1).getByLabelText('Rule 1 Monday'));
    await waitFor(() => expect(lastSave()?.rules?.[0].days).toEqual([1]));
    const saves = vi.mocked(api.saveSpeedLimits).mock.calls.length;
    fireEvent.click(row(1).getByLabelText('Rule 1 Tuesday'));  // the last day stays
    expect(api.saveSpeedLimits).toHaveBeenCalledTimes(saves);

    fireEvent.change(row(1).getByLabelText('Rule 1 speed'), { target: { value: 'full' } });
    await waitFor(() => expect(lastSave()?.rules?.[0].limit).toBeNull());
    expect(row(1).queryByLabelText('Rule 1 limit in MB/s')).toBeNull();
  });

  it('reorders and deletes', async () => {
    await show({ rules: [rule({ id: 'a' }), rule({ id: 'b', start: '12:00' })] });
    expect(row(1).getByRole('button', { name: 'Move Rule 1 up' })).toBeDisabled();
    expect(row(2).getByRole('button', { name: 'Move Rule 2 down' })).toBeDisabled();
    fireEvent.click(row(2).getByRole('button', { name: 'Move Rule 2 up' }));
    await waitFor(() => expect(lastSave()?.rules?.map(r => r.id)).toEqual(['b', 'a']));
    fireEvent.click(row(1).getByRole('button', { name: 'Delete Rule 1' }));
    await waitFor(() => expect(lastSave()?.rules?.map(r => r.id)).toEqual(['a']));
  });

  it('two quick edits both survive, whatever order the answers would come in', async () => {
    await show({ rules: [rule()] });
    const release: (() => void)[] = [];
    vi.mocked(api.saveSpeedLimits).mockImplementation(update => new Promise(resolve => {
      release.push(() => resolve(server = { ...server, ...update }));
    }));
    fireEvent.click(row(1).getByLabelText('Rule 1 Friday'));
    fireEvent.click(row(1).getByRole('checkbox', { name: 'Rule 1' }));
    await waitFor(() => expect(release).toHaveLength(1));  // the second waits for the first
    release[0]();
    await waitFor(() => expect(release).toHaveLength(2));
    expect(row(1).getByRole('checkbox', { name: 'Rule 1' })).not.toBeChecked();  // no flicker back
    release[1]();
    expect(lastSave()?.rules?.[0]).toMatchObject({ days: [0, 1, 2, 3], enabled: false });
  });

  it('a failed save is a toast and the old value comes back', async () => {
    await show({ limit: MB });
    vi.mocked(api.saveSpeedLimits).mockRejectedValue(new Error('no disk'));
    fireEvent.click(screen.getByRole('checkbox', { name: /Limit the overall speed/ }));
    await waitFor(() => expect(toasts.titles()).toEqual(["Couldn't save the speed limits"]));
    await waitFor(() => expect(screen.getByLabelText('Overall limit in MB/s')).toHaveValue('1'));
  });

  it('a failed load says so', async () => {
    vi.mocked(api.fetchSpeedLimits).mockRejectedValue(new Error('offline'));
    renderWithClient(<SpeedLimitSettings />);
    expect(await screen.findByText("Couldn't load the speed limits.")).toBeInTheDocument();
    expect(toasts.titles()).toEqual(["Couldn't load the speed limits"]);
  });
});
