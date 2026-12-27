import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, waitFor } from '@testing-library/react';
import * as api from '../api';
import { qk } from '../api/queryKeys';
import { renderHookWithClient } from '../test/queryWrapper';
import {
  useMappings, useCreateMapping, useUpdateMapping, useDeleteMapping,
  useCookies, useSaveCookies, useYtdlpVersion, useUpgradeYtdlp, useSyncThumbnails, useCheckFiles, useThemeSync,
  useUsers, useSyncUsers, useUpdateUserRole, useBotQueries, useSaveBotQuery, useDeleteBotQuery, useTestBotQuery,
  useRenameRules, useCreateRenameRule, useUpdateRenameRule, useDeleteRenameRule, useReorderRenameRules,
  useRenamePreview, useApplyRenameRules, useJobSchedules, useSaveJobSchedule,
  useFolderOptions, useSaveFolderOptions, usePreviewOrganizeFolder, useFolderActivity, useRefetchTheme,
  useSearchThemes, useThemeHistory, useSyncThemes, useStopFolderJobs,
} from './useSettings';

vi.mock('../api', () => ({
  fetchMappings: vi.fn(), createMapping: vi.fn(), updateMapping: vi.fn(), deleteMapping: vi.fn(),
  fetchCookies: vi.fn(), saveCookies: vi.fn(),
  getYtdlpVersion: vi.fn(), upgradeYtdlp: vi.fn(), syncThumbnails: vi.fn(), checkFiles: vi.fn(), runThemeSync: vi.fn(),
  fetchJobSchedules: vi.fn(), saveJobSchedule: vi.fn(),
  fetchUsers: vi.fn(), syncUsers: vi.fn(), updateUserRole: vi.fn(),
  fetchBotQueries: vi.fn(), saveBotQuery: vi.fn(), deleteBotQuery: vi.fn(), testBotQuery: vi.fn(),
  fetchRenameRules: vi.fn(), createRenameRule: vi.fn(), updateRenameRule: vi.fn(), deleteRenameRule: vi.fn(),
  reorderRenameRules: vi.fn(), testRenameRules: vi.fn(), applyRenameRules: vi.fn(),
  fetchFolderOptions: vi.fn(), saveFolderOptions: vi.fn(), previewOrganizeFolder: vi.fn(),
  fetchFolderActivity: vi.fn(), refetchTheme: vi.fn(), searchThemes: vi.fn(), fetchThemeHistory: vi.fn(), syncThemes: vi.fn(), stopFolderJobs: vi.fn(),
}));

beforeEach(() => { vi.resetAllMocks(); });

const mapping = { id: 1, downloaded_from: 'youtube.com', is_secured: false, folder: '/v', quality: null, created_at: null, updated_at: null };
const rule = { name: 'dots', pattern: '\\.', replacement: ' ', enabled: true, source: null, stop_on_match: false };

/** Run a mutation and return the invalidateQueries spy for what it refreshed. */
async function runMutation<V>(hook: () => { mutate: (v: V) => void; isSuccess: boolean; isError: boolean }, vars: V) {
  const { result, client } = renderHookWithClient(hook);
  const invalidate = vi.spyOn(client, 'invalidateQueries');
  act(() => { result.current.mutate(vars); });
  await waitFor(() => expect(result.current.isSuccess || result.current.isError).toBe(true));
  return { invalidate, result, client };
}

