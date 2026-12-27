import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import {
  fetchMappings, createMapping, updateMapping, deleteMapping,
  fetchCookies, saveCookies, fetchHiddenSettingsTabs, saveHiddenSettingsTabs,
  getYtdlpVersion, fetchYtdlpUpdate, upgradeYtdlp, syncThumbnails, checkFiles, runThemeSync, fetchJobSchedules, saveJobSchedule,
  fetchUsers, syncUsers, updateUserRole,
  fetchBotQueries, saveBotQuery, deleteBotQuery, testBotQuery,
  fetchRenameRules, createRenameRule, updateRenameRule, deleteRenameRule,
  reorderRenameRules, testRenameRules, applyRenameRules,
  fetchFolderOptions, saveFolderOptions, previewOrganizeFolder, fetchFolderActivity, refetchTheme, searchThemes, syncThemes, stopFolderJobs, fetchThemeHistory,
  type ThemeTarget, type ThemeHistoryFilter, type JobScheduleUpdate,
  type RenameRuleInput, type FolderOptions, type DestinationFolder,
} from '../api';
import { qk } from '../api/queryKeys';

// --- Source mappings ---
export function useMappings() {
  return useQuery({ queryKey: qk.mappings(), queryFn: fetchMappings });
}

export function useCreateMapping() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (data: Parameters<typeof createMapping>[0]) => createMapping(data),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.mappings() }),
  });
}

export function useUpdateMapping() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (vars: { id: number; data: Parameters<typeof updateMapping>[1] }) => updateMapping(vars.id, vars.data),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.mappings() }),
  });
}

export function useDeleteMapping() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => deleteMapping(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.mappings() }),
  });
}

// --- Cookies ---
export function useCookies(enabled = true) {
  return useQuery({ queryKey: qk.cookies(), queryFn: fetchCookies, enabled });
}

export function useSaveCookies() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (cookies: string) => saveCookies(cookies),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.cookies() }),
  });
}

// --- Settings tabs hidden until unlocked ---
export function useHiddenSettingsTabs() {
  return useQuery({ queryKey: qk.hiddenSettingsTabs(), queryFn: fetchHiddenSettingsTabs });
}

/** Saves the whole list. Optimistic, so a switch flips at once; rolled back
 *  if the server refuses, and the server's answer wins either way. */
export function useSaveHiddenSettingsTabs() {
  const qc = useQueryClient();
  const key = qk.hiddenSettingsTabs();
  return useMutation({
    mutationFn: (hidden: string[]) => saveHiddenSettingsTabs(hidden),
    onMutate: async (hidden) => {
      await qc.cancelQueries({ queryKey: key });
      const previous = qc.getQueryData<string[]>(key);
      qc.setQueryData(key, hidden);
      return { previous };
    },
    onError: (_e, _v, ctx) => { if (ctx) qc.setQueryData(key, ctx.previous); },
    onSuccess: (saved) => qc.setQueryData(key, saved),
  });
}

// --- yt-dlp jobs ---
export function useYtdlpVersion(enabled = true) {
  return useQuery({ queryKey: qk.ytdlpVersion(), queryFn: getYtdlpVersion, enabled });
}

/** What an update is doing; followed closely while one runs, and looked at now
 *  and then otherwise, since the scheduler can start one too. */
export function useYtdlpUpdate(enabled = true) {
  return useQuery({
    enabled,
    queryKey: qk.ytdlpUpdate(),
    queryFn: fetchYtdlpUpdate,
    staleTime: 0,
    refetchInterval: q => (q.state.data?.running ? 1500 : 30_000),
  });
}

export function useUpgradeYtdlp() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (retrySkipped: boolean) => upgradeYtdlp(retrySkipped),
    onSuccess: state => qc.setQueryData(qk.ytdlpUpdate(), state),
  });
}

export function useSyncThumbnails() {
  return useMutation({ mutationFn: () => syncThumbnails() });
}

/** Flips downloads' "file deleted" flags, so every downloads list (and the
 *  job's own last-run line) is stale afterwards. */
