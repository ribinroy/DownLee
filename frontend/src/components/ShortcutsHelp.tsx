import { useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { Keyboard, X } from 'lucide-react';
import { trapTab } from '../utils/player';
import { SHORTCUTS } from '../utils/listKeys';

/** The downloads list's keyboard shortcuts. `?` opens it; `?` or Esc closes it. */
export function ShortcutsHelp({ onClose }: { onClose: () => void }) {
  const boxRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented) return;   // the very press that opened it
      if (e.key === 'Escape' || (e.key === '?' && !e.repeat)) { e.preventDefault(); onClose(); }
      else trapTab(e, boxRef.current);
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);

  // The keyboard moves in, and back to where it was afterwards
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    const overflow = document.body.style.overflow;
    closeRef.current?.focus();
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = overflow;
      before?.focus?.({ preventScroll: true });
    };
  }, []);

  return createPortal(
    <div className="fixed inset-0 z-[100] flex items-center justify-center bg-black/50 p-4" onClick={onClose}>
      <div
        ref={boxRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="shortcuts-title"
        onClick={e => e.stopPropagation()}
        className="w-full max-w-md max-h-[90dvh] overflow-y-auto bg-slate-800 rounded-xl border border-slate-700 shadow-xl"
      >
        <div className="flex items-center gap-2 px-4 sm:px-6 py-4 border-b border-slate-700">
          <Keyboard className="w-5 h-5 text-cyan-400" />
          <h2 id="shortcuts-title" className="flex-1 text-base sm:text-lg font-semibold text-white">Keyboard shortcuts</h2>
          <button ref={closeRef} onClick={onClose} aria-label="Close" className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-slate-700/60">
            <X className="w-5 h-5" />
          </button>
        </div>
        <dl className="px-4 sm:px-6 py-3">
          {SHORTCUTS.map(({ keys, label }) => (
            <div key={label} className="flex items-center justify-between gap-4 py-1.5 text-sm">
              <dt className="text-slate-300">{label}</dt>
              <dd className="shrink-0 flex items-center gap-1.5 text-slate-500">
                {keys.map((k, i) => (
                  <span key={k} className="flex items-center gap-1.5">
                    {i > 0 && 'or'}
                    <kbd className="min-w-7 rounded-md border border-slate-600 bg-slate-900/60 px-2 py-0.5 text-center font-sans text-xs text-slate-200">{k}</kbd>
                  </span>
                ))}
              </dd>
            </div>
          ))}
        </dl>
      </div>
    </div>,
    document.body,
  );
}
