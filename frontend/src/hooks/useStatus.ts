import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { checkStatus, fetchStatus } from '../api/status';
import { qk } from '../api/queryKeys';
import { notify } from '../lib/notify';
import { statusPollDelay } from '../utils/status';

/** The server only checks things when asked, so this polls while the page is
 *  shown (not in a background tab): quickly while a check is running, slowly
 *  otherwise. */
export function useStatus(includeHidden: boolean) {
  return useQuery({
    queryKey: qk.status(includeHidden),
    queryFn: () => fetchStatus(includeHidden),
    staleTime: 0,
    refetchOnWindowFocus: true,
    refetchInterval: query => statusPollDelay(query.state.data),
  });
}

export function useCheckStatus(includeHidden: boolean) {
  const qc = useQueryClient();
  return useMutation({
    // A poll already under way would put the older answer back
    onMutate: () => qc.cancelQueries({ queryKey: qk.status(includeHidden) }),
    mutationFn: () => checkStatus(includeHidden),
    onSuccess: status => qc.setQueryData(qk.status(includeHidden), status),
    onError: error => notify({ type: 'error', title: "Couldn't check again", message: error.message }),
  });
}