export function useCheckFiles() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => checkFiles(),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ['downloads'] });
      qc.invalidateQueries({ queryKey: qk.jobSchedules() });
    },
  });
}

/** The theme sync job: themes and folders change, and so does its last run. */
export function useThemeSync() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => runThemeSync(),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: qk.jobSchedules() });
      qc.invalidateQueries({ queryKey: qk.folderActivity() });
      qc.invalidateQueries({ queryKey: ['settings', 'themes'] });
    },
  });
}

// --- Users ---
export function useUsers() {
  return useQuery({ queryKey: qk.users(), queryFn: () => fetchUsers().then(r => r.users) });
}

export function useSyncUsers() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: () => syncUsers(), onSuccess: () => qc.invalidateQueries({ queryKey: qk.users() }) });
}

export function useUpdateUserRole() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (vars: { userId: number; role: 'admin' | 'user' }) => updateUserRole(vars.userId, vars.role),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.users() }),
  });
}

// --- Bot queries ---
export function useBotQueries() {
  return useQuery({ queryKey: qk.botQueries(), queryFn: () => fetchBotQueries().then(r => r.queries) });
}

export function useSaveBotQuery() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (vars: { key: string; command: string; originalKey?: string }) =>
      saveBotQuery(vars.key, vars.command, vars.originalKey),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.botQueries() }),
  });
}

export function useDeleteBotQuery() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (key: string) => deleteBotQuery(key),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.botQueries() }),
  });
}

export function useTestBotQuery() {
  return useMutation({ mutationFn: (command: string) => testBotQuery(command) });
}

// --- Rename rules ----------------------------------------------------------

export function useRenameRules(enabled = true) {
  return useQuery({
    queryKey: qk.renameRules(),
    queryFn: fetchRenameRules,
    enabled,
  });
}

/** Any rule edit changes what future downloads are named, so refresh both. */
function useRefreshRules() {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: qk.renameRules() });
    qc.invalidateQueries({ queryKey: ['rename-preview'] });
  };
}

export function useCreateRenameRule() {
  const refresh = useRefreshRules();
  return useMutation({ mutationFn: (rule: RenameRuleInput) => createRenameRule(rule), onSuccess: refresh });
}

export function useUpdateRenameRule() {
  const refresh = useRefreshRules();
  return useMutation({
    mutationFn: ({ id, rule }: { id: number; rule: RenameRuleInput }) => updateRenameRule(id, rule),
    onSuccess: refresh,
  });
}

export function useDeleteRenameRule() {
  const refresh = useRefreshRules();
  return useMutation({ mutationFn: (id: number) => deleteRenameRule(id), onSuccess: refresh });
}

export function useReorderRenameRules() {
  const refresh = useRefreshRules();
  return useMutation({ mutationFn: (ids: number[]) => reorderRenameRules(ids), onSuccess: refresh });
}

/** Live preview of the saved chain over real filenames. */
export function useRenamePreview(enabled = true) {
  return useQuery({
    queryKey: ['rename-preview', 'saved'],
    queryFn: () => testRenameRules(),
    enabled,
    staleTime: 0,
  });
}

export function useApplyRenameRules() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (dryRun: boolean) => applyRenameRules(dryRun),
    onSuccess: (_data, dryRun) => {
      // A real run changes filenames the downloads list is showing.
      if (!dryRun) {
        qc.invalidateQueries({ queryKey: ['downloads'] });
        qc.invalidateQueries({ queryKey: ['rename-preview'] });
      }
    },
  });
}

export function useJobSchedules(enabled = true) {
  return useQuery({
    queryKey: qk.jobSchedules(),
    queryFn: fetchJobSchedules,
    enabled,
    // Scheduled runs happen behind the app's back, so "last run" is refreshed
    // while the tab is open rather than only on mount.
    refetchInterval: enabled ? 60_000 : false,
  });
}

