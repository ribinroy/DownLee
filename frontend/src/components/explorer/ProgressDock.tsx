import { useEffect, useRef, useState } from 'react';
import { Copy, Scissors, Trash2, Pause, Check, AlertTriangle, X } from 'lucide-react';
import { type FileTransfer, isTransferActive, transferPercent, transferTitle, pathBaseName } from '../../api/files';
import { clockTime } from '../../utils/folderOptions';

/** A delete in flight. One request with no progress of its own, so its ring
 *  spins rather than fills. */
export interface DeleteOp {
  id: number;
  paths: string[];
  permanent: boolean;
  remote: boolean;
  startedAt: number;
}

export function deleteTitle(d: DeleteOp): string {
  const what = d.paths.length === 1 ? pathBaseName(d.paths[0]) : `${d.paths.length} items`;
  if (d.remote) return `Deleting ${what} on the VPS`;
  return d.permanent ? `Deleting ${what}` : `Moving ${what} to the trash`;
}

const R = 20;
const C = 2 * Math.PI * R;

/** Ring colour + the centre for a transfer, by its state. */
function transferLook(t: FileTransfer) {
  if (t.status === 'paused') return { stroke: 'stroke-amber-400', center: <Pause className="w-4 h-4 text-amber-400" /> };
  if (isTransferActive(t)) {
    return { stroke: 'stroke-cyan-400', center: <span className="text-[11px] font-semibold tabular-nums text-white">{Math.floor(transferPercent(t))}%</span> };
  }
  if (t.status === 'done') return { stroke: 'stroke-green-400', center: <Check className="w-4 h-4 text-green-400" /> };
  return { stroke: t.status === 'cancelled' ? 'stroke-slate-400' : 'stroke-yellow-400', center: <AlertTriangle className="w-4 h-4 text-yellow-400" /> };
}

function Ring({ pct, stroke, spin, center, badge, label, onClick, pressed }: {
  pct: number; stroke: string; spin?: boolean; center: React.ReactNode; badge: React.ReactNode;
  label: string; onClick: () => void; pressed?: boolean;
}) {
  return (
    <button
      onClick={onClick}
      title={label}
      aria-label={label}
      aria-expanded={pressed}
      className="relative w-12 h-12 sm:w-14 sm:h-14 shrink-0 rounded-full bg-slate-900/95 border border-slate-700 shadow-lg shadow-black/40 backdrop-blur flex items-center justify-center transition-transform hover:scale-105 motion-safe:animate-[ring-in_200ms_ease-out]"
    >
      <svg viewBox="0 0 48 48" className={`absolute inset-0 w-full h-full -rotate-90 ${spin ? 'animate-spin [animation-duration:1.2s]' : ''}`} aria-hidden>
        <circle cx="24" cy="24" r={R} fill="none" strokeWidth="4" className="stroke-slate-700" />
        <circle
          cx="24" cy="24" r={R} fill="none" strokeWidth="4" strokeLinecap="round"
          className={`${stroke} transition-[stroke-dashoffset] duration-500`}
          strokeDasharray={C} strokeDashoffset={C * (1 - Math.max(0, Math.min(100, pct)) / 100)}
        />
      </svg>
      <span className="relative">{center}</span>
      <span className="absolute -bottom-0.5 -right-0.5 w-5 h-5 rounded-full bg-slate-800 border border-slate-600 flex items-center justify-center text-slate-300">
        {badge}
      </span>
    </button>
  );
}

/**
 * Copies, moves and deletes as rings floating at the bottom right, in a row
 * that grows leftwards from the app's + button. A copy or move opens the full
 * details (`onOpenTransfer`); a delete expands into a card of its own.
 */
export function ProgressDock({ transfers, deletes, onOpenTransfer }: {
  transfers: FileTransfer[];
  deletes: DeleteOp[];
  onOpenTransfer: (id: string) => void;
}) {
  const [expanded, setExpanded] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const dockRef = useRef<HTMLDivElement>(null);
  const open = deletes.find(d => d.id === expanded) ?? null;

  // The card's timer ticks only while it is open.
  useEffect(() => {
    if (!open) return;
    setNow(Date.now());
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      if (dockRef.current && !dockRef.current.contains(e.target as Node)) setExpanded(null);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setExpanded(null); };
    document.addEventListener('pointerdown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('pointerdown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  if (!transfers.length && !deletes.length) return null;

  return (
    <div
      ref={dockRef}
      data-testid="progress-dock"
      className="fixed z-40 bottom-4 right-[4.5rem] sm:bottom-6 sm:right-[6.5rem] max-w-[calc(100vw-5.5rem)] flex flex-row-reverse flex-wrap-reverse items-end gap-2"
    >
      {deletes.map(d => (
        <Ring
          key={`d${d.id}`}
          pct={28}
          spin
          stroke="stroke-red-400"
          center={<Trash2 className="w-4 h-4 text-red-300" />}
          badge={<Trash2 className="w-3 h-3" />}
          label={deleteTitle(d)}
          pressed={expanded === d.id}
          onClick={() => setExpanded(e => (e === d.id ? null : d.id))}
        />
      ))}
      {transfers.map(t => {
        const look = transferLook(t);
        return (
          <Ring
            key={t.id}
            pct={transferPercent(t)}
            stroke={look.stroke}
            center={look.center}
            badge={t.move ? <Scissors className="w-3 h-3" /> : <Copy className="w-3 h-3" />}
            label={`${transferTitle(t)}${isTransferActive(t) ? ` - ${Math.floor(transferPercent(t))}%` : ''}`}
            onClick={() => onOpenTransfer(t.id)}
          />
        );
      })}

      {open && (
        <div role="dialog" aria-label={deleteTitle(open)}
          className="absolute bottom-full right-0 mb-2 w-72 max-w-[calc(100vw-2rem)] rounded-2xl border border-slate-700 bg-slate-900/95 backdrop-blur-md shadow-2xl shadow-black/50 p-3 text-sm">
          <div className="flex items-start gap-2">
            <Trash2 className="w-4 h-4 mt-0.5 shrink-0 text-red-400" />
            <div className="flex-1 min-w-0">
              <div className="text-white font-medium truncate">{deleteTitle(open)}</div>
              <div className="text-xs text-slate-400">
                {open.remote ? 'Permanent - the VPS has no trash' : open.permanent ? 'Permanent' : 'Recoverable from the trash folder on this disk'}
                {' · '}running {clockTime(Math.max(0, (now - open.startedAt) / 1000))}
              </div>
            </div>
            <button onClick={() => setExpanded(null)} aria-label="Close" className="p-0.5 text-slate-500 hover:text-white">
              <X className="w-4 h-4" />
            </button>
          </div>
          <ul className="mt-2 max-h-48 overflow-y-auto space-y-0.5 text-xs text-slate-300">
            {open.paths.map(p => <li key={p} className="truncate" title={p}>{pathBaseName(p)}</li>)}
          </ul>
        </div>
      )}
    </div>
  );
}
