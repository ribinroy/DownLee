import { useEffect, useRef } from 'react';
import { Check, X } from 'lucide-react';
import { PLAYER_BUTTON } from '../../utils/player';

export interface MenuOption { value: string; label: string; hint?: string }

interface PlayerMenuProps {
  title: string;
  options: MenuOption[];
  value: string;
  onPick: (value: string) => void;
  onClose: () => void;
  /** Where the popover hangs on a wide screen: offsets from the player's right and bottom edges. */
  anchor: { right: number; bottom: number };
}

/**
 * One control's choices: a bottom sheet on a phone, a popover above the button
 * from `sm` up. Drawn inside the player's box, so fullscreen keeps it.
 */
export function PlayerMenu({ title, options, value, onPick, onClose, anchor }: PlayerMenuProps) {
  const listRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const list = listRef.current;
    const current = list?.querySelector<HTMLElement>('[aria-checked="true"]') ?? list?.querySelector<HTMLElement>('button');
    current?.focus({ preventScroll: true });
    current?.scrollIntoView({ block: 'center' });
  }, []);

  // Escape closes this before the surrounding modal, like the info panel.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopImmediatePropagation();
      onClose();
    };
    window.addEventListener('keydown', onKey, true);
    window.addEventListener('resize', onClose);     // the anchor moved
    return () => {
      window.removeEventListener('keydown', onKey, true);
      window.removeEventListener('resize', onClose);
    };
  }, [onClose]);

  const onKeyDown = (e: React.KeyboardEvent) => {
    e.stopPropagation();      // the arrows move here, they don't seek
    if (e.key === 'Tab') { e.preventDefault(); onClose(); return; }
    const items = Array.from(listRef.current?.querySelectorAll<HTMLElement>('button') ?? []);
    const i = items.indexOf(document.activeElement as HTMLElement);
    const to = ({
      ArrowDown: (i + 1) % items.length, ArrowUp: (i - 1 + items.length) % items.length, Home: 0, End: items.length - 1,
    } as Record<string, number>)[e.key];
    if (to === undefined) return;
    e.preventDefault();
    items[to]?.focus();
  };

  return (
    <div className="absolute inset-0 z-30" onKeyDown={onKeyDown}>
      <div data-testid="menu-backdrop" className="absolute inset-0 bg-black/50 sm:bg-transparent" onClick={onClose} />
      <div
        data-testid="player-menu"
        style={{ '--menu-right': `${anchor.right}px`, '--menu-bottom': `${anchor.bottom}px` } as React.CSSProperties}
        className={
          'absolute flex flex-col bg-slate-900/95 backdrop-blur-md border border-white/10 shadow-2xl text-white ' +
          'inset-x-0 bottom-0 max-h-[70%] rounded-t-2xl pb-[env(safe-area-inset-bottom)] ' +
          'sm:left-auto sm:right-[var(--menu-right)] sm:bottom-[var(--menu-bottom)] sm:w-60 sm:rounded-xl sm:pb-0 ' +
          'sm:max-h-[calc(100%-var(--menu-bottom)-0.75rem)]'
        }
      >
        <div className="flex items-center justify-between shrink-0 pl-4 pr-1 sm:py-2.5 border-b border-white/10">
          <h4 className="text-sm font-medium">{title}</h4>
          <button type="button" onClick={onClose} aria-label="Close menu" className={`${PLAYER_BUTTON} sm:hidden`}>
            <X className="w-5 h-5" />
          </button>
        </div>
        <div ref={listRef} role="menu" aria-label={title} className="overflow-y-auto overscroll-contain p-1.5">
          {options.map(o => (
            <button
              key={o.value}
              type="button"
              role="menuitemradio"
              aria-checked={o.value === value}
              onClick={() => { onPick(o.value); onClose(); }}
              className={`w-full min-h-11 flex items-center gap-3 px-3 rounded-lg text-left text-sm hover:bg-white/10 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-cyan-400 ${o.value === value ? 'text-cyan-300' : ''}`}
            >
              <Check className={`w-4 h-4 shrink-0 ${o.value === value ? '' : 'invisible'}`} />
              <span className="min-w-0 flex-1 break-words">{o.label}</span>
              {o.hint && <span className="shrink-0 text-xs text-slate-400">{o.hint}</span>}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
