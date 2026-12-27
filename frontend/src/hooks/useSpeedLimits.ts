import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { fetchSpeedLimits, saveSpeedLimits, type SpeedLimits, type SpeedLimitsUpdate, type SpeedRule } from '../api/speedLimits';
import { qk } from '../api/queryKeys';
import { notify } from '../lib/notify';
import { refetchDelay } from '../utils/speedLimits';

const SAVE_KEY = ['save-speed-limits'];

/** The limits and what is in force. The schedule moves on by itself, so it is
 *  refetched while shown, and right after the next change is due. */
export function useSpeedLimits() {
  return useQuery({
    queryKey: qk.speedLimits(),
    queryFn: fetchSpeedLimits,
    staleTime: 0,
    refetchInterval: query => refetchDelay(query.state.data),
  });
}

/** Saving, optimistically: an edit made before the last one is saved builds on
 *  it, so `editRules` starts from the list on screen, not from a render's copy. */
export function useSaveSpeedLimits() {
  const qc = useQueryClient();
  const mutation = useMutation({
    mutationKey: SAVE_KEY,
    mutationFn: (update: SpeedLimitsUpdate) => saveSpeedLimits(update),
    // One at a time: a save carries the whole rule list, so two overtaking
    // each other would undo the later edit.
    scope: { id: 'speed-limits' },
    onSuccess: saved => {
      // With another save behind this one, its edit is already on screen
      if (qc.isMutating({ mutationKey: SAVE_KEY }) <= 1) qc.setQueryData(qk.speedLimits(), saved);
    },
    onError: error => {
      notify({ type: 'error', title: "Couldn't save the speed limits", message: error.message, duration: 7000 });
      return qc.invalidateQueries({ queryKey: qk.speedLimits() });
    },
  });
  const save = (update: SpeedLimitsUpdate) => {
    void qc.cancelQueries({ queryKey: qk.speedLimits() });
    qc.setQueryData<SpeedLimits>(qk.speedLimits(), old => old && { ...old, ...update });
    mutation.mutate(update);
  };
  const editRules = (edit: (rules: SpeedRule[]) => SpeedRule[]) => {
    const current = qc.getQueryData<SpeedLimits>(qk.speedLimits());
    if (current) save({ rules: edit(current.rules) });
  };
  return { save, editRules, isPending: mutation.isPending };
}
