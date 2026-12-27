import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { qk } from '../api/queryKeys';
import {
  fetchMediaServers, saveMediaServer, deleteMediaServer, testMediaServer, refreshMediaServer,
  type MediaServer, type MediaServerChanges, type MediaServerKind,
} from '../api/mediaServers';

/** Polled while the tab is open: refreshes happen in the background. */
export function useMediaServers() {
  return useQuery({ queryKey: qk.mediaServers(), queryFn: fetchMediaServers, staleTime: 0, refetchInterval: 10_000 });
}

/** Every write answers with the server's new state, which goes straight into
 *  the list. */
function useServerMutation<V>(fn: (v: V) => Promise<MediaServer>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (v: V) => {
      // A poll already under way would put the old state back
      await qc.cancelQueries({ queryKey: qk.mediaServers() });
      return fn(v);
    },
    onSuccess: server => qc.setQueryData<MediaServer[]>(qk.mediaServers(),
      old => old?.map(s => (s.kind === server.kind ? server : s))),
  });
}

export const useSaveMediaServer = (kind: MediaServerKind) =>
  useServerMutation((changes: MediaServerChanges) => saveMediaServer(kind, changes));
export const useDeleteMediaServer = (kind: MediaServerKind) =>
  useServerMutation<void>(() => deleteMediaServer(kind));
export const useRefreshMediaServer = (kind: MediaServerKind) =>
  useServerMutation<void>(() => refreshMediaServer(kind));

export const useTestMediaServer = (kind: MediaServerKind) =>
  useMutation({ mutationFn: (form: { url: string; token?: string }) => testMediaServer(kind, form) });
