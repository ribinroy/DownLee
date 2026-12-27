import { useEffect, useRef, useState } from 'react';
import { CalendarClock, Clock } from 'lucide-react';
import type { Stats } from '../types';
import { useDiskGuard } from '../hooks/useDiskGuard';
import { diskForecast } from '../utils/diskGuard';
import { formatBytes } from '../utils/format';
import { scheduledDetail, toDownloadBytes, toDownloadDetail } from '../utils/queueStats';

/** The header's "to download" figure. Hover, tap or focus + Enter opens what it
 *  is made of and what it does to each disk: free now -> free once the whole
 *  queue is done. */
export function ToDownloadPill({ stats, showSecured }: { stats: Stats; showSecured: boolean }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const later = scheduledDetail(stats);

  // A tap has no "leave": anywhere else closes it
  useEffect(() => {
    if (!open) return;
    const outside = (e: PointerEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    const escape = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('pointerdown', outside);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('keydown', escape);
    };
  }, [open]);

  return (
    // Below sm the panel is placed against the header, not this pill, so it
    // can't run off a phone's screen
    <div
      ref={ref}
      className="sm:relative"
      onPointerEnter={e => { if (e.pointerType === 'mouse') setOpen(true); }}
      onPointerLeave={e => { if (e.pointerType === 'mouse') setOpen(false); }}
    >
      <button
        type="button"
        aria-expanded={open}
        aria-label={`To download: ${formatBytes(toDownloadBytes(stats))}. ${later ? `${later}. ` : ''}Show disk space`}
        // A mouse already opened it by hovering; its click must not close it
        onClick={e => { if ((e.nativeEvent as PointerEvent).pointerType !== 'mouse') setOpen(o => !o); }}
        className="relative flex items-center gap-1 sm:gap-2 px-2 sm:px-3 py-1.5 bg-slate-700/50 rounded-lg cursor-default sm:min-w-[100px]"
      >
        <Clock className="hidden sm:block w-4 h-4 text-yellow-400" />
        <span className="text-xs sm:text-sm text-yellow-400 tabular-nums">
          {formatBytes(toDownloadBytes(stats))}{stats.unsized_count ? '+' : ''}
        </span>
        {/* Put off to a set time: not in the figure, so say they are there. On
            a phone a corner badge - the header has no width to spare */}
        {!!stats.scheduled_count && (
          <span className="absolute -top-1.5 -right-1.5 sm:static flex items-center gap-0.5 rounded-full px-1 sm:p-0 bg-slate-900 sm:bg-transparent border border-violet-400/60 sm:border-0 text-[10px] sm:text-xs text-violet-300 tabular-nums">
            <CalendarClock className="w-2.5 h-2.5 sm:w-3.5 sm:h-3.5" />{stats.scheduled_count}
          </span>
        )}
      </button>
      {open && (
        // The padding bridges the gap, so the mouse can move onto the panel
        <div className="absolute top-full inset-x-3 sm:inset-x-auto sm:left-1/2 sm:-translate-x-1/2 sm:w-80 pt-2 z-50">
          <div role="dialog" aria-label="Disk space" className="rounded-xl border border-slate-700 bg-slate-900 p-3 text-xs text-white shadow-2xl">
            {toDownloadDetail(stats).map((line, i) => (
              <div key={line} className={i ? 'text-slate-400' : 'font-medium'}>{line}</div>
            ))}
            {later && <div className="text-slate-500">The space below counts those too</div>}
            <DiskList showSecured={showSecured} />
          </div>
        </div>
      )}
    </div>
  );
}

/** Mounted only while open, so the disks are only read then. */
function DiskList({ showSecured }: { showSecured: boolean }) {
  const { data, isError } = useDiskGuard(showSecured);
  if (!data) {
    return <p className="mt-3 text-slate-500">{isError ? "Couldn't read the disks" : 'Reading the disks…'}</p>;
  }
  return (
    <ul className="mt-3 space-y-3 max-h-[60vh] overflow-y-auto">
      {data.disks.filter(d => d.readable).map(disk => {
        const f = diskForecast(disk);
        return (
          <li key={disk.path}>
            <div className="flex items-baseline justify-between gap-3">
              <span className="truncate font-medium text-slate-200" title={disk.path}>
                {disk.path === '/' ? 'System disk' : disk.path}
              </span>
              <span className="shrink-0 text-slate-500 tabular-nums">{formatBytes(f.total)}</span>
            </div>
            <div className="my-1.5 flex h-1.5 overflow-hidden rounded-full bg-slate-700">
              <div className="bg-slate-400" style={{ width: `${f.usedPct}%` }} />
              <div className={f.tone === 'ok' ? 'bg-yellow-400' : 'bg-red-400'} style={{ width: `${f.queuePct}%` }} />
            </div>
            <div className="flex justify-between gap-3 tabular-nums">
              <span className="text-slate-400">{formatBytes(f.free)} free now</span>
              <span className={f.tone === 'ok' ? 'text-green-400' : f.tone === 'tight' ? 'text-amber-400' : 'text-red-400'}>
                {f.after < 0 ? `${formatBytes(-f.after)} short` : `${formatBytes(f.after)} after`}
              </span>
            </div>
            {f.unsized > 0 && <div className="text-slate-500">plus {f.unsized} of unknown size</div>}
          </li>
        );
      })}
    </ul>
  );
}