describe('source mappings', () => {
  it('loads the list', async () => {
    vi.mocked(api.fetchMappings).mockResolvedValue([mapping]);
    const { result } = renderHookWithClient(() => useMappings());
    await waitFor(() => expect(result.current.data).toEqual([mapping]));
  });

  it('create / update / delete each refresh the mappings list', async () => {
    vi.mocked(api.createMapping).mockResolvedValue(mapping);
    vi.mocked(api.updateMapping).mockResolvedValue(mapping);
    vi.mocked(api.deleteMapping).mockResolvedValue(undefined);

    const c = await runMutation(useCreateMapping, { downloaded_from: 'youtube.com' } as Parameters<typeof api.createMapping>[0]);
    expect(api.createMapping).toHaveBeenCalledWith({ downloaded_from: 'youtube.com' });
    expect(c.invalidate).toHaveBeenCalledWith({ queryKey: qk.mappings() });

    const u = await runMutation(useUpdateMapping, { id: 1, data: { folder: '/x' } });
    expect(api.updateMapping).toHaveBeenCalledWith(1, { folder: '/x' });
    expect(u.invalidate).toHaveBeenCalledWith({ queryKey: qk.mappings() });

    const d = await runMutation(useDeleteMapping, 1);
    expect(api.deleteMapping).toHaveBeenCalledWith(1);
    expect(d.invalidate).toHaveBeenCalledWith({ queryKey: qk.mappings() });
  });
});

describe('cookies and yt-dlp', () => {
  it('does not fetch cookies or the version while disabled', async () => {
    renderHookWithClient(() => ({ c: useCookies(false), v: useYtdlpVersion(false) }));
    await new Promise(r => setTimeout(r, 20));
    expect(api.fetchCookies).not.toHaveBeenCalled();
    expect(api.getYtdlpVersion).not.toHaveBeenCalled();
  });

  it('fetches both when enabled', async () => {
    vi.mocked(api.fetchCookies).mockResolvedValue('# Netscape');
    vi.mocked(api.getYtdlpVersion).mockResolvedValue({ version: '2026.01.01' });
    const { result } = renderHookWithClient(() => ({ c: useCookies(), v: useYtdlpVersion() }));
    await waitFor(() => expect(result.current.c.data).toBe('# Netscape'));
    await waitFor(() => expect(result.current.v.data?.version).toBe('2026.01.01'));
  });

  it('saving cookies refreshes them; starting an upgrade shows it running at once', async () => {
    vi.mocked(api.saveCookies).mockResolvedValue({ status: 'ok' });
    const state = { started: true, running: true, phase: 'checking' } as Awaited<ReturnType<typeof api.upgradeYtdlp>>;
    vi.mocked(api.upgradeYtdlp).mockResolvedValue(state);
    const s = await runMutation(useSaveCookies, 'cookie-text');
    expect(api.saveCookies).toHaveBeenCalledWith('cookie-text');
    expect(s.invalidate).toHaveBeenCalledWith({ queryKey: qk.cookies() });
    const u = await runMutation(useUpgradeYtdlp, true);
    expect(api.upgradeYtdlp).toHaveBeenCalledWith(true);
    expect(u.client.getQueryData(qk.ytdlpUpdate())).toEqual(state);
  });

  it('a thumbnail sync touches no cache', async () => {
    vi.mocked(api.syncThumbnails).mockResolvedValue({} as Awaited<ReturnType<typeof api.syncThumbnails>>);
    const { invalidate } = await runMutation(useSyncThumbnails, undefined);
    expect(invalidate).not.toHaveBeenCalled();
  });

  it('check-files refreshes every downloads list and the job line, even when it fails', async () => {
    vi.mocked(api.checkFiles).mockRejectedValue(new Error('boom'));
    const { invalidate, result } = await runMutation(useCheckFiles, undefined);
    expect(result.current.isError).toBe(true);
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['downloads'] });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: qk.jobSchedules() });
  });
});

describe('theme sync job', () => {
  it('refreshes the job line, the worker and the theme history', async () => {
    vi.mocked(api.runThemeSync).mockResolvedValue({ folders: 2, themes_removed: 1, folders_removed: 1, moved: 0, themes_queued: 3 });
    const { invalidate, result } = await runMutation(useThemeSync, undefined);
    expect(result.current.isSuccess).toBe(true);
    expect(invalidate).toHaveBeenCalledWith({ queryKey: qk.jobSchedules() });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: qk.folderActivity() });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['settings', 'themes'] });
  });
});

