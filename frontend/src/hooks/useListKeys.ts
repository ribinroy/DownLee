import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type RefObject } from 'react';
import type { Download } from '../types';
import { startKeys } from '../lib/inputMode';
import {
  isTyping, listKey, neighbour, overlayOpen, scrollDelta, takesEnter, type RowAction,
} from '../utils/listKeys';

/** Marks a row with its download's id. */
export const ROW_ATTR = 'data-download-id';
/** Marks the buttons floating over the page, which a row must not end up under. */
export const FLOATING_ATTR = 'data-floating-button';
/** Marks the fixed page header, for the same reason. */
export const HEADER_ATTR = 'data-page-header';

/** Rows left below the highlight when the next page is asked for. */
const LOAD_AHEAD = 5;
/** Space between a row and what it is kept clear of, px. */
const GAP = 12;
/** The page's own padding under the list (`pb-24`), px. */
const PAGE_END = 96;

interface Active { id: number | null; shown: boolean }
const NONE: Active = { id: null, shown: false };

/** The row the keyboard was last on, and in which list. */
export interface LastRow { id: number; view: string }

interface Options {
  downloads: Download[];
  /** Changes with the search, filter and sort: another list, not a live change. */
  view: string;
  listRef: RefObject<HTMLElement | null>;
  searchRef: RefObject<HTMLInputElement | null>;
  loadMore: () => void;
  onHelp: () => void;
  /** Outlives the page, so coming back continues from the same row. */
  rememberedRef: RefObject<LastRow | null>;
}

/** What is free of the header and of the floating buttons above this row. */
function clearArea(row: DOMRect) {
  const header = document.querySelector(`[${HEADER_ATTR}]`)?.getBoundingClientRect();
  let bottom = window.innerHeight - GAP;
  document.querySelectorAll(`[${FLOATING_ATTR}]`).forEach(el => {
    const r = el.getBoundingClientRect();
    if (r.width && r.left < row.right && r.right > row.left) bottom = Math.min(bottom, r.top - GAP);
  });
  // A window too low to clear a whole stack of buttons still needs room for a row
  return { top: (header?.bottom ?? 0) + GAP, bottom: Math.max(bottom, window.innerHeight / 2) };
}

/**
 * The downloads list by keyboard. One row is highlighted and holds the focus;
 * keys act on it through the row's own buttons (`register`). Mouse and touch
 * never bring the highlight up: only a key does, and a press elsewhere ends it.
 */
