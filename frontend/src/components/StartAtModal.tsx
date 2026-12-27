import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { CalendarClock, Loader2 } from 'lucide-react';
import type { Download } from '../types';
import { useSetStartAt } from '../hooks/useQueue';
import { startProblem, startTime, toLocalInput, type StartChoice } from '../utils/startAt';
import { StartAtPicker } from './StartAtPicker';

/** Set, change or remove the start time of a download that is waiting. */
export function StartAtModal({ download, startAt, onClose }: {
  download: Download;
  /** The time it has now, if any. */
  startAt: string | null;
  onClose: () => void;
}) {
  const [choice, setChoice] = useState<StartChoice>(() => (startAt
    ? { kind: 'custom', custom: toLocalInput(new Date(startAt)) }
    : { kind: 'night', custom: '' }));
  const save = useSetStartAt();

  // Before the queue dialog under this one hears it, or Escape closes both
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.stopPropagation();
      onClose();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [onClose]);

  const send = (at: Date | null) =>
    save.mutate({ messageId: download.message_id as string, startAt: at && at.toISOString() }, { onSuccess: onClose });

  const button = 'flex-1 flex items-center justify-center gap-2 whitespace-nowrap py-2.5 px-2 sm:px-3 text-sm sm:text-base text-white rounded-lg transition-colors disabled:opacity-50';
  return createPortal(
    // React events bubble out of a portal: stop them, or the dialog under this one closes too
    <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-[110] p-4" onClick={e => { e.stopPropagation(); onClose(); }}>
      <form
        role="dialog" aria-modal="true" aria-label="Start at"
        onClick={e => e.stopPropagation()}
        onSubmit={e => { e.preventDefault(); if (!startProblem(choice)) send(startTime(choice)); }}
        className="bg-slate-800 rounded-xl w-full max-w-md border border-slate-700 shadow-xl"
      >
        <div className="p-4 sm:p-6">
          <h3 className="flex items-center gap-2 text-base sm:text-lg font-semibold text-white">
            <CalendarClock className="w-4 h-4 text-violet-300" /> Start at
          </h3>
          <p className="mt-1 mb-4 text-sm text-slate-400 truncate" title={download.file}>{download.file}</p>
          <StartAtPicker value={choice} onChange={setChoice} kinds={['hour', 'night', 'custom']} />
        </div>
        <div className="flex gap-2 sm:gap-3 p-3 sm:p-4 border-t border-slate-700">
          <button type="button" onClick={onClose} className={`${button} bg-slate-700 hover:bg-slate-600`}>Cancel</button>
          {startAt && (
            <button type="button" onClick={() => send(null)} disabled={save.isPending} title="It takes its normal turn in the queue" className={`${button} bg-slate-700 hover:bg-slate-600`}>
              Clear time
            </button>
          )}
          <button type="submit" disabled={save.isPending || !!startProblem(choice)} className={`${button} bg-cyan-600 hover:bg-cyan-500`}>
            {save.isPending && <Loader2 className="w-4 h-4 animate-spin" />} Save
          </button>
        </div>
      </form>
    </div>,
    document.body,
  );
}