describe('users and bot queries', () => {
  it('unwrap their envelopes', async () => {
    const user = { id: 1, username: 'admin' } as api.AppUser;
    const query = { id: 1, key: 'df', command: 'df -h' } as api.BotQuery;
    vi.mocked(api.fetchUsers).mockResolvedValue({ users: [user] });
    vi.mocked(api.fetchBotQueries).mockResolvedValue({ queries: [query] });
    const { result } = renderHookWithClient(() => ({ u: useUsers(), q: useBotQueries() }));
    await waitFor(() => expect(result.current.u.data).toEqual([user]));
    await waitFor(() => expect(result.current.q.data).toEqual([query]));
  });

  it('user mutations refresh the users list', async () => {
    vi.mocked(api.syncUsers).mockResolvedValue({ synced: 1 });
    vi.mocked(api.updateUserRole).mockResolvedValue({});
    const s = await runMutation(useSyncUsers, undefined);
    expect(s.invalidate).toHaveBeenCalledWith({ queryKey: qk.users() });
    const r = await runMutation(useUpdateUserRole, { userId: 2, role: 'admin' as const });
    expect(api.updateUserRole).toHaveBeenCalledWith(2, 'admin');
    expect(r.invalidate).toHaveBeenCalledWith({ queryKey: qk.users() });
  });

  it('bot query save/delete refresh the list; a test run refreshes nothing', async () => {
    vi.mocked(api.saveBotQuery).mockResolvedValue({ queries: [] });
    vi.mocked(api.deleteBotQuery).mockResolvedValue({ queries: [] });
    vi.mocked(api.testBotQuery).mockResolvedValue({ output: 'ok' });
    const s = await runMutation(useSaveBotQuery, { key: 'k', command: 'c', originalKey: 'old' });
    expect(api.saveBotQuery).toHaveBeenCalledWith('k', 'c', 'old');
    expect(s.invalidate).toHaveBeenCalledWith({ queryKey: qk.botQueries() });
    const d = await runMutation(useDeleteBotQuery, 'k');
    expect(d.invalidate).toHaveBeenCalledWith({ queryKey: qk.botQueries() });
    const t = await runMutation(useTestBotQuery, 'uptime');
    expect(api.testBotQuery).toHaveBeenCalledWith('uptime');
    expect(t.invalidate).not.toHaveBeenCalled();
  });
});

describe('rename rules', () => {
  it('loads rules and the saved-chain preview', async () => {
    vi.mocked(api.fetchRenameRules).mockResolvedValue({ rules: [{ ...rule, id: 1, position: 0 }] });
    vi.mocked(api.testRenameRules).mockResolvedValue({ rows: [] } as unknown as Awaited<ReturnType<typeof api.testRenameRules>>);
    const { result } = renderHookWithClient(() => ({ rules: useRenameRules(), preview: useRenamePreview() }));
    await waitFor(() => expect(result.current.rules.data?.rules).toHaveLength(1));
    await waitFor(() => expect(result.current.preview.isSuccess).toBe(true));
    expect(api.testRenameRules).toHaveBeenCalledWith();
  });

  it('every rule edit refreshes the rules and the preview', async () => {
    const answer = { rules: [] };
    vi.mocked(api.createRenameRule).mockResolvedValue(answer);
    vi.mocked(api.updateRenameRule).mockResolvedValue(answer);
    vi.mocked(api.deleteRenameRule).mockResolvedValue(answer);
    vi.mocked(api.reorderRenameRules).mockResolvedValue(answer);

    for (const [hook, vars] of [
      [useCreateRenameRule, rule],
      [useUpdateRenameRule, { id: 1, rule }],
      [useDeleteRenameRule, 1],
      [useReorderRenameRules, [2, 1]],
    ] as const) {
      const { invalidate } = await runMutation(hook as () => ReturnType<typeof useDeleteRenameRule>, vars as never);
      expect(invalidate).toHaveBeenCalledWith({ queryKey: qk.renameRules() });
      expect(invalidate).toHaveBeenCalledWith({ queryKey: ['rename-preview'] });
    }
    expect(api.updateRenameRule).toHaveBeenCalledWith(1, rule);
    expect(api.reorderRenameRules).toHaveBeenCalledWith([2, 1]);
  });

  it('applying for real refreshes the downloads list; a dry run does not', async () => {
    vi.mocked(api.applyRenameRules).mockResolvedValue({} as api.RenameApplyResult);
    const dry = await runMutation(useApplyRenameRules, true);
    expect(api.applyRenameRules).toHaveBeenCalledWith(true);
    expect(dry.invalidate).not.toHaveBeenCalled();
    const real = await runMutation(useApplyRenameRules, false);
    expect(real.invalidate).toHaveBeenCalledWith({ queryKey: ['downloads'] });
    expect(real.invalidate).toHaveBeenCalledWith({ queryKey: ['rename-preview'] });
  });
});

