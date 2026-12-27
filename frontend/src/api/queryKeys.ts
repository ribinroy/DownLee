import type { FetchDownloadsOptions, TorrentClient } from './index';

// Central registry of React Query keys. Every key is a function returning a
// readonly array so params are part of the key. Invalidate by prefix, e.g.
// queryClient.invalidateQueries({ queryKey: ['torrent'] }).
export const qk = {
  downloads: (filters: Omit<FetchDownloadsOptions, 'offset' | 'limit'>) => ['downloads', filters] as const,
  authors: () => ['authors'] as const,
  stats: () => ['stats'] as const,
  queue: () => ['queue'] as const,
  // Not under ['downloads']: the realtime layer patches every key there as
  // an infinite-query list.
  transferFiles: (downloadId: number) => ['transfer-files', downloadId] as const,
  renameInfo: (downloadId: number) => ['rename-info', downloadId] as const,
  subtitles: (sourceKey: string) => ['subtitles', sourceKey] as const,
  mediaInfo: (sourceKey: string) => ['media-info', sourceKey] as const,
  seekPreviews: (sourceKey: string) => ['seek-previews', sourceKey] as const,
  internetSpeed: () => ['speedtest', 'internet'] as const,
  speedResults: (kind: string) => ['speedtest', 'results', kind] as const,
  duplicateStatus: (includeHidden: boolean) => ['duplicates', 'status', includeHidden] as const,
  duplicateResults: (scanId: string, search: string, includeHidden: boolean) =>
    ['duplicates', 'results', scanId, search, includeHidden] as const,
  status: (includeHidden: boolean) => ['status', includeHidden] as const,
  mediaServers: () => ['settings', 'media-servers'] as const,
  audioSettings: () => ['settings', 'audio'] as const,
  speedLimits: () => ['settings', 'speed-limits'] as const,
  vrSettings: () => ['vr', 'settings'] as const,
  downloadProjection: (downloadId: number) => ['vr', 'projection', downloadId] as const,
  analytics: (days: number, groupBy: 'day' | 'hour', includeDeleted: boolean) =>
    ['analytics', days, groupBy, includeDeleted] as const,
  mappings: () => ['mappings'] as const,
  cookies: () => ['cookies'] as const,
  hiddenSettingsTabs: () => ['settings', 'hidden-tabs'] as const,
  ytdlpVersion: () => ['ytdlp', 'version'] as const,
  ytdlpUpdate: () => ['ytdlp', 'update'] as const,
  jobSchedules: () => ['jobs', 'schedules'] as const,
  users: () => ['users'] as const,
  botQueries: () => ['bot', 'queries'] as const,
  renameRules: () => ['rename-rules'] as const,
  folderOptions: (includeHidden: boolean) => ['settings', 'folders', includeHidden] as const,
  diskGuard: (includeHidden: boolean) => ['settings', 'disk-guard', includeHidden] as const,
  folderActivity: () => ['settings', 'folders-activity'] as const,
  themeHistory: (limit: number, status: string, search: string) => ['settings', 'themes', limit, status, search] as const,

  vpsConfig: () => ['vps', 'config'] as const,
  vpsFolders: () => ['vps', 'folders'] as const,
  vpsFiles: (showSecured: boolean) => ['vps', 'files', showSecured] as const,
  vpsUsage: () => ['vps', 'usage'] as const,

  torrentConfig: () => ['torrent', 'config'] as const,
  torrentList: (client: TorrentClient) => ['torrent', 'list', client] as const,
  torrentDetails: (client: TorrentClient, hash: string) => ['torrent', 'details', client, hash] as const,

  fileRoots: (includeHidden: boolean) => ['files', 'roots', includeHidden] as const,
  fileList: (path: string, showHidden: boolean) => ['files', 'list', path, showHidden] as const,
  fileSearch: (path: string, query: string, showHidden: boolean) =>
    ['files', 'search', path, query, showHidden] as const,
  fileSize: (path: string) => ['files', 'size', path] as const,
  fileText: (path: string) => ['files', 'text', path] as const,
  fileTransfers: () => ['files', 'transfers'] as const,
  fileTransferFiles: (id: string) => ['files', 'transfers', id, 'files'] as const,

  telegramStatus: () => ['telegram', 'status'] as const,
  telegramApiConfig: () => ['telegram', 'api'] as const,
  telegramDialogs: () => ['telegram', 'dialogs'] as const,
} as const;
