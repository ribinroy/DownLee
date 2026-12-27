import { useEffect } from 'react';
import { useIsMutating } from '@tanstack/react-query';
import { getToken } from '../api';
import { isTransferActive } from '../api/files';
import { useFileTransfers } from '../hooks/useFiles';

/** Asks before the tab is closed or reloaded while something is in progress: a
 *  copy or move, or anything still being sent (an upload, a delete, a .torrent,
 *  a save). Downloads don't count: they run on the server for hours.
 *
 *  The dialog and its wording are the browser's; a page can't supply its own.
 *  Mounted once, by Layout, so it holds on every page - and a component of its
 *  own, so polling a running copy doesn't re-render the whole app. */
export function LeaveGuard() {
  const sending = useIsMutating() > 0;
  const copying = !!useFileTransfers().data?.transfers.some(isTransferActive);
  const busy = sending || copying;

  // Only listening while busy: a beforeunload listener can keep a page out of
  // the browser's back/forward cache.
  useEffect(() => {
    if (!busy) return;
    const ask = (e: BeforeUnloadEvent) => {
      // Signed out: the reload to the login page must not be held up.
      if (!getToken()) return;
      e.preventDefault();
      e.returnValue = true; // browsers that ignore preventDefault here
    };
    window.addEventListener('beforeunload', ask);
    return () => window.removeEventListener('beforeunload', ask);
  }, [busy]);

  return null;
}