describe('job schedules', () => {
  const schedules = { jobs: [{ id: 'check_files', label: 'Check files' }], schedules: {}, tz: 'Europe/Berlin', server_time: 'x' };

  it('loads, and is not fetched while disabled', async () => {
    vi.mocked(api.fetchJobSchedules).mockResolvedValue(schedules);
    const off = renderHookWithClient(() => useJobSchedules(false));
    await new Promise(r => setTimeout(r, 20));
    expect(api.fetchJobSchedules).not.toHaveBeenCalled();
    off.unmount();
    const { result } = renderHookWithClient(() => useJobSchedules());
    await waitFor(() => expect(result.current.data).toEqual(schedules));
  });

  it('a save refreshes the schedules', async () => {
    vi.mocked(api.saveJobSchedule).mockResolvedValue({} as Awaited<ReturnType<typeof api.saveJobSchedule>>);
    const { invalidate } = await runMutation(useSaveJobSchedule, { jobId: 'check_files', update: { time: '04:30' } });
    expect(api.saveJobSchedule).toHaveBeenCalledWith('check_files', { time: '04:30' });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: qk.jobSchedules() });
  });
});

describe('folder options', () => {
  const off = { movie_folders: false, theme_song: false, include_existing: false };
  const folder = { path: '/mnt/To6', sources: ['vps'], exists: true, options: off };

  it('loads per secured view', async () => {
    vi.mocked(api.fetchFolderOptions).mockResolvedValue({ folders: [folder] });
    const { result } = renderHookWithClient(() => useFolderOptions(true));
    await waitFor(() => expect(result.current.data?.folders).toEqual([folder]));
    expect(api.fetchFolderOptions).toHaveBeenCalledWith(true);
  });

  it('a switch flips at once and the server answer is refetched', async () => {
    let resolve!: (v: Awaited<ReturnType<typeof api.saveFolderOptions>>) => void;
    vi.mocked(api.saveFolderOptions).mockReturnValue(new Promise(r => { resolve = r; }));
    const { result, client } = renderHookWithClient(() => useSaveFolderOptions());
    client.setQueryData(qk.folderOptions(false), { folders: [folder, { ...folder, path: '/other' }] });
    const invalidate = vi.spyOn(client, 'invalidateQueries');
    act(() => { result.current.mutate({ path: '/mnt/To6', changes: { movie_folders: true } }); });
    await waitFor(() => expect(
      client.getQueryData<{ folders: typeof folder[] }>(qk.folderOptions(false))?.folders[0].options.movie_folders,
    ).toBe(true));
    expect(client.getQueryData<{ folders: typeof folder[] }>(qk.folderOptions(false))?.folders[1].options.movie_folders).toBe(false);
    act(() => resolve({ path: '/mnt/To6', options: { ...off, movie_folders: true }, organizing: false }));
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(api.saveFolderOptions).toHaveBeenCalledWith('/mnt/To6', { movie_folders: true });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['settings', 'folders'] });
  });

  it('a failed save puts the switch back', async () => {
    vi.mocked(api.saveFolderOptions).mockRejectedValue(new Error('nope'));
    const { result, client } = renderHookWithClient(() => useSaveFolderOptions());
    client.setQueryData(qk.folderOptions(false), { folders: [folder] });
    act(() => { result.current.mutate({ path: '/mnt/To6', changes: { theme_song: true } }); });
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(client.getQueryData<{ folders: typeof folder[] }>(qk.folderOptions(false))?.folders[0].options).toEqual(off);
  });

  it('previews what organising would do', async () => {
    const plan = { dry_run: true as const, moved: [], skipped: [], themes: [] };
    vi.mocked(api.previewOrganizeFolder).mockResolvedValue(plan);
    const { result } = renderHookWithClient(() => usePreviewOrganizeFolder());
    act(() => { result.current.mutate('/mnt/To6'); });
    await waitFor(() => expect(result.current.data).toEqual(plan));
    expect(api.previewOrganizeFolder).toHaveBeenCalledWith('/mnt/To6');
  });
});

