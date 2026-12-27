import { useState } from 'react';
import { HardDrive, Loader2, RotateCcw } from 'lucide-react';
import type { DiskGuardChanges, GuardedDisk } from '../api/diskGuard';
import { useDiskGuard, useSaveDiskGuard } from '../hooks/useDiskGuard';
import { useErrorToast, notify } from '../lib/notify';
import { diskState, fromGb, toGb, type DiskTone } from '../utils/diskGuard';
import { formatBytes } from '../utils/format';
import { useLayoutContext } from './Layout';

const TONE: Record<DiskTone, { badge: string; bar: string }> = {
  ok: { badge: 'bg-green-500/15 text-green-400', bar: 'bg-cyan-500' },
  held: { badge: 'bg-amber-500/15 text-amber-300', bar: 'bg-amber-500' },
  off: { badge: 'bg-slate-700/60 text-slate-400', bar: 'bg-slate-500' },
  unknown: { badge: 'bg-red-500/15 text-red-300', bar: 'bg-slate-600' },
};

/**
 * Settings -> Storage: how much space stays free on the disks downloads are
 * written to. One default, a minimum of its own per disk where wanted, and
 * what each disk looks like right now. Every control saves on change.
 */
export function LowDiskSettings() {
  const { showSecured } = useLayoutContext();
  const query = useDiskGuard(showSecured);
  const saveMut = useSaveDiskGuard(showSecured);
  useErrorToast(query.error, "Couldn't load the disks");

  const save = (changes: DiskGuardChanges) => saveMut.mutate(changes, {
    onError: e => notify({ type: 'error', title: "Couldn't save", message: e.message }),
  });

  const data = query.data;
  if (!data) {
    return query.isError
      ? <p className="text-sm text-slate-400">Couldn't load the disks.</p>
      : <div className="flex items-center gap-2 text-slate-400 text-sm"><Loader2 className="w-4 h-4 animate-spin" /> Loading…</div>;
  }

  return (
    <section aria-labelledby="low-disk-title" className="space-y-4">
      <div className="flex items-start gap-3">
        <div className="flex-1 min-w-0">
          <h3 id="low-disk-title" className="text-sm font-semibold text-white">Low-disk protection</h3>
          <p className="text-sm text-slate-400">
            Downloads wait when their disk would drop below the minimum, and running ones go back to
            waiting with their bytes kept. They start again once there is room. Nothing is deleted.
          </p>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={data.enabled}
          aria-label="Low-disk protection"
          disabled={saveMut.isPending}
          onClick={() => save({ enabled: !data.enabled })}
          className={`relative w-10 h-6 rounded-full transition-colors shrink-0 ${data.enabled ? 'bg-cyan-600' : 'bg-slate-600'}`}
        >
          <span className={`absolute top-1 left-1 w-4 h-4 rounded-full bg-white transition-transform ${data.enabled ? 'translate-x-4' : ''}`} />
        </button>
      </div>

      <div className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-700/60 bg-slate-900/40 px-3 py-2.5 ${data.enabled ? '' : 'opacity-60'}`}>
        <span className="min-w-0">
          <span className="block text-sm text-slate-200">Keep free on every disk</span>
          <span className="block text-xs text-slate-500">
            {toGb(data.default_min_free)} GB leaves room for the database, logs and joining a video. 0 turns it off.
          </span>
        </span>
        <GbInput label="Keep free on every disk" value={data.min_free} onSave={min_free => save({ min_free })} />
      </div>

      <ul className="space-y-3">
        {data.disks.map(disk => (
          <DiskCard key={disk.path} disk={disk} enabled={data.enabled} onMinimum={value => save({ disks: { [disk.path]: value } })} />
        ))}
      </ul>
    </section>
  );
}

function DiskCard({ disk, enabled, onMinimum }: {
  disk: GuardedDisk;
  enabled: boolean;
  onMinimum: (bytes: number | null) => void;
}) {
  const { tone, label } = diskState(disk, enabled);
  const { total, free } = disk;
  const known = disk.readable && total !== null && free !== null && total > 0;
  return (
    <li aria-label={disk.path} className="rounded-lg border border-slate-700/60 bg-slate-900/40 p-3 space-y-2">
      <div className="flex items-center gap-2">
        <HardDrive className="w-4 h-4 text-slate-400 shrink-0" />
        <span className="flex-1 min-w-0 truncate text-sm text-white" title={disk.path}>{disk.path}</span>
        <span className={`shrink-0 rounded px-2 py-0.5 text-xs ${TONE[tone].badge}`}>{label}</span>
      </div>

      {known && (
        <>
          <div className="relative h-2 rounded-full bg-slate-700 overflow-hidden">
            <div className={`h-full ${TONE[tone].bar}`} style={{ width: `${(1 - free / total) * 100}%` }} />
            {enabled && disk.min_free > 0 && disk.min_free < total && (
              // Where the bar must not get past
              <div className="absolute inset-y-0 w-0.5 bg-white/70" style={{ left: `${(1 - disk.min_free / total) * 100}%` }} />
            )}
          </div>
          <p className="text-xs text-slate-400 tabular-nums">
            {formatBytes(free)} free of {formatBytes(total)}
            {disk.running > 0 && ` · ${disk.running} downloading, ${formatBytes(disk.to_come)} to come`}
            {enabled && disk.low && disk.resume_at !== null && ` · starts again at ${formatBytes(disk.resume_at)}`}
          </p>
        </>
      )}
      {!disk.readable && (
        <p className="text-xs text-slate-400">Not mounted, or not answering. Downloads to it aren't held back.</p>
      )}
      {disk.sources.length > 0 && <p className="text-xs text-slate-500 break-words">{disk.sources.join(', ')}</p>}

      <div className="flex flex-wrap items-center gap-2">
        <span className="flex-1 text-xs text-slate-400">
          {disk.override === null ? 'Keeps the default' : 'Its own minimum'}
        </span>
        {disk.override !== null && (
          <button
            type="button"
            onClick={() => onMinimum(null)}
            className="flex items-center gap-1 rounded-lg px-2 py-1.5 text-xs text-slate-300 hover:text-white hover:bg-slate-700/60"
          >
            <RotateCcw className="w-3.5 h-3.5" /> Use default
          </button>
        )}
        <GbInput label={`Keep free on ${disk.path}`} value={disk.min_free} onSave={onMinimum} />
      </div>
    </li>
  );
}

/** A size in GB, saved on Enter or blur; anything unusable goes back. */
function GbInput({ label, value, onSave }: { label: string; value: number; onSave: (bytes: number) => void }) {
  const [draft, setDraft] = useState<string | null>(null);
  const commit = () => {
    if (draft === null) return;
    const bytes = fromGb(draft);
    setDraft(null);
    if (bytes === null) notify({ type: 'error', title: 'Not a size', message: 'Enter an amount in GB, 0 or more.' });
    else if (draft.trim() !== toGb(value)) onSave(bytes);
  };
  return (
    <span className="flex items-center gap-1.5 shrink-0">
      <input
        type="text"
        inputMode="decimal"
        aria-label={`${label} (GB)`}
        value={draft ?? toGb(value)}
        onChange={e => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={e => {
          if (e.key === 'Enter') e.currentTarget.blur();
          if (e.key === 'Escape') setDraft(null);
        }}
        className="w-20 rounded-lg border border-slate-600 bg-slate-700/50 px-2 py-1.5 text-right text-sm tabular-nums text-white focus:outline-none focus:border-cyan-500"
      />
      <span className="text-xs text-slate-400">GB</span>
    </span>
  );
}
