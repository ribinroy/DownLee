import { useMutation, useQuery, useQueryClient, type InfiniteData, type QueryClient } from '@tanstack/react-query';
import { fetchRenameInfo, renameDownload } from '../api';
import { qk } from '../api/queryKeys';
import type { RenamedUpdate } from '../api/socket';
import type { Download, DownloadsResponse } from '../types';

const FIELDS = ['file', 'subfolder', 'file_deleted', 'theme'] as const;

/** A download was renamed - here, in the explorer, by the rename rules or on
 *  another device: patch its row in every list, and drop what was read from
 *  the old path (tracks and details carry the filename). */
export function applyRenamed(qc: QueryClient, update: RenamedUpdate) {
  if (update.bulk) {
    qc.invalidateQueries({ queryKey: ['downloads'] });
  } else {
    // Only what the event carries: the rename rules' one names just the file
    const patch: Partial<Download> = {};
    for (const key of FIELDS) {
      if (update[key] !== undefined) Object.assign(patch, { [key]: update[key] });
    }
    qc.setQueriesData<InfiniteData<DownloadsResponse>>({ queryKey: ['downloads'] }, old => old && {
      ...old,
      pages: old.pages.map(page => ({
        ...page, downloads: page.downloads.map(d => (d.id === update.id ? { ...d, ...patch } : d)),
      })),
    });
  }
  for (const queryKey of [['subtitles'], ['media-info'], ['transfer-files'], ['vr', 'projection'],
    ['settings', 'themes'], ['files']]) {
    qc.invalidateQueries({ queryKey });
  }
}

/** What a rename would touch, or (as the error) why it can't be done. Asked
 *  every time the dialog opens: the disk may have changed since. */
export function useRenameInfo(id: number) {
  return useQuery({ queryKey: qk.renameInfo(id), queryFn: () => fetchRenameInfo(id), staleTime: 0, gcTime: 0, retry: false });
}

export function useRenameDownload() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, name }: { id: number; name: string }) => renameDownload(id, name),
    onSuccess: res => { if (res.renamed) applyRenamed(qc, { ...res.download, theme: undefined }); },
  });
}