export function useSaveJobSchedule() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (vars: { jobId: string; update: JobScheduleUpdate }) =>
      saveJobSchedule(vars.jobId, vars.update),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.jobSchedules() }),
  });
}

// --- Folder options (movie folders + theme songs) ---
export function useFolderOptions(includeHidden: boolean) {
  return useQuery({
    queryKey: qk.folderOptions(includeHidden),
    queryFn: () => fetchFolderOptions(includeHidden),
  });
}

/** Saved on flip, applied optimistically so the switch doesn't lag; the
 *  server's answer (which couples the options - a theme needs a movie
 *  folder) then wins. */
export function useSaveFolderOptions() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (vars: { path: string; changes: Partial<FolderOptions> }) =>
      saveFolderOptions(vars.path, vars.changes),
    onMutate: async ({ path, changes }) => {
      await qc.cancelQueries({ queryKey: ['settings', 'folders'] });
      const snapshots = qc.getQueriesData<{ folders: DestinationFolder[] }>({ queryKey: ['settings', 'folders'] });
      qc.setQueriesData<{ folders: DestinationFolder[] }>({ queryKey: ['settings', 'folders'] }, old => old && {
        folders: old.folders.map(f => (f.path === path ? { ...f, options: { ...f.options, ...changes } } : f)),
      });
      return { snapshots };
    },
    onError: (_e, _v, ctx) => ctx?.snapshots.forEach(([key, data]) => qc.setQueryData(key, data)),
    onSettled: () => qc.invalidateQueries({ queryKey: ['settings', 'folders'] }),
  });
}

export function usePreviewOrganizeFolder() {
  return useMutation({ mutationFn: (path: string) => previewOrganizeFolder(path) });
}

/** The movie-folders worker: polled every 2s while something runs or
 *  waits, every 15s otherwise (a download starting is what wakes it). */
export function useFolderActivity() {
  return useQuery({
    queryKey: qk.folderActivity(),
    queryFn: fetchFolderActivity,
    staleTime: 0,
    refetchInterval: q => (q.state.data && (q.state.data.current || q.state.data.queued.length) ? 2000 : 15000),
  });
}

/** Fetch a theme again, or take a picked video (`url`). The worker's new
 *  state comes back with the answer and goes straight into the cache. */
export function useRefetchTheme() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (vars: { target: ThemeTarget; url?: string }) => refetchTheme(vars.target, vars.url),
    onSuccess: ({ current, running, queued, recent }) => {
      qc.setQueryData(qk.folderActivity(), { current, running, queued, recent });
      qc.invalidateQueries({ queryKey: ['settings', 'themes'] });
    },
  });
}

/** Sync themes: queue the missing ones of a folder. */
export function useSyncThemes() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (path: string) => syncThemes(path),
    onSuccess: ({ current, running, queued, recent }) => {
      qc.setQueryData(qk.folderActivity(), { current, running, queued, recent });
      qc.invalidateQueries({ queryKey: ['settings', 'themes'] });
    },
  });
}

/** Stop: empty the worker's line and kill what runs. */
export function useStopFolderJobs() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => stopFolderJobs(),
    onSuccess: ({ current, running, queued, recent }) => {
      qc.setQueryData(qk.folderActivity(), { current, running, queued, recent });
      qc.invalidateQueries({ queryKey: ['settings', 'themes'] });
    },
  });
}

/** YouTube candidates to pick a theme from. */
export function useSearchThemes() {
  return useMutation({
    mutationFn: (vars: { target: ThemeTarget; query?: string }) => searchThemes(vars.target, vars.query),
  });
}

/** The theme_downloads table, newest first. Polled while a fetch runs. */
export function useThemeHistory(limit: number, status: ThemeHistoryFilter, search: string, live: boolean) {
  return useQuery({
    queryKey: qk.themeHistory(limit, status, search),
    queryFn: () => fetchThemeHistory({ limit, status, search }),
    staleTime: 0,
    placeholderData: prev => prev,
    refetchInterval: live ? 3000 : 30000,
  });
}