export function useListKeys({ downloads, view, listRef, searchRef, loadMore, onHelp, rememberedRef }: Options) {
  const joined = downloads.map(d => d.id).join();
  // The same array while the same rows are listed, however often one updates
  const ids = useMemo(() => (joined ? joined.split(',').map(Number) : []), [joined]);

  const [active, setActive] = useState<Active>(NONE);

  // The list changed under the highlight. It stays on its download; if that is
  // gone, on the one that followed it - or the first, in a different list.
  const [seen, setSeen] = useState({ ids, last: ids, view, fresh: false });
  if (seen.ids !== ids || seen.view !== view) {
    const fresh = seen.fresh || seen.view !== view;
    const loaded = ids.length > 0;
    setSeen({ ids, last: loaded ? ids : seen.last, view, fresh: fresh && !loaded });
    if (loaded && active.id !== null) {
      if (!active.shown) {
        if (fresh || !ids.includes(active.id)) setActive(NONE);
      } else if (!ids.includes(active.id)) {
        setActive({ id: fresh ? ids[0] : neighbour(seen.last, ids, active.id), shown: true });
      }
    }
  }

  const actions = useRef(new Map<number, (action: RowAction) => void>());
  const register = useCallback((id: number, act: (action: RowAction) => void) => {
    actions.current.set(id, act);
    return () => { if (actions.current.get(id) === act) actions.current.delete(id); };
  }, []);

  const rowOf = useCallback((id: number | null) =>
    listRef.current?.querySelector<HTMLElement>(`[${ROW_ATTR}="${id}"]`) ?? null, [listRef]);
  const idOf = useCallback((target: EventTarget | null) => {
    const row = target instanceof Element ? target.closest(`[${ROW_ATTR}]`) : null;
    return row && listRef.current?.contains(row) ? Number(row.getAttribute(ROW_ATTR)) : null;
  }, [listRef]);

  // Focus it (unless one of its own buttons has the focus) and bring it into view
  useLayoutEffect(() => {
    const row = active.shown ? rowOf(active.id) : null;
    if (!row || overlayOpen()) return;
    if (!row.contains(document.activeElement)) row.focus({ preventScroll: true });
    const { top, bottom } = clearArea(row.getBoundingClientRect());
    // The last rows need something to scroll into to get above the buttons
    if (listRef.current) {
      const extra = window.innerHeight - bottom - PAGE_END;
      listRef.current.style.marginBottom = extra > 0 ? `${extra}px` : '';
    }
    const delta = scrollDelta(row.getBoundingClientRect(), top, bottom);
    if (delta) window.scrollBy(0, delta);
  }, [active, rowOf, listRef]);

  // A dialog that closes, or a button that goes with a status, drops the focus
  // on the body: the row takes it back.
  const refocus = useCallback(() => {
    if (document.activeElement && document.activeElement !== document.body) return;
    if (!overlayOpen()) rowOf(active.id)?.focus({ preventScroll: true });
  }, [active.id, rowOf]);
  useEffect(() => { if (active.shown) refocus(); }, [downloads, active.shown, refocus]);
  useEffect(() => {
    if (!active.shown) return;
    const observer = new MutationObserver(refocus);   // dialogs are portals: children of the body
    observer.observe(document.body, { childList: true });
    return () => observer.disconnect();
  }, [active.shown, refocus]);

  // Where the keyboard comes in: the row last used while it is on screen, else
  // the first one that is.
  const entry = () => {
    const focused = idOf(document.activeElement);
    if (focused !== null) return focused;
    const onScreen = (id: number | null) => {
      const r = rowOf(id)?.getBoundingClientRect();
      if (!r) return false;
      const { top, bottom } = clearArea(r);
      return r.top >= top - GAP && r.top < bottom;
    };
    const last = active.id ?? (rememberedRef.current?.view === view ? rememberedRef.current.id : null);
    if (last !== null && ids.includes(last) && onScreen(last)) return last;
    return ids.find(onScreen) ?? ids[0];
  };

  const goTo = (id: number) => {
    startKeys();
    rememberedRef.current = { id, view };
    setActive({ id, shown: true });
    if (ids.indexOf(id) + LOAD_AHEAD >= ids.length) loadMore();
  };

  const move = (by: 1 | -1) => {
    const at = active.shown && active.id !== null ? ids.indexOf(active.id) : -1;
    goTo(at < 0 ? entry() : ids[Math.min(Math.max(at + by, 0), ids.length - 1)]);
  };

  const byKeys = useRef(false);
  // The row `/` was pressed on, for Esc to go back to
  const cameFrom = useRef<number | null>(null);

  const onKey = (e: KeyboardEvent) => {
    byKeys.current = true;
    const key = listKey(e);
    if (!key || overlayOpen()) return;

    const search = searchRef.current;
    if (search && e.target === search) {
      if (e.key === 'ArrowDown' && ids.length) {
        e.preventDefault();
        goTo(entry());
      } else if (key === 'leave') {
        e.preventDefault();
        search.blur();
        if (cameFrom.current !== null && ids.includes(cameFrom.current)) goTo(cameFrom.current);
      }
      return;
    }
    if (isTyping(e.target)) return;

    if (key === 'down' || key === 'up') {
      if (!ids.length) return;
      e.preventDefault();
      move(key === 'down' ? 1 : -1);
      return;
    }
    if (e.repeat) return;
    if (key === 'search') {
      e.preventDefault();
      const from = active.shown ? active.id : null;
      window.scrollTo(0, 0);   // the box scrolls with the page
      search?.focus({ preventScroll: true });
      search?.select();
      cameFrom.current = from;
    } else if (key === 'help') {
      e.preventDefault();
      onHelp();
    } else if (active.shown && active.id !== null) {
      if (key === 'leave') {
        e.preventDefault();
        (document.activeElement as HTMLElement | null)?.blur();
        setActive(a => ({ ...a, shown: false }));
      } else if (!(key === 'play' && takesEnter(e.target))) {
        e.preventDefault();
        actions.current.get(active.id)?.(key);
      }
    }
  };

  useEffect(() => {
    // Capturing: asked before a dialog's own Escape has taken it off the page
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
    // No dependency list: it closes over the rows and the highlight, and
    // re-binding one listener is cheaper than mirroring them in refs.
  });

  useEffect(() => {
    const hide = () => setActive(a => (a.shown ? { ...a, shown: false } : a));
    const onFocus = (e: FocusEvent) => {
      if (overlayOpen()) return;
      cameFrom.current = null;
      const id = idOf(e.target);
      if (id === null) hide();
      // Tab came to a row, or to a button in one
      else if (byKeys.current) setActive(a => (a.shown && a.id === id ? a : { id, shown: true }));
    };
    const onPointer = () => {
      byKeys.current = false;
      if (!overlayOpen()) hide();   // working in the row's own dialog keeps it
    };
    document.addEventListener('focusin', onFocus);
    window.addEventListener('pointerdown', onPointer, true);
    return () => {
      document.removeEventListener('focusin', onFocus);
      window.removeEventListener('pointerdown', onPointer, true);
    };
  }, [idOf]);

  return {
    /** The highlighted row, if the keyboard is in use. */
    activeId: active.shown ? active.id : null,
    /** The one row Tab stops at. */
    tabStopId: active.id !== null && ids.includes(active.id) ? active.id : ids[0] ?? null,
    register,
  };
}
