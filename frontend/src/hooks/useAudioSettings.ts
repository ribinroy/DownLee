import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { fetchAudioSettings, saveAudioSettings } from '../api/audio';
import { qk } from '../api/queryKeys';

/** Never served stale: whether the folder can be written to is part of it. */
export function useAudioSettings(enabled = true) {
  return useQuery({ queryKey: qk.audioSettings(), queryFn: fetchAudioSettings, enabled, staleTime: 0 });
}

export function useSaveAudioSettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: saveAudioSettings,
    onSuccess: state => {
      qc.setQueryData(qk.audioSettings(), state);
      // The music folder is a place in the explorer and on the disk list
      void qc.invalidateQueries({ queryKey: ['files', 'roots'] });
      void qc.invalidateQueries({ queryKey: ['settings', 'disk-guard'] });
      void qc.invalidateQueries({ queryKey: ['duplicates', 'status'] });
    },
  });
}
