import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { fetchDiskGuard, saveDiskGuard, type DiskGuardChanges } from '../api/diskGuard';
import { qk } from '../api/queryKeys';

/** Every destination disk with live free space, so it is polled while shown. */
export function useDiskGuard(includeHidden: boolean) {
  return useQuery({
    queryKey: qk.diskGuard(includeHidden),
    queryFn: () => fetchDiskGuard(includeHidden),
    staleTime: 0,
    refetchInterval: 10_000,
  });
}

export function useSaveDiskGuard(includeHidden: boolean) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (changes: DiskGuardChanges) => saveDiskGuard(changes, includeHidden),
    onSuccess: state => qc.setQueryData(qk.diskGuard(includeHidden), state),
  });
}
