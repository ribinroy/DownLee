import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  cancelDuplicateScan, deleteDuplicates, fetchDuplicateResults, fetchDuplicateStatus, startDuplicateScan,
} from '../api/duplicates';
import { qk } from '../api/queryKeys';

const PAGE = 30;

/** The scan is the server's: polled every second while one runs, so a reload
 *  or another device picks it up where it is. */
export function useDuplicateStatus(includeHidden: boolean) {
  return useQuery({
    queryKey: qk.duplicateStatus(includeHidden),
    queryFn: () => fetchDuplicateStatus(includeHidden),
    staleTime: 0,
    refetchInterval: q => (q.state.data?.scan?.running ? 1000 : false),
  });
}

/** Pages of confirmed groups. `scanId` null (nothing finished) asks nothing. */
export function useDuplicateResults(scanId: string | null, search: string, includeHidden: boolean) {
  return useInfiniteQuery({
    queryKey: qk.duplicateResults(scanId ?? '', search, includeHidden),
    queryFn: ({ pageParam }) => fetchDuplicateResults({ includeHidden, search, offset: pageParam, limit: PAGE }),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => {
      const loaded = pages.reduce((n, p) => n + p.groups.length, 0);
      return last.groups.length && loaded < last.total ? loaded : undefined;
    },
    enabled: !!scanId,
    staleTime: 0,
  });
}

export function useStartDuplicateScan() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { folders: string[]; minSize: number; includeHidden: boolean }) =>
      startDuplicateScan(v.folders, v.minSize, v.includeHidden),
    onSettled: () => qc.invalidateQueries({ queryKey: ['duplicates', 'status'] }),
  });
}

export function useCancelDuplicateScan() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: cancelDuplicateScan,
    onSettled: () => qc.invalidateQueries({ queryKey: ['duplicates', 'status'] }),
  });
}

export function useDeleteDuplicates() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: deleteDuplicates,
    // Settled, not success: a refused delete often means the list is out of date
    onSettled: () => Promise.all([['duplicates'], ['files'], ['downloads']]
      .map(queryKey => qc.invalidateQueries({ queryKey }))),
  });
}
