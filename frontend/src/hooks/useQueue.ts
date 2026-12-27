import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import {
  fetchQueue, setQueueLimits, reorderQueue, startQueuedNow, stopAllDownloads, resumeAllDownloads, setStartAt,
} from '../api';
import { qk } from '../api/queryKeys';
import { notify } from '../lib/notify';
import type { Download, QueueSource, QueueState } from '../types';

/** Which slot a download counts against - mirrors backend/resume.source_of(). */
export function queueSourceOf(d: Pick<Download, 'downloaded_from' | 'url'>): QueueSource {
  if (d.downloaded_from === 'vps') return 'vps';
  if (d.downloaded_from === 'telegram') return 'telegram';
  return d.url ? 'ytdlp' : 'telegram';
}

/** The download queue. Kept fresh by the socket ('queue:changed' and every
 *  download status change invalidate it); the interval is only a backstop. */
export function useQueue() {
  return useQuery({
    queryKey: qk.queue(),
    queryFn: fetchQueue,
    staleTime: 0,
    refetchInterval: 15_000,
  });
}

/** Where a waiting download stands in line (1-based), or null. */
export function useQueuePlace(messageId: string | null | undefined) {
  const { data } = useQueue();
  if (!messageId || !data) return null;
  const index = data.waiting.findIndex(d => d.message_id === messageId);
  return index < 0 ? null : index + 1;
}

/** Why a waiting download is held back by its disk, or null. */
export function useQueueHold(messageId: string | null | undefined) {
  const { data } = useQueue();
  return (messageId && data?.waiting.find(d => d.message_id === messageId)?.hold) || null;
}

/** When a waiting download is set to start, or null when it is in the line. The
 *  queue knows best; the record only fills in until it has caught up. */
export function useQueueStartAt(download: Pick<Download, 'message_id' | 'status' | 'start_at'>) {
  const { data } = useQueue();
  if (download.status !== 'waiting') return null;
  const is = (d: Download) => d.message_id === download.message_id;
  if (data?.waiting.some(is)) return null;
  return data?.scheduled?.find(is)?.start_at ?? download.start_at ?? null;
}

export function useSetStartAt() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ messageId, startAt }: { messageId: string; startAt: string | null }) => setStartAt(messageId, startAt),
    onSuccess: (state) => qc.setQueryData(qk.queue(), state),
    onError: (e) => {
      notify({ type: 'error', title: "Couldn't change the start time", message: e.message });
      qc.invalidateQueries({ queryKey: qk.queue() }); // most likely it has just started
    },
  });
}

export function useSetQueueLimits() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (limits: Partial<QueueState['limits']>) => setQueueLimits(limits),
    // Optimistic, so a stepper clicked three times in a row counts all three
    onMutate: (limits) => {
      qc.setQueryData<QueueState>(qk.queue(), old =>
        old ? { ...old, limits: { ...old.limits, ...limits } } : old);
    },
    onSuccess: (state) => qc.setQueryData(qk.queue(), state),
    onError: () => qc.invalidateQueries({ queryKey: qk.queue() }),
  });
}

export function useReorderQueue() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (messageIds: string[]) => reorderQueue(messageIds),
    // Apply the new order at once - waiting for the round trip makes a
    // dropped row snap back to where it was for a moment. The ids cover
    // running and waiting downloads; the top as many as are running now are
    // shown running (the server's answer then says which really are).
    onMutate: (messageIds) => {
      qc.setQueryData<QueueState>(qk.queue(), old => {
        if (!old) return old;
        const all = [...old.running, ...old.waiting];
        const byId = new Map(all.map(d => [d.message_id, d]));
        const ordered = messageIds.map(id => byId.get(id)).filter(d => d !== undefined);
        const slots = old.running.length;
        return { ...old, running: ordered.slice(0, slots), waiting: ordered.slice(slots) };
      });
    },
    onSuccess: (state) => qc.setQueryData(qk.queue(), state),
    onError: () => qc.invalidateQueries({ queryKey: qk.queue() }),
  });
}

export function useStartQueuedNow() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (messageId: string) => startQueuedNow(messageId),
    onSuccess: (state) => {
      qc.setQueryData(qk.queue(), state);
      qc.invalidateQueries({ queryKey: ['downloads'] });
    },
    // It passes the limits, not the disk guard - say which it was
    onError: (e) => notify({ type: 'error', title: "Can't start it now", message: e.message, duration: 7000 }),
  });
}

/** Bulk actions change many rows at once: take the queue from the response
 *  and refetch the downloads list rather than patching it row by row. */
function useBulkQueueAction<T extends QueueState>(fn: () => Promise<T>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (state) => {
      qc.setQueryData(qk.queue(), state);
      qc.invalidateQueries({ queryKey: ['downloads'] });
      qc.invalidateQueries({ queryKey: qk.stats() });
    },
  });
}

export const useStopAllDownloads = () => useBulkQueueAction(stopAllDownloads);
export const useResumeAllDownloads = () => useBulkQueueAction(resumeAllDownloads);