describe('folder activity', () => {
  const idle = { current: null, queued: [], recent: [] };

  it('loads the worker state', async () => {
    vi.mocked(api.fetchFolderActivity).mockResolvedValue(idle);
    const { result } = renderHookWithClient(() => useFolderActivity());
    await waitFor(() => expect(result.current.data).toEqual(idle));
  });

  it('fetch again / a picked video writes the worker state into the cache and refreshes the history', async () => {
    const queued = { ...idle, queued: [{ id: 1, kind: 'theme' as const, target: '/m/A', queued_at: 1 }] };
    vi.mocked(api.refetchTheme).mockResolvedValue({ ...queued, started: true, path: '/m/A' });
    const { result, client } = renderHookWithClient(() => useRefetchTheme());
    const invalidate = vi.spyOn(client, 'invalidateQueries');
    act(() => { result.current.mutate({ target: { download_id: 4 }, url: 'https://y/1' }); });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(api.refetchTheme).toHaveBeenCalledWith({ download_id: 4 }, 'https://y/1');
    expect(client.getQueryData(qk.folderActivity())).toEqual(queued);
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['settings', 'themes'] });
  });

  it('sync themes and stop write the worker state into the cache', async () => {
    const state = { current: null, queued: [{ id: 2, kind: 'theme' as const, target: '/m/A/X', queued_at: 1 }], recent: [] };
    vi.mocked(api.syncThemes).mockResolvedValue({ ...state, themes: ['/m/A/X'], started: 1 });
    vi.mocked(api.stopFolderJobs).mockResolvedValue({ ...state, queued: [], cancelled: 1, stopped: false });
    const { result, client } = renderHookWithClient(() => ({ sync: useSyncThemes(), stop: useStopFolderJobs() }));
    act(() => { result.current.sync.mutate('/m/A'); });
    await waitFor(() => expect(result.current.sync.isSuccess).toBe(true));
    expect(api.syncThemes).toHaveBeenCalledWith('/m/A');
    expect(client.getQueryData(qk.folderActivity())).toEqual(state);
    act(() => { result.current.stop.mutate(); });
    await waitFor(() => expect(result.current.stop.isSuccess).toBe(true));
    expect(client.getQueryData(qk.folderActivity())).toEqual({ ...state, queued: [] });
  });

  it('searches for candidates', async () => {
    const res = { path: '/m/A', query: 'A theme song', results: [] };
    vi.mocked(api.searchThemes).mockResolvedValue(res);
    const { result } = renderHookWithClient(() => useSearchThemes());
    act(() => { result.current.mutate({ target: { path: '/m/A' }, query: 'q' }); });
    await waitFor(() => expect(result.current.data).toEqual(res));
    expect(api.searchThemes).toHaveBeenCalledWith({ path: '/m/A' }, 'q');
  });

  it('loads the theme history with its filters', async () => {
    vi.mocked(api.fetchThemeHistory).mockResolvedValue({ items: [], total: 0 });
    const { result } = renderHookWithClient(() => useThemeHistory(50, 'failed', 'dune', false));
    await waitFor(() => expect(result.current.data).toEqual({ items: [], total: 0 }));
    expect(api.fetchThemeHistory).toHaveBeenCalledWith({ limit: 50, status: 'failed', search: 'dune' });
  });
});
