import { useEffect, useRef } from 'react';
import { START_LABEL, defaultCustom, fullStartAt, startProblem, startTime, type StartChoice, type StartKind } from '../utils/startAt';

/** When a download starts: a few quick choices, or a date and time. */
export function StartAtPicker({ value, onChange, kinds = ['now', 'hour', 'night', 'custom'] }: {
  value: StartChoice;
  onChange: (choice: StartChoice) => void;
  kinds?: StartKind[];
}) {
  const problem = startProblem(value);
  const at = startTime(value);
  // In a dialog that scrolls (a phone) the field would open below the fold
  const ref = useRef<HTMLDivElement>(null);
  const custom = value.kind === 'custom';
  useEffect(() => { if (custom) ref.current?.scrollIntoView?.({ block: 'nearest' }); }, [custom]);
  return (
    <div ref={ref} role="group" aria-label="Start at" className="scroll-mb-3">
      <div className="flex flex-wrap gap-1.5 sm:gap-2">
        {kinds.map(kind => (
          <button
            key={kind}
            type="button"
            aria-pressed={value.kind === kind}
            onClick={() => onChange({ kind, custom: value.custom || (kind === 'custom' ? defaultCustom() : '') })}
            className={`py-1.5 px-2 sm:px-2.5 rounded-lg text-xs sm:text-sm border transition-colors ${
              value.kind === kind
                ? 'bg-cyan-500/20 border-cyan-500/50 text-white'
                : 'bg-slate-900 border-slate-600 text-slate-300 hover:border-slate-500'
            }`}
          >
            {START_LABEL[kind]}
          </button>
        ))}
      </div>
      {custom && (
        // 16px on a phone, or iOS zooms the page on focus
        <input
          type="datetime-local"
          aria-label="Start date and time"
          value={value.custom}
          onChange={e => onChange({ kind: 'custom', custom: e.target.value })}
          className="mt-2 block w-full min-w-0 bg-slate-900 border border-slate-600 rounded-lg py-2 px-3 text-base sm:text-sm text-white [color-scheme:dark] focus:outline-none focus:border-cyan-500"
        />
      )}
      {problem
        ? <p role="alert" className="mt-1.5 text-xs text-red-400">{problem}</p>
        : at && <p className="mt-1.5 text-xs text-slate-400">Joins the queue {fullStartAt(at)}</p>}
    </div>
  );
}
